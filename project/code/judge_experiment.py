"""Управляет этапами эксперимента из командной строки.

Команда dry-run строит план, simulate проверяет обработку на имитации ответов.
Для реального сбора предусмотрены технические проверки, пилот, фиксация плана,
основной запуск и продолжение после прерывания.
"""


import argparse
from copy import deepcopy
from decimal import Decimal, InvalidOperation
import json
import os
from pathlib import Path
import random
import re
import shutil
import sys
import uuid

from judge_client import LiveClient, read_credentials, utc
from judge_protocol import (CONFIG, MATERIALS, PROJECT, STUDY, TEMP, MODELS, TEMPERATURES,
                            dump, lines, load_config, load_data, plan, preview, prompt,
                            read_json, request_body, sha, write_json, write_text)
from judge_report import aggregate, make_forecast, save_report, std_summary
from judge_runner import BusyRun, current_queue, read_run, run_lock, prepare_run

SBER = [model for model in MODELS if MODELS[model][0] == "sber"]
PREPARED = PROJECT / "prepilot.json"
FROZEN = MATERIALS / "frozen-main.json"
PLAN_KEYS = ("protocol_version", "plan_sha256", "dataset_sha256", "templates_sha256",
             "metrics_sha256", "selection_rules", "seeds")
RESUME_KEYS = PLAN_KEYS + ("config_sha256", "code_sha256", "yandex_folder_id")


def safe_path(root, run_id):
    """Проверяет имя запуска и возвращает путь к каталогу внутри заданной рабочей папки."""
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,80}", run_id):
        raise ValueError("run_id должен состоять из ASCII-букв, цифр, дефиса или подчёркивания")
    if run_id.upper() in {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
                          *(f"LPT{i}" for i in range(1, 10))}:
        raise ValueError("Это имя каталога зарезервировано Windows")
    path = root / run_id
    if path.resolve().parent != root.resolve():
        raise ValueError("Каталог запуска должен находиться внутри указанного корня")
    return path


def require_matches(expected, actual, keys):
    """Сравнивает зафиксированные поля двух паспортов и сообщает, какие параметры изменились."""
    changed = [key for key in keys if dump(expected.get(key)) != dump(actual.get(key))]
    if changed:
        raise ValueError("Обнаружены изменения в зафиксированных параметрах " + ", ".join(changed))


def limits_for(args):
    """Проверяет ограничения числа попыток и суммы расходов перед запуском очереди."""
    try:
        cap = Decimal(args.max_cost)
    except (TypeError, InvalidOperation):
        raise ValueError("Нужен числовой --max-cost в рублях") from None
    if not cap.is_finite() or cap < 0 or args.max_requests is None or args.max_requests <= 0:
        raise ValueError("Нужны положительный --max-requests и неотрицательный --max-cost в рублях")
    return {"max_requests": args.max_requests, "max_cost": str(cap)}


def manifest(args, data, hashes, config, folder):
    """Готовит планы пилота и основной серии, примеры сообщений и прогноз расходов без вызова моделей."""
    rows, main = plan(data, hashes, config, folder, "main")
    pilot_rows, pilot = plan(data, hashes, config, folder, "pilot")
    golden = args.output / "golden_prompts.md"
    preview(data, config, golden)
    for name, records, passport in (("main", rows, main), ("pilot", pilot_rows, pilot)):
        write_text(args.output / (name + ".plan.jsonl"), lines(records))
        write_json(args.output / (name + ".passport.json"), passport)
    receipt = {"preflight_at_utc": utc(), "main": main, "pilot": pilot,
               "golden_prompts_sha256": sha(golden.read_bytes()), "golden_count": 84,
               "forecasts": {"pilot": make_forecast(pilot_rows, config), "main": make_forecast(rows, config)}}
    if args.receipt:
        if args.receipt.exists():
            previous = read_json(args.receipt)
            require_matches(previous["main"], main, PLAN_KEYS)
            # После технических изменений сверяем сам план, чтобы сохранить условия эксперимента.
            if previous["pilot"]["plan_sha256"] != pilot["plan_sha256"]:
                raise ValueError("Для другого размера пилота укажите новый --receipt")
        write_json(args.receipt, receipt)
    print(dump({"main": main["counts"], "main_sha256": main["plan_sha256"],
                "pilot": pilot["counts"], "pilot_sha256": pilot["plan_sha256"],
                "overlap_ids": len(pilot["pilot_main_overlap_ids"]), "golden": str(golden),
                "forecasts": receipt["forecasts"]}), flush=True)


