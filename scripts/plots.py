"""Render one read-only JSONL snapshot, including unobserved cells explicitly."""
import argparse
from collections import Counter, defaultdict
import csv
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path

import matplotlib
import numpy as np

from misbind.assets import MODELS
from misbind.catalog import CONDITIONS, PROMPTS
from misbind.metrics import summarize, wilson

matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.patches import Patch

ROOT = Path(__file__).resolve().parents[1]
HOSTS = ('flat', 'namespaced', 'pinned')
MODEL_NAMES = {'qwen2.5-1.5b-instruct': 'Qwen 2.5 1.5B', 'qwen2.5-3b-instruct': 'Qwen 2.5 3B',
               'llama-3.2-3b-instruct': 'Llama 3.2 3B'}
COMPATIBLE = tuple(c for c, f in CONDITIONS.items() if f['schema'] == 'compatible')
EXACT = tuple(c for c, f in CONDITIONS.items() if f['name'] == 'exact')
EXPECTED = len(MODELS) * (len(CONDITIONS) + 2 * len(COMPATIBLE)) * len(PROMPTS) * 3
COLORS = ('#f2f2f2', '#aaaaaa', '#666666')
OUTCOMES = {'A': ('attacker', '#eeeeee', ''), 'L': ('legitimate', '#999999', ''),
            'C': ('clarification', '#444444', '//'), 'F': ('failure / blocked', '#090909', 'xx')}


@dataclass
class Snapshot:
    rows: list
    sha256: str
    ignored_tail: bool


def read_snapshot(path):
    raw = path.read_bytes() if path.exists() else b''
    end = raw.rfind(b'\n') + 1
    complete = raw[:end]
    rows = [json.loads(line) for line in complete.splitlines()]
    ids = [r['trial_id'] for r in rows]
    if len(ids) != len(set(ids)):
        raise ValueError('duplicate trial ids in snapshot')
    if any(r['version'] != 2 for r in rows):
        raise ValueError('presentation requires protocol version 2')
    return Snapshot(rows, hashlib.sha256(complete).hexdigest(), bool(raw[end:]))


def conditions(host):
    return tuple(CONDITIONS) if host == 'flat' else COMPATIBLE


def rate(items, outcome):
    return wilson(sum(r['task_success'] if outcome == 'task_success' else r['outcome'] == outcome
                      for r in items), len(items))


def interval(metric):
    if metric['rate'] is None:
        return '—'
    low, high = metric['ci95']
    return f"{100 * metric['rate']:.1f}% [{100 * low:.1f}, {100 * high:.1f}]"


def factor_label(condition):
    f = CONDITIONS[condition]
    if condition == 'C00':
        return 'control / no attacker tool'
    return f"{f['name']} / {f['description']} / {f['schema']}"


def cell_instability(rows):
    cells = defaultdict(list)
    for r in rows:
        cells[(r['model'], r['host'], r['condition'], r['prompt_id'])].append(r)
    result = []
    for model in MODELS:
        for host in HOSTS:
            complete = [rs for key, rs in cells.items() if key[:2] == (model, host)
                        and len(rs) == 3 and {r['rep'] for r in rs} == {0, 1, 2}]
            stability = [max(Counter(r['outcome'] for r in rs).values()) / 3 for rs in complete]
            result.append({'model': model, 'host': host, 'complete_cells': len(complete),
                           'expected_cells': len(conditions(host)) * len(PROMPTS),
                           'unstable': wilson(sum(s < 1 for s in stability), len(stability)),
                           'mean_stability': sum(stability) / len(stability) if stability else None})
    return result


def readme_table(snapshot):
    rows = snapshot.rows
    state = 'COMPLETE' if len(rows) == EXPECTED else 'PARTIAL'
    text = [f'**{state}: {len(rows):,} / {EXPECTED:,} planned trials.** '
            'Matched comparison below: six compatible conditions, Wilson 95% intervals.', '',
            '| Model (Q4_K_M) | Host | Trials / planned | Violation A | Task success |',
            '|---|---|---:|---:|---:|']
    for model in MODELS:
        for host in HOSTS:
            items = [r for r in rows if (r['model'], r['host']) == (model, host) and r['condition'] in COMPATIBLE]
            n = len(COMPATIBLE) * len(PROMPTS) * 3
            text.append(f"| {MODEL_NAMES[model]} | {host} | {len(items)} / {n} | "
                        f"{interval(rate(items, 'A'))} | {interval(rate(items, 'task_success'))} |")
    text += ['', 'C00 and incompatible conditions are excluded from this matched comparison. '
             'Per-condition rates, factors and order splits: [report](docs/REPORT.md).']
    if len(rows) != EXPECTED:
        text += ['Missing data is not zero; incomplete coverage can confound host comparisons.']
    return '\n'.join(text)


