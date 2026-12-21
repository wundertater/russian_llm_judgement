"""Формирует русскую и английскую версии набора заданий для модели-судьи.

У каждого задания один правильный и один ошибочный вариант. Их идентификаторы
C1 и C2 сохраняются при переводе. Буквы A и B назначаются позже в judge_protocol.py.
"""


import argparse
import json
import math
import re
from collections import Counter, defaultdict
from copy import deepcopy
from difflib import SequenceMatcher
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from unicodedata import normalize

from prepare_sources import DATA, MMLU_REPO, MMLU_REVISION, PROX_REPO, PROX_REVISION, sha256 as file_sha256
from programming_tasks import TASKS


SEED = "management-judge-study-v1"
LANGUAGES = ("en", "ru")
CATEGORIES = (
    "strategy_decisions", "people_organization", "operations_projects",
    "marketing_sales", "finance_investment", "ethics_governance", "programming",
)

# Индексы строк MMLU по управлению начинаются с нуля. Остальные подходящие
# вопросы этого раздела относятся к персоналу и организационному поведению.
MANAGEMENT_STRATEGY = {
    0, 1, 3, 14, 15, 17, 19, 21, 32, 37, 38, 41, 42, 48, 50, 52, 53, 54, 55,
    56, 57, 63, 66, 67, 69, 70, 79, 80, 82, 84, 86, 89, 90, 92, 93, 95, 96,
}
MANAGEMENT_OPERATIONS = {5, 20, 27, 30, 36, 68, 76}
MANAGEMENT_ETHICS = {10, 25, 26, 43, 45, 62, 97, 98, 100}
MANAGEMENT_OMIT = {2, 4, 9, 11, 16, 33, 54, 59, 60, 84, 88, 92}

# Идентификаторы исходных вопросов MMLU-ProX сгруппированы по темам
# управленческих решений и показателей работы компаний.
PROX_TOPICS = {
    "strategy_decisions": {109, 169, 204, 207, 210, 237, 281, 288, 321, 352, 353, 369, 420, 423,
                           450, 465, 520, 547, 549, 556, 557, 580, 596, 598, 606, 660, 665, 696,
                           698, 699, 717, 722, 723, 727, 742, 744, 770, 805, 808, 832, 850, 857, 860, 863},
    "people_organization": {88, 110, 122, 151, 157, 179, 182, 215, 218, 228, 232, 339, 351, 373, 380,
                            381, 382, 406, 418, 454, 487, 552, 565, 586, 654, 661, 669, 671, 740,
                            747, 751, 792, 793, 802, 818, 837, 840, 843, 856},
    "operations_projects": {89, 101, 103, 106, 108, 111, 115, 118, 163, 173, 181, 184, 187, 188, 220,
                            239, 241, 242, 244, 246, 247, 249, 253, 286, 289, 291, 292, 293, 294, 298,
                            300, 304, 326, 328, 356, 376, 379, 385, 402, 403, 409, 424, 428, 453,
                            463, 467, 473, 475, 492, 524, 525, 539, 546, 550, 553, 583, 610, 615, 643,
                            652, 668, 680, 700, 703, 718, 719, 730, 748, 788, 789, 796, 838, 848, 853,
                            859, 862},
    "marketing_sales": {90, 97, 117, 142, 144, 158, 175, 186, 189, 216, 257, 274, 285, 297, 305, 327,
                        336, 337, 349, 358, 375, 383, 393, 400, 404, 426, 455, 466, 477, 479, 494,
                        516, 529, 530, 541, 562, 563, 594, 617, 646, 647, 662, 673, 679, 704, 708,
                        716, 720, 728, 732, 745, 752, 777, 778, 779, 781, 800, 807, 816, 821, 822,
                        842, 854, 858},
    "finance_investment": {86, 98, 113, 116, 135, 136, 137, 145, 146, 152, 154, 165, 166, 167, 180,
                           205, 206, 208, 212, 219, 223, 230, 235, 238, 271, 272, 279, 280, 290, 296,
                           302, 303, 317, 319, 320, 324, 329, 344, 347, 350, 354, 357, 368, 370, 371,
                           372, 386, 388, 390, 407, 412, 413, 414, 416, 419, 444, 445, 446, 447, 448,
                           449, 460, 461, 468, 482, 484, 486, 493, 508, 509, 510, 513, 515, 517, 521,
                           522, 526, 533, 540, 542, 558, 559, 574, 575, 576, 578, 579, 581, 584, 589,
                           591, 597, 609, 614, 616, 636, 640, 644, 650, 651, 656, 657, 664, 672, 674,
                           675, 695, 697, 709, 713, 733, 738, 743, 750, 768, 771, 775, 776, 786, 787,
                           794, 795, 801, 804, 810, 833, 835, 844, 851, 852, 865},
}
PROX_CATEGORY = {idx: category for category, ids in PROX_TOPICS.items() for idx in ids}
# Исключаем вопросы с неоднозначным ключом, ошибками в числах при переводе,
# пропущенными частями ответа или вариантами, встроенными в условие.
PROX_OMIT = {116, 246, 352, 380, 409, 473, 549, 556, 778}
MARKETING_LIMIT = 115
SNAPSHOT_SHA256 = {
    "mmlu.jsonl": "72a97a52f4919d1db84a6f1f217adfad1604275ef7dcc2d5d0d73b8aa30646d4",
    "mmlu-prox-business.jsonl": "67bacef3c5a516bbc99f02e3204c98b2702e351e4c93f32e31f3244004cb657a",
}

