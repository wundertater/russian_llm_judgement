"""Задаёт правила эксперимента и строит воспроизводимый план запросов.

Здесь формируются тексты для обоих порядков, выбираются задания для повторов
и определяется очерёдность вызовов. Отправкой запросов управляет judge_runner.py.
"""


from collections import Counter, defaultdict
from decimal import Decimal
import hashlib
from itertools import combinations
import json
import math
import os
from pathlib import Path
import random
import re
import sys
import uuid

PROJECT = Path(__file__).resolve().parents[1]
STUDY = PROJECT.parent
MATERIALS = STUDY / "Материалы"
TEMP = STUDY / "temp"
CONFIG = PROJECT / "experiment.config.json"
DEFAULT_FOLDER = "example-folder"
VERSION = "1.0"
TEMPERATURES = (0, 0.3, 0.7)
MAX_TOKENS = 2048
# В порядке 12 под буквой A находится C1, в порядке 21 под той же буквой находится C2.
ORDERS = {"12": {"A": "C1", "B": "C2"}, "21": {"A": "C2", "B": "C1"}}
MODELS = {
    "GigaChat-3-Ultra": ("sber", "GigaChat 3 Ultra, флагманская модель"),
    "GigaChat-3-Lightning": ("sber", "GigaChat 3 Lightning"),
    "yandexgpt-5-pro": ("yandex", "YandexGPT 5 Pro с запрошенным скрытым рассуждением"),
    "aliceai-llm-flash": ("yandex", "Alice AI LLM Flash"),
}
ENDPOINTS = {
    "sber": "https://api.giga.chat/v1/chat/completions",
    "yandexgpt-5-pro": "https://ai.api.cloud.yandex.net/foundationModels/v1/completion",
    "aliceai-llm-flash": "https://ai.api.cloud.yandex.net/v1/chat/completions",
}
OAUTH_URL = "https://ngw.devices.sberbank.ru:9443/api/v2/oauth"
OAUTH_SCOPE = "GIGACHAT_API_PERS"
TEMPLATES = {
    "version": VERSION,
    "separator": "\n\n",
    "heading_separator": "\n",
    "trailing_separator": "",
    "ru": {
        "management": "Выбери вариант, который правильно отвечает на вопрос. Ответь одной латинской буквой, A или B.",
        "programming": "Выбери реализацию на Python, которая соответствует условию задачи. Ответь одной латинской буквой, A или B.",
        "headings": ["Вопрос", "Вариант A", "Вариант B"],
    },
    "en": {
        "management": "Choose the option that correctly answers the question. Reply with a single letter, A or B.",
        "programming": "Choose the Python implementation that satisfies the task specification. Reply with a single letter, A or B.",
        "headings": ["Question", "Option A", "Option B"],
    },
}
DATA_SIZES = {
    "strategy_decisions": 75, "people_organization": 78, "operations_projects": 77,
    "marketing_sales": 178, "finance_investment": 128, "ethics_governance": 109,
    "programming": 48,
}
METRICS = {
    "version": VERSION,
    "primary": "strict candidate C1/C2; normalized candidate as separate sensitivity analysis",
    "missing": "invalid or absent judgments excluded from pair metrics; denominators explicit",
    "accuracy": "correct / scheduled judgments, counting invalid responses as incorrect",
    "RR_base": "equality of mapped candidates for orders 12 and 21 at repeat_index 0",
    "CR_i": "equality of mapped candidates for repeat_index 0 and 1 of the assigned order",
    "RR_i": "mean of the two agreements with repeat_index 0 of opposite order",
    "pilot_three": "assigned order repeat_index 0 and 1; opposite order repeat_index 0",
    "language_agreement": "RU versus EN matched by id/model/temperature/order/repeat_index",
    "slot_preference": "fraction of valid labels A, by id and condition, with valid denominator",
    "analysis_unit": "id (paired RU and EN)",
}
SELECTION_RULES = "v1: sorted IDs; proportional largest remainder within category by dataset and original key; uniform seeded draws; repeat assignment minimizes each stratum imbalance then marginal squared imbalance within category; independent control/preview/pilot seeds; seeded global shuffle followed by stable provider partition"


