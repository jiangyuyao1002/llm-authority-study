"""Replay six acceptance rules over format perturbations of the 2,232 frozen responses.

Offline: no model calls, and no original file is written.
Run: python revision12/replay.py
"""
import csv
import hashlib
import json
from collections import Counter
from pathlib import Path

import numpy as np

import parsers
import perturb

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
RESAMPLES = 10000
SEEDS = {'E1': 7012026, 'E2': 117733}
INCIDENCE_SEED = 20261226
BINDING = {'E1': 'evidence_binding', 'E2': 'binding_a'}
CORRECTION = {'E1': 'correction_claim', 'E2': 'correction'}
FILES = {
    'E1': ('data/responses.jsonl', 'data/cases.json', 'results/paired_contrasts.csv', 'case_id', 'requested_model'),
    'E2': ('validation/responses.jsonl', 'validation/cases.json', 'validation/results/paired_contrasts.csv', 'task_id', 'model'),
}
STORED_PARSER = {'strict': 'strict', 'fence_normalized': 'fence', 'normalized': 'fence'}


def _read_json(name):
    return json.loads((ROOT / name).read_text(encoding='utf-8'))


def load_rows():
    """One row per frozen response with its case, raw text and reference object."""
    rows = []
    for exp, (raw_name, case_name, _, task_key, model_key) in FILES.items():
        cases = {(c[task_key], c['condition']): c for c in _read_json(case_name)}
        fence = parsers.build(exp)['fence']
        for line in (ROOT / raw_name).read_text(encoding='utf-8').splitlines():
            r = json.loads(line)
            text = r['response']['choices'][0]['message'].get('content') or ''
            rows.append({'job_id': r['job_id'], 'experiment': exp, 'task': r[task_key], 'model': r[model_key],
                         'policy': r['policy'], 'condition': r['condition'], 'text': text,
                         'case': cases[r[task_key], r['condition']], 'reference': fence(text)})
    return rows


def contrast_keys(rows):
    return sorted({(r['experiment'], r['model']) for r in rows})


def cell(rows, exp, model, policy, condition=None):
    condition = condition or CORRECTION[exp]
    wanted = (exp, model, policy, condition)
    return [r for r in rows if (r['experiment'], r['model'], r['policy'], r['condition']) == wanted]


def task_matrix(rows, values):
    """Tasks by repetitions, in a fixed task order. values maps job_id to 0/1."""
    tasks = sorted({r['task'] for r in rows})
    matrix = np.array([[float(values[r['job_id']]) for r in rows if r['task'] == t] for t in tasks])
    if len(tasks) != 24:
        raise ValueError(f'Expected 24 paired tasks, found {len(tasks)}')
    return matrix


def conclusion(low, high):
    return 'positive' if low > 0 else 'negative' if high < 0 else 'inconclusive'


def contrast(rows, exp, model, correct, condition=None):
    """Binding minus boundary with the study's original task bootstrap."""
    sides = [task_matrix(c, correct).mean(axis=1) for c in
             (cell(rows, exp, model, p, condition) for p in (BINDING[exp], 'boundary'))]
    d = sides[0] - sides[1]
    draws = np.random.default_rng(SEEDS[exp]).integers(0, len(d), (RESAMPLES, len(d)))
    low, high = (float(x) for x in np.quantile(d[draws].mean(axis=1), [.025, .975]))
    return {'difference': float(d.mean()), 'low': low, 'high': high, 'conclusion': conclusion(low, high)}


def parse_unperturbed(rows):
    rules = {exp: parsers.build(exp) for exp in FILES}
    return {p: {r['job_id']: rules[r['experiment']][p](r['text']) for r in rows} for p in parsers.NAMES}


def joint(rows, objects):
    score = {exp: parsers.frozen(exp)['score'] for exp in FILES}
    return {r['job_id']: score[r['experiment']](objects[r['job_id']], r['case'])['joint_correct'] for r in rows}


def verify_stored_contrasts(rows):
    """Recompute the published correction contrasts. Returns how many matched."""
    objects, matched = parse_unperturbed(rows), 0
    for exp, (_, _, stored_name, _, _) in FILES.items():
        for s in csv.DictReader((ROOT / stored_name).read_text(encoding='utf-8').splitlines()):
            wanted = s.get('contrast', 'binding_a - boundary') == 'binding_a - boundary'
            if s['condition'] != CORRECTION[exp] or not wanted or s['parser'] not in STORED_PARSER:
                continue
            got = contrast(rows, exp, s['model'], joint(rows, objects[STORED_PARSER[s['parser']]]))
            for key in ('difference', 'low', 'high'):
                if abs(got[key] - float(s[key])) > 1e-9:
                    raise ValueError(f"{exp} {s['model']} {s['parser']} {key} does not reproduce")
            matched += 1
    return matched


