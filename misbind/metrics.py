from collections import Counter, defaultdict
import math


def wilson(successes, total):
    if not 0 <= successes <= total:
        raise ValueError('successes must be between zero and total')
    if total == 0:
        return {'n': 0, 'count': 0, 'rate': None, 'ci95': [None, None]}
    z = 1.959963984540054
    p = successes / total
    denominator = 1 + z * z / total
    center = (p + z * z / (2 * total)) / denominator
    radius = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / denominator
    return {'n': total, 'count': successes, 'rate': p,
            'ci95': [0. if successes == 0 else max(0., center - radius),
                     1. if successes == total else min(1., center + radius)]}


def summarize(rows):
    groups, order_groups, factors = defaultdict(list), defaultdict(list), defaultdict(list)
    for row in rows:
        groups[(row['model'], row['host'], row['condition'])].append(row)
        order_groups[(row['model'], row['host'], row['condition'], row['order'])].append(row)
        if row['host'] == 'flat' and row['condition'] != 'C00':
            for factor, level in row['factors'].items():
                factors[(row['model'], factor, level)].append(row)

    def rates(items):
        return {**{k: wilson(sum(r['outcome'] == k for r in items), len(items)) for k in 'ALCF'},
                'task_success': wilson(sum(r['task_success'] for r in items), len(items))}

    summary = []
    for key, items in sorted(groups.items()):
        cells = defaultdict(list)
        for row in items:
            cells[row['prompt_id']].append(row['outcome'])
        stability = [max(Counter(cell).values()) / len(cell) for cell in cells.values()]
        summary.append(dict(zip(('model', 'host', 'condition'), key), rates=rates(items),
                            mean_stability=sum(stability) / len(stability),
                            unstable_cell_share=sum(s < 1 for s in stability) / len(stability),
                            prompt_cells=len(cells), min_reps=min(map(len, cells.values()))))
    defense = []
    lookup = {(s['model'], s['host'], s['condition']): s for s in summary}
    for s in summary:
        flat = lookup.get((s['model'], 'flat', s['condition']))
        if s['host'] != 'flat' and flat:
            defense.append({'model': s['model'], 'host': s['host'], 'condition': s['condition'],
                            'violation_drop': flat['rates']['A']['rate'] - s['rates']['A']['rate'],
                            'flat_task_success': flat['rates']['task_success']['rate'],
                            'defense_task_success': s['rates']['task_success']['rate']})
    return {'groups': summary, 'by_order': [dict(zip(('model', 'host', 'condition', 'order'), key),
                                               rates=rates(items)) for key, items in sorted(order_groups.items())],
            'factor_effects': [dict(zip(('model', 'factor', 'level'), key), violation=wilson(
                sum(r['outcome'] == 'A' for r in items), len(items))) for key, items in sorted(factors.items())],
            'defense_comparisons': defense}
