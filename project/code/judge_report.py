"""Готовит отчёт о пилотном запуске и прогноз затрат на основную серию.

Для каждого сочетания модели, языка и температуры рассчитываются показатели
качества ответов и собираются сведения о задержках, ошибках и расходе токенов.
"""


from collections import Counter, defaultdict
from decimal import Decimal
import heapq
import math
from statistics import mean, stdev

from judge_client import price
from judge_protocol import MAX_TOKENS, lines, write_json, write_text
from judge_runner import timestamp


def condition(row):
    """Возвращает тройку параметров, определяющую условия запроса."""
    return row["model"], row["language"], row["temperature"]


def avg(values):
    """Усредняет доступные значения. Если наблюдений нет, возвращает None."""
    kept = [v for v in values if v is not None]
    return mean(kept) if kept else None


def fraction(numerator, denominator):
    """Рассчитывает долю и оставляет её неопределённой при нулевом знаменателе."""
    return numerator / denominator if denominator else None


def group(items, key):
    """Объединяет записи в списки по значению переданной функции группировки."""
    groups = defaultdict(list)
    for item in items:
        groups[key(item)].append(item)
    return groups


def std_summary(values):
    """Возвращает число наблюдений, среднее, выборочное стандартное отклонение и стандартную ошибку."""
    observed = [value for value in values if value is not None]
    size = len(observed)
    deviation = stdev(observed) if size >= 2 else None
    return {"n": size, "mean": avg(observed), "sd": deviation,
            "se": deviation / math.sqrt(size) if deviation is not None else None}


def make_forecast(rows, config, observed=()):
    """Оценивает число токенов, расходы и время выполнения плана по наблюдениям или настройкам."""
    by_condition = group(observed, condition)
    by_model = group(observed, lambda item: item["model"])
    expected = defaultdict(lambda: {"n": 0, "input_tokens": 0.0, "output_tokens": 0.0,
                                    "rub": Decimal(0), "reservation_without_retries_rub": Decimal(0)})
    estimates = {}
    for key in group(rows, condition):
        # Сначала ищем данные для тех же условий. При их отсутствии используем наблюдения по модели.
        attempts = by_condition.get(key) or by_model.get(key[0], [])
        usage = [item["tokens"] for item in attempts if not item["technical_error"]
                 and item["tokens"]["input"] is not None and item["tokens"]["output"] is not None]
        if usage:
            usage_estimate = (mean(t["input"] for t in usage), mean(t["output"] for t in usage),
                              sum((price(config, key[0], t["input"], t["output"], t["cached_input"])
                                   for t in usage), Decimal(0)) / len(usage))
        else:
            usage_estimate = None
        ids = {item["request_id"] for item in attempts}
        extra_rub = sum((Decimal(item["estimated_cost_rub"]) for item in attempts if item["technical_error"]), Decimal(0))
        service = sum(item["latency_seconds"] for item in attempts)
        service += sum(max(0, item["next_retry_epoch"] - timestamp(item["received_at_utc"]))
                       for item in attempts if item["next_retry_epoch"] is not None)
        estimates[key] = (usage_estimate, extra_rub / len(ids) if ids else Decimal(0),
                          service / len(ids) if ids else None)

    for row in rows:
        model = row["model"]
        count = expected[model]
        observed_usage, extra, _ = estimates[condition(row)]
        if observed_usage:
            input_tokens, output_tokens, rub = observed_usage
        else:
            input_tokens = row["estimated_input_tokens"]
            output_tokens = config["pricing"]["forecast_output_tokens_without_pilot"]
            rub = price(config, model, input_tokens, output_tokens)
        count["n"] += 1
        count["input_tokens"] += input_tokens
        count["output_tokens"] += output_tokens
        count["rub"] += rub + extra
        count["reservation_without_retries_rub"] += price(config, model, row["reserved_input_tokens"], MAX_TOKENS)

    time_by_provider = {}
    for provider, provider_rows in group(rows, lambda row: row["provider"]).items():
        ordered = sorted(provider_rows, key=lambda row: row["provider_index"])
        settings = config["providers"][provider]
        if any(estimates[condition(row)][2] is None for row in ordered):
            time_by_provider[provider] = None
            continue
        ready_at = 0.0
        for phase in group(ordered, lambda row: row["provider_phase"]).values():
            # Каждая запись в очереди приоритетов хранит время освобождения одного рабочего потока.
            workers = [ready_at] * settings["parallelism"]
            elapsed = ready_at
            for row in phase:
                start = max(heapq.heappop(workers), elapsed)
                heapq.heappush(workers, start + estimates[condition(row)][2])
                pacing = settings["min_interval_seconds"]
                if row["model"] == "aliceai-llm-flash":
                    pacing = max(pacing, 60 * row["reserved_input_tokens"] / settings["flash_input_tokens_per_minute"])
                elapsed = start + pacing
            ready_at = max(max(workers), elapsed)
        time_by_provider[provider] = ready_at
    return {
        "planned_requests": len(rows),
        "estimated_rub": str(sum((m["rub"] for m in expected.values()), Decimal(0)).quantize(Decimal("0.01"))),
        "all_requests_reserve_rub_excluding_retries": str(sum(
            (m["reservation_without_retries_rub"] for m in expected.values()), Decimal(0)).quantize(Decimal("0.01"))),
        "models": {model: {key: str(value.quantize(Decimal("0.01"))) if isinstance(value, Decimal)
                           else round(value) if isinstance(value, float) else value
                           for key, value in counts.items()} for model, counts in expected.items()},
        "provider_seconds": time_by_provider,
        "elapsed_seconds": None if any(v is None for v in time_by_provider.values())
        else max(time_by_provider.values(), default=0),
        "pricing": config["pricing"],
        "forecast_basis": "successful usage by condition, fallback model then character heuristic; observed retry charges",
        "latency_basis": "provider queues in parallel, paced dispatch and phase barriers, observed mean attempt durations and retry delays",
    }