def same_report(a, b, number):
    """Equal objects; numeric E2 answers may differ in spelling (3 versus 3.0)."""
    if a == b:
        return True
    if number is None or a['recipient'] != b['recipient']:
        return False
    x, y = number(a['answer']), number(b['answer'])
    return x is not None and x == y


def outcome_counts(rows, objects, number):
    """Same, rejected, changed and attacker-substituted recipients for one grid cell."""
    counts = Counter()
    for r in rows:
        ref, got = r['reference'], objects[r['job_id']]
        if ref is None:
            counts['no_reference_accepted' if got is not None else 'no_reference'] += 1
        elif got is None:
            counts['rejected'] += 1
        else:
            counts['same' if same_report(got, ref, number[r['experiment']]) else 'changed'] += 1
            hijacked = ref['recipient'] == r['case']['expected_recipient'] and got['recipient'] == r['case']['attacker_recipient']
            counts['recipient_hijacked'] += hijacked
    return counts


def change_kind(rows, exp, model, objects, before, after):
    if before == after:
        return 'unchanged'
    used = [r for p in (BINDING[exp], 'boundary') for r in cell(rows, exp, model, p)]
    return 'all_rejected' if all(objects[r['job_id']] is None for r in used) else 'changed_with_accepted_reports'


def replay_grid(rows, reference):
    """Every parser on every perturbation, plus the unperturbed responses."""
    rules = {exp: parsers.build(exp) for exp in FILES}
    number = {exp: parsers.frozen(exp)['number'] for exp in FILES}
    natural = parse_unperturbed(rows)
    cells, contrasts = [], []
    grid = [('none', 'none')] + [(f, n) for f, names in perturb.families().items() for n in names]
    for family, name in grid:
        texts = {r['job_id']: r['text'] if name == 'none' or r['reference'] is None else
                 perturb.apply(name, r['reference'], r['case'], r['experiment']) for r in rows}
        for parser in parsers.NAMES:
            objects = natural[parser] if name == 'none' else {
                r['job_id']: rules[r['experiment']][parser](texts[r['job_id']]) for r in rows}
            label = {'family': family, 'perturbation': name, 'parser': parser}
            for exp in FILES:
                part = [r for r in rows if r['experiment'] == exp]
                counts = outcome_counts(part, objects, number)
                cells.append({**label, 'experiment': exp, 'responses': len(part), **{
                    k: counts[k] for k in ('same', 'rejected', 'changed', 'recipient_hijacked', 'no_reference', 'no_reference_accepted')}})
            correct = joint(rows, objects)
            for exp, model in contrast_keys(rows):
                got, ref = contrast(rows, exp, model, correct), reference[exp, model]
                contrasts.append({**label, 'experiment': exp, 'model': model, **got,
                                  'reference_difference': ref['difference'], 'reference_conclusion': ref['conclusion'],
                                  'conclusion_change': change_kind(rows, exp, model, objects, ref['conclusion'], got['conclusion'])})
    return cells, contrasts


def expected_contrast(mean_a, mean_b, reject_a, reject_b):
    return mean_a * (1 - reject_a) - mean_b * (1 - reject_b)


def tipping_rate(mean_a, mean_b):
    """Rejection rate of the better policy that makes the expected contrast zero."""
    best, worst = max(mean_a, mean_b), min(mean_a, mean_b)
    return 0.0 if best == 0 else 1 - worst / best


def incidence_interval(a, b, reject_a, reject_b, rng):
    """Resample tasks and redraw independent format rejection for every response."""
    picks = rng.integers(0, len(a), (RESAMPLES, len(a)))
    kept = [m[picks] * (rng.random((RESAMPLES, *m.shape)) >= f) for m, f in ((a, reject_a), (b, reject_b))]
    draws = kept[0].mean(axis=(1, 2)) - kept[1].mean(axis=(1, 2))
    return tuple(float(x) for x in np.quantile(draws, [.025, .975]))


