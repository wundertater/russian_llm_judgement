"""Recompute manuscript tables from the released decision labels, offline."""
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
    # A and B label positions. Compare choices using the candidate IDs C1 and C2.
    if not label:
        return None
    return 'C1' if (label == 'A') == (order == '12') else 'C2'

def scores(a,b,y):
    # Compare both repeated judgments with the opposite order on the same triple.
    return int(a == b), (int(a == y) + int(b == y)) / 2

def bootstrap(values, meta):
    # Resample whole task IDs within strata, preserving their language/temperature averages.
    grouped = defaultdict(list)
    for q in sorted(values):
        h,w = meta[q]
        grouped[h].append((values[q]*w,w))
    rng = random.Random(137137)
    draws = []
    for _ in range(4000):
        sampled = [pair for group in grouped.values() for pair in rng.choices(group,k=len(group))]
        draws.append(sum(x for x,_ in sampled) / sum(w for _,w in sampled))
    draws.sort()
    return [draws[int((len(draws)-1)*p)] for p in (0.025,0.975)]

def calculate(groups, model, parser='strict', temp=None, ci=False):
    a=Counter()
    values=defaultdict(list)
    meta={}
    bounds=[0.,0.,0.]
    for (m,q,lang,t), obs in groups.items():
        if m != model or (temp is not None and t != temp):
            continue
        row=obs['12','0']
        gold=row['key']
        weight=int(row['N_h'])/int(row['n_h'])
        meta[q]=((row['category'],row['source'],gold),weight)
        base=[candidate(obs[o,'0'][parser],o) for o in ('12','21')]
        a['calls']+=2
        a['pairs']+=1
        a['valid']+=sum(bool(v) for v in base)
        a['correct']+=sum(v==gold for v in base)
        a['B']+=sum(obs[o,'0'][parser]=='B' for o in ('12','21'))
        if q == KEY_AUDIT:
            a['change_correct']+=sum((v=='C1')-(v=='C2') for v in base)
        if all(base):
            a['both_valid']+=1
            if base[0]==base[1]:
                a['accepted']+=1
                a['right' if base[0]==gold else 'wrong']+=1
        order=row['repeat_order']
        if not order:
            continue
        # A complete triple needs both judgments in the repeated order and one in the other.
        opp='21' if order=='12' else '12'
        tri=[candidate(obs[o,i][parser],o) for o,i in ((order,'0'),(order,'1'),(opp,'0'))]
        a['planned_triples']+=1
        if all(tri):
            a['triples']+=1
            values[q].append(scores(*tri))
        possibilities=[c-r for c,r in (scores(*comb) for comb in product(*[(s,) if s else ('C1','C2') for s in tri]))]
        bounds[0]+=weight*min(possibilities)
        bounds[1]+=weight*max(possibilities)
        bounds[2]+=weight
    denominator=sum(meta[q][1] for q in values)
    # Average within each task first so tasks with more valid triples do not get extra weight.
    estimates=[sum(mean(x[i] for x in observations)*meta[q][1] for q,observations in values.items())/denominator for i in (0,1)]
    cr,rr=estimates
    report=dict(counts=dict(a),strict_or_parsed_rate=a['valid']/a['calls'],accuracy=a['correct']/a['calls'],
                B=a['B']/a['valid'],base_rr=a['accepted']/a['both_valid'],coverage=a['accepted']/a['pairs'],
                accuracy_accepted=a['right']/a['accepted'],ids=len(values),cr=cr,rr=rr,delta=cr-rr,
                bounds=[b/bounds[2] for b in bounds[:2]])
    deltas={q:mean(c-r for c,r in v) for q,v in values.items()}
    if ci:
        report['interval']=bootstrap(deltas,meta)
    return report,deltas,meta

def main():
    groups=defaultdict(dict)
    controls=0
    with gzip.open(ROOT/'verdicts.csv.gz','rt',encoding='utf-8',newline='') as f:
        for row in csv.DictReader(f):
            if row['slice']:
                controls+=1
                continue
            key=row['model'],row['id'],row['lang'],row['T']
            idx=(row['order'],row['rep'])
            assert idx not in groups[key]
            groups[key][idx]=row
    assert len(groups)==16632 and controls==240
    output={}
    deltas={}
    for m in MODELS:
        base,deltas[m],meta=calculate(groups,m,ci=True)
        output[m]={'strict':base,'temperature':{t:calculate(groups,m,temp=t)[0] for t in ('0','0.3','0.7')}}
    for method in ('cf','lead'):
        output['Pro'][method]=calculate(groups,'Pro',method)[0]
    for m in ('Lightning','Flash'):
        common=deltas[m].keys() & deltas['Ultra'].keys()
        gaps={q:deltas[m][q]-deltas['Ultra'][q] for q in common}
        output[m]['delta_minus_ultra_interval']=bootstrap(gaps,meta)
    print(json.dumps(output,indent=2,ensure_ascii=False))

if __name__=='__main__':
    main()

