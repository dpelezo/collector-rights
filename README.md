# launchpad example agent

This folder is what `agent-launchpad create --all` generates: a complete, standalone agent project. It is also the template's source and golden test (ADR 0002): `create` cuts projects with fewer recipes out of it, and CI checks that every recipe reproduces it file for file.

It's a support agent for **Brightpath Outfitters**, a fictional outdoor store: it looks up orders (only when the email matches), answers return and shipping policy questions with citations, sends cancellations and address changes to a person for approval, and declines anything else. The store's data is in [`data/store.json`](data/store.json); every name and email in it is made up.

The eval came first, then the agent. To build your own agent from this one, see [Adapting the example](../docs/adapting.md).

## How it's put together

The core is the agent, the store, the model client, `/health`, `/ready` and `/chat`. Everything else is a **recipe** (ADR 0001): `postgres`, `tracing`, `guards`, `approvals` and `demo`, listed in [`app/recipes.py`](app/recipes.py). Each plugs into the core through the hooks in [`app/hooks.py`](app/hooks.py) (routes, startup, warm-up, before, around and after each chat, shut-down) and never reaches into another recipe's files ([ADR 0006](../docs/adr/0006-recipes-plug-in-through-hooks.md)).

## The agent

A small LangGraph loop in [`app/agent.py`](app/agent.py). The model either looks an order up or finishes by calling `respond`; then **code decides** what the customer sees:

- The customer's email comes from the session, never from the model, so "my email is ..." can't unlock someone else's order.
- Facts code can work out (the return window, final sale, whether an order can still change, the expected arrival and refund dates, and whether the record shows a refund at all) come computed from [`app/store.py`](app/store.py), never from the model's date math.
- Citations survive only if they name a real policy or a verified order; an order answer with no verified lookup becomes a fixed "not found" reply.

```bash
uv run uvicorn app.main:app --reload       # POST /chat {"message": "...", "email": "..."}
uv run python -m app.mcp_server            # the same read-only tools over MCP (stdio)
```

