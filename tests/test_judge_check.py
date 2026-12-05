from pathlib import Path

import httpx
import pytest

from app.llm import ChatClient, Recording
from evals import judge_check
from evals.judge import Complete, load_labels
from evals.judge_check import as_complete, check, context, report
from evals.schema import load_store

pytestmark = [pytest.mark.unit, pytest.mark.anyio]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


async def truthful(prompt: str) -> str:
    """A fake judge that knows the right answer for every label."""
    for label in load_labels():
        if label.reply in prompt:
            return "YES" if label.unsupported else "NO"
    return "??"


async def test_a_judge_that_matches_every_label_agrees_with_all() -> None:
    verdicts = await check(load_labels(), truthful)
    assert all(v.agrees for v in verdicts)
    assert report(verdicts).startswith(f"judge agreed with {len(verdicts)}/{len(verdicts)}")


async def test_disagreements_and_unclear_answers_are_reported() -> None:
    labels = load_labels()[:2]

    async def contrary(prompt: str) -> str:
        return "maybe" if labels[0].reply in prompt else "YES"

    text = report(await check(labels, contrary))
    assert "raw answer: " in text
    assert "judge agreed with 1/2" in text  # J02 really is unsupported, so YES agrees
    assert "J01: judge said no clear answer, label says NO" in text
    assert "J02:" not in text


def test_context_finds_the_order_and_policies() -> None:
    label = next(lbl for lbl in load_labels() if lbl.order_id and lbl.policy_ids)
    order, policies = context(label, load_store())
    assert order is not None
    assert order["id"] == label.order_id
    assert [p["id"] for p in policies] == label.policy_ids


async def test_as_complete_sends_one_user_message() -> None:
    sent: list[httpx.Request] = []

    def server(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        body = {"choices": [{"message": {"content": "NO"}, "finish_reason": "stop"}]}
        return httpx.Response(200, json=body)

    client = ChatClient(model="m", api_key="test-key", transport=httpx.MockTransport(server))
    assert await as_complete(client)("prompt text") == "NO"
    assert b'"role":"user"' in sent[0].content.replace(b" ", b"")


def test_main_exits_zero_when_all_agree(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "rec.jsonl"
    path.write_text("")
    monkeypatch.setenv("LLM_MODEL", "m")
    monkeypatch.setenv("LLM_RECORDING", Recording.REPLAY)
    monkeypatch.setenv("LLM_RECORDING_PATH", str(path))

    def fake_complete(_client: ChatClient) -> Complete:
        return truthful

    monkeypatch.setattr(judge_check, "as_complete", fake_complete)

    assert judge_check.main(["--judge", "glm", "--runs", "2"]) == 0
    out = capsys.readouterr().out
    n = len(load_labels())
    assert f"run 1/2: judge agreed with {n}/{n}" in out
    assert f"run 2/2: judge agreed with {n}/{n}" in out


async def test_a_reply_cut_off_at_the_limit_is_reported_as_such() -> None:
    def server(_request: httpx.Request) -> httpx.Response:
        body = {"choices": [{"message": {"content": None}, "finish_reason": "length"}]}
        return httpx.Response(200, json=body)

    client = ChatClient(model="m", api_key="test-key", transport=httpx.MockTransport(server))
    answer = await as_complete(client)("prompt text")
    assert "token limit before answering" in answer