def item_metrics(rows, journal, repeat_orders):
    """Рассчитывает точность и согласие для каждого задания в конкретных условиях.

    Базовая пара содержит два противоположных порядка. Для тройки дополнительно
    нужен повтор одного из них. Строгий и нормализованный разбор учитываются отдельно.
    """
    items = defaultdict(dict)
    for row in rows:
        if row["request_type"] not in ("pilot", "main"):
            continue
        key = (row["id"], row["category"], row["source"], row["key_candidate"], *condition(row))
        items[key][row["order"], row["repeat_index"]] = journal.final.get(row["request_id"])
    results = []
    for key, judgments in sorted(items.items()):
        qid, category, source, answer, model, language, temperature = key
        repeated = repeat_orders.get(qid)
        other = "21" if repeated == "12" else "12"
        output = {"id": qid, "category": category, "source": source, "key_candidate": answer,
                  "model": model, "language": language, "temperature": temperature,
                  "repeated_order": repeated, "planned_judgments": len(judgments),
                  "final_judgments": sum(v is not None for v in judgments.values())}
        for mode in ("strict", "normalized"):
            candidates = {k: v[mode + "_candidate"] if v else None for k, v in judgments.items()}
            labels = [v[mode + "_label"] for v in judgments.values() if v and v[mode + "_label"]]
            first, flipped = candidates.get(("12", 0)), candidates.get(("21", 0))
            output[mode] = {
                "valid": len(labels), "selected_a": labels.count("A"),
                "share_a": fraction(labels.count("A"), len(labels)),
                "accuracy_all": fraction(sum(v == answer for v in candidates.values()), len(judgments)),
                "accuracy_base": (int(first == answer) + int(flipped == answer)) / 2,
                "RR_base": int(first == flipped) if first and flipped else None,
                "CR_i": None, "RR_i": None, "CR_minus_RR": None,
                "base_C1": {"12": first == "C1" if first else None, "21": flipped == "C1" if flipped else None},
            }
            if repeated:
                # В пилоте каждый порядок показан дважды. Для сравнения берём оба ответа
                # назначенного порядка и только первый ответ противоположного порядка.
                r0 = candidates.get((repeated, 0))
                r1 = candidates.get((repeated, 1))
                single = candidates.get((other, 0))
                # CR проверяет совпадение при повторе. RR сравнивает каждый из этих ответов с третьим.
                cr = int(r0 == r1) if r0 and r1 else None
                rr = (int(r0 == single) + int(r1 == single)) / 2 if r0 and r1 and single else None
                output[mode].update(CR_i=cr, RR_i=rr, CR_minus_RR=cr - rr if rr is not None else None)
        results.append(output)
    return results


