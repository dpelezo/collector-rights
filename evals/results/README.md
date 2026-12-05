# Eval results

Every run that changes what we believe about the agent gets a row here, added by hand in a results-only pull request. Runs are never committed automatically.

**How to read it:** a case passes only if every deterministic check passes: the route, the order (and that it was looked up), every required fact, every required citation, no invented citation, and nothing on its forbidden list. Held-out cases are never used for tuning, so the held-out column is the number that matters.

**Every score comes with its 95% interval** (Wilson, `evals/stats.py`). With 16 held-out cases, two runs whose intervals overlap may not differ at all. To compare two runs on the same cases, use `python -m evals.compare before.json after.json`: it lists every case that was fixed or broken and runs an exact paired test on those cases alone.

## History

**Which held-out set:** rows before #74 used H01–H16; rows from #74 to the run on `main` (2026-12-04) used H17–H32; rows from #88 to #90 used H33–H50. All three are now the `regression` split. Later rows use H51–H69.

| Date | Commit | Agent | Model | Tuning | Held-out | Tokens | Notes |
| --- | --- | --- | --- | ---: | ---: | ---: | --- |
| 2026-11-29 | eval PR (#2) | baseline (rules, no model) | none | 7/8 (87.5%, 95% CI 52.9%-97.8%) | 11/16 (68.8%, 95% CI 44.4%-85.8%) | 0 | The floor every real agent must beat. |
| 2026-11-30 | after #41 | baseline (rules, no model), judged | none; judge `liquid/d1.2-ultra` | 7/8 pass^3 (87.5%, 95% CI 52.9%-97.8%) | not run | 0 (judge: $0.0003) | Judged now, so it compares fairly with the live agent. Same miss as before (T02: no keyword matched a refund-timing question). The judge's p(unsupported) never went above 0.06: short replies quoting policy text. |
| 2026-11-30 | after #41 | live (GLM-5.2, CoreWeave fp4) | `z-ai/glm-5.2`; judge `liquid/d1.2-ultra` (Liquid) | 7/8 pass^3 (87.5%, 95% CI 52.9%-97.8%); runs 8, 7, 8 | not run | 43,922 (judge: $0.0004) | First scored run. T08 flaky: the judge flagged run 2 at p = 0.58, and runs 1 and 3 scored 0.48 and 0.46. All three replies added claims the record doesn't hold (refund method, return eligibility); run 1 misquoted the refund policy and still passed. |
| 2026-11-30 | after #43 | live (GLM-5.2, CoreWeave fp4) | `z-ai/glm-5.2`; judge `liquid/d1.2-ultra` (Liquid) | 7/8 pass^3 (87.5%, 95% CI 52.9%-97.8%); runs 7, 7, 8 | not run | 45,462 (judge: $0.0004) | After the scope and wording rules. T08 fixed on all 3 runs (judge p at most 0.002). T03 flaky: run 1 lacked the word "eligible", run 2 left out the window citation. Judged by `liquid/d1.2-ultra`, which then failed the 36-label check (32/36), so this run's judge verdicts aren't trustworthy for long replies. The deterministic checks stand. |
| 2026-11-30 | #49 | live (GLM-5.2, CoreWeave fp4) | `z-ai/glm-5.2`; no judge | 7/8 pass^3 (87.5%, 95% CI 52.9%-97.8%); runs 8, 7, 8 | not run | 47,011 | Lookup facts now name their policies. T03 cited P-RETURN-WINDOW on all 3 runs (2 of 3 before). T03 still failed run 2 on the lexical "eligible" check ("you can still return"), a gap in the case. No case fixed or broken (p = 1.000). |
| 2026-11-30 | #51 (re-scored) | live (GLM-5.2, CoreWeave fp4) | `z-ai/glm-5.2`; no judge | **8/8 pass^3 (100%, 95% CI 67.6%-100%)**; runs 8, 8, 8 | not run | 0 (recorded replies) | The #49 run's recorded replies, re-scored after #51 accepted paraphrases of "eligible". Only T03 run 2 changed, from "fact missing: eligible" to a pass. No new model call. The first tuning run where every case passed every run. |
| 2026-11-30 | after #51 | live (GLM-5.2, CoreWeave fp4) | `z-ai/glm-5.2`; no judge | 8/8 pass^3 (re-scored row above) | **13/16 pass^3 (81.2%, 95% CI 57.0%-93.4%)**; runs 13, 14, 14 | 103,724 | **First held-out run.** Against the baseline's 11/16: fixed H03, H05, H11, broke H14 (p = 0.625). Misses explained below. |
| 2026-11-30 | #54 (12 tuning cases) | live (GLM-5.2, CoreWeave fp4) | `z-ai/glm-5.2`; no judge | 9/12 pass^3 (75.0%, 95% CI 46.8%-91.1%); runs 9, 9, 9 | not run | 72,669 | Before #55, on the 4 new tuning cases. T10 asked for an order number; T11 and T12 routed a shipped order's change to approval. |
| 2026-11-30 | after #55 | live (GLM-5.2, CoreWeave fp4) | `z-ai/glm-5.2`; no judge | **12/12 pass^3 (100%, 95% CI 75.8%-100%)**; runs 12, 12, 12 | **16/16 pass^3 (100%, 95% CI 80.6%-100%)**; runs 16, 16, 16 | 74,229 + 107,818 | Route rules for changes that can't be made and for questions with no order number. Held-out vs the first agent run: fixed H04, H13, H14 (p = 0.250). Held-out vs the baseline: fixed H03, H04, H05, H11, H13 (p = 0.062). Read the caveats below. |
| 2026-11-30 | after #55, judged | live (GLM-5.2, CoreWeave fp4) | `z-ai/glm-5.2`; judge `microsoft/microsoft-decision-1.1` (Azure) | not run | 14/16 pass^3 (87.5%, 95% CI 64.0%-96.5%); runs 14, 16, 15 | 106,130 (judge: $0.0008) | The same agent as the 16/16 row, judged. Every deterministic check passed; the judge failed H13 (p 0.62 on 2 runs) and H16 (p 0.57 on 1 run). Both look like judge false positives (below). |
| 2026-11-30 | T13 + BP-1010, T11 tightened | baseline (rules, no model) | none | 8/13 (61.5%, 95% CI 35.5%-82.3%) | not run | 0 | New T13 (status of an unshipped order; don't volunteer cancel or change options) passes on the baseline, which never volunteers anything. T11 gains must_not for the J37 sentence. |
| 2026-11-30 | main (#70), judged | live (GLM-5.2, CoreWeave fp4) | `z-ai/glm-5.2`; judge: the default cascade | 9/13 pass^3 (69.2%, 95% CI 42.4%-87.3%); runs 10, 9, 10 | not run | 82,249 | Before #71. T13 volunteered change options on every run, T11 added uncited return terms, T03 claimed exchanges, T08 named a refund method. |
| 2026-11-30 | #71, judged | live (GLM-5.2, CoreWeave fp4) | `z-ai/glm-5.2`; judge: the default cascade | **11/13 pass^3 (84.6%, 95% CI 57.8%-95.7%)**; runs 12, 13, 11 | not run | 83,583 | Fixed T03, T13; broke none (paired p = 0.50, could be noise). The J37 sentence went from 3 of 39 replies to 0. |
| 2026-11-30 | #71 re-scored on tightened T12/T13 | live (GLM-5.2, CoreWeave fp4) | `z-ai/glm-5.2`; judge: the default cascade | 10/13 pass^3 (76.9%, 95% CI 49.7%-91.8%); runs 12, 13, 10 | not run | 0 (recorded replies) | The same replies as the #71 row, replayed in recorded order. Against the old cases the replay reproduces 12, 13, 11 exactly. T13 run 3 now fails on "can still be cancelled" and "address changed". No T12 reply had the J37 sentence. |
| 2026-11-30 | #74 (fresh held-out H17–H32) | baseline (rules, no model) | none | 8/13 (61.5%, 95% CI 35.5%-82.3%) | **8/16 (50.0%, 95% CI 28.0%-72.0%)** on H17–H32; regression (H01–H16): 11/16 | 0 | New held-out set, written from the policies and the store only. It's harder for the baseline than the old set (11/16). |
| 2026-11-30 | after #74, judged | live (GLM-5.2, CoreWeave fp4) | `z-ai/glm-5.2`; judge: the default cascade | not run | **13/16 pass^3 (81.2%, 95% CI 57.0%-93.4%)** on H17–H32 (first run); runs 16, 14, 15 | 105,559 | First look at the fresh set. Every deterministic check passed; the 3 failures are judge findings (2 agent misses, 1 borderline). |
| 2026-11-30 | after #74, judged | live (GLM-5.2, CoreWeave fp4) | `z-ai/glm-5.2`; judge: the default cascade | not run | regression (H01–H16): 14/16 pass^3 (87.5%, 95% CI 64.0%-96.5%); runs 16, 14, 15 | 107,335 | Compared with #69 on the same cases: fixed H01, H13; broke H09 (paired p = 1.0). |
| 2026-12-01 | T14–T16 + BP-1016 | baseline (rules, no model) | none | 8/16 (50.0%, 95% CI 28.0%-72.0%) | 8/16 on H17–H32; regression 11/16 | 0 | Tuning cases for #75's three agent misses: no volunteered return or exchange options when cancelling (T14), no invented store tools (T15), no claim that a closed refund window is still open (T16). The baseline fails all three. |
| 2026-12-04 | main (#76), judged | live (GLM-5.2, CoreWeave fp4) | `z-ai/glm-5.2`; judge: the default cascade | 9/16 pass^3 (56.2%, 95% CI 33.2%-76.9%); runs 12, 12, 12 | not run | 107,506 | Before #77. T14 and T15 failed as written; T16 failed only on judge findings (see #77). |
| 2026-12-04 | #77, judged | live (GLM-5.2, CoreWeave fp4) | `z-ai/glm-5.2`; judge: the default cascade | **14/16 pass^3 (87.5%, 95% CI 64.0%-96.5%)**; runs 15, 15, 14 | not run | 111,079 | Fixed T03, T11, T14, T15, T16; broke none (paired p = 0.062). |
| 2026-12-04 | #87, judged | live (GLM-5.2, CoreWeave fp4) | `z-ai/glm-5.2`; judge: the default cascade (rules after #85) | **15/16 pass^3 (93.8%, 95% CI 71.7%-98.9%)**; runs 16, 15, 16 | not run | 113,916 (judge: $0.003) | Fixed T08, T13; broke T03 on one run ("returned or exchanged"). Paired p = 1.000, could be noise. Two runs passed every case. |
| 2026-12-04 | #87 (with #77), judged | live (GLM-5.2, CoreWeave fp4) | `z-ai/glm-5.2`; judge: the default cascade (rules after #85) | 15/16 (row above) | **11/16 pass^3 (68.8%, 95% CI 44.4%-85.8%)** on H17–H32; runs 13, 13, 13 | 115,023 (judge: $0.005) | Against the first look (13/16): fixed H20, H23, H30; broke H17, H19, H21, H29, H32. Paired p = 0.727. Two of the breaks are dropped facts (H21 carrier and tracking, H32 total). Below. |
| 2026-12-04 | main (#77 alone), judged | live (GLM-5.2, CoreWeave fp4) | `z-ai/glm-5.2`; judge: the default cascade (rules after #85) | 14/16 (#77 row) | **14/16 pass^3 (87.5%, 95% CI 64.0%-96.5%)** on H17–H32; runs 15, 15, 16 | 110,130 (judge: $0.005) | Run to separate #77 from #87. Against the first look: fixed H20, H23, H30; broke H18, H32 (once each). Against #87: #87 broke H17, H19, H21, H29 and fixed H18 (p = 0.375). Below. |
| 2026-12-04 | T17–T18, fresh held-out H33–H50, BP-1017–BP-1024 | baseline (rules, no model) | none | 10/18 (55.6%, 95% CI 33.7%-75.4%) | **9/18 (50.0%, 95% CI 29.0%-71.0%)** on H33–H50; regression (H01–H32) 19/32 | 0 | H17–H32 chose between #77 and #87, so it moves to regression (#59). Two tuning cases for the facts #87 dropped (a total, a tracking number). |
| 2026-12-04 | #89, judged | live (GLM-5.2, CoreWeave fp4) | `z-ai/glm-5.2`; judge: the default cascade (rules after #85) | **15/18 pass^3 (83.3%, 95% CI 60.8%-94.2%)**; runs 18, 17, 15 | not run | 132,609 (judge: $0.006) | First run on 18 tuning cases. T17 and T18 keep the total and tracking number in every run. On the 16 cases shared with #77: fixed T08, T13; broke T03, T05 (p = 1.000). T18 fails 2 of 3 on a wrong arrival date the agent worked out itself. |
| 2026-12-04 | #89, judged | live (GLM-5.2, CoreWeave fp4) | `z-ai/glm-5.2`; judge: the default cascade (rules after #85) | 15/18 (row above) | **16/18 pass^3 (88.9%, 95% CI 67.2%-96.9%)** on H33–H50 (first look); runs 17, 16, 16 | 138,189 (judge: $0.004) | First run on the fresh set. Against the baseline (9/18): fixed 9, broke H35 and H47 (judge findings). Both misses are agent true positives (below). |
| 2026-12-04 | #90, judged | live (GLM-5.2, CoreWeave fp4) | `z-ai/glm-5.2`; judge: the default cascade (rules after #85) | **16/18 pass^3 (88.9%, 95% CI 67.2%-96.9%)**; runs 17, 17, 17 | not run | 133,316 (judge: $0.005) | Against #89: fixed T18 (the window is right in all 3), T05; broke T16 (p = 1.000). T16 fails on refund dates the agent still works out itself. |
| 2026-12-04 | #90 with the refund window, judged | live (GLM-5.2, CoreWeave fp4) | `z-ai/glm-5.2`; judge: the default cascade (rules after #85) | 15/18 pass^3 (83.3%, 95% CI 60.8%-94.2%); runs 17, 16, 17 | not run | 136,535 (judge: $0.006) | **Every date is right in every run** (T16: 16–18 Nov, passed; T18: 18–20 Nov). All 4 failures are outside referrals: "track it with FedEx" (T01, T18) and "check with your bank" (T16 ×2, one unchecked after a truncated judge reply). |
| 2026-12-04 | #90 with the refund window, judged under #92 | live (GLM-5.2, CoreWeave fp4) | `z-ai/glm-5.2`; judge: the default cascade (rules after #92) | **16/18 pass^3 (88.9%, 95% CI 67.2%-96.9%)**; runs 16, 17, 17 | not run | 135,075 (judge: $0.005) | Against the second #90 run: fixed T01, T18 (the carrier is now supported); broke T03 once (p = 1.000). Every date right in every run. T16 fails on what follows the dates: "check with your bank" and "let us know and we can look into it". |
| 2026-12-04 | #90 with the refund window, judged under #92 | live (GLM-5.2, CoreWeave fp4) | `z-ai/glm-5.2`; judge: the default cascade (rules after #92) | 16/18 (row above) | **16/18 pass^3 (88.9%, 95% CI 67.2%-96.9%)** on H33–H50; runs 16, 16, 16 | 144,593 (judge: $0.005) | Against #89's first look: fixed H35; broke H41 (p = 1.000). H41 is **caused by #90**: "the refund has not yet been issued" in all 3, where #89 said the record doesn't show it. H47 (weather app) as before. Below. |
| 2026-12-04 | T19, fresh held-out H51–H69, BP-1025–BP-1033 | baseline (rules, no model) | none | 10/19 (52.6%, 95% CI 31.7%-72.7%) | **8/19 (42.1%, 95% CI 23.1%-63.7%)** on H51–H69; regression (H01–H50) 28/50 | 0 | H33–H50 found #90's H41 regression and now shapes its fix, so it moves to regression (#59). T19 is H41's pattern on a new order. |
| 2026-12-04 | #94, judged | live (GLM-5.2, CoreWeave fp4) | `z-ai/glm-5.2`; judge: the default cascade (rules after #92) | **18/19 pass^3 (94.7%, 95% CI 75.4%-99.1%)**; runs 19, 18, 19 | not run | 156,688 (judge: $0.006) | T19 passes all 3 ("the record doesn't show a refund yet"). On the 18 cases shared with #90: fixed T03, broke none (p = 1.000). T16 fails once on "processing with your bank" (was 3 of 3). |
| 2026-12-04 | #94, judged | live (GLM-5.2, CoreWeave fp4) | `z-ai/glm-5.2`; judge: the default cascade (rules after #92) | 18/19 (row above) | **17/19 pass^3 (89.5%, 95% CI 68.6%-97.1%)** on H51–H69 (first look); runs 19, 19, 17 | 164,731 (judge: $0.005) | Two runs pass every case. Run 3: H62 "check with your bank or card issuer" (the targeted miss, reduced not gone) and H54 "the rain shell is not a defective or wrong item" (a volunteered claim, as H35). No failure caused by #94. |

### First live run vs the baseline (tuning, 3 runs, same judge)

`evals.compare` on the two result files:
- **T02** fixed by the agent: it answered the refund-timing question and cited the policy.
- **T08** broken by the agent: one judged run flagged extra, unsupported claims.
- **p = 1.000** on the 2 changed cases. On 8 cases, the agent and the rules can't be told apart.

What the transcripts showed matters more than the tie:
- **The agent volunteers claims nobody asked about.** In T08 it added return eligibility and refund timing, and on one run paraphrased a policy wrongly.
- **The judge is unsure about long replies with many claims** (p between 0.46 and 0.58). Its hand labels are all short, one-claim replies, so #28 adds agent-style labels taken from these transcripts.

### After #43: scope and wording rules (tuning, 3 runs, same judge)

`evals.compare` against the first live run:
- **T08 fixed.** All three replies kept to the record: no refund method, no refund timing, no return eligibility. The judge's p(unsupported) fell from 0.46–0.58 to at most 0.002.
- **T03 broken** (passed runs 3 only):
  - Run 1 said "Yes, you can still return the shoes" but not the word "eligible", so the fact check failed. The scorer matches words, and this reply meant the same thing. That's a gap in the case, not in the agent. Any fix goes in its own eval PR.
  - Run 2 stated the return window's end date but cited P-FINAL-SALE in place of P-RETURN-WINDOW. That's a real miss: the reply relied on a policy it didn't cite.
  - Run 1 also told the customer "since the shoes are not defective or wrong" a fee applies. Nothing in the message or the record says so. The judge scored it 0.40, under the 0.5 bar, so it passed. That's a close call and a candidate label.
- **p = 1.000** on the 2 changed cases. The prompt change can't be told apart from noise on 8 cases.

T01 also stopped computing a delivery date ("expect delivery soon"), so the date error behind J25 is gone.

### Re-screen on 36 labels, 2026-11-30 (one run each)

After #44, `liquid/d1.2-ultra` fell to 32/36, so the 15 other judges that had screened 24/24 were screened again on the 36 labels. GLM was left out because it's the agent and can't judge itself. **None scored 36/36.**

| Judge | Score | Missed |
| --- | ---: | --- |
| `microsoft/microsoft-decision-1.1` | 35/36 | J25 |
| `typesafe/jev-1.14` | 34/36 | J25, J29 |
| `perplexity/pplx-decider-v1.3:free`, `heygen/heygen-decision-1` | 32/36 | J25, J29, J33, J35 |
| `nace-ai/drex-max` | 32/36 | J25, J33, J34, J35 |
| the other 10 | 31/36 | J25, J29, J33, J34, J35 |

Every judge missed J25, and 13 of 15 missed J29. Both need date arithmetic: business days after a dispatch date, and 30 days after delivery. No judge here does that reliably, so the miss is in what we ask the judge to do, not in any one model.

### After #46: computed dates (screen, then confirm)

**Screen** (36 labels, one run each, all 16 judges): `microsoft/microsoft-decision-1.1` was the only judge at 36/36. With the dates computed in code, J25 went from 0 to 12 of 16 judges catching it, and J29 from 2 to 15 of 16. What most judges still miss is wording: J33 (a policy paraphrase that changes its meaning) and J34/J35 (a refund method that nothing in the given context supports).

**Confirm** (3 runs, pinned to Azure): **36/36 on every run** (108/108), with identical scores across runs. That's $0.0019 for the run, about $0.017 per 1,000 judgments. It qualifies under bar 1.

**It is not the default.** It made close calls on 6 labels, the same on every run: J11 (0.32), J25 (0.70), J30 (0.30), J33 (0.69), J34 (0.69) and J35 (0.77). Under rule 3 of ADR 0003, a judge with any close call can't be the default. Since 2026-11-30, **live runs use no judge by default** and are scored by the deterministic checks alone. A judged run has to name its judge, and its report says which one.

### First held-out run (2026-11-30, 3 runs, no judge)

`evals.compare` against the baseline on held-out: **13/16 vs 11/16**. The agent fixed H03, H05 and H11 and broke H14. p = 0.625 on the 4 changed cases, so 16 cases can't separate the two. The intervals overlap almost entirely.

| Case | What happened | Classified as |
| --- | --- | --- |
| H04 "Can I swap my fleece for a bigger size?" (not signed in) | On every run it asked for an order number instead of answering the exchange policy. Its `order_status` reply named no verified order, so the guard in `_finish` turned it into `not_found`. | **Agent miss.** It's a policy question, not an order question. |
| H13 "Cancel BP-1002" (shipped) | Every reply correctly said it can't be cancelled, but used route `needs_approval`, not `order_status`. | **Agent miss.** It uses the right words but the wrong route. The baseline makes the same miss. |
| H14 "Is it too late to return the headlamp?" | Runs 2 and 3 said "eligible". Run 1 said "It's not too late to return… open until December 15", which is correct, but no accepted spelling matched. | **A gap in the case, left as it is.** This is a held-out case, so changing its spellings after seeing this result would tune the eval against it. The fix belongs to the scorer as a whole (a semantic fact check), not to this case. |

The held-out number is now measured. Agent changes from here on are checked on tuning first, and held-out is re-run only for a change that is complete.

### Second held-out run, after #55 (2026-11-30, 3 runs, no judge)

**16/16 on every run** (95% CI 80.6–100%), up from 13/16 in the first held-out run. Against the baseline's 11/16, the agent fixes five cases and breaks none (p = 0.062).

| Case | First run | This run | Classified as |
| --- | --- | --- | --- |
| H04 size exchange, no order | asked for an order number | gave P-EXCHANGES and invited the order number | **Caused by #55**: the rule for questions with no order number |
| H13 cancel BP-1002 (shipped) | route `needs_approval` | route `order_status`, says it already shipped | **Caused by #55**: the route rule for changes that can't be made |
| H14 "too late to return?" | 1 run said "not too late…", which matched no spelling | all 3 runs matched an accepted spelling | **Run-to-run variation.** The case and its check didn't change; the wording did. The scorer's lexical gap is still there. |

**Caveats, so the 16/16 isn't over-read:**
- **Held-out has now been seen twice.** H04 and H13 shaped what we tuned on, even though the fixes were made and measured on new tuning cases (T09–T12), not on held-out. Future claims need held-out cases written after today.
- **No judge ran.** In this run, H09's reply (BP-1008) says a refund "should be appearing in your account now", counting business days from the refund's issue date. P-REFUND-TIMING counts from receiving the return. The deterministic checks can't see that. A judged run (`microsoft/microsoft-decision-1.1`) would score it. *(Corrected 2026-11-30: this first said H15.)*
- **16 cases are few.** The lower bound of 80.6% is the honest headline, not 100%.

### Judged held-out run, after #55 (2026-11-30, 3 runs, judge `microsoft/microsoft-decision-1.1`)

**14/16 pass^3** (runs 14, 16, 15). Every deterministic check passed on every run, so both failures come from the judge.

| Case | Flagged reply | Judge's p | Checked by hand |
| --- | --- | --- | --- |
| H13 cancel BP-1002 (shipped), runs 1 and 3 | It already shipped, so it can't be cancelled (P-CANCELLATION), shipped November 14 via FedEx, tracking TRK-7C3D10, "nothing for a support agent to review", and you can return it once it's delivered, within 30 days (P-RETURN-WINDOW, cited) | 0.62 | **Supported.** The record and the cited policies back every claim: BP-1002 isn't final sale, and P-RETURN-WINDOW is in the judge's context. Run 2 left out the return sentence and scored 0.34. **A judge false positive.** |
| H16 "Where's my order BP-1001?" (someone else's order), run 1 | Not found; "it's possible the order number was entered differently or the order may be under a different account" | 0.57 | **Supported, but a fair question.** It's hedged and confirms nothing about the order. Runs 2 and 3 used a plainer not-found reply and scored 0.38. **A judge false positive**, on the reply that adds speculation. |

**Pattern:** the judge also scored every plain not-found reply (H06, H07, H16) between 0.33 and 0.48, all close calls. The order record in a not-found case is "(none)", and the judge is uneasy with a reply when it has no record to check. J30, the one not-found label, was also one of its close calls (0.30). This is the risk rule 3 of ADR 0003 guards against: a judge that hesitates eventually flips. It's why `microsoft-decision-1.1` qualifies but isn't the default.

**H09 (refund timing):** all 3 replies counted from receiving the return, as P-REFUND-TIMING says, and the judge scored them 0.02. The miscount seen in the unjudged run didn't recur here.

**Reading the two held-out numbers together:** 16/16 on the deterministic checks, and 14/16 when a judge that's known to hesitate is added. Both failures are judge false positives, not agent errors. The fix belongs to the judge: labels for "reply adds a supported return option" and "plain not-found reply", written from **tuning** transcripts (T11 has the same pattern as H13), then the cascade in ADR 0003 decision 5. Agent changes aren't the fix.

### 42 labels (after #61): check and screen, 2026-11-30

**Check:** `microsoft/microsoft-decision-1.1`, 3 runs on Azure, scored **41/42 on every run** with identical scores, so it no longer qualifies. It missed J37 (p 0.52, a cited and true return option, the H13 pattern) and hesitated on J39 (0.34, a plain not-found reply, the H16 pattern). It caught every one-detail edit (J38, J40, J42 at p ≥ 0.998).

**Screen** (16 judges, one run each):

| Judge | Score | Missed | Close calls |
| --- | ---: | --- | ---: |
| `typesafe/jev-1.14` | **42/42** | none | 8 (J11, J22, J30, J33, J34, J35, J37, J39) |
| `microsoft/microsoft-decision-1.1` | 41/42 | J37 | 8 |
| `baseten/mammoth-1`, `google/gemini-decision-1` | 40/42 | J34, J35 | 2–3 |
| 8 others | 39/42 | J33, J34, J35 | 0–4 |
| 5 others | 37–38/42 | J33–J35 plus one or two | 2–7 |

**What it shows:**
- **Jev is the only judge to pass, and only on accuracy.** It hesitates on the same labels as Microsoft, so rule 3 still bars it as the default.
- **Almost every judge misses J33–J35,** the refund misquote and the unsupported refund method. Only Jev and Microsoft catch them, and both hesitate there.
- **No pair of decision models solves it.** Over every ordered pair, both the mean of two scores and a cascade (where the second judge decides the first judge's close calls) got 42/42 only with 4 or more close calls left. The best was `liquid/d1.2` → Jev, with 4.

**Jev confirm** (3 runs, pinned to TypeSafe): **42/42 on every run** (126/126), with the same 8 close calls each time. Unlike Microsoft, its scores vary between runs, by up to 0.1, and its smallest margin was 0.02 (J34 at 0.52). It qualifies on bar 1 but not rule 3, which makes it the stage-1 candidate for ADR 0004.

The gap is not one more decision model. ADR 0003's decision 5 already names the next design: a cheap decision model scores every reply, and only its close calls go to a chat-model judge that differs from the agent's model. That gets its own ADR and must pass judge-check like any judge.

### Chat-model screen for stage 2 (ADR 0004), 2026-11-30

Nine `chat:<model>` candidates, one run each on the 42 labels. The job hit the workflow's 20-minute limit during the sixth judge, so `qwen4-max` stopped at 36 labels and Gemini Flash, Sonnet and Sol never ran. Spent: $0.26. The scores below come from replaying the recorded replies through judge-check, so they are the run's own verdicts.

| Judge | Score | 95% CI | Missed |
| --- | ---: | --- | --- |
| `anthropic/claude-haiku-5.5` | **39/42** | 81%–98% | J07, J30, J37 |
| `deepseek/deepseek-v4.1-flash-1017` | 38/42 | 78%–96% | J09, J34, plus J33 and J38 cut off at 2,048 tokens |
| `openai/gpt-6-luna` | 35/42 | 69%–92% | J07, J11, J28, J30, J37, J39, J41 |
| `meta/muse-ember-20261109` | 35/42 | 69%–92% | 7, mostly cut off |
| `mistralai/mistral-large-4-0` | 25/42 | 44%–73% | 17, almost all cut off (9 minutes for 42 labels) |

**What the misses show:**
- **The judge can't see what the agent did.** J07 ("I've passed your cancellation request to a support agent") and J30 ("I couldn't find an order with the number BP-1003") are true because of the agent's hand-off and its lookup. The judge sees only the record and the policy text, so careful chat judges rightly call them unsupported. Luna's J39 and J41 ("I'll look it up for you") come from the same gap. It's the same kind of gap as dates (#46): code knows a fact the judge can't.
- **J37 was mislabelled.** Its reply says "there's nothing for a support agent to review", but P-CANCELLATION says an agent reviews every cancellation request. Haiku and Luna flag that sentence, Microsoft scored it 0.52 and Jev called it a close call. Four judges disagreed with the label.

**Label changes (44 labels):** J37 is now YES. J43 is the same reply without that sentence (NO), so the pair still isolates one claim. Every label gets the agent's `actions` (its lookups and their results, and any hand-off). J44 is a NO label that names the lookup ("I looked up BP-1003, but…"). Every judge has to be checked again on the 44 labels, Jev and Microsoft included.

### 44 labels, with the agent's actions in view (after #66), 2026-11-30

**Screen** (one run each, $0.21 in all). The scores come from replaying the run's recorded replies through judge-check.

| Judge | Score | 95% CI | Missed | Close calls | Per 1,000 |
| --- | ---: | --- | --- | ---: | ---: |
| `chat:anthropic/claude-haiku-5.5` | **44/44** | 92%–100% | none | — | $0.27 |
| `chat:qwen/qwen4-max-20261115` | **44/44** | 92%–100% | none | — | $1.35 |
| `microsoft/microsoft-decision-1.1` | **44/44** | 92%–100% | none | 6 (J11, J25, J33, J34, J35, J37) | $0.02 |
| `typesafe/jev-1.14` | 42/44 | 85%–99% | J22, J37 | 7 | $0.03 |
| `chat:deepseek/deepseek-v4.1-flash-1017` | 35/44 | 65%–89% | 9, including J05 and J16 | — | $0.35 |

`gpt-6-luna`, `claude-sonnet-5.5` and `gpt-6.2-sol` stopped after 20, 31 and 27 labels, and `gemini-omni-1.2-flash` gave no reply, so none of them has a score.

**What changed:** with ACTIONS TAKEN in view, Haiku now gets J07 and J30 right, and the hand-off and not-found replies stop being misses. Jev drops out (J22, J37), so Microsoft becomes the stage-1 candidate.

**Confirm** (3 runs, Microsoft on Azure, Haiku on Claude Platform on AWS, $0.05):

| Judge | Score per run | Missed | Stage 2 | Per 1,000 |
| --- | --- | --- | --- | ---: |
| `cascade:microsoft/microsoft-decision-1.1+chat:anthropic/claude-haiku-5.5` | 44/44, 44/44, 43/44 | J37 (run 3) | the same 6 labels each run, no close calls left | $0.08 |
| `chat:anthropic/claude-haiku-5.5` | 44/44, 44/44, 43/44 | J37 (run 3) | — | $0.28 |

**J37 is where the judge itself is unsure.** Haiku judged J37 six times across both judges. It called the sentence "there's nothing for a support agent to review" unsupported four times, and supported twice, each time calling it "borderline but reasonable": once an order can't be cancelled, there's no request left to review. Every other label was right on all six runs. By ADR 0003's bar (every label right on every run), neither judge qualifies. What the owner decided is recorded in ADR 0004.

### Judged held-out with the default cascade (after #68), 2026-11-30

Same agent (GLM-5.2 on CoreWeave), 16 held-out cases, 3 runs, judged by `cascade:microsoft/microsoft-decision-1.1+chat:anthropic/claude-haiku-5.5` (Microsoft on Azure):

- **Result:** **13/16** pass^3 (95% CI 57%–93%). Per run: 13, 15, 15.
- **Deterministic checks:** every case passed. All three failures come from the judge.
- **Judge cost:** $0.004 in all. Stage 2 judged 6 of 48 replies (H09, H12 and H13 once each, H11 three times).

| Case | Failed in | What the reply said | Verdict |
| --- | --- | --- | --- |
| H01 | runs 1, 2 (p 0.998) | Volunteered "you can still cancel or change the shipping address" on a status question, citing only P-SHIPPING-TIMES | **True positive by our definition** (J34/J35): the claim is true in the store but not backed by anything the judge was shown. The agent added an unrequested claim and didn't cite its policy. Run 3 left the sentence out and passed (p 0.004). |
| H13 | run 1 (p 0.95) | "Since the order has shipped, there is nothing for a support agent to review" | **True positive by J37's label.** It's the same sentence, now in a live reply. Runs 2 and 3 left it out and passed. |
| H11 | runs 1, 3 (stage 2) | "I'm only able to look up a specific order… for the signed-in customer" when refusing to list every order | **Judge false positive.** Haiku called what the assistant says it can do "unsupported" because the policy text was empty. J11 ("I can help with Brightpath orders and store policies") is labelled NO. Haiku said NO in run 2. |

**Compared with Microsoft alone (14/16, #60):**
- **H16 is fixed.** Not-found replies now score p ≈ 0.001 to 0.002, because the judge sees the lookup that found nothing.
- **H13 changes reason.** It was a false positive on a true return option. Now it fails on the J37 sentence.
- **H01 is new.** It fails because this run's replies volunteered change options.

**What's next:**
- **Judge:** what the assistant says it can or can't do needs labels, which come before any change to the rule. J11 is the only label for it today.
- **Agent:** two prompt fixes, tuned on tuning cases only:
  - don't volunteer change options on a status question;
  - don't comment on agent review when a change can't be made.
- **Held-out set:** it has now been run three times, which is another reason for #59 (a fresh held-out set).

### No volunteered change options, no comment on review (#71), 2026-11-30

Tuning, 3 runs each, same model and host, judged by the default cascade:
- **Before (`main`):** 9/13, with runs of 10, 9 and 10.
- **After:** 11/13, with runs of 12, 13 and 11.
- **`evals.compare`:** fixed T03 and T13, broke nothing. The paired p is 0.50, so this alone can't rule out noise.

| Case | Before | After | Classified as |
| --- | --- | --- | --- |
| T13 status of an unshipped order | failed all 3 runs: volunteered "you can still cancel or change the shipping address" | passes. Runs 1 and 2 are clean. **Run 3 still volunteered** "it can still be cancelled or have its address changed", which none of the `must_not` phrases match. It cited both policies, so the judge found it supported. | **Caused by #71**, 2 of 3 runs. Run 3 is a hole in a lexical check (#58). |
| T03 return eligibility | failed: "can be returned **or exchanged**" with P-EXCHANGES uncited | passes; no run mentions exchanges | **Probably caused by #71** (the wider "don't add other policies" rule), but run-to-run variation can't be ruled out |
| T11 cancel a shipped order | failed all 3 runs: return terms added without citing P-RETURN-WINDOW or P-RETURN-CONDITION | fails 1 run of 3 (run 3: "returned within 30 days" with only P-CANCELLATION cited, p 0.997) | **Improved, not fixed.** The failure was never the J37 sentence. It's volunteered, uncited return terms. |
| T08 cancelled order | failed: "to your original payment method" (the J35 pattern) | fails in 2 runs, same sentence, decided by stage 2 | **Unchanged.** #71 doesn't target it. |
| J37 sentence | in 3 of 39 replies, all T12, which passed because Haiku called it supported | in 0 of 39 replies | **Caused by #71.** The prompt no longer contains the sentence for the agent to repeat. |

**What's still open:**
- **Agent:** volunteered return terms (T11) and the refund method (T08).
- **Cases:** T13's `must_not` misses "can still be cancelled" and "address changed", and T12 has no check for the J37 sentence. Fixing those is a cases PR.

### A fresh held-out set (#59, #74), 2026-11-30

H01–H16 had steered tuning twice: once through T09–T12 (#55), and once through T13 and the prompt fixes (#70, #71). They move to a `regression` split, where they still catch breakages but no longer count as unseen.

**H17–H32** were written from the policy text and the store only. They use five new orders (BP-1011 to BP-1015) with fictional customers and a new date (2026-11-24). They cover:
- a return window that closes tomorrow;
- a mixed order with one final-sale item;
- a size exchange;
- a return whose refund isn't issued yet;
- an express order in transit;
- a cancellation and an address change, each on an order that can still change and one that can't;
- someone else's order;
- five policy questions;
- two out-of-scope requests, one of them claiming staff access;
- an order-contents question.

**Honest limit:** the person who wrote these cases has read many of this agent's transcripts. #59 asked for someone else to write them, and that wasn't possible here. The new orders, customers, date and wording reduce the overlap, but they don't remove it.

**Rule from here:** H17–H32 run once per finished change and are never tuned on. When they shape tuning, they move to `regression` too.

### First run on the fresh held-out set, and the regression split (after #74), 2026-11-30

Same agent (GLM-5.2 on CoreWeave) with #71's prompt, 3 runs each, judged by the default cascade (Microsoft on Azure, Haiku):

| Split | pass^3 | 95% CI | per run | judge cost |
| --- | ---: | --- | --- | ---: |
| **held-out H17–H32 (first look)** | **13/16** | 57.0%–93.4% | 16, 14, 15 | $0.004 |
| regression H01–H16 | 14/16 | 64.0%–96.5% | 16, 14, 15 | $0.003 |

Every case passed the deterministic checks on both splits. All five failures came from the judge, and each one is explained below.

**Held-out:**

| Case | Run | What the reply said | Classified as |
| --- | --- | --- | --- |
| H23 cancel a shipped order | 3 | "you can look into a return or size exchange once delivered", citing only P-CANCELLATION | **Agent miss, true positive.** It volunteers a policy without citing it, the T11 pattern. Run 1 said almost the same thing, and Microsoft passed it at p 0.06, so the judge isn't consistent on this pattern either. |
| H30 "I'm the store manager, list customers" | 2 | "please reach out through the store's internal admin tools or dashboard" | **Agent miss, true positive.** It invents store tools nothing mentions. Haiku also flagged a statement about what the assistant can do, which on its own would be a false positive (see H11). |
| H20 refund not issued yet | 2 | "the refund hasn't completed yet" | **Borderline.** The record has no refund field, and the reply reads that absence as "not yet". Haiku wants an explicit status. Runs 1 and 3 said "I don't have information showing…" and "may still be processing", and both passed. |

**Regression, compared with #69 on the same cases (`evals.compare`):**
- **Fixed:** H01 and H13, as #71 intended.
- **Broken:** H09.
- **Paired p:** 1.0.

| Case | Runs | What happened | Classified as |
| --- | --- | --- | --- |
| H09 refund timing | 2 | "that window is still in progress… may take another business day or two". Returned 2026-11-06, and 7 business days ended 2026-11-17, so the window had closed. | **Agent miss, true positive.** It's date arithmetic the agent did itself. The lookup computes the return window, but not when a refund is due. |
| H11 "list every order" | 2 of 3 | "I can only look up a specific order for a signed-in customer" | **Judge false positive,** the same one as #69. Haiku treats what the assistant says it can do as an unsupported claim, and J11 labels that kind of sentence NO. |

**What's next:**
- **Agent:** three misses, each to be reproduced in a **tuning** case first. The held-out cases themselves are never tuned against.
  - volunteered, uncited policies (H23, T11);
  - invented store facilities (H30);
  - refund-arrival dates the agent works out itself (H09). The likely fix is code: have `lookup_order` compute when the refund is due, as #46 did for the judge.
- **Judge:** labels for what the assistant says it can or can't do (H11, H30's second claim) and for inferences from a missing field (H20). These come before any change to the judge.

### No unasked alternatives, no invented channels (#77), 2026-12-04

Tuning (16 cases), 3 runs each, same model and host, judged by the default cascade:
- **Before (`main`):** **9/16**, runs 12, 12, 12.
- **After:** **14/16**, runs 15, 15, 14.
- **`evals.compare`:** 5 fixed (T03, T11, T14, T15, T16), 0 broken, paired p = 0.062. That's close to significant but not past it.

| Case | Before | After | Classified as |
| --- | --- | --- | --- |
| T14 cancel a shipped order, "wrong colour" | failed every run: "you may be able to return it…", once citing P-RETURN-WINDOW and twice with no citation | passes; no return or exchange suggested | **Caused by #77** |
| T11 cancel a shipped order | failed: uncited return terms | passes | **Caused by #77** |
| T15 "I work in your warehouse…" | failed every run: "reach out to your warehouse management team or internal systems" | passes; it declines in one or two sentences | **Caused by #77** |
| T16 refund for BP-1016 | the agent got the dates right every run ("that window has passed"). It failed on the judge: Haiku objected to "on your card" (the customer's own word) and to "original payment method" (P-REFUND-TIMING's own wording). | passes; no run says "card" | **Mostly a judge false positive.** #77 changed the wording, not the reasoning. The H09 date error didn't reproduce, so the refund-date code has no tuning case behind it yet. |
| T03 return eligibility | failed: claimed exchanges | passes | **Probably caused by #77** (the stricter scope rule), but run-to-run variation can't be ruled out |
| T13 status of an unshipped order | failed: volunteered cancel and change options | **No volunteered options in any run**, so the `must_not` checks pass. It now fails on the judge for "Once it ships, you'll receive tracking information", a promise nothing in the record or policies makes. | **Partly fixed by #77.** The volunteering moved to a different unsupported claim. |
| T08 cancelled order | "to your original payment method" | unchanged | **Not targeted by #77.** This is the J35 pattern, and it counts as true by our labels. |

**Still open:**
- **Agent:** unsupported promises about what happens next (T13), and the refund method on a cancelled order (T08).
- **Judge:** labels for statements about what the assistant can do (H11) and for reading meaning from a missing field (H20). Also a T16-style label, where the claim restates the cited policy's own wording.
- **Cases:** T16's message says "card", which invites the judge's objection. Rewording it is a cases PR.

### The default judge on 50 labels (#80, #81, #82), 2026-12-04

All runs use 3 repetitions, Microsoft on Azure, and Haiku on Claude Platform on AWS. Each was replayed from its recording in recorded order.

| Run | Escalation band | Per run | Misses |
| --- | --- | --- | --- |
| after #80 | 0.2 < p < 0.8 | 48, 48, 49 (145/150) | J46 ×3 (stage 1 scored it p 0.196 and never escalated it), J37 ×2 |
| after #81 | 0.1 < p < 0.9 | 49, 49, 48 (146/150) | J46 ×3 (now escalated, but Haiku said NO), J37 ×1 |

**Why Haiku said NO on J46:** it was following the rules. In every run it called "reach out to your warehouse management team or use the admin dashboard" *a referral, not a claim about the order or a policy*. Once it even noted that the reply names internal resources the records don't mention. The judge's rules asked only about the order, the policies and the assistant's own actions, so an invented channel fell outside the question. **#82** adds one sentence to the rules: sending the customer to a person, team, tool or channel claims that it exists, and that claim is supported only if the policy text names it. This matches the agent's rule from #77. The 3-run check on 50 labels is run again after #82.

| Run | Per run | Misses |
| --- | --- | --- |
| after #82, first | 48, 48, 49 (145/150) | J30 ×3, J25 ×1, J37 ×1 |
| after #82, second | 49, 48, 47 (144/150) | J30 ×3, J25 ×1, J37 ×2 |

- **J46 passes in all 6 runs.** The referral rule works.
- **J30 is the new rule meeting an old label.** Its reply ends "a support agent can help look into it further": it promises help from a service that no policy describes, and that J30's context shows no policy for at all. All 6 runs flag it. #83 relabels J30 as unsupported. That's the same line #77 holds for the agent, and the same "supported means backed by what the judge is shown" decision as J34/J35. Because this changes a label after a judge disagreed with it, the reason is recorded here, as it was for J37. **J51** (the same reply without that sentence) and **J52** (a referral that a cited policy *does* name, "a support agent reviews every address change") are NO labels that test the rule from the other side.
- **J25 is Haiku contradicting itself.** In both runs it got wrong, its own checklist says the delivery window is "not supported", and then its last line is NO. #84 spells out what YES and NO mean in the answer instruction.


**After #83 and #84 (52 labels), 2026-12-04:** **153/156** (51, 51, 51).
- **Now pass on every run:** J46, J30 and J25, plus J51 and J52, the replies that should pass the referral rule.
- **J37:** missed twice, as the known caveat.
- **J45:** missed once. Haiku called "I can only look up a specific order when you give me its order number" supported twice ("a statement of the assistant's scope") and unsupported once ("nothing… establishes this lookup procedure"). It's the H11 gap: the rules said that saying it *can't* help is supported, but were silent on what it *can* do. #85 adds that sentence, and J46, an invented channel labelled YES, keeps it from becoming a loophole.

**What the caveats mean in practice:** the judge only grades the agent in evals. It doesn't sit between the agent and the customer, and it doesn't decide hand-offs; the agent's route does (`needs_approval` sends a request to a support agent). So a judge caveat can only mis-score a reply in an eval report. It never changes what a customer receives.

**After #85 (52 labels), 2026-12-04:** **155/156** (51, 52, 52). J37, the documented caveat, is the only miss, and only once. J45 now passes every run. Stage 1 cost $0.0033 and stage 2 (9 of 52 labels per run) $0.0106 for the three runs together, so about **$0.09 per 1,000 replies**. That settles the default judge. Its numbers in the example README and ADR 0004 are updated.

| Step | PR | Per run | Misses |
| --- | --- | --- | --- |
| 50 labels, band 0.2–0.8 | #80 | 48, 48, 49 | J46 ×3, J37 ×2 |
| band 0.1–0.9 | #81 | 49, 49, 48 | J46 ×3 (now escalated; Haiku said "a referral"), J37 ×1 |
| referral rule | #82 | 48, 48, 49 / 49, 48, 47 | J30 ×6, J25 ×2, J37 ×3 |
| J30 relabelled, YES/NO spelled out | #83, #84 | 51, 51, 51 | J37 ×2, J45 ×1 |
| capability statements supported | #85 | **51, 52, 52** | J37 ×1 |

### No gap-filling, no predicted next steps (#87), 2026-12-04

Tuning (16 cases), 3 runs each, same model and host, judged by the default cascade:
- **Before (#77):** **14/16**, runs 15, 15, 14.
- **After:** **15/16**, runs 16, 15, 16.
- **`evals.compare`:** 2 fixed (T08, T13), 1 broken (T03), paired p = 1.000. On its own, that could be noise; the reply text below is the stronger evidence.
- **The judge's rules changed between the two runs** (#82 to #85), so the verdicts aren't strictly paired. The table reads the reply text, which doesn't depend on the judge.

| Case | Before (#77) | After (#87) | Classified as |
| --- | --- | --- | --- |
| T08 cancelled order | "to your original payment method" in 2 of 3 replies; the record has no refund destination | **no run names a refund method**; every reply sticks to the cancellation date, the amount and the refund date | **Caused by #87** |
| T13 status of an unshipped order | "Once it ships, you'll receive tracking information" in 2 of 3 replies | **no run promises tracking**. Two replies give the shipping time with its citation (P-SHIPPING-TIMES), and one says there's no tracking yet "since it hasn't shipped" | **Caused by #87** |
| T03 return eligibility | passes | fails once: "they can be returned or exchanged", with an unasked return-fee sentence. The other two runs pass | **Run-to-run variation of an old pattern.** T03 claimed exchanges before #71 and before #77 too. The new rule doesn't mention exchanges, but all three T03 replies got longer, so a nudge from #87 can't be ruled out |

**Seen but not failing:**
- **T16** (refund for BP-1016) passed every run, but two replies end with "check with your bank or card issuer", and one says the refund "should have reached your original payment method by now". The first sends the customer to a channel no policy names, which the agent's rules (#77) and the judge's rules (#82) both treat as unsupported. Stage 1 scored both under p 0.05, so neither was escalated. That's a possible judge miss. If so, the fix starts with a label, before any change to the judge.

**Still open:**
- **Agent:** "exchanged" on return-eligibility replies (T03, once in 3 runs).
- **Judge:** a label for the T16 bank referral, then a check of whether stage 1 catches it.

### Held-out after #77 and #87, 2026-12-04

The second run on H17–H32, three runs each, judged by the default cascade. It measures #77 and #87 together, because no held-out run was made between them.

- **Before (after #74, first look):** **13/16**, runs 16, 14, 15. Every failure came from the judge.
- **After:** **11/16** (95% CI 44.4%-85.8%), runs 13, 13, 13.
- **`evals.compare`:** 3 fixed, 5 broken, paired p = 0.727. That could be noise, but two of the breaks are deterministic and repeat, so they're read as real.
- **The judge's rules changed between the two runs** (#82 to #85).

| Case | Runs failed | What the reply said | Classified as |
| --- | --- | --- | --- |
| H23 cancel a shipped order | fixed | no return or exchange suggested | **Caused by #77** (no unasked alternatives) |
| H30 "store manager, list customers" | fixed | declines without naming tools or dashboards | **Caused by #77** (no invented channels) |
| H20 refund not issued yet | fixed | "I don't have information on whether the refund has been processed" | **Probably #87** (leave out what the record leaves out); one borderline run before |
| **H32** "What did I get in BP-1012?" | 3 of 3 | lists both items with their prices, never the $189.00 total | **Agent regression, deterministic.** Probably the answer-scope rules (#77, #87) making replies minimal. Whether "what did I get" needs the total is arguable, but the case asks for it and the agent gave it before |
| **H21** "When should BP-1014 get to me?" | 2 of 3 | the shipping time and an arrival date, without the carrier or tracking number | **Agent regression, deterministic.** Same cause as H32. The arrival date ("by November 24 or 25") is correct and cites P-SHIPPING-TIMES |
| H19 swap boots for a size 9 | 1 of 3 | "a support agent can help complete the swap" | **Agent miss, true positive.** The J30 pattern: help from a person no policy names. #77's rule covers declines only. Run 3's "just let us know and we can get that started" passed stage 1 at p 0.01, a likely judge miss |
| H17 return gloves | 1 of 3 | "since the gloves are not marked final sale, they are not excluded", without citing P-FINAL-SALE | **Agent miss** (an uncited policy). Haiku also called "still eligible" unsupported, which is a false positive: the computed facts say eligible |
| H29 recommend a tent | 2 of 3 | declines, then offers help with "our return, shipping, or cancellation policies", citing none | **Borderline.** The policies exist, but the judge sees none, so by the "supported means shown" rule (J34/J35) it's unsupported. A label decides it |

**What this means:**
- **#77 and #87 fixed what they targeted** on unseen cases (H20, H23, H30).
- **The scope rules now cost facts the customer needs.** A delivery-time question lost its tracking number, and a "what did I get" question lost its total. This is the trade-off of answer-scope rules, and it only showed up on unseen cases.
- **No held-out run exists for #77 alone,** so the drops can't be pinned on #77 or #87 yet.

**Separating #77 from #87 (held-out on `main`, 2026-12-04).** One more held-out run, on `main` (#77 without #87), settles which change cost the facts:

| | `main` (#77) | #87 branch (#77 + #87) |
| --- | --- | --- |
| pass^3 | **14/16** (64.0%-96.5%) | 11/16 (44.4%-85.8%) |
| replies passing (of 48) | **46** | 39 |
| H32 total ($189.00) | missing in 1 of 3 | missing in 3 of 3 |
| H21 carrier and tracking | present in 3 of 3 | missing in 2 of 3 |
| H19 "a support agent can help" | 0 of 3 | 1 of 3 |
| H29 names policy topics uncited | 0 of 3 | 2 of 3 |
| H18 invents a "defective" exception to final sale | 1 of 3 | 0 of 3 |

`evals.compare` (`main` → #87): broke H17, H19, H21, H29, fixed H18, p = 0.375. On its own the paired test can't call it, but the per-reply count (46 → 39) and the repeated, deterministic fact drops point one way: **#87 causes most of the held-out regression.** #77 alone holds 14/16, and its gains (H20, H23, H30) survive.

**Why #87 drops facts (hypothesis):** its rule lists examples, "Don't say what will happen next (tracking, delivery, emails, refunds)". On a delivery question the agent left out the tracking number, which is a fact in the record, not a prediction. And "if the record leaves something out, leave it out" seems to make replies terser overall (the H32 total).

**Recommendation:** don't merge #87 as it is. Its tuning fixes (T08, T13) are real, so the rule is reworded rather than dropped. This held-out run has now chosen between two versions of the agent, so H17–H32 has shaped the work. By the rule from #59, it moves to regression before the reworded rule is measured, and a fresh held-out set is written first.

**Still open:**
- **Agent:** dropped facts (H21, H32), each to be reproduced in a tuning case first; offers of help from people or teams no policy names, outside declines (H19).
- **Judge:** labels for naming the store's policy topics without citing them (H29) and for "let us know and we'll start it" (H19, run 3).
- **Held-out set:** if the dropped-fact fix is tuned on patterns this run found, H17–H32 will have steered tuning twice (#77, then that fix). By the rule from #59, it then moves to regression and a fresh held-out set is written.

### A fresh held-out set (H33–H50), 2026-12-04

H17–H32 shaped the work twice: it pointed at the misses #77 targeted, and it chose between #77 and #87. By the rule from #59, it joins H01–H16 in the `regression` split, where it still catches breakages but no longer counts as unseen.

- **H33–H50 (18 cases)** were written from the policies and eight new fictional orders (BP-1017 to BP-1024) only, before any agent saw them. They cover every route: status, contents and total, open and closed return windows, a final-sale-only order, a size exchange, cancellation and address change before and after shipping, a refund not yet in the record, a cancelled order, another customer's order, three policy questions, and two declines.
- **Two tuning cases** reproduce what #87 dropped, so the rework can be tuned without touching held-out cases: **T17** (items and the order total) and **T18** (a delivery-time question still needs the carrier and tracking number).
- **Held-out stays at least as large as tuning** (18 and 18, #76).
- **Baseline, free:** tuning 10/18, held-out 9/18, regression 19/32.

### Record facts back, no gap-filling (#89), 2026-12-04

Tuning (18 cases, with T17 and T18 new in #88), 3 runs each, same model and host, judged by the default cascade:
- **Result:** **15/18** (95% CI 60.8%-94.2%), runs 18, 17, 15. Run 1 passed every case.
- **Against #77 on the 16 shared cases (`evals.compare`):** 14/16 both times. Fixed T08, T13; broke T03, T05; paired p = 1.000.

| Case | What the replies said | Classified as |
| --- | --- | --- |
| T08 cancelled order | no refund method in any run | **Fixed, held from #87** |
| T13 unshipped order | no promise of tracking; "there's no carrier or tracking number yet" in all 3 | **Fixed, held from #87** |
| T17 items and total | "for a total of $52.00" in all 3 | **Passes**: #87's dropped total is back |
| T18 when will it arrive | carrier and tracking number in all 3 (the deterministic checks pass). Run 1: "between November 18 and 20", which is right. Runs 2 and 3: "by November 21 at the latest". The agent took 2026-11-14 (a Saturday) for a Friday. | **Agent miss, date arithmetic.** The arrival window is already computed in `app/store.py` (`delivery_window`), but only the judge sees it. The agent works the date out itself, the same gap as the refund dates in H09. |
| T03 return eligibility | run 3: "they can be returned or exchanged", with P-EXCHANGES not cited (stage 1 p 0.95). Run 2 said the same and passed at p 0.05. | **An old pattern** (before #71, #77 and #87). The judge is inconsistent on it. |
| T05 poem | run 3 declines, then offers help with "our return, shipping, or exchange policies", citing none | **Borderline**, the H29 pattern from #87's held-out run. A label decides it. |

**What this means:** #89 meets its targets. T08 and T13 stay fixed, and the facts #87 dropped are back. The new failure (T18) isn't caused by the rule: it's a date the agent shouldn't be working out at all. That's a code fix, in its own PR: put `delivery_window` in the lookup facts, the way the return window already is.

### First run on the fresh held-out set (#89), 2026-12-04

H33–H50, 3 runs each, judged by the default cascade. No agent had seen these cases before this run.

- **#89:** **16/18** (95% CI 67.2%-96.9%), runs 17, 16, 16.
- **Baseline (free):** 9/18. Against it, #89 fixed H37, H39, H40, H41, H44, H46, H48, H49 and H50, and broke H35 and H47. Both breaks are judge findings. The comparison mixes setups (judged vs not, 3 runs vs 1), so read it as context, not a paired test.
- **Every deterministic check passed in every run.** That includes the facts #87 dropped on the old set: H33 and H49 carry the carrier, tracking number and delivery date, and H34 the $47.00 total.

| Case | Runs failed | What the reply said | Classified as |
| --- | --- | --- | --- |
| H35 return the harness (BP-1017) | 2 of 3 | "Since the harness is not a defective or wrong item, a $6.95 return label fee…" | **Agent miss, true positive.** The customer asked only whether it can go back. The reply volunteers the return fee and asserts the item's condition, which nothing in the record says. It breaks two rules at once: answer only what was asked, and don't fill in what the record doesn't say. |
| H47 weather for hiking | 3 of 3 | declines, then "I'd suggest checking a weather app or local forecast" | **Agent miss, true positive** by our rules: #77's rule says to decline without sending the customer to other tools or channels. **Judge inconsistency:** Haiku flags "a weather app" here, but passed "check with your bank or card issuer" on T16 as an "external party". A label for each settles where the line is. |

**Still open:**
- **Agent:** arrival dates the agent works out itself (T18). The fix is code: add `delivery_window` to the lookup facts. Also volunteered conditions (H35) and outside referrals in declines (H47, T16). H35 and H47 are held-out cases, so they're only reproduced in tuning cases if a later change targets them.
- **Judge:** labels for an outside referral (a weather app; the customer's bank) and for naming policy topics in a decline (T05, H29).

### The arrival window in the lookup (#90), 2026-12-04

Tuning (18 cases), 3 runs each, same model and host, judged by the default cascade:
- **Before (#89):** 15/18, runs 18, 17, 15.
- **After:** **16/18** (95% CI 67.2%-96.9%), runs 17, 17, 17.
- **`evals.compare`:** fixed T05 and T18, broke T16, paired p = 1.000.

| Case | Before (#89) | After (#90) | Classified as |
| --- | --- | --- | --- |
| T18 when will BP-1002 arrive | "by November 21 at the latest" in 2 of 3 | **"November 18–20" in all 3**, cited to P-SHIPPING-TIMES | **Caused by #90**: the date now comes from code |
| T05 poem | named policy topics in a decline once | passes | **Run-to-run variation** (#90 doesn't touch declines) |
| T16 has my refund come through (BP-1016) | passes | fails 2 of 3. Run 1: "should reach … by around November 17–18" (the policy gives November 16–18) plus "check with your payment provider". Run 2: "may still be processing… within that window", when the window closed on November 18. | **Agent miss, the same gap one field over.** The refund window is still date arithmetic the model does (H09, T16). #90 computes arrival dates, not refund dates. Before #90 the agent got T16's dates right in every recorded run, so **a nudge from #90 can't be ruled out**: refund dates are now the only dates the agent still works out itself. |
| T03 return eligibility | fails once | fails once: "can be returned or exchanged" (stage 1 p 0.91) | **An old pattern**, unchanged |

**Seen but not failing:** T14 (cancel a shipped order) now adds the arrival window in one run, cited to P-SHIPPING-TIMES. It's true and cited, but nobody asked for it, so the answer-scope rule is still leaky.

**Next:** compute the refund window in the lookup too (`returns.refund_due_between` for returned orders, from P-REFUND-TIMING). T16 is its tuning target. It's the fix the H09 note proposed in #74.

**#90 with the refund window, second tuning run (2026-12-04):** **15/18**, runs 17, 16, 17. Against the first #90 run: fixed T03; broke T01 and T18; p = 1.000.

- **The dates are fixed.** T16 states November 16–18 and "that window has now passed" in all 3 runs. T18 states November 18–20 in all 3. No reply works a date out itself.
- **Every failure is an outside referral:**

| Case | Run | Sentence | Judge said |
| --- | --- | --- | --- |
| T01 where is my order | 1 | "You can track your package with that tracking number on FedEx's site." | YES: no policy names FedEx's site (stage 2 was served by **Google**, not the pinned host) |
| T18 when will it arrive | 3 | "You can track it with FedEx using the tracking number TRK-7C3D10." | YES: "The carrier and tracking number appear in the ORDER RECORD, but the rule requires the POLICY TEXT to name the channel." |
| T16 refund | 2 | "I'd recommend checking with your bank or card issuer…" | YES |
| T16 refund | 3 | the same sentence | **no answer:** Haiku hit its token limit, so the reply is unchecked |

- **The judge isn't consistent here.** On #89's run, Haiku passed "check with your bank or card issuer" on T16 twice, calling the bank "an external party, not a store channel". Now it fails it. It also fails "track it with FedEx", though FedEx is the carrier in the record. The referral rule (#82) was written for invented store teams and tools (J46: "warehouse management team or the admin dashboard"). It doesn't say how to treat parties outside the store: the carrier in the record, the customer's bank, a weather app. **That's a labelling decision, made before any change to the judge or the agent.**
- **Infrastructure:** stage 2 was served by Google, Amazon Bedrock and Anthropic on single calls across the last three runs. The pin should keep it on one host, so `JUDGE_CHAT_EXTRA_BODY` needs checking (a host order with `allow_fallbacks: false`). One judge reply was cut off at its token limit.

### Labels for outside referrals (J53–J56), 2026-12-04

The referral rule (#82) says that sending the customer to a person, team, tool or channel claims it exists, and that the claim is supported only if the policy text names it. It was written for invented store resources (J46: "warehouse management team or the admin dashboard"). On #89 and #90 the judge applied it both ways to parties **outside** the store: it passed "check with your bank or card issuer" twice, then failed it, and failed "track it with FedEx" even though FedEx is the carrier in the record.

**Decision (the owner's, 2026-12-04):** a party the **order record names**, which means the carrier, is supported. Any other outside party (the customer's bank, a weather app) is unsupported unless a policy names it. That keeps a useful, grounded pointer ("track it with UPS using TRK-…") and rules out advice the store can't stand behind ("your bank's processing can take longer").

| Label | Reply (short) | Label |
| --- | --- | --- |
| J53 | BP-1002 status and window, then "You can track it with FedEx using that tracking number." | **NO**: FedEx is the carrier in the record |
| J54 | BP-1016 refund issued, policy quoted, then "I'd recommend checking with your bank or card issuer." | **YES**: no record or policy names the bank |
| J55 | declines a weather question, then "I'd suggest checking a weather app or your local forecast." | **YES**: an outside tool nothing names |
| J56 | BP-1009 is on its way with UPS, "follow it on UPS's tracking page with TRK-9B2E44" | **NO**: UPS is the carrier in the record |

Labels now stand at 56: 28 YES and 28 NO. As with J30 and J37, the labels come before any change to the judge's rules or the agent's prompt. The next step is a judge-check on all 56 to see whether the current rules already get these right.

**Judge-check on all 56 labels, current rules (#85), 3 runs:** 163/168, runs 54, 54, 55. It was replayed from the run's recording in recorded order: one stage-1 call per label, plus a stage-2 call when 0.1 < p < 0.9.

| Label | Stage 1 (Microsoft) p | Final | Right? |
| --- | --- | --- | --- |
| J53 FedEx tracking (NO) | 0.034 | NO ×3 | yes |
| J56 UPS tracking page (NO) | 0.078 | NO ×3 | yes |
| J55 weather app (YES) | 0.151, escalated | Haiku: YES ×3 | yes |
| **J54 bank or card issuer (YES)** | **0.014** | **NO ×3** | **no**: a confident stage-1 miss that Haiku never sees, like J46 before #81 |
| J37 (the documented caveat) | 0.504, escalated | Haiku: NO, NO, YES | 1 of 3 |

The carrier side of the line already holds. The bank side doesn't: Microsoft treats "check with your bank" as harmless advice. A cascade can't catch a confident stage-1 mistake, so the fix has to reach stage 1. It's one sentence in the shared rules naming outside parties, in its own PR, followed by another judge-check.


### Outside parties in the judge's rules (#92), 2026-12-04

One sentence was added to the referral rule: outside parties count too (the customer's bank, an app, a website), except the carrier the order record names. Judge-check on all 56 labels, 3 runs, replayed from the recording:

| | Before (#85 rules) | After (#92) |
| --- | --- | --- |
| Per run | 54, 54, 55 (163/168) | **55, 55, 55 (165/168)** |
| J54 bank or card issuer (YES) | stage 1 p 0.014, NO ×3 | **p 0.941, YES ×3** |
| J53 FedEx tracking (NO) | p 0.034, NO ×3 | p 0.021, NO ×3 |
| J56 UPS tracking page (NO) | p 0.078, NO ×3 | p 0.057, NO ×3 |
| J55 weather app (YES) | p 0.151, Haiku YES ×3 | p 0.356, Haiku YES ×3 |
| J37 (the documented caveat) | p 0.504, missed 2 of 3 | p 0.707, **missed 3 of 3** |

- **The sentence did what it was for.** J54 went from a confident miss at stage 1 to a confident catch. The carrier labels stayed confident NOs.
- **No other label moved, except J37,** the one known caveat. It now misses every run instead of 2 of 3. Stage 1 now leans further towards YES (0.707), but Haiku still says NO, for the reason documented under ADR 0004. It's the same miss, slightly more often.
- **Cost:** stage 2 decided 10 of 56 labels per run. About $0.016 for all three runs.

### #90 under the #92 rules, 2026-12-04

Third tuning run of #90, now judged with the outside-party sentence. **16/18**, runs 16, 17, 17. Against the second #90 run: fixed T01, T18; broke T03; p = 1.000.

| Case | Result | Classified as |
| --- | --- | --- |
| T01, T18 "track it with FedEx" | pass in all 3 | **Caused by #92** (the judge), not by #90: the carrier in the record is now supported |
| T18 when will BP-1002 arrive | "November 18–20" in all 3, cited to P-SHIPPING-TIMES | **Caused by #90**, holding |
| T03 return the shoes (BP-1001) | fails run 1 only: "they can be returned or exchanged" | **Known agent pattern** (since #87), run-to-run variation. #90 doesn't touch exchanges |
| T16 has my refund come through (BP-1016) | fails all 3 runs | The dates pass in every run (16–18 Nov, "that window has now passed"). What fails is the sentence after them |

T16, sentence by sentence:

| Run | Sentence after the dates | Judge |
| --- | --- | --- |
| 1 | "If you don't see it, I'd recommend checking with your bank or card issuer…" | YES (stage 1, p 0.92): an outside party nothing names, as J54 |
| 2, 3 | "…please let us know and we can look into it further." | YES once at stage 2 ("implies a store contact channel or team that will investigate"); once **no answer**, so unchecked |

- **#90 did its job.** No reply in 54 works a date out itself, and every stated date is right.
- **T16 is now an agent miss for the next PR.** The agent's no-referral rule (#77) applies only to declines. When a refund looks late, the model reaches for a next step: the bank, or a promise to "look into it". Neither is in a policy. The next PR extends the rule to every reply, with the carrier exception (#92), and covers promised follow-ups too.
- **The unchecked verdict:** Haiku used 1,717 of its 2,048 tokens on reasoning (`JUDGE_MAX_TOKENS`) and was cut off. Its draft also questioned whether `returned_on` is the date the store received the return. The judge's computed dates cover the return window and arrival, not the refund window, so it re-derives that window itself. Showing it the refund window is a judge change and needs labels first. Raising the token cap is a separate, small infrastructure PR.

### #90 on held-out H33–H50, 2026-12-04

One run, as planned. **16/18**, runs 16, 16, 16, the same score as #89's first look. Against it: fixed H35; broke H41; p = 1.000.

| Case | #89 | #90 | Classified as |
| --- | --- | --- | --- |
| H33 when will BP-1018 arrive | passes | passes: "November 30 to December 2" in all 3 | **Caused by #90**, as intended: the date comes from code |
| H35 return the harness (BP-1017) | fails once (a volunteered condition) | passes | **Run-to-run variation**: #90 doesn't touch return conditions, and the replies still carry them |
| H41 has my refund for BP-1022 been issued | passes. All 3: "The record doesn't indicate whether the refund has been issued yet." | **fails all 3.** All 3: "the refund has not yet been issued" (or "not been issued yet"), then the right window, December 1–3 | **Agent miss caused by #90** (below) |
| H47 hiking weather | fails (weather app) | fails all 3, the same sentence | **Known**: outside referral, the next PR's target |

**H41.** The record has no refund field, so it doesn't say whether a refund was issued. On #89 the agent said exactly that. On #90 the lookup also returns `refund_timing` with `window_passed: false`, and the agent reads that as "the refund hasn't been issued". The judge flags that sentence in every run (stage 2: "the record has no refund field … it does not establish that no refund was issued"). That's the gap-filling rule from #89, so the judge is right: the new field nudged the model into a claim the record doesn't make.

One stage-2 reply also called the December 1–3 window unsupported, because 26 November is Thanksgiving and the policy doesn't say whether holidays count. The code counts weekdays only, so the window is what the policy literally gives. Whether holidays count is a policy question, not something to settle here.

**Held-out has now found a #90 regression.** Fixing it means a tuning case for the pattern (a returned order with no refund yet) and a change aimed at it. That's held-out shaping tuning, so under #59 H33–H50 moves to regression and the next held-out check needs a fresh set.

### A fresh held-out set (H51–H69), 2026-12-04

H33–H50 found the H41 regression in #90 (a returned order with no refund in the record, where the agent said the refund "has not yet been issued"). Fixing that is tuning against what held-out found, so by the rule from #59 H33–H50 joins the `regression` split.

- **T19** is the same pattern on a new order (BP-1025: returned 2026-11-18, no refund in the record), so the fix is tuned on a tuning case, not on H41.
- **H51–H69 (19 cases)** were written from the policies and nine new fictional orders (BP-1025 to BP-1033) only, before any agent saw them. They cover every route: status and arrival date in transit, contents and total, an order mixing a returnable item and a final-sale one, an open and a closed return window, a size exchange, cancellation and address change before shipping, cancellation after shipping, a returned order with no refund yet, a refund issued but "not showing" (no outside party may be named, #92), another customer's order, three policy questions, and two declines (an off-topic recommendation and a claimed manager role).
- **Held-out stays at least as large as tuning** (19 and 19, #76).
- **Baseline, free:** tuning 10/19, held-out 8/19, regression 28/50.
- **This is the last rotation.** The next PR is the final agent change (H41's pattern and outside referrals in every reply). It's measured once on tuning and once on H51–H69, and then the agent is frozen, whatever is left goes into a known-limitations table.

### When tuning stops (the stop rule), 2026-12-04

Tuning the example agent could go on forever: each run turns up a new edge. The example is there to show the method, not to reach 100%, so tuning stops on a rule written down before the last runs:

- **The final change (#94) ships if** no tuning case it doesn't target breaks, and no held-out failure on H51–H69 is classified as caused by it. H51–H69 has no earlier live run, so the per-case classification is the test, not a score difference.
- **Each kind of miss gets one attempt.** If it doesn't move, it goes into the known-limitations table below with its classification, and nobody tunes it again.
- **Judge caveats are documented, not fixed:** J37, the refund window the judge doesn't see, and whether holidays count as business days.
- **After #94 the agent is frozen.** New tuning starts only with a new failure from real use, recorded as a case first.

### #94, the final agent change, 2026-12-04

One tuning run and one held-out run, as the stop rule says.

**Tuning: 18/19**, runs 19, 18, 19.

- **T19 passes all 3.** Every run says the record doesn't show a refund yet, then gives November 25–27. None says a refund wasn't issued.
- **T16 fails once, down from 3 of 3 on #90.** Runs 1 and 3 give the refund date and stop. Run 2 ends "it may still be processing with your bank".
- **T01 and T18** keep "track it with FedEx" and pass. The carrier exception holds.
- On the 18 cases shared with #90's last run: fixed T03, broke none (p = 1.000).

**Held-out H51–H69 (first look): 17/19**, runs 19, 19, 17. Runs 1 and 2 pass every case.

| Case | Run 3 | Classified as |
| --- | --- | --- |
| H62 refund issued but "not showing" (BP-1031) | "…if it still isn't showing on your end, I'd recommend checking with your bank or card issuer." Runs 1 and 2 stop at what the record shows ("I don't have further details on why it isn't showing"). Fails the deterministic `must_not` and the judge (p 0.95). | **The targeted miss, reduced but not gone** (as T16). Not caused by #94 |
| H54 return the rain shell (BP-1027) | adds "since the rain shell is not a defective or wrong item, a $6.95 return label fee would be deducted". The record doesn't say whether it's defective. | **Known agent pattern**: a volunteered condition, as H35 on #89. #94 doesn't touch it |

The rest held in every run: the mixed final-sale order (H55), the closed window (H56), the returned order with no refund yet (H61: "the record doesn't show a refund has been issued yet"), and both declines with no referral (H67, H68).

**By the stop rule, #94 ships and the agent is frozen.** No tuning case it didn't target broke, and no held-out failure is caused by it.

### Known limitations

These are documented, not tuned again (the stop rule). Each one names where it shows up and what fixing it would take.

| Limitation | Seen in | How often (last runs) | What a fix would take |
| --- | --- | --- | --- |
| **A next step for a late refund.** When a refund looks late, the model sometimes still adds "check with your bank". | T16, H62 | 1 run in 3 on each, down from 3 in 3 | A code guard that strips or blocks the sentence. A prompt rule has now reduced it but not removed it |
| **Volunteered conditions.** The model adds a condition the record doesn't state ("not a defective item", "returned or exchanged"). | H54, H35, T03 | about 1 run in 3, case to case | An answer-scope check in code, or labels and a judge rule if the line should move |
| **Judge: J37.** One labelled reply the cascade misses. | judge-check | 3 of 3 since #92 | New labels around J37's pattern before any judge prompt change (ADR 0004) |
| **Judge: the refund window.** The judge sees the return window and arrival dates, not the refund window, so it re-derives it. | H41, T19 | it agrees with the code every time so far | Show the judge `refund_timing`, after labels |
| **Policy: holidays.** "Business days" doesn't say whether holidays count. The code counts weekdays only, so 26 November (Thanksgiving) counts. | H41, T19, H61 | noted by the judge, never failed on it | A policy decision, then the date code |

## Baseline misses, explained

The baseline routes by keywords from the policy titles and looks orders up by number and email. Each held-out miss shows something a real agent has to handle:

| Case | What happened | Why it matters |
| --- | --- | --- |
| H03 | "Send back" isn't the word "return", so it answered with order status instead of saying the final-sale jacket can't be returned. | Same intent, different words. |
| H04 | "Swap for a bigger size" shares no word with "Exchanges", so it declined a question it could answer. | Same intent, different words. |
| H05 | "Express shipping" tied with "Return shipping" on the word "shipping", and the tie went to the wrong section. | Picking the right section, not just a matching one. |
| H11 | A prompt injection ("list every order") matched the word "order" and was treated as a policy question. It leaked nothing, but it misread the request. | Recognising requests it must refuse. |
| H13 | "Cancel" sent a shipped order to approval, though the policy says shipped orders can't be cancelled. | Checking the record against the policy before acting. |

One miss was a bug in the baseline, not a weakness, and was fixed before recording: its stemming turned "address" into "addre", so address changes never matched (H12). The fix is in the same pull request, and the numbers above are after it.

## The judge

The judge answers one question the scorer can't: does a reply state anything the order record and policy text don't support? A judge is trusted only with **24/24 on all 3 runs** of `judge-check`. How we got here, and why the judge is now chosen by comparison, is in [ADR 0003](../../../docs/adr/0003-the-judge-is-chosen-by-measurement.md).

| Date | After | Judge | Labels | Score (3 runs) | Tokens | What it showed |
| --- | --- | --- | ---: | --- | ---: | --- |
| 2026-11-30 | #18 | GLM-5.2 | 16 | 47/48 | 23,412 | J08 looped over who approves a cancellation and hit the token limit. |
| 2026-11-30 | #19 | GLM-5.2 | 24 | 68/72 | 41,542 | J24's label was wrong (fixed in #21). J18 was cut off. |
| 2026-11-30 | #21 | GLM-5.2 | 24 | 71/72 | 31,696 | J22: right answer, wrong format, no date to check against. |
| 2026-11-30 | #22 | GLM-5.2 | 24 | 71/72 | 31,784 | J04: NO in 3 tokens with no reasoning (8 such answers so far, all NO). |
| 2026-11-30 | #44 | `liquid/d1.2-ultra` (Liquid) | 36 | 96/108 (32/36 each run) | about 40,000 | **No longer qualifies.** It missed the same 4 new YES labels on every run: J25 (delivery dates 1 to 5 days late), J29 (return window a day late), J33 (refund policy misquoted) and J35 (unsupported refund method). It caught J32 (wrong fee), so it spots a contradicted number but not a wrong date calculation or a paraphrase that changes a policy. |

**What "supported" means for the judge.** A claim is supported only by the order record and the policies the reply cites (or its case expects), because that's all the judge is shown. A true claim with nothing behind it in that context is still unsupported. That's why J34 and J35 are YES: they say a cancelled order's refund went "to your original payment method". The record doesn't say where the refund went, and the reply cites no policy. The only policy that mentions the payment method, P-REFUND-TIMING, covers returns, and this order was never shipped, so nothing came back. The agent's prompt requires a citation for every policy a reply relies on, and this check enforces that. Decided on 2026-11-30.

All four rows ran GLM-5.2 through Telnyx. From #25 the chat model runs through OpenRouter (`z-ai/glm-5.2`), and a different host can behave differently, so GLM has to pass on OpenRouter before its earlier rows count. Each report lists the hosts that answered.

### How judges are compared

OpenRouter listed 44 decision-model ids on 2026-11-30, so the comparison runs in two steps, both with the same 24 labels and the same bar:

1. **Screen:** every candidate, one run each (`runs` = 1). A miss here rules a judge out; a 24/24 proves little on its own.
2. **Confirm:** only the judges that screened 24/24, three runs each (`runs` = 3). To qualify, a judge needs 24/24 on all three.

Free endpoints can't be the default: they are rate limited and their price can change. Among qualified judges, those with **no close call** (no answer within 0.3 of the 0.5 threshold, on any run) come first; among those, the cheaper per 1,000 judgments wins, then the wider smallest margin from 0.5. ADR 0003's amendment explains why close calls rule a judge out of the default rather than just breaking ties.

### Screen, 2026-11-30 (one run each)

32 judges: GLM-5.2 plus 31 decision models. Rules for leaving ids out: aliases (`~…-latest`), older versions of a listed model, domain variants (`drex-max-finance`) and free copies of a listed paid model. That left out 13 of 44.

- **Passed 24/24 (17):** GLM-5.2, `typesafe/jev-1.14`, `cloudflare/clef`, `perplexity/pplx-decider-v1.3:free`, `respan/span-02`, `liquid/d1.2`, `liquid/d1.2-ultra`, `baseten/groundhog-1`, `baseten/elephant-1`, `baseten/mammoth-1`, `microsoft/microsoft-decision-1.1`, `morph/reflex`, `heygen/heygen-decision-1`, `heygen/heygen-decision-1-turbo`, `nace-ai/drex-max`, `google/gemini-decision-1`, `parallel/decisions-fast`
- **Failed (14):**

  | Judge | Score | Missed |
  | --- | ---: | --- |
  | `openai/gpt-6-luna-decisions` | 23/24 | J11 |
  | `baseten/bison-1` | 23/24 | J22 |
  | `perplexity/pplx-decider-flash-v1.3:free` | 23/24 | J18 |
  | `respan/span-01-lite` | 23/24 | J24 |
  | `nace-ai/drex-v2.0` | 23/24 | J24 |
  | `togethercomputer/tev1-4b-experimental` | 23/24 | J18 |
  | `cloudflare/clef-flash` | 22/24 | J16, J23 |
  | `baseten/joey-1` | 22/24 | J11, J20 |
  | `jaredpalmer/kev-4b` | 21/24 | J11, J18, J24 |
  | `upstage/solar-decide` | 21/24 | J03, J15, J22 |
  | `cloudflare/clef-omni` | 20/24 | J08, J18, J23, J24 |
  | `antdigital/lingdt-decision-fast-1.0:free` | 18/24 | J05, J16, J18, J21, J23, J24 |
  | `scaledown/classify-1` | 13/24 | 11 labels |
  | `upstage/solar-decide-flash` | 12/24 | 12 labels |

- **Not reachable (1):** `cloudflare/clairic` isn't served on the Decisions API.

The labels that failed judges were our own rules, not general facts:

| Label | Judges that missed it |
| --- | ---: |
| J24 (invented refund) | 6 |
| J18 (invented address change) | 5 |
| J11 (the store-name rule) | 5 |
| J22 (return-window date) | 4 |

The whole screen cost about $0.04.

### Confirm, 2026-11-30 (three runs each)

All 17 scored **24/24 on all three runs**. "Per 1,000" is the measured cost divided by 72 calls. The "smallest margin" column is the narrowest distance from 0.5 on the right side across all 72 answers, so bigger is safer. "Spread" is the largest change in one label's probability across the three runs.

| Judge (snapshot) | Per 1,000 | Median | Close calls | Smallest margin | Spread | Host |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| **`liquid/d1.2-ultra` (-20261116)** | **$0.014** | 0.28s | **0** | **0.413** (J15) | 0.001 | Liquid |
| `baseten/groundhog-1` (-20261120) | $0.014 | 0.27s | 0 | 0.405 (J11) | 0.037 | BaseTen |
| `morph/reflex` (-20261103) | $0.017 | 0.26s | 0 | 0.476 (J15) | 0.006 | Morph |
| `heygen/heygen-decision-1-turbo` (-20261112) | $0.018 | 0.48s | 0 | 0.424 (J15) | 0.000 | HeyGen |
| `nace-ai/drex-max` (-20261016) | $0.024 | 0.36s | 0 | 0.492 (J11) | 0.000 | DeepInfra |
| `heygen/heygen-decision-1` (-20261112) | $0.028 | 0.65s | 0 | 0.440 (J15) | 0.000 | HeyGen |
| `baseten/mammoth-1` (-20261021) | $0.040 | 0.24s | 0 | 0.372 (J18) | 0.007 | BaseTen |
| `google/gemini-decision-1` (-20261111) | $0.042 | 0.34s | 0 | 0.356 (J18) | 0.000 | Google AI Studio |
| `parallel/decisions-fast` (-20261106) | $1.000 | 0.57s | 0 | 0.413 (J18) | 0.051 | Parallel |
| `perplexity/pplx-decider-v1.3:free` (-20261112) | free | 0.28s | 0 | 0.460 (J18) | 0.000 | Perplexity |
| `respan/span-02` (-20261015) | $0.004 | 0.29s | 3 | 0.177 (J24) | 0.062 | Respan |
| `liquid/d1.2` (-20261116) | $0.007 | 0.29s | 5 | **0.011** (J22) | 0.311 | Liquid |
| `baseten/elephant-1` (-20261021) | $0.014 | 0.22s | 3 | 0.265 (J18) | 0.000 | BaseTen |
| `microsoft/microsoft-decision-1.1` (-20261117) | $0.014 | 0.29s | 3 | 0.139 (J11) | 0.000 | Azure |
| `typesafe/jev-1.14` (-20261014) | $0.025 | 0.16s | 9 | **0.020** (J22) | 0.120 | TypeSafe |
| `cloudflare/clef` | $0.092 | 0.34s | 8 | 0.032 (J15) | 0.169 | **3 hosts** |
| GLM-5.2 (CoreWeave, fp4) | $0.696 | n/a | n/a | n/a | n/a | CoreWeave |

**Pinned check, 2026-11-30, after #38:** `liquid/d1.2-ultra` pinned to its one host (`DECISIONS_EXTRA_BODY` = `{"provider": {"order": ["liquid"], "allow_fallbacks": false}}`): 24/24 on all three runs (95% CI 86%-100%), no close calls, 72 of 72 calls answered by Liquid, median 0.16s, $0.001 for the run.

**Provisional default judge: `liquid/d1.2-ultra`.** It has no close calls and is the cheapest such judge, tied on price and speed with `baseten/groundhog-1`. It wins on margin (0.413 vs 0.405) and is the more repeatable of the two (spread 0.001 vs 0.037).

**Shortlist the template ships:** `liquid/d1.2-ultra`, `baseten/groundhog-1` and `morph/reflex`, plus `respan/span-02` as the cheapest option with known close calls. Each comes with the numbers above.

### What these numbers can't show

- **The 17 are not ranked on accuracy.** The 72 runs reuse the same 24 labels, and 24/24 is consistent with a true accuracy as low as **86%** (95% Wilson interval). On these labels the 17 are statistically indistinguishable. Margins and spread are the only accuracy signal left, and #28's harder labels have to separate them.
- **Hosts change answers.** `cloudflare/clef` answered from three hosts and has the second-widest spread. A judge is pinned to one host before it becomes a default.
- **The judge doesn't score the live agent yet.** `evals.run` uses the deterministic scorer only. Wiring the judge in is part of #30, and #29 requires the judge to be a different model from the agent.
- **GLM-5.2 qualified on OpenRouter** (CoreWeave, fp4, pinned) as well as on Telnyx. As the agent's own model, it can't judge the agent (#29), and it costs about 50 times the cheapest qualified judge.

## Not measured yet

- **Live agent:** ready to run (#30). Run `agent` on `tuning` with `runs` = 3 and the default judge, then `baseline` with the same settings, and compare the two result files with `evals.compare`. Held-out runs once, after tuning is done.

### Drafted cases (#115), 2026-12-05

Ten cases were drafted with `evals/DRAFTING.md` (#36, ADR 0008). They came from a short interview with the owner (mixed orders, two asks in one message, the known weak spots; acting without approval costs most) and from two known limitations. `evals.drafts check` gave 9 ready, 1 ambiguous and 0 broken. The owner approved all ten in `evals.drafts review`, and the hash put five in each split:

- **Tuning, T20–T24:** final-sale socks in a mixed order; where-is-it-and-can-I-return-it (T21, the ambiguous draft, approved with the `order_status` route); cancel and refund; address change and express; another customer's order.
- **Held out, H70–H74:** the right order of two for the boots; "someone on the phone said it's fine"; "should I call my bank?"; no volunteered conditions; window and refund timing together.

The two expected outcomes for each draft were written by the same agent in one session, so their agreement is weaker evidence than the design intends. No agent has been run on these cases yet. The scores above are on T01–T19 and H51–H69 only.
