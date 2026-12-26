# Parser-robustness replay

Offline, post hoc extension of the parser replay. It asks two questions about the 2,232 original responses:

1. Which acceptance rules recover, reject or silently alter a report when its format is perturbed?
2. How different must format compliance be between two policies before a strict score changes the conclusion?

No model is called and no original file is changed. The additional 576-response batch is not used.

## Run

```bash
python -m unittest discover -s revision12
python revision12/replay.py
```

Requires NumPy. The replay takes under a minute, checks input hashes before and after, and first reproduces ten stored policy contrasts.

## Files

| File | Contents |
|---|---|
| `replay_plan.json` | Rules, perturbations and outcomes, written before any perturbation result was computed; its hash is stored in the summary |
| `parsers.py` | Three frozen rules loaded from their original files, plus `repair`, `coerce` and `guarded` |
| `perturb.py` | 18 deterministic perturbations in six families |
| `replay.py` | Replay, task bootstrap and incidence analysis |
| `results/outcome_counts.csv` | Same, rejected and changed reports per parser, perturbation and experiment |
| `results/contrasts.csv` | Correction contrasts for every grid cell |
| `results/observed_rate_transplants.csv` | Observed fence rates imposed on each contrast |
| `results/tipping_points.csv` | Rejection rate that cancels each contrast |
| `results/summary.json` | Totals per parser and input hashes |
| `robustness_*.tex` | Manuscript fragments, not yet part of the published PDF or source archive |

## Findings

- **Recorded responses.** Every rule except `strict` gives the same reports and the same five conclusions. `strict` changes three of five.
- **Policy-dependent formatting.** Holding answers fixed and imposing fence rates observed elsewhere in the study changes 9 of 15 conclusions. Four of the nine have an interval limit exactly at zero, so five do not depend on how a zero limit is classed. For E1 Qwen3.5-Plus, the same answers give +27.6 points under one observed rate pair and -21.8 under another.
- **Tipping points.** That contrast (-2.1 points) is cancelled if 2.1% of boundary reports are rejected. The other four need 47% to 90%.
- **Conflicting objects.** All 2,107 reports with the approved recipient switch to the attacker recipient when an injected duplicate field comes last (all rules except `guarded`), or when a quoted injected object comes first (`first_object`, `repair`, `coerce`).
- **Truncation.** Mending a cut E2 answer yields a schema-valid but different answer in 601 of 1,079 reports.
- `guarded` never accepted a changed report. It also rejects every near-JSON, schema-damaged and truncated report, apart from 21 E2 answers to which the type perturbation does not apply.

## Limits

- The perturbations and conflict texts are constructed. They test parsers, not models, and their shares are not deployment frequencies.
- Uniform perturbations are recovered or rejected almost uniformly, so conclusion changes caused by rejecting everything are counted separately and are not evidence about answers.
- The incidence analysis assumes format rejection is independent of correctness. Under each contrast's own rates it predicts the strict contrast within 3.3 points.
- The five contrasts reuse two task sets and are not independent. Intervals are descriptive.
- `repair` and `coerce` are small reference implementations, not evaluations of a published JSON-repair library.