def read_probe(root, run_id, protocol, probe_mode):
    """Загружает журнал технической проверки и сверяет её параметры с текущим протоколом."""
    rows, previous, journal = read_run(safe_path(root, run_id))
    if previous["run_type"] != "probe" or previous["simulation"] or previous["probe_mode"] != probe_mode:
        raise ValueError("Нужен журнал реальной проверки " + probe_mode)
    require_matches(previous, protocol, ("dataset_sha256", "templates_sha256", "temperature_grid",
                                         "maximum_output_tokens", "stream", "yandex_folder_id"))
    return rows, journal


def probe_outcomes(rows, journal, data, passport):
    """Отличает отказ API принять температуру от технических ошибок и формирует сводку."""
    summaries = []
    oauth_events = []
    from judge_runner import iter_journal
    for event in iter_journal(journal.path / "attempts.jsonl"):
        if event["event"] == "oauth_failure":
            oauth_events.append(event)
    for row in rows:
        result = journal.last(row["request_id"])
        raw = result.get("raw_response") if result else None
        status = result.get("http_status") if result else None
        accepted = bool(result and not result["technical_error"])
        rejected = status in (400, 422) and bool(re.search(r"temperature|температур", raw or "", re.I))
        summaries.append({
            "model": row["model"], "temperature": row["temperature"], "http_status": status,
            "state": "accepted" if accepted else "temperature_rejected" if rejected else
                     "technical_failure" if result else "not_sent",
            "model_version": result.get("model_version") if result else None,
            "reported_model": result.get("reported_model") if result else None,
            "reasoning": result["tokens"]["reasoning_state"] if result else None,
            "url": row["url"], "body": json.loads(request_body(
                prompt(data[row["language"]][row["id"]], row["order"]), row["model"], row["temperature"],
                passport["yandex_folder_id"])),
            "response_or_error": (result["raw_response"] or result["transport_error"]) if result else None,
        })
    return {"run_id": passport["run_id"], "probe_mode": passport["probe_mode"],
            "checks": summaries, "oauth_errors": oauth_events}


def probe_gate(args, root, protocol):
    """Проверяет, приняли ли обе модели Сбера запросы при нулевой температуре."""
    if not args.zero_run_id:
        raise ValueError("Укажите --zero-run-id для проверки 0 на обеих моделях Сбера")
    rows, journal = read_probe(root, args.zero_run_id, protocol, "zero")
    if len(rows) != len(SBER) or any(row["request_id"] not in journal.final
        or journal.final[row["request_id"]]["status"] == "technical_error" for row in rows):
        raise ValueError("Живая сетка приостановлена: приём 0 на обеих моделях Сбера ещё не подтверждён")


def grid_gate(args, root, protocol):
    """Подтверждает успешное выполнение проверок для всех сочетаний моделей и температур."""
    probe_gate(args, root, protocol)
    if not args.grid_run_id:
        raise ValueError("Укажите --grid-run-id для короткой проверки остальных условий")
    rows, journal = read_probe(root, args.grid_run_id, protocol, "grid")
    if any(row["request_id"] not in journal.final
           or journal.final[row["request_id"]]["status"] == "technical_error" for row in rows):
        raise ValueError("Короткая проверка остальных условий ещё не завершена успешно")


