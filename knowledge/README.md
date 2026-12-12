# Knowledge

> **In this project:** drafts come from the legal pipeline in [`legal/`](legal/), not from the recipe's `sources`, `extract` and `resolve` below. That pipeline covers frozen sources (`legal/sources.py`, `sources/` at the root), passages (`legal/passages.py`), extraction with rule kinds and citations (`legal/extract.py`), and resolve (`legal/resolve.py`). Drafts, the legal checks and approval by passage are in `legal/blocks.py`. Review, releases and the agent's reader are the recipe's: `python -m knowledge.blocks check` runs the recipe's checks, and `python -m knowledge.legal.blocks check` runs those plus the legal ones.

Reviewed facts your agent can search, kept in Git. The method is the one [collector-rights](https://github.com/dpelezo/collector-rights) used to raise its eval from 12/37 to 20/37 cases, against retrieval over the raw sources ([ADR 0009](https://github.com/dpelezo/agent-launchpad/blob/main/docs/adr/0009-open-core-line.md)).

## How a fact gets to the agent

1. **List your sources** in `sources.toml`: help-center pages by URL, or files in this repo by path. Then lock them:

   ```bash
   uv run python -m knowledge.sources fetch
   ```

   Pages are kept in `.cache/` (ignored by git). `sources.lock.json` is committed instead, with each source's hash. A page that errors, redirects to another site, or looks like a bot challenge isn't saved. Extraction reads a source only while it still matches its hash.

2. **Say what the agent needs to know** in `topics.toml`: each topic has a title and the sources to read for it. Then extract:

   ```bash
   LLM_TOKEN_BUDGET=200000 uv run python -m knowledge.extract run   # paid: one call per topic and passage
   ```

   Each fact comes back with the source's exact words as evidence. Code keeps a fact only if every quote is really in the passage; the rest are listed, with the reason, in `extracted/report.json`. Replies are cached, so a second run with the same sources is free.

3. **Resolve into drafts.** No model:

   ```bash
   uv run python -m knowledge.resolve draft
   ```

   Exact duplicates merge, keeping every source. Near duplicates link to each other in `related`. Facts from different sources that give different numbers (14 days against 30) are listed in `extracted/review.json` as conflicts for the reviewer to settle. Each draft is one Markdown file in `draft/<topic>/<id>.md`:

   ```markdown
   ---
   id: returns-3f9a2c1d
   topics: [returns]
   sources:
   - source: returns#1
     evidence:
     - Unworn items can be returned within 30 days of delivery.
   cite: Returns
   related: []
   eval_cases: []
   version: 1
   ---
   Unworn items can be returned within 30 days of delivery.
   ```

4. **Review as a pull request.** Open a PR with a topic's drafts and review them like code: reword a statement, settle a conflict, drop a fact, link the eval cases a fact should keep passing. When they're right, in the same PR:

   ```bash
   uv run python -m knowledge.blocks approve --topic returns --pr 12   # stamps them, appends a release
   uv run python -m knowledge.blocks drop returns-3f9a2c1d --pr 12    # a fact that shouldn't ship
   ```

   Need more on a fact than the recipe defines, such as a rule's kind or the other facts a guidance page explains? Put it under `fields:` in the frontmatter. It's yours: hashed with the block, reviewed like the rest, and given to your agent as `Fact.fields`. The recipe never reads it.

   Merging the PR approves them. `releases.jsonl` gains one line, with a hash of every published block. A reworded fact keeps its id, so it isn't drafted again.

5. **Release.** At start-up the agent reads the current release and checks it against that hash. A release that doesn't match is refused and shown on `/ready`. Once a release has at least one fact, the agent gets a read-only `search_knowledge` tool, and a reply can cite a fact only after the tool returned it.

CI runs `knowledge.blocks check` (ids unique, published blocks approved, release lines in sequence and matching the published blocks), `knowledge.sources check` and `knowledge.resolve check` (the drafts are what a fresh resolve gives). `knowledge.extract check` re-checks every saved quote against its source; run it locally, where the fetched pages are. To go back, `blocks rollback r0003 --pr N` appends a line pointing at an earlier release; revert the pull requests after it, so the files match its hash again.

## Does the release help? The before/after gate

Write eval cases for the questions your knowledge should answer, scored by the facts the reply must state (`expected.facts`), not by block ids. Then run the gate from **Actions > knowledge gate**, or locally:

```bash
LLM_TOKEN_BUDGET=200000 uv run python -m evals.knowledge_gate --split tuning --runs 3   # paid
```

The same agent answers the same cases twice: once searching chunks of your locked sources (what plain retrieval over your docs would see), once searching the reviewed release. It reports both scores with 95% intervals and every case that changed, with a paired test. Your agent isn't the store agent? Write one async function that scores an arm (`evals.knowledge_gate.Evaluate`: it gets the arm's checked release and returns per-case scores) and name it with `--evaluate module:function`, or the `KNOWLEDGE_GATE_EVALUATE` repository variable for the workflow. Already cut your sources your own way? Name that raw arm with `--raw module:function` (a function returning a release source), or `KNOWLEDGE_GATE_RAW`. The release checks and the comparison stay the same. In CI the sources are fetched with `--keep-lock`, so a page that changed since it was locked stops the run instead of skewing it.

## Reading the release from an MCP server

Set `KNOWLEDGE_MCP_URL` and the agent reads the current release from that server's `knowledge://release/current` resource instead of these files, with the same hash check. The resource is JSON: `{"id": ..., "hash": ..., "blocks": [...]}`, each block as the files store it. `KNOWLEDGE_MCP_TOKEN`, when set, is sent as a bearer token.

## What this doesn't do

This recipe builds and checks a release once, by hand. Keeping it correct as your sources change is the part [KFaaS](https://github.com/dpelezo/agent-launchpad/blob/main/docs/adr/0009-open-core-line.md) runs for you: finding gaps and conflicts from real conversations, re-extracting when a source changes, and sending reviewers only what changed.
