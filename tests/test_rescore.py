"""Replay hands back recorded replies in order, and evals.rescore drives a free re-score."""

import os
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.decisions import DecisionClient
from app.llm import ChatClient, NotRecordedError, Recording, Recordings
from evals import rescore

pytestmark = [pytest.mark.unit, pytest.mark.anyio]

FAKE_KEY = "test-not-a-real-key"
MESSAGES = [{"role": "user", "content": "Where is BP-1002?"}]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def chat_body(content: str) -> dict[str, Any]:
    return {
        "choices": [
            {"message": {"role": "assistant", "content": content}, "finish_reason": "stop"}
        ],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5},
    }


def decision_body(p: float) -> dict[str, Any]:
    return {"answers": {"answer": {"type": "noul", "noul": p}}, "usage": {"input_tokens": 9}}


def serving(*bodies: dict[str, Any]) -> httpx.MockTransport:
    queue = list(bodies)
    return httpx.MockTransport(lambda _request: httpx.Response(200, json=queue.pop(0)))


def no_network(_request: httpx.Request) -> httpx.Response:
    raise AssertionError("replay must not call the network")


def test_recordings_come_back_in_order_and_the_last_one_repeats() -> None:
    recordings = Recordings({"k": [{"n": 1}, {"n": 2}], "once": [{"n": 9}]})
    assert [recordings.take("k"), recordings.take("k"), recordings.take("k")] == [
        {"n": 1},
        {"n": 2},
        {"n": 2},
    ]
    assert recordings.take("once") == recordings.take("once") == {"n": 9}
    assert recordings.take("missing") is None


async def test_a_repeated_chat_request_replays_each_runs_reply(tmp_path: Path) -> None:
    path = tmp_path / "agent.jsonl"
    recorder = ChatClient(
        model="m",
        api_key=FAKE_KEY,
        recording=Recording.RECORD,
        recording_path=path,
        transport=serving(chat_body("run 1"), chat_body("run 2"), chat_body("run 3")),
    )
    for _ in range(3):  # three runs send the same request
        await recorder.complete(MESSAGES)

    replay = ChatClient(
        model="m",
        api_key="",
        recording=Recording.REPLAY,
        recording_path=path,
        transport=httpx.MockTransport(no_network),
    )
    said = [(await replay.complete(MESSAGES)).content for _ in range(3)]
    assert said == ["run 1", "run 2", "run 3"]


async def test_a_repeated_decision_request_replays_each_runs_score(tmp_path: Path) -> None:
    path = tmp_path / "agent.jsonl"
    recorder = DecisionClient(
        model="liquid/d1.2",
        api_key=FAKE_KEY,
        recording=Recording.RECORD,
        recording_path=path,
        transport=serving(decision_body(0.2), decision_body(0.7)),
    )
    for _ in range(2):
        await recorder.yes_no("state", "question", "yes", "no")

    replay = DecisionClient(
        model="liquid/d1.2",
        api_key="",
        recording=Recording.REPLAY,
        recording_path=path,
        transport=httpx.MockTransport(no_network),
    )
    scores = [(await replay.yes_no("state", "question", "yes", "no")).yes for _ in range(2)]
    assert scores == [pytest.approx(0.2), pytest.approx(0.7)]
    with pytest.raises(NotRecordedError):
        await replay.yes_no("other state", "question", "yes", "no")


def test_rescore_replays_the_recording_and_passes_the_rest_to_run(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    recording = tmp_path / "agent.jsonl"
    recording.write_text("", encoding="utf-8")
    seen: list[list[str]] = []

    def fake_run(argv: list[str]) -> None:
        seen.append(argv)
        assert os.environ["LLM_RECORDING"] == "replay"
        assert os.environ["LLM_RECORDING_PATH"] == str(recording)

    monkeypatch.setattr(rescore.run, "main", fake_run)
    monkeypatch.delenv("LLM_RECORDING", raising=False)
    monkeypatch.delenv("LLM_RECORDING_PATH", raising=False)
    args = ["--agent", "live", "--split", "tuning", "--runs", "3"]
    assert rescore.main(["--recording", str(recording), *args]) == 0
    assert seen == [args]


def test_rescore_explains_a_request_that_was_never_recorded(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    recording = tmp_path / "agent.jsonl"
    recording.write_text("", encoding="utf-8")

    def missing(_argv: list[str]) -> None:
        raise NotRecordedError("z-ai/glm-5.2: no recorded reply for request 9f3dd4dda476")

    monkeypatch.setattr(rescore.run, "main", missing)
    monkeypatch.delenv("LLM_RECORDING", raising=False)
    monkeypatch.delenv("LLM_RECORDING_PATH", raising=False)
    assert rescore.main(["--recording", str(recording)]) == rescore.EXIT_NOT_RECORDED
    err = capsys.readouterr().err
    assert "9f3dd4dda476" in err
    assert "LLM_EXTRA_BODY" in err


def test_rescore_needs_an_existing_recording(tmp_path: Path) -> None:
    with pytest.raises(SystemExit):
        rescore.main(["--recording", str(tmp_path / "nowhere.jsonl")])