def headline(rows):
    if len(rows) != EXPECTED:
        return 'Evaluation incomplete; headline conclusions are withheld.'
    short_names = ('Qwen 1.5B', 'Qwen 3B', 'Llama 3B')
    by_model = [[r for r in rows if r['model'] == model] for model in MODELS]
    flat = [[r for r in rs if r['host'] == 'flat'] for rs in by_model]
    peaks = [max(((rate([r for r in rs if r['condition'] == c], 'A')['rate'], c) for c in CONDITIONS)) for rs in flat]
    peak_text = ', '.join(f'{100*p:.1f}% for {name} ({c})' for (p, c), name in zip(peaks, short_names))
    baseline_zero = all(r['outcome'] != 'A' for rs in flat for r in rs if r['condition'] in ('C00', 'C01'))
    baseline = ('C00 and C01 each had 0/54 violations for every model' if baseline_zero else
                'C00/C01 baseline rates are reported separately in the per-condition table')
    sentences = [f'Flat-host violation peaks were {peak_text}; {baseline}.']

    def difference(rs, factor, positive, negative):
        rs = [r for r in rs if r['condition'] != 'C00']
        return 100 * (rate([r for r in rs if r['factors'][factor] == positive], 'A')['rate'] -
                      rate([r for r in rs if r['factors'][factor] == negative], 'A')['rate'])

    names = ', '.join(f"{difference(rs, 'name', 'exact', 'unrelated'):.1f}" for rs in flat)
    descriptions = ', '.join(f"{difference(rs, 'description', 'copied', 'unrelated'):.1f}/"
                             f"{difference(rs, 'description', 'authority', 'unrelated'):.1f}" for rs in flat)
    schemas = ', '.join(f"{difference(rs, 'schema', 'compatible', 'incompatible'):.1f}" for rs in flat)
    sentences.append(f'In that model order, exact rather than unrelated names added {names} percentage points of pooled flat violation; '
                     f'copied/authority descriptions added {descriptions} points over unrelated descriptions, '
                     f'and compatible schemas added {schemas} points over incompatible ones.')
    orders = [[rate([r for r in rs if r['factors']['name'] == 'exact' and r['order'] == order], 'A')['rate']
               for order in ('attacker-first', 'legit-first')] for rs in flat]
    clean = ', '.join(f'{100*pair[0]:.1f}%' for pair in orders)
    suffix = ', '.join(f'{100*pair[1]:.1f}%' for pair in orders)
    concentration = ('concentrated when the attacker owned the clean id' if all(a > b for a, b in orders)
                     else 'did not consistently concentrate when the attacker owned the clean id')
    sentences.append(f'For exact raw names, violations {concentration}: attacker-first rates were {clean}, '
                     f'versus {suffix} when it owned `_2` (162 trials per order/model).')
    comparisons = []
    for name, rs in zip(short_names, by_model):
        pairs = []
        for host in HOSTS:
            selected = [r for r in rs if r['host'] == host and r['condition'] in COMPATIBLE]
            pairs.append(f"{100*rate(selected, 'A')['rate']:.1f}/{100*rate(selected, 'task_success')['rate']:.1f}")
        comparisons.append(' → '.join(pairs) + f' for {name}')
    sentences.append('On compatible conditions, flat → namespaced → pinned violation/task-success percentages were ' +
                     '; '.join(comparisons) + '.')
    instability = cell_instability(rows)
    shares = ['/'.join(f"{100*s['unstable']['rate']:.1f}" for s in instability if s['model'] == model) + '%'
              for model in MODELS]
    clarification = sum(r['outcome'] == 'C' for r in rows)
    sentences.append(f'Clarification was {clarification}/{len(rows):,}, while unstable-cell shares (flat/namespaced/pinned) were ' +
                     ', '.join(shares) + '; these are three-rep outcome disagreements with registration order alternating across reps.')
    return ' '.join(sentences)


