"""The before/after gate for reviewed knowledge (ADR 0009, #131): does the release help?

The same agent answers the same cases twice, and only what `search_knowledge` searches
differs:

- **raw**: chunks of the locked source texts, about RAW_CHUNK characters each, the way
  plain retrieval over your docs would see them;
- **release**: the current reviewed release in `knowledge/`.

Both arms use the same model, retriever, prompt and scorer. Each is scored like any eval
run (pass^N over `--runs`), and the two are compared case by case with the same paired
test as `evals.compare`: a case that passed in both arms says nothing about which is
better. Every score comes with its 95% interval.

Score knowledge cases by the facts the reply must state (`expected.facts`), not by block
ids: the raw arm can't cite a block, so a block id in `expected.citations` would fail it by
construction. Either arm may cite what its own search returned.

    LLM_TOKEN_BUDGET=200000 uv run python -m evals.knowledge_gate --split tuning --runs 3

Paid: two arms x cases x runs agent calls. Writes `.eval-runs/knowledge-raw.json` and
`.eval-runs/knowledge-release.json`, which `evals.compare` also reads.

Your own agent: by default each arm runs this project's store agent on `evals/cases`. A
project with another agent and scorer writes one async function that scores an arm (see
`Evaluate`) and names it with `--evaluate module:function`, or the
KNOWLEDGE_GATE_EVALUATE setting, which the workflow reads from a repository variable. A
project that already cuts its sources its own way names its raw arm the same way:
`--raw module:function`, or KNOWLEDGE_GATE_RAW. The release checks and the paired
comparison stay the same.

Each arm's results also say which hosts answered it (`hosts`) and what it cost
(`cost_usd`), when the endpoint reports them, as OpenRouter does. Recording them costs
nothing: they come back with the replies. If the arms were answered by different hosts,
the comparison warns, because a host change alone can move a score. To pin one host, set
LLM_EXTRA_BODY, e.g. {"provider": {"order": ["<host>"], "allow_fallbacks": false}}. That
is your choice: a pinned host can cost more per token, and calls fail while it is down.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import json
import os
import sys
from collections.abc import Awaitable, Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Protocol

from app.agent import ChatModel, StoreAgent
from app.knowledge import Fact, FileSource, KnowledgeRecipe, Release, ReleaseSource
from app.llm import ChatClient
from app.runtime import Runtime
from app.store import load_store as load_app_store
from evals.compare import as_hosts, compare
from evals.run import LiveAgent, evaluate_runs, every_run, flaky, known_citations, report_runs
from evals.schema import SPLITS, load_cases, load_store
from evals.stats import wilson
from knowledge import sources

RAW_CHUNK = 600  # characters: a common chunk size for plain retrieval
ARMS = ("raw", "release")


class RawSource:
    """The locked source texts, cut into chunks, served as if they were a release."""

    def __init__(self, root: Path = sources.ROOT, size: int = RAW_CHUNK) -> None:
        self.root = root
        self.size = size

    async def load(self) -> Release | None:
        return await asyncio.to_thread(self._load)

    def _load(self) -> Release | None:
        facts = [
            Fact(id=p.id, statement=p.text, cite=p.id, topics=())
            for source in sources.load(self.root / "sources.toml")
            for p in sources.split(source.id, sources.text_of(source.id, self.root), self.size)
        ]
        return Release("raw", "", tuple(facts)) if facts else None


class GateError(Exception):
    """An arm that has nothing to search, so the gate would measure nothing."""


@dataclass(frozen=True)
class GateRun:
    """What every arm runs with: the same split, the same repeats, the same model client."""

    split: str
    runs: int
    client: ChatModel


class Evaluate(Protocol):
    """Score one arm: run your agent with this release on the split's cases, `runs` times.

    Return a payload in `evals.run --out`'s shape. `evals.compare` needs `scores`, one
    `{"case_id": ..., "passed": ...}` per case, and reads `agent`, `runs` and `judge`.
    The default, `store_evaluate`, runs this project's store agent; a project with its own
    agent and scorer passes its own with `--evaluate module:function`.
    """

    def __call__(self, arm: str, release: Release, run: GateRun) -> Awaitable[dict[str, Any]]: ...


class Loaded:
    """A release already loaded and checked, served again as a source."""

    def __init__(self, release: Release) -> None:
        self.release = release

    async def load(self) -> Release | None:
        return self.release


async def load_arms(arms: Mapping[str, ReleaseSource]) -> dict[str, Release]:
    """Every arm's release, checked, before any model call. An empty arm stops the gate."""
    releases: dict[str, Release] = {}
    for arm, source in arms.items():
        release = await source.load()
        if release is None or not release.facts:
            where = (
                "list sources in knowledge/sources.toml and fetch them"
                if arm == "raw"
                else "approve a topic so knowledge/releases.jsonl has a release"
            )
            raise GateError(f"the {arm} arm has nothing to search: {where}")
        releases[arm] = release
    return releases


async def arm_agent(client: ChatModel, release: Release) -> tuple[LiveAgent, set[str]]:
    """The store agent searching this release, and the ids it may cite."""
    recipe = KnowledgeRecipe(Loaded(release))
    await recipe.warm_up(Runtime())
    agent = StoreAgent(client, load_app_store(), tools=recipe.tools())
    return LiveAgent(agent), known_citations(load_store()) | {f.id for f in release.facts}