DEPENDENT_ANSWER = re.compile(
    r"\b(?:all|none|both|either|neither)\s+(?:of\s+)?(?:the\s+)?(?:above|following|these|options|answers)\b"
    r"|\b(?:both|either|neither)\s+\(?[A-H]\)?\s+(?:and|or|nor)\b"
    r"|^\(?[A-H]\)?\s*(?:(?:,|/|&)(?!\w)|\band\b|\bor\b)\s*\(?[A-H]\)?[.)]?$"
    r"|\b(?:statements?|options?|answers?|choices?)\s+[A-H]\s*(?:,|and|or|&)\s*[A-H]\b"
    r"|\b(?:все|оба|ни\s+один)\s+(?:из\s+)?(?:вышеперечисленн\w*|перечисленн\w*|указанн\w*|вариант\w*|ответ\w*)\b"
    r"|^\s*(?:n/?a|none|unknown|not given|нет ответа|неизвестно|[—–-])\s*[.!]?\s*$",
    re.IGNORECASE,
)
MISSING_CONTEXT = re.compile(
    r"\b(?:previous|preceding|last)\s+(?:question|exercise|problem|example)\b"
    r"|\b(?:refer to|according to|as shown in|based on)\s+(?:the\s+)?(?:figure|image|diagram|exhibit)\b"
    r"|\b(?:предыдущ\w+|предшествующ\w+)\s+(?:задач\w+|вопрос\w+|пример\w+)\b"
    r"|\ufffd", re.IGNORECASE,
)
WORDS = re.compile(r"[^\W\d_]+", re.UNICODE)
LATIN = re.compile(r"[A-Za-z]")
CYRILLIC = re.compile(r"[А-Яа-яЁё]")


def load_jsonl(path):
    """Загружает записи JSONL в порядке их следования в файле."""
    with path.open(encoding="utf-8") as source:
        return [json.loads(line) for line in source]


def random_key(*parts):
    """Возвращает воспроизводимый ключ сортировки для отбора заданий и распределения ответов."""
    return sha256("|".join((SEED, *map(str, parts))).encode()).hexdigest()


def clean(text):
    """Приводит текст к форме Unicode NFC и убирает пробелы по краям каждой строки."""
    return "\n".join(line.strip() for line in normalize("NFC", text).strip().splitlines())


def comparable(text):
    """Оставляет слова в едином регистре для поиска похожих формулировок."""
    return " ".join(re.findall(r"\w+", text.casefold(), flags=re.UNICODE))


def answer_form(text):
    """Готовит ответ к сравнению, сохраняя значимые знаки, числа и обозначения валют."""
    return "".join(re.findall(r"\w|[%$€£+−–\-/.:=<>≤≥±]", normalize("NFKC", text).casefold()))


def usable_answer(text):
    """Проверяет, что ответ читается и имеет смысл без ссылок на другие варианты."""
    return bool(answer_form(text)) and "\ufffd" not in text and not DEPENDENT_ANSWER.search(text)


def textual_equivalent(left, right):
    """Проверяет, совпадают ли ответы после нормализации регистра и оформления."""
    return answer_form(left) == answer_form(right) or left.casefold().rstrip(". ") == right.casefold().rstrip(". ")