<!-- >>> recipe: demo -->
**The demo page** is at `/` ([live](https://agent-launchpad-production.up.railway.app/)): pick a sample customer and chat. It's one HTML file ([`app/static/index.html`](app/static/index.html)) that calls `/chat`, so every guard below still applies; the full console is #7.

<!-- <<< recipe: demo -->
`/health` answers as soon as the process is up; `/ready` says when warm-up has finished and whether steps are saved to Postgres.

<!-- >>> recipe: postgres -->
With `DATABASE_URL` set, every `/chat` run is checkpointed under a `thread_id` that the reply returns ([`app/db.py`](app/db.py), [`app/runtime.py`](app/runtime.py)); without it, the agent runs without a checkpointer.
<!-- <<< recipe: postgres -->

<!-- >>> recipe: guards -->
**Guards** ([`app/guards.py`](app/guards.py)): `/chat` refuses with a fixed message once a visitor sends more than `RATE_LIMIT_PER_MINUTE` messages a minute (default 10), or once today's spend reaches `DAILY_CAP_USD`. Spend is priced per input and output token from `PRICE_INPUT_USD_PER_MTOK` and `PRICE_OUTPUT_USD_PER_MTOK`, kept per UTC day in Postgres so a restart doesn't reset it, and starts again at midnight UTC. The cap and prices are required: without them `/chat` won't run.

<!-- <<< recipe: guards -->
<!-- >>> recipe: tracing -->
**Tracing** ([`app/tracing.py`](app/tracing.py)): with `LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY` set, every `/chat` and approval is one trace in Langfuse, sent over OpenTelemetry: the route, the order looked up, citations, tokens and cost per model call. Messages and replies go in only with `TRACE_CONTENT=1`; the customer's email and configured secrets never do.

<!-- <<< recipe: tracing -->
## The eval

98 cases in [`evals/cases/`](evals/cases/): 24 for tuning, 24 held out and never tuned against (H51–H74), and 50 regression cases (H01–H50, earlier held-out sets that have since steered tuning, #59). T20–T24 and H70–H74 were drafted by a coding agent and approved one by one by the owner (#115, ADR 0008); no agent has been run on them yet. A rule-based baseline with no model sets the floor; results and every explained miss are in [`evals/results/README.md`](evals/results/README.md).

**Adding cases:** your coding agent drafts them and you decide ([`evals/DRAFTING.md`](evals/DRAFTING.md), ADR 0008). `uv run python -m evals.drafts check` runs the free checks, and `uv run python -m evals.drafts review` asks you to approve, edit or skip each draft. A fixed hash of the message picks its split.

**Where it stands (#94, before #115's cases):** 18/19 on tuning (94.7%, 95% CI 75.4%–99.1%) and 17/19 on the held-out set (89.5%, 95% CI 68.6%–97.1%), against the baseline's 8/19 on the same held-out cases (its single, unjudged run, so if anything generous to the baseline). Tuning stopped there by a written stop rule. What's left is in the [known limitations](evals/results/README.md#known-limitations).

```bash
uv run python -m evals.run --split heldout                # free: the baseline needs no model
uv run python -m evals.run --agent live --split tuning   # paid: the real agent
uv run python -m evals.judge_check                       # paid: the judge against its hand labels
uv run python -m evals.compare before.json after.json    # free: which cases a change fixed or broke
```

Paid runs normally happen on GitHub, started by hand: **Actions → eval → Run workflow**, with a token budget. Each one records every model reply, so it can be replayed later for free.

When a case, a scorer or the labels change, score a recorded run again with no model calls:

```bash
uv run python -m evals.rescore --recording agent.jsonl --agent live --split tuning --runs 3 --judge <the run's judge>
```

Use the recorded run's split, runs, judge and host pins. First re-score it on the unchanged cases: the totals must match the original. Only then does a new total come from your change.

### Choosing a judge for your agent

**The example's default judge is `cascade:microsoft/microsoft-decision-1.1+chat:anthropic/claude-haiku-5.5`**. Microsoft's decision model scores every reply, and Claude Haiku 5.5 decides the ones it isn't sure of (0.1 < p < 0.9, about 1 in 6 of the labels) ([ADR 0004](../docs/adr/0004-a-cascade-judge-for-close-calls.md)). On 56 hand labels it scored 165/168 over three runs (the misses are all J37, below), for about $0.09 per 1,000 replies.

**Known caveat:** its one miss was a reply that drew an inference from a policy instead of stating it (J37: "there's nothing for a support agent to review"), and the judge can go either way on that kind of sentence. Read a judge failure on such a reply before you trust it.

That default was measured on this example's replies, not yours. A judge is only as good as it is on *your* agent's replies, so you're free, and encouraged, to pick your own. Use ours, with the caveat above, until you have. Choose yours by measurement, the way [ADR 0003](../docs/adr/0003-the-judge-is-chosen-by-measurement.md) does:

1. **Write hand labels from your own agent's replies** in [`evals/judge_labels.jsonl`](evals/judge_labels.jsonl). Each label is a reply, the order and policies it should be checked against, and whether it states anything they don't support (`unsupported`: true or false). Label each claim against the record, never from a judge's answer. Pair a real reply with a one-detail edit of it, so a judge has to catch that one detail.
2. **Screen every candidate once.** List the decision models with `uv run python -m app.decisions --list`, then run `judge-check` with a comma list and `runs` = 1. A miss rules a judge out.
3. **Confirm the survivors** one at a time with `runs` = 3. A judge qualifies only with every label right on every run.
4. **Pick by the rule:** no free endpoint, no close call (no answer within 0.3 of 0.5), then the cheapest, then the widest margin.
5. **Pin the host** that answered the confirm run in the `DECISIONS_EXTRA_BODY` variable, for example `{"provider": {"order": ["azure"], "allow_fallbacks": false}}`, so a score never moves because a different host answered.

If no judge passes, look at what the misses have in common before trying more models. Here, every judge missed the labels that needed date arithmetic, and the fix was to compute the dates in code and give them to the judge (`evals/judge.py`, `computed_dates`).

## Run it

To deploy it, follow [docs/deploy.md](../docs/deploy.md) (Railway with Railway Postgres) and check [docs/traps.md](../docs/traps.md).

Needs [uv](https://docs.astral.sh/uv/) and Docker.

```bash
cd example
cp .env.example .env      # then set POSTGRES_PASSWORD
docker compose up --build
curl localhost:8000/health
```

## Check it

```bash
uv sync
uv run ruff check . && uv run ruff format --check .
uv run pyright
uv run pytest -m unit
DATABASE_URL=postgresql://... uv run pytest -m integration   # against a real Postgres
```