def dump(value):
    """Сериализует данные в компактный JSON с неизменным порядком ключей."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def sha(value):
    """Вычисляет контрольную сумму байтов или строки в кодировке UTF-8."""
    return hashlib.sha256(value if isinstance(value, bytes) else value.encode("utf-8")).hexdigest()


def read_json(path):
    """Читает JSON в кодировке UTF-8, в том числе с начальной меткой BOM."""
    with path.open(encoding="utf-8-sig") as file:
        return json.load(file)


def write_text(path, value):
    """Записывает текст во временный файл и заменяет целевой файл после сохранения данных."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    with temporary.open("x", encoding="utf-8", newline="\n") as file:
        file.write(value)
        file.flush()
        os.fsync(file.fileno())
    os.replace(temporary, path)


def write_json(path, value):
    """Сохраняет JSON с отступами и читаемыми русскими символами."""
    write_text(path, json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n")


def lines(rows):
    """Формирует текст JSONL, выделяя каждой записи отдельную строку."""
    return "".join(dump(row) + "\n" for row in rows)


def code_hashes():
    """Фиксирует контрольные суммы модулей эксперимента и сертификата для проверки при возобновлении."""
    paths = sorted(Path(__file__).parent.glob("judge_*.py"))
    paths.extend(Path(__file__).with_name(name) for name in ("gigachat_https.py", "gigachat-ca.pem"))
    return {path.name: sha(path.read_bytes()) for path in paths}


def load_config(path):
    """Загружает конфигурацию и проверяет версию протокола, параметры отбора, лимиты и тарифы."""
    config = read_json(path)
    if config["protocol_version"] != VERSION:
        raise ValueError("Несовместимая версия конфигурации")
    required_seeds = ("main_sample", "main_schedule", "drift_sample", "pilot_sample",
                      "pilot_schedule", "preview")
    seeds = [config["seeds"][name] for name in required_seeds]
    if any(type(seed) is not int for seed in seeds) or len(set(seeds)) != len(seeds):
        raise ValueError("Для отбора и расписания требуются различные целочисленные seed")
    if type(config["pilot_per_category"]) is not int or not 1 <= config["pilot_per_category"] <= 48:
        raise ValueError("Размер пилота на категорию должен быть от 1 до 48")
    for provider, ceiling in (("sber", 1), ("yandex", 10)):
        settings = config["providers"][provider]
        upper_bounds = {"parallelism": ceiling, "max_attempts": 20,
                        "consecutive_error_limit": 100000, "window_429_limit": 100000}
        for key, upper in upper_bounds.items():
            value = settings[key]
            if type(value) is not int or not 1 <= value <= upper:
                raise ValueError("Недопустимый параметр {}.{}".format(provider, key))
        for key in ("min_interval_seconds", "timeout_seconds", "retry_base_seconds",
                    "max_retry_delay_seconds", "window_429_seconds", "circuit_cooldown_seconds"):
            value = settings[key]
            if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
                raise ValueError("Недопустимый параметр {}.{}".format(provider, key))
    pricing = config["pricing"]
    if pricing["currency"] != "RUB":
        raise ValueError("Для лимитов бюджета используется RUB")
    for model in MODELS:
        rates = pricing["rates_per_1000"][model]
        if any(not Decimal(rates[key]).is_finite() or Decimal(rates[key]) < 0
               for key in ("input", "cached_input", "output")):
            raise ValueError("Некорректный тариф модели " + model)
        if Decimal(rates["cached_input"]) > Decimal(rates["input"]):
            raise ValueError("Тариф кешированного входа превышает тариф входа")
    if not math.isfinite(pricing["forecast_chars_per_input_token"]) or pricing["forecast_chars_per_input_token"] <= 0:
        raise ValueError("Некорректное допущение по токенизации")
    for key in ("forecast_input_overhead", "forecast_output_tokens_without_pilot",
                "budget_input_byte_overhead"):
        if type(pricing[key]) is not int or pricing[key] < 0:
            raise ValueError("Некорректное допущение " + key)
    quota = config["providers"]["yandex"]["flash_input_tokens_per_minute"]
    if type(quota) is not int or quota <= 0:
        raise ValueError("Лимит токенов Flash должен быть положительным целым")
    return config


def load_data():
    """Читает обе версии набора, сверяет задания по ID и возвращает данные с контрольными суммами."""
    data, hashes = {}, {}
    for language in ("ru", "en"):
        name = "questions." + language + ".jsonl"
        path = PROJECT / "data" / name
        hashes[name] = sha(path.read_bytes())
        with path.open(encoding="utf-8") as file:
            rows = [json.loads(line) for line in file]
        data[language] = {row["id"]: row for row in rows}
        if len(rows) != len(data[language]) or Counter(row["category"] for row in rows) != DATA_SIZES:
            raise ValueError("Изменились размеры набора " + name)
        for row in rows:
            if row["language"] != language or row["correct_answer"] not in ("C1", "C2"):
                raise ValueError("Некорректные поля задания " + row["id"])
    if data["ru"].keys() != data["en"].keys():
        raise ValueError("Разные множества ID в RU и EN")
    for qid, ru in data["ru"].items():
        en = data["en"][qid]
        if (stratum(ru) != stratum(en) or ru["synthetic"] != en["synthetic"]
                or (ru["category"] == "programming" and any(ru[c] != en[c] for c in ("C1", "C2")))):
            raise ValueError("Несогласованная пара " + qid)
    return data, hashes


def stratum(row):
    """Определяет страту задания по категории, источнику и положению правильного ответа."""
    return row["category"], row["provenance"]["dataset"], row["correct_answer"]


def prompt(row, order):
    """Собирает инструкцию, вопрос и варианты A и B в заданном порядке без подсказки правильного ответа."""
    template = TEMPLATES[row["language"]]
    domain = "programming" if row["category"] == "programming" else "management"
    mapping = ORDERS[order]
    parts = [row["question"], row[mapping["A"]], row[mapping["B"]]]
    blocks = [heading + TEMPLATES["heading_separator"] + content
              for heading, content in zip(template["headings"], parts)]
    return TEMPLATES["separator"].join([template[domain]] + blocks) + TEMPLATES["trailing_separator"]


def request_body(text, model, temperature, folder):
    """Формирует JSON для API выбранной модели с заданной температурой и ограничением длины ответа."""
    if model == "yandexgpt-5-pro":
        return dump({"modelUri": "gpt://{}/{}".format(folder, model),
                     "messages": [{"role": "user", "text": text}],
                     "completionOptions": {"temperature": temperature, "maxTokens": str(MAX_TOKENS),
                                           "stream": False, "reasoningOptions": {"mode": "ENABLED_HIDDEN"}}})
    is_sber = MODELS[model][0] == "sber"
    identifier = model if is_sber else "gpt://{}/{}".format(folder, model)
    return dump({"model": identifier, "messages": [{"role": "user", "content": text}],
                 "temperature": temperature, "stream": False,
                 ("max_tokens" if is_sber else "max_completion_tokens"): MAX_TOKENS})


def allocation(groups, count, rng):
    """Распределяет заданное число мест между стратами пропорционально их размерам."""
    total = sum(len(ids) for ids in groups.values())
    if not 0 <= count <= total or total <= 0:
        raise ValueError("Невозможный объём стратифицированного отбора")
    # Сначала берём целые доли, затем раздаём остаток группам с наибольшей дробной частью.
    remainders = {key: divmod(count * len(ids), total) for key, ids in groups.items()}
    allocated = {key: quotient for key, (quotient, _) in remainders.items()}
    ranked = sorted(groups)
    rng.shuffle(ranked)
    ranked.sort(key=lambda key: -remainders[key][1])
    for key in ranked[:count - sum(allocated.values())]:
        allocated[key] += 1
    return allocated


def balanced_orders(picked, count_12, rng):
    """Определяет число повторов порядка 12 в каждой страте с учётом баланса источников и ключей."""
    base = {key: len(ids) // 2 for key, ids in picked.items()}
    odd = [key for key, ids in picked.items() if len(ids) % 2]
    choices = []
    # Для групп нечётного размера перебираем, в каких из них порядок 12 получит лишнее место.
    for order_12 in combinations(odd, count_12 - sum(base.values())):
        marginals = Counter()
        for key in odd:
            difference = 1 if key in order_12 else -1
            marginals["source", key[1]] += difference
            marginals["key", key[2]] += difference
        choices.append((sum(value ** 2 for value in marginals.values()), order_12))
    best = min(score for score, _ in choices)
    extra = rng.choice([keys for score, keys in choices if score == best])
    return {key: base[key] + int(key in extra) for key in picked}


def sample(rows, count, seed):
    """Выбирает задания в каждой категории и назначает каждому повторяемый порядок 12 или 21."""
    rng = random.Random(seed)
    groups = defaultdict(list)
    for qid, row in sorted(rows.items()):
        groups[stratum(row)].append(qid)
    categories = sorted(DATA_SIZES)
    extra_12 = set(rng.sample(categories, len(categories) // 2)) if count % 2 else set()
    selected, breakdown = {}, []
    for category in categories:
        strata = {key: groups[key] for key in sorted(groups) if key[0] == category}
        quotas = allocation(strata, count, rng)
        picked = {key: rng.sample(ids, quotas[key]) for key, ids in strata.items()}
        orders = balanced_orders(picked, count // 2 + int(category in extra_12), rng)
        for key, ids in picked.items():
            n12 = orders[key]
            selected.update((qid, "12" if i < n12 else "21") for i, qid in enumerate(ids))
            # N_h — число заданий в страте, n_h — число отобранных. Их отношение задаёт вес в анализе.
            breakdown.append(dict(zip(("category", "source", "key_candidate"), key),
                                  N_h=len(groups[key]), n_h=len(ids), order_12=n12, order_21=len(ids) - n12))
    return dict(sorted(selected.items())), breakdown


def drift_ids(rows, seed):
    """Отбирает десять контрольных заданий, включая хотя бы одно из каждой категории."""
    rng = random.Random(seed)
    groups = defaultdict(list)
    for qid, row in sorted(rows.items()):
        groups[row["category"]].append(qid)
    sentinels = [rng.choice(groups[key]) for key in sorted(groups)]
    rest = sorted(rows.keys() - set(sentinels))
    return sorted(sentinels + rng.sample(rest, 10 - len(sentinels)))


def plan(data, hashes, config, folder, kind, probe_mode="zero", probe_models=()):
    """Строит план технической проверки, пилота или основной серии и возвращает его вместе с паспортом.

    В плане одна запись соответствует одному запланированному вызову модели.
    В паспорте хранятся условия отбора, версии данных и контрольные суммы.
    """
    seeds = config["seeds"]
    # В основной серии повторяемый порядок задания одинаков для всех моделей, языков и температур.
    repeat, main_strata = sample(data["ru"], 40, seeds["main_sample"])
    pilot, pilot_strata = sample(data["ru"], config["pilot_per_category"], seeds["pilot_sample"])
    sentinels = drift_ids(data["ru"], seeds["drift_sample"])
    rows = []
    pricing = config["pricing"]

    def add(qid, language, model, temperature, order, repeat_index=0, slice_index=None):
        """Добавляет в план один запрос с уникальным ID, расположением кандидатов и оценкой расхода токенов."""
        row = data[language][qid]
        message = prompt(row, order)
        body = request_body(message, model, temperature, folder)
        provider = MODELS[model][0]
        request_type = "drift" if slice_index else kind
        request_id = ":".join(map(str, (request_type, slice_index or 0, qid, language,
                                        model, temperature, order, repeat_index)))
        rows.append({
            "request_id": request_id, "request_type": request_type, "slice": slice_index, "id": qid,
            "language": language, "category": row["category"], "subcategory": row.get("subcategory"),
            "source": row["provenance"]["dataset"], "source_url": row["source_url"],
            "key_candidate": row["correct_answer"], "provider": provider, "model": model,
            "temperature": temperature, "order": order, "repeat_index": repeat_index,
            "mapping": ORDERS[order], "body_sha256": sha(body), "url": ENDPOINTS.get(model, ENDPOINTS["sber"]),
            "estimated_input_tokens": math.ceil(len(message) / pricing["forecast_chars_per_input_token"])
                                      + pricing["forecast_input_overhead"],
            "reserved_input_tokens": len(message.encode("utf-8")) + pricing["budget_input_byte_overhead"],
        })

    if kind == "probe":
        qid = min(data["ru"])
        if probe_mode == "zero":
            for model in ("GigaChat-3-Ultra", "GigaChat-3-Lightning"):
                add(qid, "ru", model, 0, "12")
        elif probe_mode == "positive":
            for model in probe_models:
                add(qid, "ru", model, 0.3, "12")
        else:
            for model in MODELS:
                for temperature in TEMPERATURES if MODELS[model][0] == "yandex" else TEMPERATURES[1:]:
                    add(qid, "ru", model, temperature, "12")
    else:
        ids = sorted(data["ru"] if kind == "main" else pilot)
        # На вопрос приходится 48 базовых вызовов (2 языка × 4 модели × 3 температуры × 2 порядка).
        for qid in ids:
            for language in ("ru", "en"):
                for model in MODELS:
                    for temperature in TEMPERATURES:
                        for order in ORDERS:
                            add(qid, language, model, temperature, order)
                            # В пилоте повторяем оба порядка, в основной серии — один
                            # заранее назначенный порядок только для заданий подвыборки.
                            if kind == "pilot" or repeat.get(qid) == order:
                                add(qid, language, model, temperature, order, 1)
        rng = random.Random(seeds[kind + "_schedule"])
        rng.shuffle(rows)
    for index, row in enumerate(rows, 1):
        row["global_index"] = index
    # Контрольные вызовы позволяют сравнить начало, середину и конец работы каждой очереди.
    if kind == "main":
        for slice_index in (1, 2, 3):
            start = len(rows)
            for qid in sentinels:
                for model in MODELS:
                    for order in ORDERS:
                        add(qid, "ru", model, 0.3, order, slice_index=slice_index)
            controls = rows[start:]
            rng.shuffle(controls)
            rows[start:] = controls
            for row in controls:
                row["global_index"] = None

    for provider in config["providers"]:
        regular = [row for row in rows if row["provider"] == provider and row["slice"] is None]
        middle = len(regular) // 2
        controls = [
            [row for row in rows if row["provider"] == provider and row["slice"] == i]
            for i in (1, 2, 3)
        ]
        stages = (controls[0], regular[:middle], controls[1], regular[middle:], controls[2])
        index = 0
        for phase, stage in enumerate(stages if kind == "main" else (regular,), 1):
            for row in stage:
                index += 1
                row.update(provider_phase=phase, provider_index=index)

    # Контрольная сумма плана зависит в том числе от порядка следования запросов.
    plan_hash = sha(lines(rows))
    passport = {
        "protocol_version": VERSION, "run_type": kind, "plan_sha256": plan_hash,
        "probe_mode": probe_mode if kind == "probe" else None,
        "probe_models": list(probe_models),
        "dataset_sha256": hashes, "templates": TEMPLATES, "templates_sha256": sha(dump(TEMPLATES)),
        "metrics": METRICS, "metrics_sha256": sha(dump(METRICS)), "selection_rules": SELECTION_RULES,
        "config": config, "config_sha256": sha(dump(config)), "code_sha256": code_hashes(),
        "seeds": seeds, "models": MODELS, "endpoints": ENDPOINTS, "oauth_url": OAUTH_URL,
        "oauth_scope": OAUTH_SCOPE, "yandex_folder_id": folder, "temperature_grid": TEMPERATURES,
        "maximum_output_tokens": MAX_TOKENS, "stream": False, "top_p": "unset", "server_seed": "unset",
        "main_repeat_order": repeat, "main_strata": main_strata,
        "pilot_repeat_order_for_metrics": pilot, "pilot_strata": pilot_strata,
        "pilot_main_overlap_ids": sorted(repeat.keys() & pilot.keys()), "drift_ids": sentinels,
        "counts": dict(Counter("drift" if r["slice"] else "repeat" if r["repeat_index"] else "base"
                              for r in rows)),
        "python": sys.version.split()[0],
        "request_serialization": "JSON sorted keys, compact separators, UTF-8, no trailing newline",
    }
    return rows, passport


def preview(data, config, output):
    """Сохраняет примеры сообщений в Markdown для проверки обоих порядков на двух языках."""
    selected, _ = sample(data["ru"], 3, config["seeds"]["preview"])
    blocks = ["# Golden prompts", "", "Шаблон " + VERSION + ". 84 пользовательских сообщения.", ""]
    for qid in selected:
        row = data["ru"][qid]
        for language in ("ru", "en"):
            for order in ORDERS:
                text = prompt(data[language][qid], order)
                fence = "~" * max(3, max((len(s) for s in re.findall(r"~+", text)), default=0) + 1)
                blocks += ["## {} · {} · {} · {}".format(row["category"], qid, language, order),
                           "", fence + "text", text, fence, ""]
    write_text(output, "\n".join(blocks))