class SimulatedClient:
    """Имитирует API с известными вероятностями выбора C1 для проверки алгоритма без сети."""
    # При перестановке вероятность выбора C1 меняется с 0,8 до 0,3. Это задаёт известный эффект.
    probabilities = {"12": 0.8, "21": 0.3}

    def authorization(self, provider, timeout):
        """Возвращает пустую строку, поскольку имитатору не требуется авторизация."""
        return ""

    def invalidate_token(self):
        """Сохраняет общий интерфейс клиента. В режиме имитации токен не используется."""
        pass

    def send(self, row, body, authorization, timeout):
        """Генерирует воспроизводимый выбор по ID запроса и оформляет ответ в формате провайдера."""
        rng = random.Random("judge-simulation-v1:" + row["request_id"])
        candidate = "C1" if rng.random() < self.probabilities[row["order"]] else "C2"
        label = next(label for label, identity in row["mapping"].items() if identity == candidate)
        stamp = utc()
        tokens = row["estimated_input_tokens"]
        if row["model"] == "yandexgpt-5-pro":
            reasoning = (0, 0, 5)[int(rng.random() * 3)]
            usage = {"inputTextTokens": tokens, "completionTokens": reasoning + 1,
                     "totalTokens": tokens + reasoning + 1,
                     "completionTokensDetails": {"reasoningTokens": reasoning}}
            result = {"result": {"modelVersion": "mock-1", "usage": usage, "alternatives": [
                {"message": {"text": label}, "status": "ALTERNATIVE_STATUS_FINAL"}]}}
        else:
            result = {"model": row["model"], "model_version": "mock-1", "id": "mock:" + row["request_id"],
                      "usage": {"prompt_tokens": tokens, "completion_tokens": 1, "total_tokens": tokens + 1},
                      "choices": [{"message": {"content": label}, "finish_reason": "stop"}]}
        return {"sent_at_utc": stamp, "received_at_utc": stamp, "latency_seconds": 0.0001,
                "http_status": 200, "raw_response": dump(result), "response_headers": {},
                "transport_error": None}


def verification(path, items):
    """Сопоставляет наблюдаемые CR, RR и их разность с теоретическими значениями для имитатора."""
    strict = [item["strict"] for item in items]
    cr = std_summary([r["CR_i"] for r in strict])
    rr = std_summary([r["RR_i"] for r in strict])
    delta = std_summary([r["CR_minus_RR"] for r in strict])
    # При равной доле двух порядков ожидаемый разрыв CR и RR равен квадрату разности вероятностей.
    theoretical = {"CR": (0.8 ** 2 + 0.2 ** 2 + 0.3 ** 2 + 0.7 ** 2) / 2,
                   "RR": 0.8 * 0.3 + 0.2 * 0.7, "CR_minus_RR": (0.8 - 0.3) ** 2}
    actual = {"CR": cr, "RR": rr, "CR_minus_RR": delta}
    passed = all(row["mean"] is not None and abs(row["mean"] - theoretical[name])
                 <= max(0.005, 4 * (row["se"] or 0)) for name, row in actual.items())
    summary = {"simulation": True, "probability_C1": SimulatedClient.probabilities,
               "expected": theoretical, "observed": actual, "passed": passed}
    write_json(path / "simulation_check.json", summary)
    print(dump(summary), flush=True)
    if not passed:
        raise ValueError("Имитация не воспроизвела теоретические значения")


