"""The before/after gate: raw chunks against the reviewed release, same cases (#131).

Scripted replies only: the gate's own logic is free to test; a real run is paid.
"""

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from app.knowledge import FileSource, Release
from evals import knowledge_gate
from evals.knowledge_gate import GateError, RawSource
from evals.schema import Case
from knowledge import blocks, sources
from knowledge.blocks import Block, Source
from tests.fakes import ScriptedModel, calls, tool_call

pytestmark = pytest.mark.unit

GUIDE = "# Care\n\n" + "\n\n".join(
    f"Paragraph {n}: waxed jackets need care. " * 3 for n in range(8)
)


def knowledge_root(root: Path) -> Path:
    (root / "sources").mkdir(parents=True)
    (root / "sources" / "care.md").write_text(GUIDE)
    (root / "sources.toml").write_text('[[source]]\nid = "care"\npath = "sources/care.md"\n')
    sources.save_lock(
        {"care": {"path": "sources/care.md", "sha256": sources.sha256(GUIDE)}},
        root / "sources.lock.json",
    )
    fact = Block(
        id="wax-yearly",
        topics=["care"],
        sources=[Source(source="care#1", evidence=["waxed jackets need care"])],
        statement="Re-wax waxed jackets once a year to keep them waterproof.",
    )
    blocks.write_blocks([fact], root / "draft")
    blocks.approve("care", pr=3, date="2026-12-10", root=root)
    return root


CASE = Case.model_validate(
    {
        "id": "K01",
        "input": {"message": "How often should I re-wax my jacket?", "today": "2026-12-10"},
        "expected": {"route": "policy", "facts": ["once a year"]},
        "note": "knowledge: re-waxing",
    }
)


def only_case(split: str) -> list[Case]:
    del split
    return [CASE]


def answer(reply: str, cite: str) -> list[Any]:
    return [
        calls(tool_call("search_knowledge", {"query": "re-wax jacket"})),
        calls(
            tool_call(
                "respond",
                {"route": "policy", "reply": reply, "order_id": None, "citations": [cite]},
                "r1",
            )
        ),
    ]


def test_raw_chunks_come_from_the_locked_sources(tmp_path: Path) -> None:
    release = asyncio.run(RawSource(knowledge_root(tmp_path), size=200).load())
    assert release is not None
    assert release.id == "raw"
    assert len(release.facts) > 1
    assert all(f.id.startswith("care#") and len(f.statement) <= 200 for f in release.facts)


def test_no_sources_means_no_raw_arm(tmp_path: Path) -> None:
    assert asyncio.run(RawSource(tmp_path).load()) is None


def test_the_gate_scores_both_arms_on_the_same_cases(tmp_path: Path) -> None:
    root = knowledge_root(tmp_path)
    model = ScriptedModel(
        *answer("Paragraphs say waxed jackets need care.", "care#1"),
        *answer("Re-wax it once a year.", "wax-yearly"),
    )
    arms = {"raw": RawSource(root), "release": FileSource(root)}
    run = knowledge_gate.GateRun("tuning", 1, model)  # type: ignore[arg-type]
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(knowledge_gate, "load_cases", only_case)
        results = asyncio.run(knowledge_gate.gate(arms, knowledge_gate.store_evaluate, run))
    raw, release = results["raw"], results["release"]
    assert (raw["passed"], release["passed"]) == (0, 1)
    assert raw["scores"][0]["failures"] == ["fact missing: once a year"]  # its citation is fine
    assert release["agent"] == "live+knowledge:release"
    assert release["interval_95"][0] > 0
    assert raw["tokens"] == release["tokens"] == 20


class HostedModel(ScriptedModel):
    """A scripted client that counts hosts and cost the way `ChatClient` does."""

    def __init__(self, hosts: list[str], *replies: Any) -> None:
        super().__init__(*replies)
        self._hosts = list(hosts)
        self.providers: dict[str, int] = {}
        self.cost = 0.0

    async def complete(self, *args: Any, **kwargs: Any) -> Any:
        reply = await super().complete(*args, **kwargs)
        host = self._hosts.pop(0)
        self.providers[host] = self.providers.get(host, 0) + 1
        self.cost += 0.001
        return reply