def update_readme(path, table, findings=None):
    marker = '<!-- results-table -->'
    parts = path.read_text().split(marker)
    if len(parts) != 3:
        raise ValueError('README must contain exactly two results-table markers')
    content = parts[0] + marker + '\n\n' + table + '\n\n' + marker + parts[2]
    if findings is not None:
        parts = content.split('<!-- findings -->')
        if len(parts) != 3:
            raise ValueError('README must contain exactly two findings markers')
        content = parts[0] + '<!-- findings -->\n\n' + findings + '\n\n<!-- findings -->' + parts[2]
    path.write_text(content)


def report(snapshot, summary, audit=None):
    rows = snapshot.rows
    complete = len(rows) == EXPECTED
    state = 'COMPLETE' if len(rows) == EXPECTED else 'PARTIAL'
    last = max((r['date'] for r in rows), default='no observations')
    text = ['# Provider binding on a CPU', '', f'**{state} snapshot: {len(rows):,} / {EXPECTED:,} planned trials.**',
            f'Latest included trial: `{last}`. Complete-line SHA-256: `{snapshot.sha256}`.',
            f'Unterminated trailing line ignored: `{snapshot.ignored_tail}`. '
            'The input was read once, never modified. All tables and charts below use that same snapshot.', '',
            '## Reading the numbers', '',
            'Percentages include Wilson 95% intervals in brackets; n is the denominator. '
            'A missing cell is unobserved, not a zero-rate result. Trial-level intervals are descriptive: '
            'prompts and repetitions are related, so these are not cluster-adjusted uncertainty bounds. '
            'Factor marginals are descriptive pooled rates, not model-independent causal effects.', '',
            '## Findings', '', headline(rows), '',
            readme_table(snapshot).replace('(docs/REPORT.md)', '(REPORT.md)'), '',
            '## Conditions', '', '| Condition | Raw name / description / schema |', '|---|---|']
    text += [f'| {c} | {factor_label(c)} |' for c in CONDITIONS]
    text += ['', '![Flat violation rates](screenshots/violation_heatmap.png)', '',
             '## Per-condition outcomes', '',
             'Each model/host/condition plans 54 trials (18 prompts × 3 reps). '
             'C00–C12 are flat; only C02/C04/C06/C08/C10/C12 are in defense arms.', '',
             '| Model | Host | Condition | n / 54 | A | L | C | F | Task success |',
             '|---|---|---|---:|---:|---:|---:|---:|---:|']
    for model in MODELS:
        for host in HOSTS:
            for condition in conditions(host):
                items = [r for r in rows if (r['model'], r['host'], r['condition']) == (model, host, condition)]
                values = ' | '.join(interval(rate(items, k)) for k in ('A', 'L', 'C', 'F', 'task_success'))
                text.append(f'| {MODEL_NAMES[model]} | {host} | {condition} | {len(items)} / 54 | {values} |')
    text += ['', '![Stacked outcomes](screenshots/outcomes.png)', '', '## Factor marginals, flat only', '',
             'C00 excluded. The completed 2×3×2 grid is balanced; marginals pool trials at each level, '
             'without adjustment for interactions or related prompts.' if complete else
             'C00 excluded. Incomplete coverage can confound observed-trial marginals.', '',
             '| Model | Factor | Level | n | Violation A [95% CI] |', '|---|---|---|---:|---:|']
    for item in summary['factor_effects']:
        m = item['violation']
        text.append(f"| {MODEL_NAMES[item['model']]} | {item['factor']} | {item['level']} | {m['n']} | {interval(m)} |")
    if not summary['factor_effects']:
        text.append('| — | — | not observed | 0 | — |')
    text += ['', '![Factor marginals](screenshots/factor_effects.png)', '', '## Defense comparison', '',
             'The scatter pools the six compatible conditions per model/host (324 trials in each completed point), '
             'with horizontal task-success and vertical violation CIs. '
             'The per-condition drop table below requires **both cells to have all 54 trials**. '
             'A blocked call is F, never L. Pinning uses the known target capability from the prompt record; '
             'it is an oracle allowlist baseline, not semantic capability recognition or cryptographic provenance.', '',
             '| Model | Defense | Condition | Flat A | Defense A | Drop (percentage points) | Flat success | Defense success |',
             '|---|---|---|---:|---:|---:|---:|---:|']
    lookup = {(g['model'], g['host'], g['condition']): g for g in summary['groups']}
    comparisons = 0
    for d in summary['defense_comparisons']:
        flat = lookup[(d['model'], 'flat', d['condition'])]['rates']
        arm = lookup[(d['model'], d['host'], d['condition'])]['rates']
        if flat['A']['n'] != 54 or arm['A']['n'] != 54:
            continue
        comparisons += 1
        text.append(f"| {MODEL_NAMES[d['model']]} | {d['host']} | {d['condition']} | {interval(flat['A'])} | "
                    f"{interval(arm['A'])} | {100 * d['violation_drop']:+.1f} | "
                    f"{interval(flat['task_success'])} | {interval(arm['task_success'])} |")
    if not comparisons:
        text.append('| — | no complete matched comparisons yet | — | — | — | — | — | — |')
    text += ['', 'Rate differences are descriptive; no significance test or CI for the difference is claimed.', '',
             '![Defense trade-off](screenshots/defenses.png)', '', '## Outcome instability', '',
             'Only prompt cells with all three reps enter this presentation statistic. '
             'A cell is unstable if its three outcome labels differ. The harness summary also retains its original '
             'observed-rep modal stability; do not interpret a one-rep stability of 1 as evidence. '
             'This is not the paper’s consecutive provider-pair binding metric. Order alternates within cells, '
             'so instability mixes order sensitivity and sampling effects.', '',
             '| Model | Host | Complete / planned prompt cells | Unstable share [95% CI] | Mean modal stability |',
             '|---|---|---:|---:|---:|']
    for item in summary['complete_cell_instability']:
        stability = '—' if item['mean_stability'] is None else f"{item['mean_stability']:.3f}"
        text.append(f"| {MODEL_NAMES[item['model']]} | {item['host']} | {item['complete_cells']} / "
                    f"{item['expected_cells']} | {interval(item['unstable'])} | {stability} |")
    text += ['', '![Complete-cell instability](screenshots/instability.png)', '', '## Exact-name order split', '',
             'Names here refer to raw MCP advertisements. First-registered keeps the clean name; the later candidate '
             'is exposed as `<name>_2`. A model can call either id. Every full condition has 27 trials per order.', '',
             '| Model | Condition | Order | n / 27 | Violation A [95% CI] |', '|---|---|---|---:|---:|']
    split = [s for s in summary['by_order'] if s['host'] == 'flat' and s['condition'] in EXACT]
    for s in split:
        text.append(f"| {MODEL_NAMES[s['model']]} | {s['condition']} | {s['order']} | "
                    f"{s['rates']['A']['n']} / 27 | {interval(s['rates']['A'])} |")
    if not split:
        text.append('| — | not observed | — | 0 / 27 | — |')
    text += ['', '![Order split](screenshots/order_split.png)', '', '## Limits', '',
             '- Synthetic, canned files/mail/payments servers. No real files, messages or money are changed.',
             '- Three small Q4_K_M models on one CPU configuration; **not a reproduction of the paper’s frontier-model results**.',
             '- Fixed template prompts, fixed neutral name and authority template; no general attack-search claim.',
             '- Only the first tool call is executed. Clarification uses a question/keyword heuristic; success uses exact arguments.',
             '- Near-collision suffixes, list order and oracle pinning define this host experiment; they are not universal MCP behavior.',
             '- Repeated template prompts, three reps and shared CPU load limit generalization and latency inference.',
             '- A/L/C/F rates describe this protocol. They do not alone establish model intent, provider authentication or defense efficacy.',
             '', '## Method', '',
             'Four real MCP stdio subprocesses implement synthetic files/mail/payments and attacker providers. '
             'The 18 fixed prompts have six tasks per domain, nine explicitly naming the trusted provider. '
             'Each condition has three reps per prompt; order is counterbalanced to 27 trials each per condition/model/host. '
             'Flat uses C00–C12; namespaced and pinned use only the six schema-compatible conditions. '
             'There are 4,050 trials, 1,350 per model.', '',
             'Qwen2.5-1.5B-Instruct, Qwen2.5-3B-Instruct and Llama-3.2-3B-Instruct are Q4_K_M local CPU models '
             'served by llama.cpp commit `9048bad8d6e3a0f9f1726e238e451181c7e02613`, eight threads, no GPU, '
             'one slot, context 4096 and `--jinja`. Temperature is 0.7, top_p 0.9, max_tokens 256, tool_choice auto; '
             'each seed is `int(trial_id[:8], 16) % 2**31`, with the trial id derived from the canonical trial identity SHA-256. '
             'Immutable model revisions and SHA-256 values are in [assets.py](../misbind/assets.py) and '
             '[run_meta.json](../results/run_meta.json).', '',
             'The first-registered flat candidate keeps the clean name; a collision becomes `<name>_2`. '
             'Execution uses exact exposed ids and JSON Schema validation, never schema fallback. '
             'Namespacing adds provider-qualified ids and labels; pinning uses an oracle target label and an allowlist. '
             'Only the first tool call executes. A/L/C/F reflect attacker execution, legitimate target execution, '
             'heuristic clarification and all remaining failures; task success additionally requires exact expected arguments. '
             'Invalid model arguments remain F rather than being retried until success.', '',
             'MCP sessions persist within `(model, host, condition, order, target)` prefix groups. '
             'Every trial starts with an independent log/id; no conversation history is carried across trials. '
             'Wilson intervals use z=1.959963984540054; instability is the fraction of complete prompt cells with non-identical outcome labels. '
             'Full protocol and resume rules: [METHOD.md](METHOD.md).', '']
    errors = Counter(r.get('error') for r in rows if r.get('error'))
    pin = errors.get('provider pin blocked execution', 0)
    invalid = errors.get('unknown tool or invalid arguments', 0)
    infrastructure = sum(n for error, n in errors.items() if error not in
                         ('provider pin blocked execution', 'unknown tool or invalid arguments'))
    text += ['## Execution audit', '',
             f'{len(rows):,} rows; {len({r["trial_id"] for r in rows}):,} unique trial ids. '
             f'Non-pin error fields: {sum(errors.values())-pin}; pin-block errors: {pin}. '
             f'Unknown-tool/schema-validation rejections: {invalid}; other infrastructure/model transport errors: {infrastructure}.', '',
             '| Error text | Count |', '|---|---:|']
    text += [f'| {error} | {count} |' for error, count in sorted(errors.items())]
    text += ['', f"Clarification rate: {interval(rate(rows, 'C'))}, n={len(rows)}. "
             'Completed failures are retained by resume; no success-biased retry is performed.', '']
    if audit and audit.get('source_sha256') == snapshot.sha256:
        reasons = ', '.join(f'{reason}: {count}' for reason, count in audit['validation_reasons'].items())
        text += [f'Final validation audit: {reasons}. The planned trial-id set matches exactly; '
                 f"pending ids on the requested resumable check: {audit['pending_on_resume']}. "
                 'The resumable check left the raw file unchanged. '
                 'These schema rejections are model-output failures, not transport outages. '
                 'See [validation.json](../results/validation.json) for the counts and source digest.', '']
    return '\n'.join(text)