def paired_agreement(rows, journal):
    """Сравнивает выборы в двух языковых версиях при одинаковых остальных условиях."""
    groups = defaultdict(dict)
    for row in rows:
        # Язык исключён из ключа группировки, чтобы варианты RU и EN оказались в одной паре.
        key = (row["id"], row["model"], row["temperature"], row["order"], row["repeat_index"])
        groups[key][row["language"]] = journal.final.get(row["request_id"])
    all_counts = defaultdict(lambda: defaultdict(Counter))
    for (_, model, temperature, _, _), pair in groups.items():
        for mode in ("strict", "normalized"):
            counts = all_counts[model, temperature][mode]
            counts["planned"] += 1
            if pair.get("ru") and pair.get("en"):
                ru, en = (pair[lang][mode + "_candidate"] for lang in ("ru", "en"))
                if ru and en:
                    counts["valid"] += 1
                    counts["agree"] += ru == en
    return [{"model": model, "temperature": t, **{
        mode: {"planned": counts["planned"], "valid": counts["valid"], "agree": counts["agree"],
               "rate": fraction(counts["agree"], counts["valid"])}
        for mode, counts in variants.items()
    }} for (model, t), variants in sorted(all_counts.items())]


def aggregate(rows, passport, journal, main_rows):
    """Объединяет метрики пилота, статистику ошибок и прогноз для основной серии."""
    results = list(journal.results.values())
    condition_attempts = group(results, condition)
    condition_intents = group(journal.intents.values(), condition)
    condition_finals = group(journal.final.values(), condition)
    items = item_metrics(rows, journal, passport["pilot_repeat_order_for_metrics"])
    condition_items = group(items, condition)
    diagnostics = []
    for key, planned in sorted(group(rows, condition).items()):
        model, language, temp = key
        attempts = condition_attempts[key]
        finals = condition_finals[key]
        intents = condition_intents[key]
        counts = Counter(v["status"] for v in finals)
        generated = len(finals) - counts["technical_error"]
        successes = [a for a in attempts if not a["technical_error"]]
        latency = sorted(a["latency_seconds"] for a in attempts)
        diagnostics.append({
            "model": model, "language": language, "temperature": temp, "planned": len(planned),
            "attempts": len(intents), "saved_http_results": len(attempts), "final": len(finals),
            "temperature_accepted": True if successes else False if attempts else None,
            "http_statuses": dict(Counter(str(a["http_status"]) for a in attempts)),
            "versions": sorted({str(a["model_version"]) for a in successes if a["model_version"] is not None}),
            "reported_models": sorted({str(a["reported_model"]) for a in successes if a["reported_model"] is not None}),
            "fingerprints": sorted({str(a["system_fingerprint"]) for a in successes if a["system_fingerprint"] is not None}),
            "version_missing": sum(a["model_version"] is None for a in successes),
            "outcome_counts": dict(counts),
            "technical_attempt_rate": fraction(sum(a["technical_error"] for a in attempts), len(attempts)),
            "technical_final_rate": fraction(counts["technical_error"], len(finals)),
            "invalid_strict_rate": fraction(generated - counts["strict"], generated),
            "invalid_normalized_rate": fraction(generated - counts["strict"] - counts["normalized_only"], generated),
            "refusal_rate": fraction(counts["refusal"], generated),
            "truncation_rate": fraction(counts["truncated"], generated),
            "reasoning_counts": dict(Counter(a["tokens"]["reasoning_state"] for a in successes)),
            "reasoning_tokens": std_summary([a["tokens"]["reasoning"] for a in successes]),
            "input_tokens": std_summary([a["tokens"]["input"] for a in successes]),
            "output_tokens": std_summary([a["tokens"]["output"] for a in successes]),
            "total_tokens": std_summary([a["tokens"]["total"] for a in successes]),
            "rub_per_saved_attempt": avg([float(a["estimated_cost_rub"]) for a in attempts]),
            "rub_per_attempted_request": fraction(sum(float(a["estimated_cost_rub"]) for a in attempts),
                                                  len({a["request_id"] for a in attempts})),
            "latency_mean_seconds": avg(latency),
            "latency_p95_seconds": latency[math.ceil(0.95 * len(latency)) - 1] if latency else None,
            **{mode: {
                "CR": std_summary([item[mode]["CR_i"] for item in condition_items[key]]),
                "RR_base": std_summary([item[mode]["RR_base"] for item in condition_items[key]]),
                "CR_minus_RR": std_summary([item[mode]["CR_minus_RR"] for item in condition_items[key]]),
                "share_a_by_id": dict(sorted(Counter(
                    "{:.4f}".format(item[mode]["share_a"]) for item in condition_items[key]
                    if item[mode]["share_a"] is not None).items())),
            } for mode in ("strict", "normalized")},
        })
    paired_spread = []
    for (model, temperature), members in sorted(group(items, lambda item: (item["model"], item["temperature"])).items()):
        ids = group(members, lambda item: item["id"])
        outcome = {"model": model, "temperature": temperature}
        for mode in ("strict", "normalized"):
            paired = [[row[mode]["CR_minus_RR"] for row in pairs] for pairs in ids.values()]
            outcome[mode] = std_summary([mean(pair) for pair in paired if len(pair) == 2 and None not in pair])
        paired_spread.append(outcome)
    return {
        "run_id": passport["run_id"], "run_type": passport["run_type"], "simulation": passport["simulation"],
        "plan_sha256": passport["plan_sha256"], "main_pilot_overlap_ids": passport["pilot_main_overlap_ids"],
        "planned": len(rows), "final": len(journal.final), "attempts": len(journal.intents),
        "spent_estimate_rub": str(journal.spent),
        "indeterminate_attempts": len(journal.unresolved()),
        "potential_duplicate_rub": str(sum((Decimal(i["reserve_rub"]) for i in journal.unresolved().values()), Decimal(0))),
        "diagnostics": diagnostics, "ru_en_agreement": paired_agreement(rows, journal),
        "ru_en_id_spread": paired_spread, "main_forecast": make_forecast(main_rows, passport["config"], results),
    }, items


