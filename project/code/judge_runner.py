"""Управляет очередями провайдеров, учитывает расходы и восстанавливает запуск после сбоя.

Журнал attempts.jsonl хранит события каждой попытки, а verdicts.jsonl содержит
окончательные ответы. Один запрос может потребовать нескольких попыток.
"""


from collections import Counter, defaultdict, deque
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal
import heapq
import json
import os
import time

from judge_client import AuthError, expense, extract, parse_verdict, price, retry_after, utc
from judge_protocol import MAX_TOKENS, dump, lines, prompt, read_json, request_body, sha, write_json, write_text


class BusyRun(Exception):
    """Сигнализирует о том, что каталог запуска уже занят другим процессом."""
    pass


@contextmanager
def run_lock(directory):
    """Удерживает блокировку каталога, пока процесс работает с журналами запуска."""
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / "run.lock").open("a+b") as lock:
        if os.name == "nt":
            import msvcrt
            lock.seek(0)
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                raise BusyRun("Каталог запуска уже открыт другим процессом") from None
        else:
            import fcntl
            try:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                raise BusyRun("Каталог запуска уже открыт другим процессом") from None
        yield


def timestamp(value):
    """Переводит время из формата ISO 8601 в секунды с начала эпохи Unix."""
    return datetime.fromisoformat(value).timestamp()


def iter_journal(path, repair=False):
    """Читает журнал по одной записи. В режиме восстановления отделяет оборванную последнюю строку."""
    if not path.exists():
        return
    with path.open("r+b" if repair else "rb") as file:
        while True:
            offset = file.tell()
            line = file.readline()
            if not line:
                return
            if not line.endswith(b"\n"):
                if not repair:
                    raise ValueError("Неполная строка в " + path.name + ". Восстановите запуск командой resume.")
                tail = path.with_name(path.name + ".partial." + sha(line)[:16])
                if not tail.exists():
                    with tail.open("xb") as quarantine:
                        quarantine.write(line)
                        quarantine.flush()
                        os.fsync(quarantine.fileno())
                file.seek(offset)
                file.truncate()
                file.flush()
                os.fsync(file.fileno())
                return
            try:
                yield json.loads(line.decode("utf-8"))
            except (UnicodeError, ValueError):
                raise ValueError("Повреждена полная строка журнала {} на смещении {}".format(
                    path.name, offset)) from None


def append(file, row):
    """Дописывает событие отдельной строкой JSON и принудительно сохраняет изменения на диск."""
    file.write(dump(row) + "\n")
    file.flush()
    os.fsync(file.fileno())


