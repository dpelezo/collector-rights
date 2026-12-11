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
| 7 | replication of runs 4 to 6 | r0011 | 6 / 7 / 13 | 10 / 8 / 18 | 7 / 2 | 0.18 |
| 8 | replication of runs 4 to 6 | r0011 | 8 / 6 / 14 | 10 / 7 / 17 | 8 / 5 | 0.58 |
| 9 | replication of runs 4 to 6 | r0011 | 5 / 6 / 11 | 12 / 8 / 20 | 11 / 2 | 0.022 |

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

## Runs 7 to 9: replication (2026-12-11)

The same code, release r0011, model `z-ai/glm-5.2` and 300,000-token budget per arm as runs 4 to 6, run again to see whether the result holds. Nothing changed between the two sets, so every difference between them is run-to-run variation.

- **Majority of three, per case:** before 12/37 (32.4%, 95% CI 19.6% to 48.5%), after 19/37 (51.4%, 35.9% to 66.6%).
  - Fixed T01, T03, T09, T10, T11, T12, T18, H04 and H09. Broke H02 and T04. Sign test p = 0.065.
  - Tuning: 5/19 to 11/19. Held-out: 7/18 to 8/18.
- **Case-runs:** before 38 of 111 (34.2%, 26.1% to 43.5%), after 55 of 111 (49.5%, 40.4% to 58.7%). 26 fixed, 9 broken, p = 0.0060.
- **Against runs 4 to 6**, passes out of three:

  | Arm | Case | Runs 4 to 6 | Runs 7 to 9 |
  |---|---|---|---|
  | release | T04 | 2 | 1 |
  | raw | T03 | 2 | 1 |
  | raw | T18 | 2 | 1 |
  | raw | H18 | 1 | 3 |
  | raw | T04 | 0 | 2 |

  Four of the five were already split within runs 4 to 6. The fifth, T04, already flipped there in the release arm. These moves turned T04 from fixed into broken and H18 from fixed into a tie. That's why the per-case p rose from 0.021 to 0.065, while the case-run result barely moved.
- **Tokens:** raw 81,629, 81,694 and 82,481; release 57,415, 55,027 and 57,218. The release arm again uses about 30% fewer.

## All six runs on r0011 (runs 4 to 9)

- **Case-runs:** before 75 of 222 (33.8%, 95% CI 27.9% to 40.2%), after 111 of 222 (50.0%, 43.5% to 56.5%). 52 fixed, 16 broken, p = 0.000014. This treats each case-run as a trial, so it's optimistic.
- **Per case** (one vote per case, the stricter test): the release arm passes 12 cases more often than the raw arm and 3 less often, p = 0.035. The 3 are H02 (raw 6 of 6, release 0 of 6), T13 and T14 (raw 2 of 6, release 0 of 6).
- **Never passed by the release arm in six runs:** T05, T06, T08, T13, T14, T16 in tuning, and H01, H02, H03, H06, H07, H08, H10, H11, H16, H17 held-out.
- **Held-out still moves little:** a gain of 1 or 2 cases out of 18 in every set. Most of the gain is on tuning cases, which the release was reviewed with in view.

