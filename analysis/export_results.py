"""Преобразует локальный CSV с ответами моделей в сжатую таблицу для analysis/tables.py.

В итоговую таблицу входят параметры задания, ключ, метки и признаки расхождений.
Полные тексты ответов нужны только для разбора и в выгрузку не включаются.
"""

import argparse
import csv
import gzip
import io
import json
import re
import unicodedata
from pathlib import Path

LEADING = re.compile(r"""^[\s*_\x60"'«(\[]*([AaBbАаВв])(?!\w)""")
EXPLICIT = re.compile(r"""(?i)(?:\b(?:правильный\s+)?ответ\s*(?:[—:\-]|это)|\b(?:correct\s+)?answer\s*(?:[—:\-]|is\b)|\b(?:я\s+)?выбираю\s+)[\s*_\x60"'«(\[]*(?:(?:option|вариант)\s+)?([ABАВ])(?!\w)""")
MODELS = {'GigaChat-3-Ultra':'Ultra', 'GigaChat-3-Lightning':'Lightning',
          'aliceai-llm-flash':'Flash', 'yandexgpt-5-pro':'Pro'}
FIELDS = 'id category source key N_h n_h model lang T order rep repeat_order slice strict cf lead explicit conflict'.split()

def normalize(letter):
    """Приводит букву к верхнему регистру и заменяет кириллические А и В на латинские A и B."""
    return letter.upper().translate(str.maketrans({'А':'A', 'В':'B'}))

def export(source, output):
    """Извлекает метки тремя способами и сохраняет отсортированные записи в формате CSV с gzip."""
    rows = []
    with source.open(encoding='utf-8', newline='') as stream:
        for r in csv.DictReader(stream):
            raw = json.loads(r['response_text_json']) or ''
            # Для дополнительной проверки удаляем невидимые форматирующие символы Unicode категории Cf.
            clean = ''.join(c for c in raw if unicodedata.category(c) != 'Cf').strip()
            eligible = r['status'] not in {'refusal','truncated','technical_error'}
            lead = LEADING.match(clean) if eligible else None
            first = normalize(lead[1]) if lead else ''
            # Если строгой метки нет, сравниваем первую букву с последним явным выбором в пояснении.
            marked = EXPLICIT.findall(clean) if first and not r['strict_label'] else []
            rows.append([r['id'],r['category'],r['source'],r['gold_candidate'],r['N_h'],r['n_h'],
                         MODELS[r['model']],r['language'],r['temperature'],r['order'],r['repeat_index'],
                         r['assigned_repeat_order'],r['slice'],r['strict_label'],
                         clean if eligible and clean in ('A','B') else '',first,int(bool(marked)),
                         int(bool(marked and normalize(marked[-1]) != first))])
    s = io.StringIO(newline='')
    writer = csv.writer(s, lineterminator='\n')
    writer.writerow(FIELDS)
    writer.writerows(sorted(rows))
    # Фиксируем время в заголовке gzip, чтобы дата запуска не влияла на результат.
    output.write_bytes(gzip.compress(s.getvalue().encode('utf-8'), mtime=0))

if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('source',type=Path)
    cli.add_argument('output',type=Path)
    args = cli.parse_args()
    export(args.source,args.output)