class Journal:
    """Восстанавливает состояние запросов, версий моделей и расходов по журналу попыток."""
    def __init__(self, path, plan, passport, repair):
        """Строит индекс запросов по плану, воспроизводит события и сверяет итоговые вердикты."""
        self.path = path
        self.passport = passport
        self.index = {row["request_id"]: row for row in plan}
        self.intents = {}
        self.results = {}
        self.final = {}
        self.last_number = Counter()
        self.segments = {}
        self.spent = Decimal(0)
        self.possible_cost_results = Decimal(0)
        for event in iter_journal(path / "attempts.jsonl", repair):
            self.consume(event)
        self.validate_verdicts(repair)

    def validate_verdicts(self, repair):
        """Ищет противоречия и при восстановлении дописывает сохранившиеся только в журнале попыток вердикты."""
        verdict_path = self.path / "verdicts.jsonl"
        recorded = set()
        for verdict in iter_journal(verdict_path, repair):
            rid = verdict["request_id"]
            if rid in recorded or self.final.get(rid) != verdict:
                raise ValueError("Журнал вердиктов расходится с журналом попыток")
            recorded.add(rid)
        # После сбоя ответ мог попасть в журнал попыток, но ещё не попасть в файл вердиктов.
        missing = [verdict for rid, verdict in self.final.items() if rid not in recorded]
        if missing and repair:
            with verdict_path.open("a", encoding="utf-8", newline="\n") as file:
                for verdict in missing:
                    append(file, verdict)

    def consume(self, event):
        """Проверяет очередное событие и обновляет номер попытки, расходы или итоговый вердикт."""
        if event["run_id"] != self.passport["run_id"]:
            raise ValueError("В журнале встретился чужой run_id")
        kind = event["event"]
        if kind == "oauth_failure":
            return
        rid, number = event["request_id"], event["http_attempt"]
        row = self.index.get(rid)
        if row is None or any(event[key] != value for key, value in row.items()):
            raise ValueError("Строка журнала расходится с планом")
        key = rid, number
        if kind == "send_intent":
            if number != self.last_number[rid] + 1 or rid in self.final:
                raise ValueError("Дублирование завершённого вызова или разрыв нумерации")
            self.intents[key] = event
            self.last_number[rid] = number
            return
        if kind != "http_result" or key not in self.intents or key in self.results or rid in self.final:
            raise ValueError("Нарушена последовательность попыток в журнале")
        self.results[key] = event
        self.spent += Decimal(event["estimated_cost_rub"])
        if event["cost_basis"] == "estimated_possible_charge":
            self.possible_cost_results += Decimal(event["estimated_cost_rub"])
        if event["segment"] is not None:
            self.segments[event["model"]] = event["segment"], event["segment_signature"]
        if event["verdict"] is not None:
            self.final[rid] = event["verdict"]

    def unresolved(self):
        """Находит попытки, для которых записано намерение отправить запрос, но неизвестен результат."""
        return {key: event for key, event in self.intents.items() if key not in self.results}

    def last(self, rid):
        """Возвращает результат последней попытки запроса либо None, если ответа в журнале нет."""
        return self.results.get((rid, self.last_number[rid]))

    def segment(self, model, info):
        """Определяет, начался ли новый сегмент наблюдений из-за смены версии или идентификатора модели."""
        previous = self.segments.get(model)
        signature = {key: info[key] for key in ("reported_model", "model_version", "system_fingerprint")
                     if info[key] is not None}
        if not signature:
            return (*(previous or (None, {})), False)
        if not previous:
            return 1, signature, True
        number, known = previous
        changed = any(key in known and known[key] != value for key, value in signature.items())
        return number + int(changed), signature if changed else dict(known, **signature), changed


def read_run(path, repair=False):
    """Сверяет контрольную сумму плана с паспортом и загружает состояние запуска."""
    passport = read_json(path / "passport.json")
    plan_path = path / "plan.jsonl"
    if sha(plan_path.read_bytes()) != passport["plan_sha256"]:
        raise ValueError("Хеш сохранённого плана не совпадает с паспортом")
    rows = list(iter_journal(plan_path))
    return rows, passport, Journal(path, rows, passport, repair)


def prepare_run(path, rows, protocol, run_id, simulation, limits):
    """Создаёт план и паспорт нового запуска, исключая перезапись существующих результатов."""
    target = path / "passport.json"
    if target.exists():
        raise ValueError("Запуск уже существует. Воспользуйтесь resume.")
    if any((path / name).exists() for name in ("attempts.jsonl", "verdicts.jsonl", "checkpoint.json")):
        raise ValueError("Каталог содержит журнал с отсутствующим паспортом")
    passport = dict(protocol, run_id=run_id, created_at_utc=utc(), simulation=simulation,
                    original_limits=limits)
    write_text(path / "plan.jsonl", lines(rows))
    write_json(target, passport)
    return passport


