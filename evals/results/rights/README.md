# Rights eval: before/after results (#130, the M4 gate)

Same agent (`app.rights`), retriever (BM25, k=12), prompt, model (`z-ai/glm-5.2`) and
the 37 approved cases (19 tuning, 18 held-out). Only the knowledge differs:

- **raw** (before): the six frozen source texts in about 600-character chunks, no citations.
- **release** (after): the reviewed release, 484 rules with their citations.

Each `run-<n>-<actions run id>/` holds both arms' scores and answers (`raw.json`,
`release.json`), the case-by-case comparison (`compare.txt`), and the recorded replies, so
a run replays without a model call. Scores come from `evals.rights.score`, with no judge.

## History

| Run | Change | Release | Before: tuning / held-out / all | After: tuning / held-out / all | Fixed / broken | p |
|---|---|---|---|---|---|---|
| 1 | first run (#37) | r0010 | 4 / 2 / 6 | 4 / 5 / 9 | 5 / 2 | 0.45 |
| 2 | citations from code (#39) | r0010 | 5 / 4 / 9 | 5 / 6 / 11 | 6 / 4 | 0.75 |
| 3 | a comment also cites its paragraph (#41) | r0010 | 6 / 7 / 13 | 7 / 8 / 15 | 5 / 3 | 0.73 |
| 4 | guidance rules link the law (#42, #43) | r0011 | 6 / 6 / 12 | 11 / 8 / 19 | 8 / 1 | 0.039 |
| 5 | repeat of run 4 | r0011 | 7 / 6 / 13 | 12 / 7 / 19 | 9 / 3 | 0.15 |
| 6 | repeat of run 4 | r0011 | 6 / 6 / 12 | 11 / 7 / 18 | 9 / 3 | 0.15 |

Out of 19 tuning and 18 held-out cases. p is the exact paired (sign) test on the cases that
changed between the arms in that run.

## Runs 4 to 6 together (release r0011, three runs per arm)

- **Case-runs:** before 37 of 111 (33.3%), after 56 of 111 (50.5%). 26 fixed, 7 broken,
  sign test p = 0.0013. This treats each case-run as a trial, so repeated cases make it
  optimistic.
- **Majority of three, per case** (one vote per case, the stricter test): before 12/37,
  after 20/37. Fixed T01, T04, T09, T10, T11, T12, H04, H09 and H18; broke H02. p = 0.021.
  - Tuning: 6/19 to 12/19. Held-out: 6/18 to 8/18.
- **Tokens:** the release arm uses about 30% fewer (57k against 80k per run).
- **Cost:** about $0.13 per run, both arms.

Never passed by the release arm in runs 4 to 6: T05, T06, T08, T13, T14, T16 in tuning,
plus 10 held-out cases. Flipped between runs: T04, T07, T10, T18, H13, H18.
