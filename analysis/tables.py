"""Воспроизводит таблицы исследования по сохранённым вердиктам без обращения к моделям.

Входной файл verdicts.csv.gz содержит оба порядка, повторные и контрольные вызовы.
Программа выводит JSON с оценками и интервалами для сравнения с results.json.
"""

import csv
import gzip
import json
import random
from collections import Counter, defaultdict
from itertools import product
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).resolve().parent
MODELS = ('Ultra','Lightning','Flash','Pro')
KEY_AUDIT = 'mmlu-business_ethics-086'

def candidate(label, order):
    """Преобразует букву позиции A или B в постоянный идентификатор ответа C1 или C2.

    Например, B в порядке 12 и A в порядке 21 означают один и тот же вариант C2.
    """
    if not label:
        return None
    return 'C1' if (label == 'A') == (order == '12') else 'C2'

def scores(a,b,y):
    """Возвращает согласие при повторе (CR) и после перестановки (RR).

    a и b — выборы в одинаковом порядке, y — выбор после перестановки. Все три
    значения уже приведены к C1 или C2. Если с y совпал один выбор, RR равен 0,5.
    """
    return int(a == b), (int(a == y) + int(b == y)) / 2

def bootstrap(values, meta):
    """Строит 95%-й бутстрэп-интервал по 4 000 повторным выборкам заданий внутри страт."""
    # В выборку попадает целое задание с уже объединёнными языками и температурами.
    grouped = defaultdict(list)
    for q in sorted(values):
        h,w = meta[q]
        grouped[h].append((values[q]*w,w))
    rng = random.Random(137137)
    # Фиксированное начальное значение позволяет воспроизвести интервалы при повторном запуске.
    draws = []
    for _ in range(4000):
        sampled = [pair for group in grouped.values() for pair in rng.choices(group,k=len(group))]
        draws.append(sum(x for x,_ in sampled) / sum(w for _,w in sampled))
    draws.sort()
    return [draws[int((len(draws)-1)*p)] for p in (0.025,0.975)]

def calculate(groups, model, parser='strict', temp=None, ci=False):
    """Вычисляет показатели выбранной модели по всем температурам или по одной из них.

    Параметр parser выбирает правило извлечения метки. При ci=True рассчитывается
    интервал разности CR и RR. По каждому заданию также сохраняется его вклад в разность.
    """
    a=Counter()
    values=defaultdict(list)
    meta={}
    bounds=[0.,0.,0.]
    for (m,q,lang,t), obs in groups.items():
        if m != model or (temp is not None and t != temp):
            continue
        row=obs['12','0']
        gold=row['key']
        # Вес учитывает, что в разных стратах для повтора отобраны разные доли заданий.
        weight=int(row['N_h'])/int(row['n_h'])
        meta[q]=((row['category'],row['source'],gold),weight)
        # В точность входят оба исходных порядка. Дополнительный повтор нужен для оценки согласия.
        base=[candidate(obs[o,'0'][parser],o) for o in ('12','21')]
        a['calls']+=2
        a['pairs']+=1
        a['valid']+=sum(bool(v) for v in base)
        a['correct']+=sum(v==gold for v in base)
        a['B']+=sum(obs[o,'0'][parser]=='B' for o in ('12','21'))
        # Отдельно оцениваем, как повлияла бы смена ключа спорного задания с C2 на C1.
        if q == KEY_AUDIT:
            a['change_correct']+=sum((v=='C1')-(v=='C2') for v in base)
        # Пара принимается, если оба ответа распознаны и указывают на одного кандидата.
        if all(base):
            a['both_valid']+=1
            if base[0]==base[1]:
                a['accepted']+=1
                a['right' if base[0]==gold else 'wrong']+=1
        order=row['repeat_order']
        if not order:
            continue
        # В тройке два ответа получены в повторяемом порядке и один в противоположном.
        opp='21' if order=='12' else '12'
        tri=[candidate(obs[o,i][parser],o) for o,i in ((order,'0'),(order,'1'),(opp,'0'))]
        a['planned_triples']+=1
        if all(tri):
            a['triples']+=1
            values[q].append(scores(*tri))
        # Для пропусков перебираем возможные ответы C1 и C2. Крайние значения дают границы разрыва.
        possibilities=[c-r for c,r in (scores(*comb) for comb in product(*[(s,) if s else ('C1','C2') for s in tri]))]
        bounds[0]+=weight*min(possibilities)
        bounds[1]+=weight*max(possibilities)
        bounds[2]+=weight
    denominator=sum(meta[q][1] for q in values)
    # Усредняем внутри задания до взвешивания, чтобы число полных троек не увеличивало его вес.
    estimates=[sum(mean(x[i] for x in observations)*meta[q][1] for q,observations in values.items())/denominator for i in (0,1)]
    cr,rr=estimates
    # Для базового RR учитываются пары с двумя метками, для охвата — все плановые пары.
    report=dict(counts=dict(a),strict_or_parsed_rate=a['valid']/a['calls'],accuracy=a['correct']/a['calls'],
                B=a['B']/a['valid'],base_rr=a['accepted']/a['both_valid'],coverage=a['accepted']/a['pairs'],
                accuracy_accepted=a['right']/a['accepted'],ids=len(values),cr=cr,rr=rr,delta=cr-rr,
                bounds=[b/bounds[2] for b in bounds[:2]])
    deltas={q:mean(c-r for c,r in v) for q,v in values.items()}
    if ci:
        report['interval']=bootstrap(deltas,meta)
    return report,deltas,meta

def main():
    """Группирует вызовы, проверяет полноту основной серии и печатает итоговые таблицы в JSON."""
    groups=defaultdict(dict)
    controls=0
    with gzip.open(ROOT/'verdicts.csv.gz','rt',encoding='utf-8',newline='') as f:
        for row in csv.DictReader(f):
            # Контрольные вызовы проверяют стабильность во времени и в основные оценки не входят.
            if row['slice']:
                controls+=1
                continue
            key=row['model'],row['id'],row['lang'],row['T']
            idx=(row['order'],row['rep'])
            assert idx not in groups[key]
            groups[key][idx]=row
    # 693 задания × 4 модели × 2 языка × 3 температуры дают 16 632 группы.
    assert len(groups)==16632 and controls==240
    output={}
    deltas={}
    for m in MODELS:
        base,deltas[m],meta=calculate(groups,m,ci=True)
        output[m]={'strict':base,'temperature':{t:calculate(groups,m,temp=t)[0] for t in ('0','0.3','0.7')}}
    # Для Pro дополнительно проверяем влияние удаления символов Cf и извлечения начальной буквы.
    for method in ('cf','lead'):
        output['Pro'][method]=calculate(groups,'Pro',method)[0]
    for m in ('Lightning','Flash'):
        # Разрыв каждой модели сравниваем с Ultra на одних и тех же заданиях.
        common=deltas[m].keys() & deltas['Ultra'].keys()
        gaps={q:deltas[m][q]-deltas['Ultra'][q] for q in common}
        output[m]['delta_minus_ultra_interval']=bootstrap(gaps,meta)
    print(json.dumps(output,indent=2,ensure_ascii=False))

if __name__=='__main__':
    main()