class Queue:
    """Ведёт очередь одного провайдера с разделением на этапы и учётом задержек между запросами."""
    def __init__(self, rows, journal, settings):
        """Оставляет в очереди незавершённые запросы и восстанавливает минутный расход токенов Flash."""
        self.settings = settings
        self.phases = defaultdict(deque)
        self.phase = 0
        self.retries = []
        self.pending = 0
        self.next_send = 0.0
        self.errors = 0
        self.hits_429 = deque()
        self.flash = deque()
        self.flash_tokens = 0
        now = time.time()
        for row in sorted(rows, key=lambda row: row["provider_index"]):
            # Завершённый запрос пропускается даже при нарушении моделью требуемого формата.
            if row["request_id"] in journal.final:
                continue
            self.phases[row["provider_phase"]].append(row)
        for event in sorted(journal.intents.values(), key=lambda event: event["intent_at_utc"]):
            if event["model"] != "aliceai-llm-flash":
                continue
            age = now - timestamp(event["intent_at_utc"])
            if age < 60:
                self.flash.append((time.monotonic() - max(0, age), event["reserved_input_tokens"]))
                self.flash_tokens += event["reserved_input_tokens"]

    def expire_flash(self, now):
        """Исключает из расчёта квоты Flash токены, зарезервированные более минуты назад."""
        while self.flash and self.flash[0][0] <= now - 60:
            _, amount = self.flash.popleft()
            self.flash_tokens -= amount

    def next_row(self, now):
        """Выбирает доступный запрос для отправки с учётом очереди повторов и лимита параллельности."""
        if self.pending >= self.settings["parallelism"] or now < self.next_send:
            return None
        if self.retries and self.retries[0][0] <= now:
            return self.retries[0][2], "retry"
        if self.phase not in self.phases:
            if self.pending or self.retries or not self.phases:
                return None
            self.phase = min(self.phases)
        return self.phases[self.phase][0], "plan"

    def consume(self, now, row, origin):
        """Снимает запрос с очереди и учитывает занятое место, интервал отправки и резерв токенов."""
        if origin == "retry":
            heapq.heappop(self.retries)
        else:
            rows = self.phases[self.phase]
            rows.popleft()
            if not rows:
                del self.phases[self.phase]
        self.pending += 1
        self.next_send = now + self.settings["min_interval_seconds"]
        if row["model"] == "aliceai-llm-flash":
            self.flash.append((now, row["reserved_input_tokens"]))
            self.flash_tokens += row["reserved_input_tokens"]

    def settle(self, row, result):
        """Освобождает место в очереди, планирует повтор при необходимости и определяет причину паузы."""
        self.pending -= 1
        if result["verdict"] is None:
            delay = max(0, result["next_retry_epoch"] - time.time())
            heapq.heappush(self.retries, (time.monotonic() + delay, row["provider_index"], row))
        self.errors = self.errors + 1 if result["technical_error"] else 0
        now = time.monotonic()
        if result["http_status"] == 429:
            self.hits_429.append(now)
        while self.hits_429 and self.hits_429[0] <= now - self.settings["window_429_seconds"]:
            self.hits_429.popleft()
        if len(self.hits_429) >= self.settings["window_429_limit"]:
            return "rate_limit_window"
        if self.errors >= self.settings["consecutive_error_limit"]:
            return "consecutive_errors"
        return None


def resolve_response(row, intent, response, journal, config, settings, client):
    """Разбирает ответ API, оценивает расходы и решает, нужен ли повтор после технического сбоя."""
    status = response["http_status"]
    try:
        payload = json.loads(response["raw_response"] or "{}")
    except ValueError:
        payload = {}
    payload = payload if isinstance(payload, dict) else {}
    info = extract(payload, row["model"])
    successful = (not response["transport_error"] and status is not None and 200 <= status < 300
                  and info["valid_envelope"] and str(info["finish_reason"]).lower() != "error")
    http_attempt = intent["http_attempt"]
    transient = (response["transport_error"] or status is None or status in (408, 425, 429)
                 or (status is not None and 500 <= status < 600)
                 or (status is not None and 200 <= status < 300 and not successful))
    if status == 401 and row["provider"] == "sber":
        client.invalidate_token()
        transient = not any(previous["http_status"] == 401 for key, previous in journal.results.items()
                            if key[0] == row["request_id"])
    # Повторная попытка после сбоя не считается повтором задания при расчёте CR.
    can_retry = not successful and transient and intent["completed_http_attempts"] + 1 < settings["max_attempts"]
    verdict = None
    segment = segment_signature = None
    boundary = False
    if successful:
        segment, segment_signature, boundary = journal.segment(row["model"], info)
    cost, basis = expense(config, row, info, status, response["transport_error"])
    pause_seconds = max(retry_after(response["response_headers"].get("retry-after")),
                        min(settings["max_retry_delay_seconds"],
                            settings["retry_base_seconds"] * 2 ** (intent["completed_http_attempts"])))
    if not can_retry:
        parsed = parse_verdict(info["generated_text"], info["finish_reason"], info["refusal"], row["mapping"])
        if not successful:
            parsed.update(status="technical_error", raw_label=None, ambiguous_raw_label=False, strict_label=None,
                          normalized_label=None, strict_candidate=None, normalized_candidate=None)
        verdict = dict(row, **parsed, run_id=intent["run_id"], run_type=intent["run_type"],
                       http_attempt=http_attempt, http_status=status, sent_at_utc=response["sent_at_utc"],
                       received_at_utc=response["received_at_utc"], model_version=info["model_version"],
                       reported_model=info["reported_model"], segment=segment, finish_reason=info["finish_reason"])
    return dict(
        intent, **response, event="http_result", **info, technical_error=not successful,
        transient=bool(transient), verdict=verdict, segment=segment, segment_boundary=boundary,
        segment_signature=segment_signature, estimated_cost_rub=str(cost), cost_basis=basis,
        next_retry_epoch=time.time() + pause_seconds if can_retry else None,
    )


