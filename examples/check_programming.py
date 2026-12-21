"""Проверяет авторские задачи по программированию без сети и ключей API.

Можно указать имя одной задачи, вывести их список с --list или проверить весь набор.
"""


import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "project" / "code"))

from build_datasets import execute
from programming_tasks import TASKS


def main():
    """Запускает обе реализации на одних входах и возвращает код 1 при нарушении условий проверки."""
    parser = argparse.ArgumentParser(description="Проверка авторских задач на Python без API.")
    tasks = {item["key"]: item for item in TASKS}
    parser.add_argument("task", nargs="?", help="имя задачи, например supplier_quote")
    parser.add_argument("--list", action="store_true", help="показать имена всех задач")
    args = parser.parse_args()
    if args.list:
        print("\n".join(tasks))
        return 0
    if args.task is not None and args.task not in tasks:
        parser.error("нет задачи с таким именем. Список задач доступен через --list.")

    selected = [tasks[args.task]] if args.task else TASKS
    total_cases = 0
    errors = 0
    for task in selected:
        # Используем только реализации и тесты из programming_tasks.py.
        cases = [{"args": inputs, "expected": expected} for inputs, expected in task["cases"]]
        total = len(cases)
        correct = sum(execute(task["correct"], case) for case in cases)
        incorrect = sum(execute(task["incorrect"], case) for case in cases)
        print(f'{task["key"]}: эталон {correct}/{total}, вариант с ошибкой {incorrect}/{total}')
        total_cases += total
        # Один тест должен выявлять ошибку, а другой должен проходить на обеих реализациях.
        errors += correct != total or incorrect in (0, total)
    print(f"Задач: {len(selected)}, контрольных входов: {total_cases}, нарушений: {errors}")
    return int(errors > 0)


if __name__ == "__main__":
    sys.exit(main())