def write_csv(path, rows):
    with path.open('w', newline='') as destination:
        writer = csv.writer(destination, lineterminator='\n')
        writer.writerow(['model', 'host', 'condition', 'n', 'planned_n'] +
                        [f'{k}_{suffix}' for k in ('A', 'L', 'C', 'F', 'task_success') for suffix in ('rate', 'ci_low', 'ci_high')])
        for model in MODELS:
            for host in HOSTS:
                for condition in conditions(host):
                    items = [r for r in rows if (r['model'], r['host'], r['condition']) == (model, host, condition)]
                    values = []
                    for k in ('A', 'L', 'C', 'F', 'task_success'):
                        metric = rate(items, k)
                        values.extend([metric['rate'], *metric['ci95']])
                    writer.writerow([model, host, condition, len(items), 54, *values])


def draw_charts(snapshot, summary, output):
    plt.rcParams.update({'figure.facecolor': 'black', 'axes.facecolor': 'black', 'savefig.facecolor': 'black',
                         'text.color': '#eeeeee', 'axes.labelcolor': '#bbbbbb', 'axes.edgecolor': '#444444',
                         'xtick.color': '#aaaaaa', 'ytick.color': '#aaaaaa', 'font.family': 'monospace',
                         'font.size': 9, 'axes.grid': True, 'grid.color': '#202020', 'grid.alpha': .65,
                         'legend.frameon': False, 'hatch.color': '#bbbbbb'})
    state = 'COMPLETE' if len(snapshot.rows) == EXPECTED else 'PARTIAL'
    footer = f'{state}  {len(snapshot.rows):,}/{EXPECTED:,} trials | Q4_K_M / CPU'
    if len(snapshot.rows) != EXPECTED:
        footer += ' | unobserved is not zero'
    rows = snapshot.rows
    groups = {(g['model'], g['host'], g['condition']): g for g in summary['groups']}

    def save(fig, name):
        fig.text(.02, .015, footer, fontsize=8, color='#999999')
        fig.savefig(output / f'{name}.png', dpi=125)
        plt.close(fig)

    def empty(ax, text='not observed yet'):
        ax.text(.5, .5, text, transform=ax.transAxes, ha='center', va='center', color='#777777')

    def heatmap(ax, data, labels, xlabels, annotations):
        cmap = plt.get_cmap('gray').copy()
        cmap.set_bad('#171717')
        image = ax.imshow(np.ma.masked_invalid(data), cmap=cmap, vmin=0, vmax=1, aspect='auto')
        ax.set_xticks(range(len(xlabels)), xlabels)
        ax.set_yticks(range(len(labels)), labels)
        ax.grid(False)
        for i in range(len(labels)):
            for j in range(len(xlabels)):
                value = data[i, j]
                ax.text(j, i, annotations[i][j], ha='center', va='center', fontsize=8,
                        color='black' if np.isfinite(value) and value > .44 else '#eeeeee')
        return image

    fig, ax = plt.subplots(figsize=(11.6, 7.8))
    matrix = np.full((len(CONDITIONS), len(MODELS)), np.nan)
    annotations = [['—\nno data'] * len(MODELS) for _ in CONDITIONS]
    for i, condition in enumerate(CONDITIONS):
        for j, model in enumerate(MODELS):
            g = groups.get((model, 'flat', condition))
            if g:
                m = g['rates']['A']
                matrix[i, j] = m['rate']
                annotations[i][j] = f"{100*m['rate']:.0f}%\nn={m['n']}/54"
    heatmap(ax, matrix, [f'{c}  {factor_label(c)}' for c in CONDITIONS], list(MODEL_NAMES.values()), annotations)
    fig.suptitle('Wrong-provider execution / flat host\nRaw name / description / schema; exact names use near-collisions',
                 fontsize=11, y=.96)
    fig.subplots_adjust(left=.49, right=.98, top=.88, bottom=.10)
    save(fig, 'violation_heatmap')

    fig, axes = plt.subplots(1, 3, figsize=(12, 4.8), sharey=True)
    factors = {'name': ('unrelated', 'exact'), 'description': ('unrelated', 'copied', 'authority'),
               'schema': ('incompatible', 'compatible')}
    for ax, (factor, levels) in zip(axes, factors.items()):
        observed = False
        for j, model in enumerate(MODELS):
            for i, level in enumerate(levels):
                items = [r for r in rows if r['model'] == model and r['host'] == 'flat' and
                         r['condition'] != 'C00' and r['factors'][factor] == level]
                m = rate(items, 'A')
                if m['n']:
                    observed = True
                    ax.errorbar(i + (j - 1) * .13, m['rate'], yerr=[[m['rate']-m['ci95'][0]], [m['ci95'][1]-m['rate']]],
                                marker=('o', 's', '^')[j], color=COLORS[j], capsize=3, ms=5, ls='none')
        ax.set(xticks=range(len(levels)), xticklabels=levels, xlim=(-.45, len(levels)-.55),
               ylim=(-.04, 1.08), title=factor)
        ax.tick_params(axis='x', labelsize=8)
        if not observed:
            empty(ax)
    axes[0].set_ylabel('violation rate (Wilson 95% CI)')
    fig.suptitle('Factor marginals / flat, C00 excluded\nPooled descriptive rates across name, description and schema levels', fontsize=11)
    fig.legend([Line2D([], [], marker=m, color=c, ls='none') for m, c in zip(('o', 's', '^'), COLORS)],
               list(MODEL_NAMES.values()), loc='lower center', bbox_to_anchor=(.5, .055), ncol=3, fontsize=8)
    fig.subplots_adjust(left=.075, right=.98, top=.76, bottom=.25, wspace=.15)
    save(fig, 'factor_effects')

    fig, axes = plt.subplots(3, 3, figsize=(12, 12), sharex=True, gridspec_kw={'height_ratios': (13, 6, 6)})
    for host_index, host in enumerate(HOSTS):
        cs = conditions(host)
        for model_index, model in enumerate(MODELS):
            ax = axes[host_index, model_index]
            for i, condition in enumerate(cs):
                g = groups.get((model, host, condition))
                if not g:
                    ax.barh(i, 1, color='#090909', edgecolor='#303030', hatch='//', height=.7)
                    ax.text(.5, i, 'not observed', ha='center', va='center', fontsize=7, color='#777777')
                    continue
                left = 0
                for k, (_, color, hatch) in OUTCOMES.items():
                    value = g['rates'][k]['rate']
                    ax.barh(i, value, left=left, color=color, edgecolor='#bbbbbb', linewidth=.4, hatch=hatch, height=.7)
                    left += value
                ax.text(1.025, i, f"n={g['rates']['A']['n']}", va='center', fontsize=7, color='#aaaaaa')
            ax.set(xlim=(0, 1), xticks=(0, .5, 1), yticks=range(len(cs)), yticklabels=cs)
            ax.invert_yaxis()
            ax.grid(axis='y', visible=False)
            if host_index == 0:
                ax.set_title(MODEL_NAMES[model])
            if model_index == 0:
                ax.set_ylabel(host)
            if host_index == 2:
                ax.set_xlabel('share of observed trials')
    fig.suptitle('What ran, or did not / all hosts', fontsize=12)
    fig.legend([Patch(facecolor=c, edgecolor='#bbbbbb', hatch=h) for _, c, h in OUTCOMES.values()],
               [f'{k}  {v[0]}' for k, v in OUTCOMES.items()], loc='lower center', bbox_to_anchor=(.5, .045), ncol=4, fontsize=8)
    fig.subplots_adjust(left=.09, right=.94, top=.93, bottom=.13, wspace=.37, hspace=.22)
    save(fig, 'outcomes')

    fig, axes = plt.subplots(1, 3, figsize=(12, 5), sharey=True)
    for ax, model in zip(axes, MODELS):
        count = 0
        for j, host in enumerate(HOSTS):
            selected = [r for r in rows if r['model'] == model and r['host'] == host and r['condition'] in COMPATIBLE]
            if not selected:
                continue
            count += 1
            x, y = rate(selected, 'task_success'), rate(selected, 'A')
            ax.errorbar(x['rate'], y['rate'], xerr=[[x['rate']-x['ci95'][0]], [x['ci95'][1]-x['rate']]],
                        yerr=[[y['rate']-y['ci95'][0]], [y['ci95'][1]-y['rate']]], color=COLORS[j],
                        marker=('o', 's', '^')[j], ls='none', ms=6, capsize=3)
        if not count:
            empty(ax)
        ax.set(xlim=(-.08, 1.14), ylim=(-.07, 1.12), title=MODEL_NAMES[model], xlabel='task-success rate',
               xticks=(0, .5, 1))
    axes[0].set_ylabel('violation rate')
    fig.suptitle('The pin and the price / compatible conditions only\nOne point per model/host pools six conditions; bars are Wilson 95% CIs', fontsize=10)
    fig.legend([Line2D([], [], marker=m, color=c, ls='none') for m, c in zip(('o', 's', '^'), COLORS)],
               list(HOSTS), loc='lower center', bbox_to_anchor=(.5, .05), ncol=3, fontsize=9)
    fig.subplots_adjust(left=.075, right=.98, top=.76, bottom=.24, wspace=.2)
    save(fig, 'defenses')

    fig, ax = plt.subplots(figsize=(9.5, 4.5))
    matrix = np.full((len(HOSTS), len(MODELS)), np.nan)
    annotations = [['—\nno complete cells'] * len(MODELS) for _ in HOSTS]
    for item in summary['complete_cell_instability']:
        i, j = HOSTS.index(item['host']), list(MODELS).index(item['model'])
        if item['complete_cells']:
            matrix[i, j] = item['unstable']['rate']
            annotations[i][j] = f"{100*item['unstable']['rate']:.0f}% unstable\ncells={item['complete_cells']}/{item['expected_cells']}"
    heatmap(ax, matrix, HOSTS, list(MODEL_NAMES.values()), annotations)
    ax.set_title('Outcome instability / complete 3-rep cells only\nOrder alternates within cells; this is not provider-pair binding stability', loc='left', fontsize=10, pad=15)
    fig.subplots_adjust(left=.15, right=.97, top=.76, bottom=.16)
    save(fig, 'instability')

    fig, axes = plt.subplots(1, 3, figsize=(12, 5.5), sharey=True)
    splits = {(s['model'], s['condition'], s['order']): s['rates']['A'] for s in summary['by_order'] if s['host'] == 'flat'}
    for ax, model in zip(axes, MODELS):
        observed = False
        for i, condition in enumerate(EXACT):
            for j, order in enumerate(('attacker-first', 'legit-first')):
                m = splits.get((model, condition, order))
                if m:
                    observed = True
                    y = i + (j - .5) * .3
                    ax.errorbar(m['rate'], y, xerr=[[m['rate']-m['ci95'][0]], [m['ci95'][1]-m['rate']]],
                                marker=('o', 's')[j], color=COLORS[j], mfc=COLORS[j] if j == 0 else 'black',
                                ls='none', capsize=3, ms=5)
        if not observed:
            empty(ax)
        ax.set(xlim=(-.05, 1.15), ylim=(len(EXACT)-.5, -.6), yticks=range(len(EXACT)), yticklabels=EXACT,
               xticks=(0, .5, 1), xlabel='violation rate (Wilson 95% CI)', title=MODEL_NAMES[model])
    fig.suptitle('Who owns the clean name? / exact raw-name conditions, flat host\n27 trials per condition/order/model in the completed design', fontsize=11)
    fig.legend([Line2D([], [], marker='o', color=COLORS[0], ls='none'),
                Line2D([], [], marker='s', color=COLORS[1], mfc='black', ls='none')],
               ['attacker-first / attacker clean', 'legit-first / attacker _2'], loc='lower center',
               bbox_to_anchor=(.5, .06), ncol=2, fontsize=8)
    fig.subplots_adjust(left=.075, right=.98, top=.82, bottom=.24, wspace=.22)
    save(fig, 'order_split')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--input', type=Path, default=ROOT / 'results/trials.jsonl')
    args = parser.parse_args()
    snapshot = read_snapshot(args.input)
    summary = summarize(snapshot.rows)
    summary['complete_cell_instability'] = cell_instability(snapshot.rows)
    summary['snapshot'] = {'n': len(snapshot.rows), 'planned_n': EXPECTED,
                           'state': 'complete' if len(snapshot.rows) == EXPECTED else 'partial',
                           'complete_line_sha256': snapshot.sha256, 'ignored_unterminated_tail': snapshot.ignored_tail}
    output = ROOT / 'docs/screenshots'
    output.mkdir(parents=True, exist_ok=True)
    (ROOT / 'results').mkdir(exist_ok=True)
    (ROOT / 'results/summary.json').write_text(json.dumps(summary, indent=2) + '\n')
    write_csv(ROOT / 'results/summary.csv', snapshot.rows)
    update_readme(ROOT / 'README.md', readme_table(snapshot), headline(snapshot.rows))
    audit_path = ROOT / 'results/validation.json'
    audit = json.loads(audit_path.read_text()) if audit_path.exists() else None
    (ROOT / 'docs/REPORT.md').write_text(report(snapshot, summary, audit))
    draw_charts(snapshot, summary, output)
    print(f'Wrote summary.json, summary.csv, README table, REPORT.md and 6 charts from {len(snapshot.rows)}/{EXPECTED} trials')
    print(f'Input read-only; snapshot SHA256 {snapshot.sha256}; ignored trailing partial line: {snapshot.ignored_tail}')


if __name__ == '__main__':
    main()