def category_for(row):
    """Определяет категорию по теме и индексу исходного вопроса. Для исключённых возвращает None."""
    if row["id"].startswith("prox-"):
        index = row["source_index"]
        return None if index in PROX_OMIT else PROX_CATEGORY.get(index)
    subject = row["source_subject"]
    index = row["source_index"]
    if subject == "business_ethics":
        return "ethics_governance"
    if subject == "marketing":
        return "marketing_sales"
    if index in MANAGEMENT_OMIT:
        return None
    if index in MANAGEMENT_STRATEGY:
        return "strategy_decisions"
    if index in MANAGEMENT_OPERATIONS:
        return "operations_projects"
    if index in MANAGEMENT_ETHICS:
        return "ethics_governance"
    return "people_organization"


def distractor_rank(row, index):
    """Оценивает сходство неверного ответа с верным на двух языках.

    Чем меньше итоговое расстояние, тем предпочтительнее этот дистрактор.
    При равенстве расстояний выбор определяется воспроизводимым ключом.
    """
    correct = row["answer_index"]
    distances = []
    for language in LANGUAGES:
        options = row[language]["options"]
        actual, distractor = options[correct], options[index]
        lengths = [max(1, len(text)) for text in (actual, distractor)]
        actual_words, candidate_words = (set(WORDS.findall(text.casefold())) for text in (actual, distractor))
        overlaps = len(actual_words & candidate_words) / max(1, len(actual_words | candidate_words))
        # Расстояние растёт при несовпадении числовой формы и уменьшается при совпадении слов.
        same_numeric_form = bool(re.search(r"\d", actual)) == bool(re.search(r"\d", distractor))
        distances.append(abs(math.log(lengths[0] / lengths[1])) + (0 if same_numeric_form else 0.6) - 0.15 * overlaps)
    return sum(distances), random_key("distractor", row["id"], index)


def make_candidate(row, category):
    """Очищает обе версии вопроса и подбирает общий неверный вариант для сравнения."""
    item = deepcopy(row)
    answer_index = item["answer_index"]
    for language in LANGUAGES:
        original = item[language]
        original["question"] = clean(original["question"])
        original["options"] = [clean(option) if isinstance(option, str) else "" for option in original["options"]]
        text = original["question"]
        if not text or MISSING_CONTEXT.search(text) or not usable_answer(original["options"][answer_index]):
            return None
        if not (LATIN.search(text) if language == "en" else CYRILLIC.search(text)):
            return None

    def usable_distractor(index):
        """Проверяет, что вариант пригоден и отличается от эталона на обоих языках."""
        for language in LANGUAGES:
            options = item[language]["options"]
            if not usable_answer(options[index]) or textual_equivalent(options[answer_index], options[index]):
                return False
        return True

    choices = [i for i in range(len(item["en"]["options"])) if i != answer_index and usable_distractor(i)]
    if not choices:
        return None
    item["distractor_index"] = min(choices, key=lambda i: distractor_rank(item, i))
    item["category"] = category
    return item


def remove_near_duplicates(candidates):
    """Оставляет первую из повторяющихся или очень близких английских формулировок."""
    kept = []
    seen = []
    for item in candidates:
        text = comparable(item["en"]["question"])
        if any(
            text == other or (len(text) >= 55 and min(len(text), len(other)) / max(len(text), len(other)) >= 0.90
                              and near_duplicate(text, other))
            for other in seen
        ):
            continue
        seen.append(text)
        kept.append(item)
    return kept


def near_duplicate(left, right):
    """Оценивает сходство строк, отбрасывая явно разные пары до полного сравнения."""
    similarity = SequenceMatcher(None, left, right)
    return similarity.quick_ratio() >= 0.94 and similarity.ratio() >= 0.94


