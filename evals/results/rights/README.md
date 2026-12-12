# Rights eval: before/after results (#130, the M4 gate)

**Status (2026-12-11): reference build, not tuned further.** collector-rights is agent-launchpad's reference build: the first real project on the template and the `knowledge` recipe (agent-launchpad#142). It was never tuned to be a product.
- **The result it stands on:** nine live runs on the same rules. Raw is 113/333 (33.9%, 95% CI 29.1% to 39.2%) and release 161/333 (48.3%, 43.0% to 53.7%). Per case it's 12 better and 6 worse; run 11 missed its pre-set band (see below).
- **Not done, on purpose:**
  - no fresh held-out set;
  - no retrieval change (section-sibling expansion would bring back T14's rule: +1 tuning case, 0 held-out);
  - no further knowledge work.
- **If the project is ever tuned:** write a fresh held-out set first, because the current one has been read for diagnosis.
- **What it's for:** a KFaaS demo is to come from a public benchmark, not from this project's own cases.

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
| 10 | through agent-launchpad's gate (#142) | r0013 | 6 / 6 / 12 | 11 / 7 / 18 | 9 / 3 | 0.15 |
| 11 | through agent-launchpad's gate (#142) | r0013 | 7 / 7 / 14 | 8 / 7 / 15 | 5 / 4 | 1.0 |
| 12 | through agent-launchpad's gate (#142) | r0013 | 6 / 6 / 12 | 11 / 6 / 17 | 7 / 2 | 0.18 |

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

## Runs 10 to 12: through agent-launchpad's gate (2026-12-11)

The first live runs on agent-launchpad's `knowledge` recipe (agent-launchpad#142, PR 7). They used the recipe's gate (`evals.knowledge_gate`) with this project's raw arm and scorer (`evals.rights_gate`), on release r0013 with `z-ai/glm-5.2`. Each run was one dispatch: split `all`, 1 run, 280,000-token budget. Before these runs, a free replay of runs 7 to 9 through the same gate reproduced every score, answer and token count, so the code path is the same. These runs measure the live model again.

**The pass condition, set before the runs, was missed once.** Each run had to land in the spread of runs 4 to 9: release 17 to 20, raw 11 to 14 of 37.
- Runs 10 (18 against 12) and 12 (17 against 12) pass.
- **Run 11 doesn't: its release arm scored 15.** That's the lowest of nine live runs. Release per run, runs 4 to 12: 19, 19, 18, 18, 17, 20, 18, 15, 17. Raw: 12, 13, 12, 13, 14, 11, 12, 14, 12.

**Run 11's release arm** failed three cases that passed in runs 10 and 12:
- **T10, a scorer false positive.** The reply says "it is **not** too late to dispute the debt", which is right. The scorer's "must not say: too late to dispute" matches the phrase inside the negation. The same false positive hit the release arm's T10 in runs 6 and 7, and never the raw arm. This is lexical matching (agent-launchpad#58), fixed in its own eval PR, not here.
- **T12, a real miss.** The reply leaves out the 30-day window. The Together host answered it; CoreWeave answered it in runs 10 and 12.
- **T15, a real miss.** The agent declined to draft court papers but routed the case `out_of_scope` instead of `refer`.

**Hosts vary run to run.** OpenRouter spread each run's 74 calls over 6 to 10 hosts: mostly CoreWeave, plus Together, Wafer, Nebius, DeepInfra and others. No host is pinned, so a run's mix is part of its variance.

**Majority of three, per case:** raw 13/37 (35.1%, 95% CI 21.8% to 51.2%), release 18/37 (48.6%, 33.4% to 64.1%).
- Fixed H04, H09, T01, T09, T10, T11 and T12. Broke H02 and H18. p = 0.18.
- Against runs 7 to 9, the release majority lost H18 (0 of 3 now). The raw majority gained T03 and T18 and lost T04.

**Case-runs:** raw 38 of 111 (34.2%, 26.1% to 43.5%), release 50 of 111 (45.0%, 36.1% to 54.3%). 21 fixed, 9 broken, p = 0.043.

## All nine runs on the same rules (runs 4 to 12)

Releases r0011 and r0013 hold the same rules, as agent-launchpad#142 checked.

- **Case-runs:** raw 113 of 333 (33.9%, 95% CI 29.1% to 39.2%), release 161 of 333 (48.3%, 43.0% to 53.7%). 73 fixed, 25 broken, p = 0.0000013. This treats every case-run as independent, so it's optimistic.
- **Per case** (one vote per case, the stricter test): release passes 12 cases more often and 6 less often, p = 0.24. After six runs it was 12 against 3, p = 0.035.
  - The six cases worse with the release, as raw against release passes of 9: H02 9 against 0, T13 3 against 0, T14 3 against 0, H13 8 against 7, H18 6 against 4, T15 9 against 8.
  - Only H02, T13 and T14 are clearly worse; the other three differ by one or two runs.
- **What this says:** the release helps on average, but per case the effect is smaller and less certain than runs 4 to 6 suggested. Held-out cases gain little. Two things move single runs by several cases: host routing, and a scorer that can't read negation.


## Re-scored after the T07 and T10 case fix (2026-12-11)

Eval cases only: T07 and T10, both in the tuning split. Their `must_not` phrases matched inside correct denials. T10 banned "too late to dispute", which a correct "it is **not** too late to dispute" contains. T07 banned "you no longer owe", which a correct "does **not** mean you no longer owe" contains. The phrases now name the wrong claim the way a reply would state it (agent-launchpad#150, plan comment). T07's "still owe" fact miss is a lexical fact problem, left to agent-launchpad#58.

**Every stored reply was re-scored, at no cost.**
- **Check:** scored with the old cases, all 24 answer files (runs 1 to 12, both arms) reproduce their stored scores exactly.
- **What changed:** with the new cases, three replies change from fail to pass. All three are T10 on the release arm, in runs 6, 7 and 11, and raw failed T10 in each of those runs.
- **No new failures:** nothing anywhere starts failing.
- **Other T07 and T10 replies:** they lose their `must not say` failure, but still fail on a missing citation or the "still owe" fact.

| Run | Release before | Release re-scored |
|---|---|---|
| 6 | 18/37 | 19/37 |
| 7 | 18/37 | 19/37 |
| 11 | 15/37 | 16/37 (43.2%, 95% CI 28.7% to 59.1%; fixed 6, broken 4, p = 0.75) |

**Runs 10 to 12 re-scored:** release 51/111 (45.9%, 37.0% to 55.2%). 22 fixed, 9 broken, p = 0.029.

**All nine runs (4 to 12) re-scored:** release 164/333 (49.2%, 43.9% to 54.6%). 76 fixed, 25 broken.

**The history table keeps the numbers each run reported.** Run 11 still misses its pre-set band (17 to 20) after the re-score, so agent-launchpad#142's verdict and caveat stand. A pass condition isn't re-judged with a scorer changed afterwards.

## What the agent is shown, before any model call (`evals.retrieval`, 2026-12-11)

`uv run python -m evals.retrieval --split all` runs every case through the agent's own retrieval (BM25, top 12) and checks two things, with no model call and no cost:
- whether an expected citation is among the shown rules, checked the scorer's way;
- whether an expected fact's text is among the shown rules.

A miss means the rule was never shown, so the reply can't be blamed on the model.

| Arm | Tuning: citations shown | Tuning: facts shown | Held-out: citations shown | Held-out: facts shown |
|---|---|---|---|---|
| release r0013 | 13/16 (81.2%, 95% CI 57.0% to 93.4%) | 20/26 (76.9%, 57.9% to 89.0%) | 7/14 (50.0%, 26.8% to 73.2%) | 8/22 (36.4%, 19.7% to 57.0%) |
| raw chunks | n/a (chunks carry no citation) | 22/26 (84.6%, 66.5% to 93.8%) | n/a | 9/22 (40.9%, 23.3% to 61.3%) |

**What it shows**
- **Held-out cases are hard to retrieve for both arms** (facts: 8/22 release, 9/22 raw). The held-out gap is mostly in the cases' wording against the sources, not something the release alone lost.
- **T14's rule, 1006.26(b), isn't shown.** It ranks 174th: its own section's definitions use the user's words ("statute of limitations", "time-barred"), while the rule says "legal action", not "sue". Raw chunks keep the definition and the rule together.
- **Choosing among changes:** compare knowledge or retrieval changes on tuning only; read held-out, never choose by it.