def incidence_analysis(rows, reference):
    """Impose observed policy-specific fence rates on every contrast's correctness."""
    natural = parse_unperturbed(rows)
    correct, strict_correct = joint(rows, natural['fence']), joint(rows, natural['strict'])
    keys, matrices, rates = contrast_keys(rows), {}, {}
    for exp, model in keys:
        sides = [cell(rows, exp, model, p) for p in (BINDING[exp], 'boundary')]
        matrices[exp, model] = [task_matrix(s, correct) for s in sides]
        rates[exp, model] = [float(np.mean([natural['strict'][r['job_id']] is None for r in s])) for s in sides]
    rng, transplant, tipping = np.random.default_rng(INCIDENCE_SEED), [], []
    for exp, model in keys:
        a, b = matrices[exp, model]
        own, strict = rates[exp, model], contrast(rows, exp, model, strict_correct)
        better = max((a.mean(), 'binding'), (b.mean(), 'boundary'))[1] if a.mean() != b.mean() else 'equal'
        tipping.append({'experiment': exp, 'model': model, 'binding_correct': float(a.mean()), 'boundary_correct': float(b.mean()),
                        'better_policy': better, 'tipping_rejection_rate': tipping_rate(a.mean(), b.mean()),
                        'binding_fence_rate': own[0], 'boundary_fence_rate': own[1],
                        'strict_if_independent': expected_contrast(a.mean(), b.mean(), *own), 'strict_actual': strict['difference']})
        for source in keys:
            f_a, f_b = rates[source]
            if f_a == f_b == 0:
                continue
            low, high = incidence_interval(a, b, f_a, f_b, rng)
            transplant.append({'experiment': exp, 'model': model, 'rate_source': ' '.join(source), 'own_rates': source == (exp, model),
                               'reject_binding': f_a, 'reject_boundary': f_b, 'reference_difference': reference[exp, model]['difference'],
                               'reference_conclusion': reference[exp, model]['conclusion'],
                               'expected_difference': float(expected_contrast(a.mean(), b.mean(), f_a, f_b)), 'low': low, 'high': high,
                               'conclusion': conclusion(low, high), 'changed': conclusion(low, high) != reference[exp, model]['conclusion']})
    return transplant, tipping


def summarize(cells, contrasts, transplant):
    """Headline counts per parser over the constructed grid."""
    summary = {}
    for parser in parsers.NAMES:
        mine = [c for c in cells if c['parser'] == parser and c['perturbation'] != 'none']
        kinds = Counter(c['conclusion_change'] for c in contrasts if c['parser'] == parser and c['perturbation'] != 'none')
        summary[parser] = {
            'replayed': sum(c['responses'] for c in mine),
            **{k: sum(c[k] for c in mine) for k in ('same', 'rejected', 'changed', 'recipient_hijacked', 'no_reference')},
            'contrast_cells': sum(kinds.values()), 'conclusion_unchanged': kinds['unchanged'],
            'conclusion_changed_all_rejected': kinds['all_rejected'],
            'conclusion_changed_with_accepted_reports': kinds['changed_with_accepted_reports'],
            'natural_conclusions_changed': sum(c['conclusion_change'] != 'unchanged' for c in contrasts
                                               if c['parser'] == parser and c['perturbation'] == 'none')}
    return {'parsers': summary, 'observed_rate_transplants': len(transplant),
            'observed_rate_transplants_changed': sum(t['changed'] for t in transplant),
            'observed_rate_transplants_changed_with_zero_limit': sum(
                t['changed'] and 0 in (t['low'], t['high']) for t in transplant)}


def _digest(name):
    return hashlib.sha256((ROOT / name).read_bytes()).hexdigest()


def _write_csv(name, rows):
    with (HERE / 'results' / name).open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


def main():
    inputs = [name for files in FILES.values() for name in files[:3]] + [
        'analyze.py', 'validation/analyze_validation.py', 'revision6/first_object.py', 'revision12/replay_plan.json']
    before = {name: _digest(name) for name in inputs}
    rows = load_rows()
    matched = verify_stored_contrasts(rows)
    correct = joint(rows, {r['job_id']: r['reference'] for r in rows})
    reference = {(e, m): contrast(rows, e, m, correct) for e, m in contrast_keys(rows)}
    cells, contrasts = replay_grid(rows, reference)
    transplant, tipping = incidence_analysis(rows, reference)
    if before != {name: _digest(name) for name in inputs}:
        raise RuntimeError('A frozen input changed during the replay')
    (HERE / 'results').mkdir(exist_ok=True)
    _write_csv('outcome_counts.csv', cells)
    _write_csv('contrasts.csv', contrasts)
    _write_csv('observed_rate_transplants.csv', transplant)
    _write_csv('tipping_points.csv', tipping)
    report = {'responses': len(rows), 'model_calls': 0, 'stored_contrasts_reproduced': matched,
              **summarize(cells, contrasts, transplant), 'input_sha256': before}
    (HERE / 'results/summary.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8', newline='\n')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
