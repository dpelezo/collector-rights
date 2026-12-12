"""The rights agent in agent-launchpad's gate (#142): raw arm, scorer, pass^N. Scripted only."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from app.knowledge import FileSource
from app.llm import Reply
from evals import knowledge_gate
from evals import rights_gate as rg
from evals import rights_run as rr
from evals.rights import Case, load_cases
from tests.fakes import ScriptedModel, text

pytestmark = [pytest.mark.unit, pytest.mark.anyio]

T01 = next(c for c in load_cases("tuning") if c.id == "T01")
RIGHT = {
    "route": "rule",
    "reply": "No. Calls before 8 a.m. your local time are presumed inconvenient.",
    "used": [],
    "citations": ["12 CFR 1006.6(b)(1)(i)"],
}


def said(**fields: Any) -> Reply:
    return text(json.dumps(RIGHT | fields))


def only(*cases: Case) -> Any:
    def load(split: str) -> list[Case]:
        del split
        return list(cases)

    return load


async def test_the_raw_arm_is_this_projects_chunks_in_their_order() -> None:
    release = await rg.raw().load()
    assert release is not None
    assert release.id == rg.RAW_RELEASE
    assert rg.rules_for(release) == rr.raw_chunks()


async def test_the_release_arm_gets_the_agents_rules() -> None:
    release = await FileSource().load()
    assert release is not None
    assert rg.rules_for(release) == (await rr.release_rules())[1]


async def test_evaluate_scores_an_arm_like_rights_run(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rg, "load_cases", only(T01))
    release = await rg.raw().load()
    assert release is not None
    run = knowledge_gate.GateRun("all", 1, ScriptedModel(said()))  # type: ignore[arg-type]
    result = await rg.evaluate("raw", release, run)
    assert [(s["case_id"], s["passed"]) for s in result["scores"]] == [("T01", True)]
    assert (result["arm"], result["release"], result["runs"]) == ("raw", rg.RAW_RELEASE, 1)
    assert result["summary"]["tuning"].startswith("1/1")


async def test_a_case_passes_only_if_it_passes_every_run(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rg, "load_cases", only(T01))
    release = await rg.raw().load()
    assert release is not None
    model = ScriptedModel(said(), said(route="refer"), said())
    result = await rg.evaluate("raw", release, knowledge_gate.GateRun("all", 3, model))  # type: ignore[arg-type]
    assert result["scores"][0]["passed"] is False
    assert [r[0]["passed"] for r in result["per_run"]] == [True, False, True]


def test_the_gate_runs_both_arms_and_compares_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(rg, "load_cases", only(T01))
    model = ScriptedModel(said(route="refer"), said())  # raw fails, release passes
    code = knowledge_gate.main(
        [
            "--split",
            "all",
            "--runs",
            "1",
            "--out",
            str(tmp_path),
            "--evaluate",
            "evals.rights_gate:evaluate",
            "--raw",
            "evals.rights_gate:raw",
        ],
        client=model,  # type: ignore[arg-type]
    )
    assert code == 0
    raw = json.loads((tmp_path / "knowledge-raw.json").read_text())
    release = json.loads((tmp_path / "knowledge-release.json").read_text())
    assert (raw["scores"][0]["passed"], release["scores"][0]["passed"]) == (False, True)
    assert release["release"].startswith("r")
    assert "T01" in capsys.readouterr().out


RUN_9 = Path(__file__).resolve().parents[1] / "evals" / "results" / "rights"


def test_the_gate_replays_run_9_exactly(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Run 9's recorded replies, through the recipe's gate: every score, answer and token
    count must come out as recorded. A change to what the agent reads breaks this."""
    (run_dir,) = RUN_9.glob("run-9-*")
    recording = tmp_path / "run-9.jsonl"
    recording.write_text(
        (run_dir / "raw-recording.jsonl").read_text()
        + (run_dir / "release-recording.jsonl").read_text()
    )
    monkeypatch.setenv("LLM_RECORDING", "replay")
    monkeypatch.setenv("LLM_RECORDING_PATH", str(recording))
    monkeypatch.setenv("LLM_MODEL", "z-ai/glm-5.2")
    monkeypatch.setenv("LLM_API_KEY", "fake-key-for-replay")
    monkeypatch.delenv("LLM_EXTRA_BODY", raising=False)
    out = tmp_path / "out"
    gate = ["--evaluate", "evals.rights_gate:evaluate", "--raw", "evals.rights_gate:raw"]
    knowledge_gate.main(["--split", "all", "--runs", "1", "--out", str(out), *gate])
    for arm in ("raw", "release"):
        recorded = json.loads((run_dir / f"{arm}.json").read_text())
        replayed = json.loads((out / f"knowledge-{arm}.json").read_text())
        assert replayed["scores"] == recorded["scores"]
        assert replayed["answers"] == recorded["answers"]
        assert replayed["tokens"] == recorded["tokens"]
