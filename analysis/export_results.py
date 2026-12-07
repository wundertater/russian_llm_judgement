"""Export analytical fields from the local review CSV (Python 3.10+)."""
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
    return letter.upper().translate(str.maketrans({'А':'A', 'В':'B'}))

def export(source, output):
    rows = []
    with source.open(encoding='utf-8', newline='') as stream:
        for r in csv.DictReader(stream):
            raw = json.loads(r['response_text_json']) or ''
            clean = ''.join(c for c in raw if unicodedata.category(c) != 'Cf').strip()
            eligible = r['status'] not in {'refusal','truncated','technical_error'}
            lead = LEADING.match(clean) if eligible else None
            first = normalize(lead[1]) if lead else ''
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
    output.write_bytes(gzip.compress(s.getvalue().encode('utf-8'), mtime=0))

if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('source',type=Path)
    cli.add_argument('output',type=Path)
    args = cli.parse_args()
    export(args.source,args.output)