def current_queue(path, passport, rows, data, client, limits, allowed_providers=None):
    """Выполняет план с учётом лимитов и сохраняет состояние для продолжения работы.

    Рабочие потоки отправляют запросы. Координатор проверяет бюджет перед каждой
    отправкой и последовательно записывает результаты в оба журнала.
    """
    config = passport["config"]
    settings = config["providers"]
    journal = Journal(path, rows, passport, repair=True)
    waiting = {provider: Queue([r for r in rows if r["provider"] == provider], journal, cfg)
               for provider, cfg in settings.items()
               if allowed_providers is None or provider in allowed_providers}
    inflight, holds = {}, {}
    spend_limit = Decimal(limits["max_cost"])
    reason = None
    started_utc = utc()
    next_progress = time.monotonic() + 30
    previous_checkpoint_path = path / "checkpoint.json"
    if previous_checkpoint_path.exists():
        resume_time = read_json(previous_checkpoint_path).get("resume_not_before_utc")
        if resume_time and timestamp(resume_time) > time.time():
            print("Пауза провайдера до " + resume_time, flush=True)
            return read_json(previous_checkpoint_path)
    resume_not_before = None
    completed_counts = Counter(rid for rid, _ in journal.results)
    # Если связь оборвалась после отправки, провайдер мог обработать запрос и учесть расход.
    orphans = journal.unresolved()
    orphan_keys = defaultdict(list)
    for key in orphans:
        orphan_keys[key[0]].append(key[1])
    possible_duplicate = sum((Decimal(event["reserve_rub"]) for event in orphans.values()), Decimal(0))

    def record(file, event):
        """Сначала записывает событие на диск, затем обновляет состояние в памяти."""
        append(file, event)
        journal.consume(event)

    def broadcast_pause(cause):
        """Фиксирует первую причину остановки выдачи новых запросов."""
        nonlocal reason
        if reason is None:
            reason = cause

    def admission(provider, queue, row, origin, now, log, pool):
        """Проверяет квоты и тело запроса, фиксирует намерение отправки и передаёт вызов рабочему потоку."""
        rid = row["request_id"]
        last = journal.last(rid)
        if last and last["next_retry_epoch"] and time.time() < last["next_retry_epoch"]:
            return
        if row["model"] == "aliceai-llm-flash":
            quota = queue.settings["flash_input_tokens_per_minute"]
            queue.expire_flash(now)
            if row["reserved_input_tokens"] > quota:
                broadcast_pause("flash_attempt_exceeds_quota")
                return
            if queue.flash_tokens + row["reserved_input_tokens"] > quota:
                return
        if len(journal.intents) >= limits["max_requests"]:
            broadcast_pause("request_budget")
            return
        reserve = price(config, row["model"], row["reserved_input_tokens"], MAX_TOKENS)
        if journal.spent + possible_duplicate + reserve > spend_limit:
            broadcast_pause("cost_budget")
            return
        if journal.spent + possible_duplicate + sum(holds.values()) + reserve > spend_limit:
            return  # По завершении текущих вызовов часть резерва может освободиться.
        text = prompt(data[row["language"]][row["id"]], row["order"])
        body = request_body(text, row["model"], row["temperature"], passport["yandex_folder_id"])
        if sha(body) != row["body_sha256"]:
            raise ValueError("Тело запроса расходится с планом")
        try:
            auth = client.authorization(provider, queue.settings["timeout_seconds"])
        except AuthError as error:
            record(log, dict(error.record, event="oauth_failure", run_id=passport["run_id"],
                             run_type=passport["run_type"]))
            broadcast_pause("oauth_failure")
            return
        unresolved_numbers = sorted(orphan_keys[rid])
        intent = dict(
            row, event="send_intent", run_id=passport["run_id"], run_type=passport["run_type"],
            http_attempt=journal.last_number[rid] + 1, intent_at_utc=utc(),
            completed_http_attempts=completed_counts[rid], reserve_rub=str(reserve),
            indeterminate_resolved=bool(unresolved_numbers), prior_indeterminate_attempts=unresolved_numbers,
        )
        # Запись о попытке должна попасть на диск до отправки запроса.
        record(log, intent)
        key = rid, intent["http_attempt"]
        queue.consume(time.monotonic(), row, origin)
        holds[key] = reserve
        future = pool.submit(client.send, row, body, auth, queue.settings["timeout_seconds"])
        inflight[future] = queue, row, intent

    print("{} · {} planned · max {} attempts, {} RUB".format(
        passport["run_id"], len(rows), limits["max_requests"], limits["max_cost"]), flush=True)
    with (path / "attempts.jsonl").open("a", encoding="utf-8", newline="\n") as log, \
            (path / "verdicts.jsonl").open("a", encoding="utf-8", newline="\n") as verdicts, \
            ThreadPoolExecutor(max_workers=max(1, sum(q.settings["parallelism"] for q in waiting.values()))) as pool:
        while inflight or any(q.phases or q.retries for q in waiting.values()):
            try:
                done = [future for future in inflight if future.done()]
                done.sort(key=lambda future: future.result()["received_at_utc"])
                for future in done:
                    queue, row, intent = inflight[future]
                    result = resolve_response(row, intent, future.result(), journal, config, queue.settings, client)
                    record(log, result)
                    del inflight[future]
                    holds.pop((row["request_id"], intent["http_attempt"]))
                    completed_counts[row["request_id"]] += 1
                    if result["verdict"] is not None:
                        append(verdicts, result["verdict"])
                    pause = queue.settle(row, result)
                    if pause:
                        if reason is None:
                            seconds = max(queue.settings["circuit_cooldown_seconds"],
                                          retry_after(result["response_headers"].get("retry-after")))
                            resume_not_before = datetime.fromtimestamp(
                                time.time() + seconds, timezone.utc).isoformat()
                        broadcast_pause(row["provider"] + ":" + pause)
                    if journal.spent + possible_duplicate > spend_limit:
                        broadcast_pause("cost_budget")
                if reason is not None and not inflight:
                    break
                now = time.monotonic()
                if now >= next_progress:
                    print("{} / {} final · {} attempts · {} RUB accounted".format(
                        len(journal.final), len(rows), len(journal.intents),
                        round(journal.spent + possible_duplicate, 2)), flush=True)
                    next_progress = now + 30
                if reason is None:
                    for provider, queue in waiting.items():
                        scheduled = queue.next_row(now)
                        if scheduled:
                            admission(provider, queue, *scheduled, now, log, pool)
                        if reason:
                            break
                if inflight:
                    wait(tuple(inflight), timeout=0.05, return_when=FIRST_COMPLETED)
                elif reason is None:
                    time.sleep(0.05)
            except KeyboardInterrupt:
                broadcast_pause("interrupted")
            except OSError:
                broadcast_pause("journal_write_failure")
                # Даже при ошибке fsync строка могла сохраниться. При возобновлении нужно
                # заново прочитать журнал и выявить попытки с неизвестным результатом.
                break
    unresolved = journal.unresolved()
    unresolved_cost = sum((Decimal(event["reserve_rub"]) for event in unresolved.values()), Decimal(0))
    counts = Counter(v["status"] for v in journal.final.values())
    checkpoint = {
        "run_id": passport["run_id"], "plan_sha256": passport["plan_sha256"], "status": (
            "complete" if reason != "journal_write_failure" and len(journal.final) == len(rows) else "paused"),
        "reason": reason or (None if len(journal.final) == len(rows) else "missing_credentials"),
        "resume_not_before_utc": resume_not_before,
        "session_started_at_utc": started_utc, "checkpoint_at_utc": utc(),
        "final_requests": len(journal.final), "planned_requests": len(rows),
        "generation_attempts_reserved": len(journal.intents), "http_results": len(journal.results),
        "estimated_cost_rub": str(journal.spent), "estimated_unknown_result_rub": str(journal.possible_cost_results),
        "possible_duplicate_cost_rub": str(unresolved_cost), "total_budget_accounted_rub": str(journal.spent + unresolved_cost),
        "prior_indeterminate_count": len(unresolved), "verdict_counts": counts, "limits": limits,
    }
    write_json(path / "checkpoint.json", checkpoint)
    print(dump(checkpoint), flush=True)
    return checkpoint