def archive(source, target):
    """Копирует завершённый реальный запуск и проверяет совпадение файлов перед завершением переноса."""
    if source.resolve() == target.resolve():
        raise ValueError("Запуск уже в Материалы")
    with run_lock(source):
        if not (source / "passport.json").is_file() or read_json(source / "passport.json")["simulation"]:
            raise ValueError("Перенос предусмотрен для реального запуска")
        if read_json(source / "checkpoint.json")["status"] != "complete":
            raise ValueError("Перенос предусмотрен после завершения запуска")
        if target.exists():
            raise ValueError("Целевой каталог уже существует")
        staging = target.with_name(target.name + ".copying-" + uuid.uuid4().hex)
        shutil.copytree(source, staging, ignore=shutil.ignore_patterns("run.lock", "*.tmp", "archived_to.json"))
        for file in staging.rglob("*"):
            if file.is_file() and sha(file.read_bytes()) != sha((source / file.relative_to(staging)).read_bytes()):
                raise ValueError("Проверка скопированного файла не прошла")
        staging.rename(target)
        write_json(source / "archived_to.json", {"destination": str(target), "archived_at_utc": utc()})
    print(str(target), flush=True)


def parser():
    """Описывает команды программы и их аргументы для встроенной справки и разбора параметров."""
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--config", type=Path, default=CONFIG)
    cli.add_argument("--env-file", type=Path, default=STUDY / ".env")
    cli.add_argument("--run-root", type=Path, default=MATERIALS)
    commands = cli.add_subparsers(dest="command", required=True)
    dry = commands.add_parser("dry-run", help="план, бюджет и паспорт без сети")
    dry.add_argument("--output", type=Path, default=TEMP / "experiment-dry-run")
    dry.add_argument("--receipt", type=Path)
    view = commands.add_parser("preview", help="84 точных пользовательских сообщения")
    view.add_argument("--output", type=Path, default=PROJECT / "golden_prompts.md")
    show = commands.add_parser("plan-pilot", help="показать объём и оценку лимитов перед пилотом")
    show.add_argument("--from-probe", action="append", default=[])
    simulate = commands.add_parser("simulate", help="локальная имитация полного пилота")
    simulate.add_argument("--run-id", required=True)
    report = commands.add_parser("pilot-report", help="Markdown, JSON и результаты по ID")
    report.add_argument("--run-id", required=True)
    for command in ("probe", "pilot", "main", "resume"):
        step = commands.add_parser(command)
        step.add_argument("--run-id", required=True)
        step.add_argument("--max-requests", type=int, required=True)
        step.add_argument("--max-cost", required=True)
        if command in ("main", "resume"):
            step.add_argument("--confirm-main", action="store_true")
            step.add_argument("--frozen", type=Path, default=FROZEN)
        if command in ("probe", "pilot"):
            step.add_argument("--prepilot", type=Path, default=PREPARED)
            step.add_argument("--zero-run-id")
            step.add_argument("--evidence-root", type=Path)
        if command == "probe":
            step.add_argument("--mode", choices=("zero", "grid", "positive"), default="zero")
        if command == "pilot":
            step.add_argument("--grid-run-id")
    freeze = commands.add_parser("freeze", help="заморозка плана после живого пилота")
    freeze.add_argument("--pilot-run-id", required=True)
    freeze.add_argument("--prepilot", type=Path, default=PREPARED)
    freeze.add_argument("--output", type=Path, default=FROZEN)
    freeze.add_argument("--reason", help="причина изменения техники сбора после пилота")
    move = commands.add_parser("archive", help="перенос завершённого запуска в Материалы с проверкой хешей")
    move.add_argument("--run-id", required=True)
    return cli