def test_each_arm_records_the_hosts_that_answered_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = knowledge_root(tmp_path)
    model = HostedModel(
        ["CoreWeave", "Together", "CoreWeave", "CoreWeave"],
        *answer("Needs care.", "care#1"),
        *answer("Once a year.", "wax-yearly"),
    )
    arms = {"raw": RawSource(root), "release": FileSource(root)}
    run = knowledge_gate.GateRun("tuning", 1, model)  # type: ignore[arg-type]
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(knowledge_gate, "load_cases", only_case)
        results = asyncio.run(knowledge_gate.gate(arms, knowledge_gate.store_evaluate, run))
    # Per arm, not counted from the start of the gate.
    assert results["raw"]["hosts"] == {"CoreWeave": 1, "Together": 1}
    assert results["release"]["hosts"] == {"CoreWeave": 2}
    assert results["raw"]["cost_usd"] == results["release"]["cost_usd"] == 0.002
    out = capsys.readouterr().out
    assert "knowledge: raw  hosts: CoreWeave 1, Together 1" in out
    assert "knowledge: release  hosts: CoreWeave 2" in out


def test_a_client_that_reports_no_hosts_records_none(tmp_path: Path) -> None:
    root = knowledge_root(tmp_path)
    model = ScriptedModel()
    run = knowledge_gate.GateRun("tuning", 1, model)  # type: ignore[arg-type]
    arms = {"raw": RawSource(root), "release": FileSource(root)}
    results = asyncio.run(knowledge_gate.gate(arms, counted, run))
    assert results["release"]["hosts"] == {}
    assert results["release"]["cost_usd"] == 0.0
    assert knowledge_gate.hosts_line({}) == "not reported"


async def own_hosts(arm: str, release: Release, run: knowledge_gate.GateRun) -> dict[str, Any]:
    """A project's evaluate that records hosts itself: the gate keeps its numbers."""
    data = await counted(arm, release, run)
    return {**data, "hosts": {"mine": 7}}


def test_a_custom_evaluate_gets_hosts_unless_it_sets_them(tmp_path: Path) -> None:
    root = knowledge_root(tmp_path)
    model = HostedModel([])
    model.providers = {"CoreWeave": 3}  # earlier calls, before the gate
    run = knowledge_gate.GateRun("tuning", 1, model)  # type: ignore[arg-type]
    arms = {"raw": RawSource(root), "release": FileSource(root)}
    plain = asyncio.run(knowledge_gate.gate(arms, counted, run))
    assert plain["release"]["hosts"] == {}  # no calls during the arm, so none counted
    kept = asyncio.run(knowledge_gate.gate(arms, own_hosts, run))
    assert kept["release"]["hosts"] == {"mine": 7}