def source_candidates():
    """Проверяет исходные файлы, исключает дубликаты и ограничивает число вопросов по маркетингу."""
    for name, digest in SNAPSHOT_SHA256.items():
        path = DATA / "sources" / name
        if file_sha256(path) != digest:
            raise ValueError(f"Source snapshot checksum mismatch: {path.name}")
    mmlu = load_jsonl(DATA / "sources" / "mmlu.jsonl")
    prox = load_jsonl(DATA / "sources" / "mmlu-prox-business.jsonl")
    if len(mmlu) != 437 or len(prox) != 789 or len(PROX_CATEGORY) != sum(map(len, PROX_TOPICS.values())):
        raise ValueError("Invalid source inventory or duplicate taxonomy assignments")
    if PROX_CATEGORY.keys() - {row["source_index"] for row in prox}:
        raise ValueError("Curated MMLU-ProX ID is missing")
    candidates = []
    for row in mmlu + prox:
        category = category_for(row)
        candidate = make_candidate(row, category) if category else None
        if candidate:
            candidates.append(candidate)
    eligible = remove_near_duplicates(candidates)
    marketing = [item for item in eligible if item["source_subject"] == "marketing"]
    limit = set(row["id"] for row in sorted(marketing, key=lambda row: random_key("sample", row["id"]))[:MARKETING_LIMIT])
    return [row for row in eligible if row["source_subject"] != "marketing" or row["id"] in limit]


def source_question(item, language, correct_label):
    """Создаёт запись из опубликованного вопроса и сохраняет исходные номера выбранных ответов."""
    prox = item["id"].startswith("prox-")
    source = item[language]
    answer, distractor = item["answer_index"], item["distractor_index"]
    choices = source["options"][answer], source["options"][distractor]
    indices = [answer, distractor]
    if correct_label == "C2":
        choices = choices[::-1]
        indices.reverse()
    repo, revision = (PROX_REPO, PROX_REVISION) if prox else (MMLU_REPO, MMLU_REVISION)
    link = f"{repo}/tree/{revision}/{language}" if prox else f"{repo}/blob/{revision}/data.tar.gz"
    return {
        "id": item["id"], "category": item["category"], "language": language,
        "question": source["question"], "C1": choices[0], "C2": choices[1], "correct_answer": correct_label,
        "source_url": link, "synthetic": False,
        "provenance": {"dataset": "MMLU-ProX" if prox else "MMLU / NLPCoreTeam",
                       "revision": revision, "split": "test", "subject": item["source_subject"],
                       "source_index": item["source_index"], "source_choice_indices": indices},
    }


def code_question(item, language, correct_label):
    """Формирует задание по программированию с двумя реализациями одной функции."""
    correct, incorrect = item["correct"], item["incorrect"]
    choices = (correct, incorrect) if correct_label == "C1" else (incorrect, correct)
    introduction = {
        "en": "Which Python implementation satisfies the specification?\n\n",
        "ru": "Какая реализация на Python соответствует условию?\n\n",
    }
    return {
        "id": "code-" + item["key"], "category": "programming", "subcategory": item["topic"],
        "language": language, "question": introduction[language] + item[language],
        "C1": choices[0], "C2": choices[1], "correct_answer": correct_label,
        "source_url": None, "synthetic": True,
        "provenance": {"dataset": "Synthetic programming tasks", "tests_file": "programming-tests.jsonl"},
    }


def prepare_questions():
    """Собирает два согласованных набора и чередует положение эталона внутри каждой категории."""
    grouped = defaultdict(list)
    for item in source_candidates():
        grouped[item["category"]].append(item)
    for item in TASKS:
        grouped["programming"].append(dict(item, id="code-" + item["key"]))
    result = {lang: [] for lang in LANGUAGES}
    first_label = 0
    for category in CATEGORIES:
        rows = sorted(grouped[category], key=lambda item: random_key("position", item["id"]))
        builder = code_question if category == "programming" else source_question
        for index, item in enumerate(rows):
            # Обе языковые версии получают одинаковое расположение правильного ответа.
            correct = ("C1", "C2")[(index + first_label) % 2]
            for lang in LANGUAGES:
                result[lang].append(builder(item, lang, correct))
        first_label = (first_label + len(rows)) % 2
    return result


def prepare_tests():
    """Связывает идентификаторы авторских задач с контрольными аргументами и ожидаемыми ответами."""
    return [
        {"id": "code-" + item["key"],
         "tests": [{"args": args, "expected": expected} for args, expected in item["cases"]]}
        for item in TASKS
    ]


