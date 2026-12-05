---
name: eval-draft
description: Draft eval cases for this agent from an interview or real failures, with the mechanical checks; a person approves each one. Use when asked to write, draft or add eval cases.
---

# Draft eval cases

Follow [`evals/DRAFTING.md`](../../../evals/DRAFTING.md), section "For the coding agent". In short:

1. Ask the person for real failures or tickets; without any, interview them about the agent's job.
2. Append drafts to `evals/cases/drafts.jsonl`, each with `expected`, an independently written `second_expected`, a `reference` reply the scorer passes and a `wrong` reply it fails. Include cases where the agent must not act.
3. Run `uv run python -m evals.drafts check` and fix every broken draft.
4. Tell the person to run `uv run python -m evals.drafts review`. You never approve, choose a split, or edit a case after seeing scores.