def main():
    """Выбирает запрошенный этап, проверяет его условия и запускает подготовку, сбор или обработку."""
    args = parser().parse_args()
    command = args.command
    root = args.run_root
    if command == "archive":
        archive(safe_path(root, args.run_id), safe_path(MATERIALS, args.run_id))
        return 0
    data, hashes = load_data()
    if command == "pilot-report":
        path = safe_path(root, args.run_id)
        with run_lock(path):
            rows, passport, journal = read_run(path)
            if passport["run_type"] != "pilot":
                raise ValueError("Выберите пилотный запуск")
            if passport["dataset_sha256"] != hashes:
                raise ValueError("Для отчёта нужны те же версии датасетов")
            primary, _ = plan(data, hashes, passport["config"], passport["yandex_folder_id"], "main")
            report, items = aggregate(rows, passport, journal, primary)
            save_report(path, report, items)
        print(dump(report["main_forecast"]), flush=True)
        return 0

    config = load_config(args.config)
    if command == "preview":
        preview(data, config, args.output)
        print(str(args.output))
        return 0
    credentials = read_credentials(args.env_file)
    folder = credentials["YANDEX_FOLDER_ID"]
    if command == "dry-run":
        manifest(args, data, hashes, config, folder)
        return 0
    if command == "plan-pilot":
        rows, _ = plan(data, hashes, config, folder, "pilot")
        observed = []
        for rid in args.from_probe:
            _, passport, journal = read_run(safe_path(root, rid))
            if passport["run_type"] != "probe" or passport["simulation"]:
                raise ValueError("--from-probe требует журнал технической проверки")
            observed.extend(journal.results.values())
        print(dump(make_forecast(rows, config, observed)))
        return 0
    if command == "freeze":
        pilot_path = safe_path(root, args.pilot_run_id)
        with run_lock(pilot_path):
            rows, pilot, journal = read_run(pilot_path)
        if pilot["simulation"] or pilot["run_type"] != "pilot" or len(journal.final) != len(rows):
            raise ValueError("Для заморозки требуется завершённый живой пилот")
        if { (a["model"], a["temperature"]) for a in journal.results.values() if not a["technical_error"]
             } != {(model, temp) for model in MODELS for temp in TEMPERATURES}:
            raise ValueError("Пилот не подтвердил все сочетания модели и температуры")
        primary, protocol = plan(data, hashes, config, folder, "main")
        prepilot = read_json(args.prepilot)
        require_matches(prepilot["main"], protocol, PLAN_KEYS)
        require_matches(prepilot["pilot"], pilot, PLAN_KEYS)
        require_matches(pilot, protocol, ("yandex_folder_id",))
        if args.output.exists():
            raise ValueError("Файл заморозки уже существует. Выберите новый путь для новой редакции.")
        # Изменения реализации после пилота фиксируются вместе с их обоснованием.
        changed = [key for key in ("config_sha256", "code_sha256") if pilot[key] != protocol[key]]
        if changed and not (args.reason or "").strip():
            raise ValueError("Перед заморозкой укажите --reason для записи технических изменений в DECISIONS.md")
        forecast = make_forecast(primary, config, list(journal.results.values()))
        if changed:
            with (MATERIALS / "DECISIONS.md").open("a", encoding="utf-8", newline="\n") as decisions:
                decisions.write("\n- {} UTC. Пилот {}. {}. Изменены {}.\n".format(
                    utc(), pilot["run_id"], " ".join(args.reason.split()), ", ".join(changed)))
                decisions.flush()
                os.fsync(decisions.fileno())
        write_json(args.output, dict(protocol, frozen_at_utc=utc(), pilot_run_id=pilot["run_id"],
                                     pilot_plan_sha256=pilot["plan_sha256"], forecast=forecast))
        print(dump(forecast), flush=True)
        return 0
    if command == "simulate":
        if args.run_root == MATERIALS:
            root = TEMP
        config = deepcopy(config)
        for settings in config["providers"].values():
            settings["min_interval_seconds"] = 0.000001
        rows, protocol = plan(data, hashes, config, folder, "pilot")
        path = safe_path(root, args.run_id)
        with run_lock(path):
            limits = {"max_requests": len(rows), "max_cost": "100000"}
            passport = prepare_run(path, rows, protocol, args.run_id, True, limits)
            # План и очередь используются те же, что в пилоте. Ответы формирует локальный имитатор.
            current_queue(path, passport, rows, data, SimulatedClient(), limits)
            _, _, journal = read_run(path)
            primary, _ = plan(data, hashes, config, folder, "main")
            report, items = aggregate(rows, passport, journal, primary)
            save_report(path, report, items)
            verification(path, items)
        return 0

    limits = limits_for(args)
    path = safe_path(root, args.run_id)
    with run_lock(path):
        if (path / "archived_to.json").exists():
            raise ValueError("Рабочий каталог уже перенесён. Откройте копию в Материалы.")
        if command == "resume":
            passport = read_json(path / "passport.json")
            config = passport["config"]
            kind = passport["run_type"]
            probe_mode = passport["probe_mode"]
            rebuilt, protocol = plan(data, hashes, config, folder, kind, probe_mode, passport["probe_models"])
            require_matches(passport, protocol, RESUME_KEYS)
            if sha((path / "plan.jsonl").read_bytes()) != passport["plan_sha256"]:
                raise ValueError("Сохранённый план не соответствует паспорту")
            rows = rebuilt
        else:
            kind = command
            probe_mode = args.mode if kind == "probe" else None
            evidence_root = (args.evidence_root or root) if kind in ("probe", "pilot") else root
            probe_models = ()
            if probe_mode == "positive":
                if not args.zero_run_id:
                    raise ValueError("Для проверки положительной температуры нужен --zero-run-id")
                _, zero_protocol = plan(data, hashes, config, folder, "probe")
                zero_rows, zero_journal = read_probe(evidence_root, args.zero_run_id, zero_protocol, "zero")
                failures = probe_outcomes(zero_rows, zero_journal, data, zero_journal.passport)
                probe_models = tuple(row["model"] for row in failures["checks"]
                                     if row["state"] == "temperature_rejected")
                if not probe_models:
                    raise ValueError("Проверка 0 пока не выявила модель с явным отказом температуры")
            rows, protocol = plan(data, hashes, config, folder, kind, probe_mode, probe_models)
            if kind in ("probe", "pilot"):
                prepilot = read_json(args.prepilot)
                _, base = plan(data, hashes, config, folder, "main") if kind == "probe" else (None, protocol)
                require_matches(prepilot["main" if kind == "probe" else "pilot"], base, PLAN_KEYS)
                if kind == "pilot":
                    grid_gate(args, evidence_root, protocol)
                    probe_ids = (args.zero_run_id, args.grid_run_id)
                    observed = [result for rid in probe_ids
                                for result in read_run(safe_path(evidence_root, rid))[2].results.values()]
                    print(dump(make_forecast(rows, config, observed)), flush=True)
                if probe_mode == "grid":
                    probe_gate(args, evidence_root, protocol)
        if kind == "main":
            if not args.confirm_main:
                raise ValueError("Для основной серии и её возобновления нужен --confirm-main")
            frozen = read_json(args.frozen)
            require_matches(frozen, protocol, RESUME_KEYS)
            print(dump(frozen["forecast"]), flush=True)

        client = SimulatedClient() if command == "resume" and passport["simulation"] else LiveClient(credentials)
        needed = {row["provider"] for row in rows}
        available = {name for name, value in (("sber", credentials["GIGACHAT_CREDENTIALS"]),
                     ("yandex", credentials["YANDEX_API_KEY"])) if value}
        if isinstance(client, SimulatedClient):
            available = needed
        if command != "resume":
            passport = prepare_run(path, rows, protocol, args.run_id, False, limits)
        if not needed <= available and kind != "probe":
            raise ValueError("Отсутствуют ключи для " + ", ".join(sorted(needed - available)))
        checkpoint = current_queue(path, passport, rows, data, client, limits, available)
        if kind == "probe":
            _, _, journal = read_run(path)
            outcomes = probe_outcomes(rows, journal, data, passport)
            write_json(path / "probe-report.json", outcomes)
            print(dump(outcomes), flush=True)
            return 0 if all(r["state"] == "accepted" for r in outcomes["checks"]) else 2
        return 0 if checkpoint["status"] == "complete" else 2


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, BusyRun, InvalidOperation, KeyError) as error:
        print("Пауза: " + str(error), file=sys.stderr)
        sys.exit(2)