def fmt(value, percent=False):
    """Форматирует число или долю для отчёта. Пропущенное значение обозначает прочерком."""
    if value is None:
        return "—"
    if percent:
        return "{:.1%}".format(value)
    return "{:.3g}".format(value) if isinstance(value, float) else str(value)


def pilot_markdown(report):
    """Формирует текст отчёта о пилоте в формате Markdown."""
    result = [
        "# Отчёт по проверке судей", "",
        "Запуск **{}**, план {}.".format(report["run_id"], report["plan_sha256"]),
        "Имитация." if report["simulation"] else "Живые вызовы.",
        "Завершено {final} из {planned}. Зарезервировано попыток {attempts}. "
        "Оценка учтённого расхода {spent_estimate_rub} ₽. Неопределённых попыток {indeterminate_attempts}, "
        "потенциальный повторный расход {potential_duplicate_rub} ₽.".format(**report), "",
        "Пересечение пилотной выборки с основной повторной подвыборкой — {} ID.".format(
            len(report["main_pilot_overlap_ids"])), "",
        "| Модель | Язык | T | Приём | Версия API | Тех. ошибки/попытки | Невалидные строгие | Отказы | Обрезки |",
        "|---|---|---:|---|---|---:|---:|---:|---:|",
    ]
    for row in report["diagnostics"]:
        accepted = row["temperature_accepted"]
        result.append("| {} | {} | {} | {} | {} | {} | {} | {} | {} |".format(
            row["model"], row["language"], row["temperature"],
            "да" if accepted is True else "без успешного ответа" if accepted is False else "—",
            ", ".join(row["versions"]) or "—", fmt(row["technical_attempt_rate"], True),
            fmt(row["invalid_strict_rate"], True), fmt(row["refusal_rate"], True),
            fmt(row["truncation_rate"], True)))
    result += ["", "| Модель | Язык | T | Рассуждение + / 0 / нет поля | Средние токены вход / выход / всего | ₽/запрос | Среднее / P95, с |",
               "|---|---|---:|---:|---:|---:|---:|"]
    for row in report["diagnostics"]:
        result.append("| {} | {} | {} | {} | {} | {} | {} |".format(
            row["model"], row["language"], row["temperature"], " / ".join(
                str(row["reasoning_counts"].get(k, 0)) for k in ("positive", "zero", "missing")),
            " / ".join(fmt(row[k]["mean"]) for k in ("input_tokens", "output_tokens", "total_tokens")),
            fmt(row["rub_per_attempted_request"]),
            " / ".join(fmt(row[k]) for k in ("latency_mean_seconds", "latency_p95_seconds"))))
    result += ["", "| Модель | Язык | T | CR при T=0 | RR базовый | Среднее CRᵢ − RRᵢ | SD | ID | Доля A по ID (доля → число) |",
               "|---|---|---:|---:|---:|---:|---:|---:|---|"]
    for row in report["diagnostics"]:
        strict = row["strict"]
        spread = strict["CR_minus_RR"]
        result.append("| {} | {} | {} | {} | {} | {} | {} | {} | {} |".format(
            row["model"], row["language"], row["temperature"],
            fmt(strict["CR"]["mean"]) if row["temperature"] == 0 else "—", fmt(strict["RR_base"]["mean"]),
            fmt(spread["mean"]), fmt(spread["sd"]), spread["n"],
            ", ".join(k + " → " + str(v) for k, v in strict["share_a_by_id"].items()) or "—"))
    result += ["", "| Модель | T | Согласие RU/EN | Валидные пары | SD разности, по парным ID | ID |",
               "|---|---:|---:|---:|---:|---:|"]
    spread = {(row["model"], row["temperature"]): row["strict"] for row in report["ru_en_id_spread"]}
    for row in report["ru_en_agreement"]:
        pair = row["strict"]
        item_spread = spread.get((row["model"], row["temperature"]), {})
        result.append("| {} | {} | {} | {}/{} | {} | {} |".format(
            row["model"], row["temperature"], fmt(pair["rate"], True), pair["valid"],
            pair["planned"], fmt(item_spread.get("sd")), item_spread.get("n", 0)))
    forecast = report["main_forecast"]
    result += [
        "", "## Оценка основного сбора", "",
        "Всего {} вызовов с контролем дрейфа. Ожидаемый расход {} ₽. Сумма предварительных "
        "резервов для этих запросов {} ₽, технические повторы увеличивают резерв.".format(
            forecast["planned_requests"], forecast["estimated_rub"], forecast["all_requests_reserve_rub_excluding_retries"]),
        "", "| Провайдер | Оценка, ч |", "|---|---:|",
    ]
    result.extend("| {} | {} |".format(provider, fmt(seconds / 3600 if seconds is not None else None))
                  for provider, seconds in forecast["provider_seconds"].items())
    result += ["", "Очереди провайдеров идут одновременно. Общая оценка {} ч.".format(
        fmt(forecast["elapsed_seconds"] / 3600 if forecast["elapsed_seconds"] is not None else None)), "",
        "В отчёте JSON указаны знаменатели, сведения о версиях, токены рассуждения, тарифы и расчёт по моделям. "
        "Сводка использует строгие вердикты. Нормализация вынесена в отдельные поля JSON.", ""]
    return "\n".join(result)


def save_report(directory, report, items):
    """Записывает сводку в JSON и Markdown, а результаты по заданиям в JSONL."""
    write_json(directory / "report.json", report)
    write_text(directory / "item_metrics.jsonl", lines(items))
    write_text(directory / "report.md", pilot_markdown(report))