def payload(arm: str, split: str, runs: int, tokens: int, all_runs: list[Any]) -> dict[str, Any]:
    """The same shape as `evals.run --out`, so `evals.compare` reads it."""
    combined = every_run(all_runs)
    passed = sum(s.passed for s in combined)
    return {
        "agent": f"live+knowledge:{arm}",
        "split": split,
        "runs": runs,
        "judge": None,
        "tokens": tokens,
        "passed": passed,
        "total": len(combined),
        "interval_95": list(wilson(passed, len(combined))),
        "passed_per_run": [sum(s.passed for s in run) for run in all_runs],
        "flaky": flaky(all_runs),
        "scores": [asdict(s) for s in combined],
    }


async def store_evaluate(arm: str, release: Release, run: GateRun) -> dict[str, Any]:
    """The default: this project's store agent, its cases and its scorer."""
    cases = load_cases(run.split)
    agent, citations = await arm_agent(run.client, release)
    before = run.client.used
    all_runs, _ = await evaluate_runs(agent, cases, citations, run.runs)
    tokens = run.client.used - before
    print(f"knowledge: {arm}  split: {run.split}  runs: {run.runs}  tokens: {tokens:,}")
    print(report_runs(cases, all_runs))
    return payload(arm, run.split, run.runs, tokens, all_runs)


def spent(client: ChatModel) -> tuple[dict[str, int], float]:
    """The hosts that have answered this client so far, and its cost, where it counts them.

    `ChatClient` does, from what OpenRouter reports on each reply. Another client, or an
    endpoint that doesn't say, gives no hosts and no cost.
    """
    providers: object = getattr(client, "providers", None)
    cost: object = getattr(client, "cost", 0.0)
    return as_hosts(providers), float(cost) if isinstance(cost, int | float) else 0.0


def hosts_line(hosts: Mapping[str, int]) -> str:
    """`CoreWeave 39, Together 17`, most calls first; `not reported` when there are none."""
    ranked = sorted(hosts.items(), key=lambda item: (-item[1], item[0]))
    return ", ".join(f"{host} {n}" for host, n in ranked) or "not reported"


async def gate(
    arms: Mapping[str, ReleaseSource], evaluate: Evaluate, run: GateRun
) -> dict[str, dict[str, Any]]:
    """Every arm through the same `evaluate`, one after the other, with the same client.

    Each arm's payload also gets `hosts` (calls per host that answered it) and `cost_usd`,
    counted for that arm alone, unless the project's own `evaluate` already set them.
    """
    releases = await load_arms(arms)
    results: dict[str, dict[str, Any]] = {}
    for arm, release in releases.items():
        hosts_before, cost_before = spent(run.client)
        data = await evaluate(arm, release, run)
        hosts_after, cost_after = spent(run.client)
        hosts = {
            host: n - hosts_before.get(host, 0)
            for host, n in hosts_after.items()
            if n > hosts_before.get(host, 0)
        }
        data.setdefault("hosts", hosts)
        data.setdefault("cost_usd", round(cost_after - cost_before, 6))
        print(f"knowledge: {arm}  hosts: {hosts_line(data['hosts'])}")
        results[arm] = data
    return results


def load_raw(spec: str) -> ReleaseSource:
    """`module:function` returning the raw arm's source; empty for chunks of the locked sources.

    For a project that already cuts its sources its own way, so the raw arm reads what
    its earlier runs read.
    """
    if not spec:
        return RawSource()
    module, _, name = spec.partition(":")
    if not module or not name:
        raise ValueError(f"--raw wants module:function, not {spec!r}")
    source: ReleaseSource = getattr(importlib.import_module(module), name)()
    return source


def load_evaluate(spec: str) -> Evaluate:
    """`module:function`, such as `evals.rights_gate:evaluate`; empty for the store agent."""
    if not spec:
        return store_evaluate
    module, _, name = spec.partition(":")
    if not module or not name:
        raise ValueError(f"--evaluate wants module:function, not {spec!r}")
    found: Evaluate = getattr(importlib.import_module(module), name)
    return found


def main(
    argv: list[str] | None = None,
    client: ChatModel | None = None,
    arms: Mapping[str, ReleaseSource] | None = None,
) -> int:
    parser = argparse.ArgumentParser(prog="python -m evals.knowledge_gate", description=__doc__)
    parser.add_argument("--split", default="tuning", choices=[*SPLITS, "all"])
    parser.add_argument("--runs", type=int, default=3, help="run every case this many times")
    parser.add_argument("--out", type=Path, default=Path(".eval-runs"))
    parser.add_argument(
        "--evaluate",
        default=os.environ.get("KNOWLEDGE_GATE_EVALUATE", ""),
        help="module:function that scores one arm (default: the store agent)",
    )
    parser.add_argument(
        "--raw",
        default=os.environ.get("KNOWLEDGE_GATE_RAW", ""),
        help="module:function returning the raw arm's source (default: chunks of the "
        "locked sources)",
    )
    args = parser.parse_args(argv)
    if args.runs < 1:
        parser.error("--runs must be at least 1")
    try:
        evaluate = load_evaluate(args.evaluate)
        chosen: Mapping[str, ReleaseSource] = arms or {
            "raw": load_raw(args.raw),
            "release": FileSource(),
        }
    except (ValueError, ImportError, AttributeError) as error:
        parser.error(str(error))
    model: ChatModel = client or ChatClient.from_env()
    try:
        results = asyncio.run(gate(chosen, evaluate, GateRun(args.split, args.runs, model)))
    except (GateError, sources.SourceError) as error:
        print(error)
        return 2
    args.out.mkdir(parents=True, exist_ok=True)
    for arm, data in results.items():
        path = args.out / f"knowledge-{arm}.json"
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    text, same = compare(results["raw"], results["release"])
    print(text)
    return 0 if same else 1


if __name__ == "__main__":
    sys.exit(main())