def test_an_arm_with_nothing_to_search_stops_before_any_model_call(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    class Empty:
        async def load(self) -> Release | None:
            return None

    model = ScriptedModel()
    code = knowledge_gate.main(
        ["--out", str(tmp_path)],
        client=model,
        arms={"raw": Empty(), "release": Empty()},  # type: ignore[arg-type]
    )
    assert code == 2
    assert "raw arm has nothing to search" in capsys.readouterr().out
    assert model.requests == []
    with pytest.raises(GateError, match="release arm"):
        asyncio.run(knowledge_gate.load_arms({"release": Empty()}))


def test_the_command_line_writes_both_runs_and_compares_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = knowledge_root(tmp_path / "k")

    monkeypatch.setattr(knowledge_gate, "load_cases", only_case)
    model = ScriptedModel(*answer("Needs care.", "care#1"), *answer("Once a year.", "wax-yearly"))
    out = tmp_path / "runs"
    code = knowledge_gate.main(
        ["--runs", "1", "--out", str(out)],
        client=model,  # type: ignore[arg-type]
        arms={"raw": RawSource(root), "release": FileSource(root)},
    )
    assert code == 0
    saved = json.loads((out / "knowledge-release.json").read_text())
    assert (saved["passed"], saved["total"]) == (1, 1)
    assert (out / "knowledge-raw.json").is_file()
    text = capsys.readouterr().out
    assert "knowledge: raw" in text
    assert "K01" in text


def test_runs_must_be_positive() -> None:
    with pytest.raises(SystemExit):
        knowledge_gate.main(["--runs", "0"], client=ScriptedModel())  # type: ignore[arg-type]


async def counted(arm: str, release: Release, run: knowledge_gate.GateRun) -> dict[str, Any]:
    """A project's own scorer: here, one case that passes when the arm has a block id."""
    passed = any(f.id == "wax-yearly" for f in release.facts)
    return {
        "agent": f"mine:{arm}",
        "runs": run.runs,
        "judge": None,
        "scores": [{"case_id": "R1", "passed": passed}],
    }


def test_a_project_scores_the_arms_with_its_own_evaluate(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = knowledge_root(tmp_path / "k")
    model = ScriptedModel()
    code = knowledge_gate.main(
        ["--runs", "1", "--out", str(tmp_path / "runs"), "--evaluate", f"{__name__}:counted"],
        client=model,  # type: ignore[arg-type]
        arms={"raw": RawSource(root), "release": FileSource(root)},
    )
    assert code == 0
    assert model.requests == []  # this evaluate never called the model
    saved = json.loads((tmp_path / "runs" / "knowledge-release.json").read_text())
    assert saved["agent"] == "mine:release"
    out = capsys.readouterr().out
    assert "R1" in out


def test_the_evaluate_setting_comes_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KNOWLEDGE_GATE_EVALUATE", f"{__name__}:counted")
    captured: dict[str, Any] = {}

    async def fake_gate(
        arms: Any, evaluate: knowledge_gate.Evaluate, run: knowledge_gate.GateRun
    ) -> dict[str, dict[str, Any]]:
        del arms, run
        captured["evaluate"] = evaluate
        raise GateError("stop here")

    monkeypatch.setattr(knowledge_gate, "gate", fake_gate)
    assert knowledge_gate.main(["--runs", "1"], client=ScriptedModel(), arms={}) == 2  # type: ignore[arg-type]
    assert captured["evaluate"] is counted


def test_the_evaluate_setting_is_checked() -> None:
    assert knowledge_gate.load_evaluate("") is knowledge_gate.store_evaluate
    with pytest.raises(ValueError, match="module:function"):
        knowledge_gate.load_evaluate("no_colon")
    with pytest.raises(SystemExit):
        knowledge_gate.main(["--evaluate", "evals.missing:thing"], client=ScriptedModel())  # type: ignore[arg-type]
    with pytest.raises(SystemExit):
        knowledge_gate.main(["--evaluate", f"{__name__}:nothing"], client=ScriptedModel())  # type: ignore[arg-type]


def test_a_loaded_release_is_served_as_is(tmp_path: Path) -> None:
    release = asyncio.run(FileSource(knowledge_root(tmp_path)).load())
    assert release is not None
    assert asyncio.run(knowledge_gate.Loaded(release).load()) is release


def project_raw() -> RawSource:
    """A project's own raw arm: here, chunks of 200 characters."""
    return RawSource(size=200)


def test_a_project_names_its_own_raw_arm(monkeypatch: pytest.MonkeyPatch) -> None:
    assert isinstance(knowledge_gate.load_raw(""), RawSource)
    assert knowledge_gate.load_raw(f"{__name__}:project_raw").size == 200  # type: ignore[attr-defined]
    with pytest.raises(ValueError, match="module:function"):
        knowledge_gate.load_raw("no_colon")
    monkeypatch.setenv("KNOWLEDGE_GATE_RAW", f"{__name__}:project_raw")
    captured: dict[str, Any] = {}

    async def fake_gate(
        arms: Any, evaluate: knowledge_gate.Evaluate, run: knowledge_gate.GateRun
    ) -> dict[str, dict[str, Any]]:
        del evaluate, run
        captured["arms"] = arms
        raise GateError("stop here")

    monkeypatch.setattr(knowledge_gate, "gate", fake_gate)
    assert knowledge_gate.main(["--runs", "1"], client=ScriptedModel()) == 2  # type: ignore[arg-type]
    assert captured["arms"]["raw"].size == 200
    assert isinstance(captured["arms"]["release"], FileSource)
    with pytest.raises(SystemExit):
        knowledge_gate.main(["--raw", f"{__name__}:nothing"], client=ScriptedModel())  # type: ignore[arg-type]
