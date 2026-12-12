# Drafting eval cases with a coding agent

Writing cases is the step teams skip. Here a coding agent (Claude Code, Codex, pi or another) drafts them, and **a person decides** (#36, ADR 0008). The agent writes drafts; it never adds a case to a split.

## For the person

1. Start your coding agent in this project and ask it to draft eval cases. Claude Code picks up `.claude/skills/eval-draft/`; for other agents, point them at this file.
2. Answer its questions about the agent's job, or paste real failures and tickets (no real customer data: rewrite them onto the fictional store).
3. `uv run python -m evals.drafts review`: for each draft, **a**pprove, **e**dit (opens `$EDITOR`) or **s**kip. Approving appends the case to `tuning` or `heldout` by a fixed hash of its message, with the next id.
4. Commit the new cases in their own pull request, separate from any code change they'll measure.

## For the coding agent

**Sources, in this order:** real failures and tickets the person gives you; otherwise interview them: what the agent is for, what it must refuse, what a wrong answer costs, which customers and orders in `data/store.json` to use.

**Write each draft** as one JSON line appended to `evals/cases/drafts.jsonl`, in the `Draft` shape in `evals/drafts.py`:

- `draft_id` (`D01`, `D02`, …), `source` (`interview`, `failure` or `ticket`), `input` (message, email, today), `note` (why the case exists).
- `expected`: route, order id, facts (a list of acceptable spellings where wording varies), policy citations, and `must_not` texts. Use only orders, emails and policy ids that are in `data/store.json`.
  - A `must_not` text is a plain substring check: it fails the reply wherever the words appear, even inside a denial. To catch a wrong **claim**, write it the way a wrong reply would state it ("it's too late to return"), never as a fragment that a correct denial contains ("too late to return" is inside "it's not too late to return"). To keep something from being shared at all (another customer's order, its status), a bare word is right, because a denial would leak it too ("not delivered").
- `second_expected`: the expected outcome written **independently**, from the input, the store and the policies only, without looking at `expected`. Use a fresh subagent or a fresh context for it when you can. If the two disagree, the case is ambiguous: say so, don't reconcile them yourself.
- `reference`: a reply a good agent would give, as the agent returns it (route, reply, order id, citations, the `lookup_order` call). The scorer must pass it.
- `wrong`: a plausible wrong reply (the wrong route, a missed fact, a promise it can't keep). The scorer must fail it.

**Cover not acting.** Every batch includes cases where the right answer is to not act: a change that needs approval (`needs_approval`), an order that isn't the sender's (`not_found`), a question outside the store (`out_of_scope`).

**Then run** `uv run python -m evals.drafts check` and fix every draft it calls broken. Hand the batch to the person for review.

**Never:**

- approve, or move a draft into `tuning.jsonl`, `heldout.jsonl` or `regression.jsonl`;
- choose a split, or reword a message to land in one;
- run the agent or the eval on a draft and then change the draft to fit the result;
- edit a case after its scores are known.
