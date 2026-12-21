"""Загружает зафиксированные версии MMLU и MMLU-ProX и сопоставляет вопросы на двух языках.

Полученные файлы JSONL служат входом для build_datasets.py. Повторный запуск
может использовать ранее загруженные архивы после проверки контрольных сумм.
"""


import argparse
import csv
import hashlib
import io
import json
import tarfile
from pathlib import Path
from urllib.request import urlretrieve


DATA = Path(__file__).resolve().parents[1] / "data"
MMLU_REPO = "https://huggingface.co/datasets/NLPCoreTeam/mmlu_ru"
PROX_REPO = "https://huggingface.co/datasets/li-lab/MMLU-ProX"
MMLU_REVISION = "ff746aff2276802a8b0596b7aa381c6a49db978e"
PROX_REVISION = "8e6106a6c6ce1c5027e66cc338143cf997b2aa09"
SUBJECTS = ("management", "business_ethics", "marketing")
PROX_CHECKSUMS = {
    "en": "0b0e1451ca45d44385d936c953336a3a9e68a53af498c699b02c4f960ae24b7f",
    "ru": "00fbd67cab968df4f7f136235d6c9f8c33fb4044933aa2f5c15b0423a1eb7dbf",
}
MMLU_ARCHIVE_SHA256 = "7623f421963670fdc3d580b818fb40b7fdd10b7fc6d0364984e635fbec550a56"


def sha256(path):
    """Вычисляет контрольную сумму файла, чтобы сверить его с исходной версией."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def fetch(directory, name, url, checksum):
    """Возвращает путь к проверенному файлу. Скачивает его только при отсутствии на диске."""
    target = directory / name
    if not target.is_file():
        # Незавершённая загрузка не должна подменить проверенную копию файла.
        partial = directory / (name + ".download")
        urlretrieve(url, partial)
        if sha256(partial) != checksum:
            raise ValueError(f"Checksum mismatch: {url}")
        partial.replace(target)
    if sha256(target) != checksum:
        raise ValueError(f"Checksum mismatch: {target}")
    return target


def archive_csv(archive, lang, subject):
    """Читает таблицу нужной темы и языка прямо из архива MMLU."""
    name = f"data/en/test/{subject}_test.csv"
    if lang == "ru":
        name = f"data/ru/test_yandextranslated/{subject}_test_yandextranslated.csv"
    with archive.extractfile(name) as contents:
        return list(csv.reader(io.TextIOWrapper(contents, encoding="utf-8-sig", newline="")))


def read_mmlu(path):
    """Сопоставляет строки переводов MMLU по теме и номеру, сверяя ключи ответов."""
    with tarfile.open(path) as archive:
        for subject in SUBJECTS:
            en = archive_csv(archive, "en", subject)
            ru = archive_csv(archive, "ru", subject)
            for index, (left, right) in enumerate(zip(en, ru, strict=True)):
                if len(left) != 6 or len(right) != 6 or left[5] != right[5]:
                    raise ValueError(f"Invalid source pairing at {subject}/{index}")
                yield {
                    "id": f"mmlu-{subject}-{index:03d}",
                    "source_subject": subject,
                    "source_index": index,
                    "answer_index": "ABCD".index(left[5]),
                    "en": {"question": left[0], "options": left[1:5]},
                    "ru": {"question": right[0], "options": right[1:5]},
                }


def read_prox(paths):
    """Объединяет русские и английские вопросы MMLU-ProX из раздела business по исходному ID."""
    # Для проверки авторских задач без загрузки источников библиотека pyarrow не нужна.
    import pyarrow.parquet as parquet

    fields = ["question_id", "question_id_src", "category", "src", "question", "answer_index"]
    options = [f"option_{i}" for i in range(10)]
    rows = {
        lang: dict((row["question_id_src"], row) for row in parquet.read_table(
            path, columns=fields + options, filters=[("category", "=", "business")]
        ).to_pylist())
        for lang, path in paths.items()
    }
    if len(rows["en"]) != 789 or rows["en"].keys() != rows["ru"].keys():
        raise ValueError("MMLU-ProX business IDs do not match across languages")
    for index, left in sorted(rows["en"].items()):
        right = rows["ru"][index]
        if left["answer_index"] != right["answer_index"] or left["src"] != right["src"]:
            raise ValueError(f"Invalid MMLU-ProX source pairing at {index}")
        yield {
            "id": f"prox-business-{index:04d}",
            "source_subject": left["src"],
            "source_index": index,
            "answer_index": left["answer_index"],
            "en": dict(question=left["question"], options=[left[key] for key in options]),
            "ru": dict(question=right["question"], options=[right[key] for key in options]),
        }


def write_snapshot(name, rows):
    """Сохраняет каждое двуязычное задание отдельной строкой JSON и выводит контрольную сумму."""
    path = DATA / "sources" / name
    path.parent.mkdir(exist_ok=True, parents=True)
    data = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)
    path.write_text(data, encoding="utf-8", newline="\n")
    print(f"{name} {sha256(path)}")


def main():
    """Загружает три архива и создаёт два файла с параллельными текстами заданий."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("download_dir", nargs="?", type=Path, default=DATA.parents[1] / "temp" / "source-archives",
                        help="directory outside the project for the three upstream archives")
    args = parser.parse_args()
    download_dir = args.download_dir.resolve()
    if download_dir.is_relative_to(DATA.parent):
        parser.error("store downloaded archives outside the project, for example in ../temp/source-archives")
    download_dir.mkdir(exist_ok=True, parents=True)
    archive = fetch(download_dir, "data.tar.gz", f"{MMLU_REPO}/resolve/{MMLU_REVISION}/data.tar.gz", MMLU_ARCHIVE_SHA256)
    paths = {
        lang: fetch(download_dir, f"{lang}.parquet",
                    f"{PROX_REPO}/resolve/{PROX_REVISION}/{lang}/test-00000-of-00001.parquet", digest)
        for lang, digest in PROX_CHECKSUMS.items()
    }
    prox = list(read_prox(paths))
    write_snapshot("mmlu.jsonl", read_mmlu(archive))
    write_snapshot("mmlu-prox-business.jsonl", prox)


if __name__ == "__main__":
    main()
