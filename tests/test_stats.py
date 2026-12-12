import json
from pathlib import Path

import pytest

from evals.compare import compare
from evals.compare import main as compare_main
from evals.stats import paired_p, rate, share, wilson

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("passed", "total", "low", "high"),
    [
        (24, 24, 0.862, 1.000),  # a perfect score on 24 labels still allows 86%
        (11, 16, 0.444, 0.858),  # the baseline's held-out score
        (0, 24, 0.000, 0.138),
        (12, 24, 0.314, 0.686),
    ],
)
def test_wilson_matches_known_values(passed: int, total: int, low: float, high: float) -> None:
    got_low, got_high = wilson(passed, total)
    assert got_low == pytest.approx(low, abs=0.001)
    assert got_high == pytest.approx(high, abs=0.001)


def test_wilson_edges() -> None:
    assert wilson(0, 0) == (0.0, 1.0)
    with pytest.raises(ValueError, match="between 0 and 4"):
        wilson(5, 4)


def test_rate_and_share_read_naturally() -> None:
    assert rate(11, 16) == "11/16 (68.8%, 95% CI 44.4%-85.8%)"
    assert share(24, 24) == "100.0%, 95% CI 86.2%-100.0%"
    assert rate(0, 0) == "0/0"


@pytest.mark.parametrize(
    ("gained", "lost", "p"),
    [(0, 0, 1.0), (3, 0, 0.25), (5, 0, 0.0625), (6, 0, 0.03125), (2, 2, 1.0), (1, 6, 0.125)],
)
def test_paired_p_is_the_exact_mcnemar_test(gained: int, lost: int, p: float) -> None:
    assert paired_p(gained, lost) == pytest.approx(p)
    assert paired_p(lost, gained) == pytest.approx(p)  # symmetric


def run(agent: str, passed: dict[str, bool]) -> dict[str, object]:
    return {
        "agent": agent,
        "scores": [{"case_id": c, "passed": p, "failures": []} for c, p in passed.items()],
    }


def test_compare_lists_what_changed_and_warns_about_noise() -> None:
    before = run("baseline", {"H01": True, "H02": False, "H03": False, "H04": True})
    after = run("live", {"H01": True, "H02": True, "H03": True, "H04": False})
    text, same = compare(before, after)

    assert same
    assert "before: baseline  2/4" in text
    assert "after:  live  3/4" in text
    assert "fixed:  2  H02, H03" in text
    assert "broken: 1  H04" in text
    assert "p = 1.000" in text
    assert "could be noise" in text


def test_compare_refuses_runs_over_different_cases(tmp_path: Path) -> None:
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    a.write_text(json.dumps(run("x", {"H01": True})))
    b.write_text(json.dumps(run("y", {"H02": True})))
    assert compare_main([str(a), str(b)]) == 1
    same = tmp_path / "same.json"
    same.write_text(json.dumps(run("y", {"H01": False})))
    assert compare_main([str(a), str(same)]) == 0


def test_compare_warns_when_the_runs_had_different_hosts() -> None:
    scores = [{"case_id": "A", "passed": True}]

    def run(hosts: object) -> dict[str, object]:
        data: dict[str, object] = {"scores": scores}
        if hosts is not None:
            data["hosts"] = hosts
        return data

    def warned(before: object, after: object) -> bool:
        text, _ = compare(run(before), run(after))
        return "answered by" in text

    assert warned({"CoreWeave": 2, "Together": 1}, {"CoreWeave": 3})
    assert warned({"CoreWeave": 3}, {"Together": 3})
    assert warned({"CoreWeave": 2, "Together": 1}, {"CoreWeave": 2, "Together": 1})
    assert not warned({"CoreWeave": 3}, {"CoreWeave": 5})  # one pinned host
    assert not warned(None, {"CoreWeave": 3})  # an older file without hosts
    assert not warned({}, {})  # an endpoint that reports none