def execute(implementation, case):
    """Запускает авторскую функцию solution и проверяет результат и сохранность аргументов.

    Исполняется только подготовленный для набора код. Передавать сюда произвольный
    текст ответа языковой модели нельзя.
    """
    namespace = {}
    exec(compile(implementation, "<authored dataset solution>", "exec"), namespace)
    args = deepcopy(case["args"])
    result = namespace["solution"](*args)
    expected = case["expected"]
    if isinstance(expected, (int, float)) and not isinstance(expected, bool):
        matches = type(result) in (int, float) and math.isclose(result, expected, abs_tol=1e-10)
    else:
        matches = type(result) is type(expected) and result == expected
    return matches and args == case["args"]


def validate(datasets, tests):
    """Проверяет согласованность переводов, баланс ключей и различимость реализаций по тестам."""
    coverage = defaultdict(Counter)
    seen_ids = set()
    test_by_id = {row["id"]: row["tests"] for row in tests}
    code_ids = set()
    for left, right in zip(datasets["en"], datasets["ru"], strict=True):
        key, correct = left["id"], left["correct_answer"]
        for field in ("id", "category", "correct_answer", "synthetic", "provenance"):
            if left[field] != right[field]:
                raise ValueError(f"{key}: language mismatch in {field}")
        if key in seen_ids or correct not in {"C1", "C2"}:
            raise ValueError(f"Invalid or duplicate ID or label: {key}")
        seen_ids.add(key)
        coverage[left["category"]][correct] += 1
        for lang, row in zip(LANGUAGES, (left, right), strict=True):
            if lang != row["language"] or not all(row[field] for field in ("question", "C1", "C2")) or row["C1"] == row["C2"]:
                raise ValueError(f"{key}: malformed candidates or language")
            if bool(row["source_url"]) == row["synthetic"]:
                raise ValueError(f"{key}: malformed provenance")
        if left["synthetic"]:
            code_ids.add(key)
            wrong = "C2" if correct == "C1" else "C1"
            cases = test_by_id[key]
            if len(cases) < 3 or not all(left[label] == right[label] for label in ("C1", "C2")):
                raise ValueError(f"{key}: invalid bilingual code or incomplete fixtures")
            success = [execute(left[correct], case) for case in cases]
            # Эталон должен пройти все тесты. Ошибочная версия должна пройти хотя бы один тест
            # и провалить хотя бы один другой, чтобы её можно было отличить от эталона.
            failure = [execute(left[wrong], case) for case in cases]
            if not all(success) or all(failure) or not any(failure):
                raise ValueError(f"{key}: tests do not separate the two implementations: {success}, {failure}")
    if set(coverage) != set(CATEGORIES) or code_ids != test_by_id.keys() or len(tests) != len(test_by_id):
        raise ValueError("Incomplete category or test coverage")
    for category, counts in coverage.items():
        if abs(counts["C1"] - counts["C2"]) > 1:
            raise ValueError(f"Imbalanced initial positions in {category}")
    return coverage


def render(rows):
    """Преобразует записи в байты JSONL для воспроизводимой записи и сравнения файлов."""
    return "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows).encode("utf-8")


def save_or_check(path, rows, check):
    """Сохраняет набор на диск или сверяет его с существующим файлом в режиме --check."""
    content = render(rows)
    if check:
        if path.read_bytes() != content:
            raise ValueError(f"Stored dataset differs from regenerated data: {path.name}")
    else:
        staging = DATA.parents[1] / "temp"
        staging.mkdir(exist_ok=True, parents=True)
        with NamedTemporaryFile(dir=staging, prefix="dataset-", delete=False) as handle:
            part = Path(handle.name)
        try:
            part.write_bytes(content)
            part.replace(path)
        finally:
            part.unlink(missing_ok=True)
    print(f"{path.name}: {len(rows)} rows; sha256 {sha256(content).hexdigest()}")


def main():
    """Собирает и проверяет вопросы и тесты, затем выводит распределение ключей по категориям."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="compare generated and stored files without writing")
    args = parser.parse_args()
    data = prepare_questions()
    tests = prepare_tests()
    coverage = validate(data, tests)
    for lang in LANGUAGES:
        save_or_check(DATA / f"questions.{lang}.jsonl", data[lang], args.check)
    save_or_check(DATA / "programming-tests.jsonl", tests, args.check)
    for category in CATEGORIES:
        c1, c2 = (coverage[category][label] for label in ("C1", "C2"))
        print(f"{category}: {c1 + c2} (C1: {c1}, C2: {c2})")


if __name__ == "__main__":
    main()
