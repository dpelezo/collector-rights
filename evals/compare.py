"""Compare two eval runs on the same cases: which cases changed, and could it be noise?

    uv run python -m evals.compare .eval-runs/before.json .eval-runs/after.json

Both files come from `evals.run --out`. Totals hide what matters: 11/16 to 12/16 can be
one case fixed, or three fixed and two broken. This lists every case that changed and
tests only those (exact McNemar), since a case that passed both times says nothing about
which run is better. Exits 1 if the runs don't cover the same cases.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, cast

from evals.stats import paired_p, rate

SIGNIFICANT = 0.05


def load(path: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def as_hosts(value: object) -> dict[str, int]:
    """Calls per host from a run file or a client; anything else counts as none."""
    if not isinstance(value, dict):
        return {}
    items = cast("dict[object, object]", value).items()
    return {str(host): n for host, n in items if isinstance(n, int)}


def host_warning(before_value: object, after_value: object) -> list[str]:
    """A warning unless both runs were answered by the same single host.

    Runs that don't record hosts (older files, endpoints that don't report them) get none.
    """
    before, after = as_hosts(before_value), as_hosts(after_value)
    if not (before and after):
        return []
    if len(before) == 1 and before.keys() == after.keys():
        return []
    return [
        f"warning: the runs were answered by {len(before)} and {len(after)} hosts "
        f"({', '.join(sorted(before))} vs {', '.join(sorted(after))}), so some of the "
        "difference may be the host; pin one with LLM_EXTRA_BODY to rule that out"
    ]


def compare(before: dict[str, Any], after: dict[str, Any]) -> tuple[str, bool]:
    """A report, and whether both runs covered the same cases."""
    old = {s["case_id"]: bool(s["passed"]) for s in before["scores"]}
    new = {s["case_id"]: bool(s["passed"]) for s in after["scores"]}
    if set(old) != set(new):
        only = sorted(set(old) ^ set(new))
        return f"the runs cover different cases: {', '.join(only)}", False

    warnings: list[str] = []
    for key, what in (("judge", "judged"), ("runs", "run")):
        if before.get(key) != after.get(key):
            warnings.append(
                f"warning: the runs were {what} differently ({before.get(key)} vs "
                f"{after.get(key)}), so some of the difference is the setup, not the agent"
            )
    warnings.extend(host_warning(before.get("hosts"), after.get("hosts")))
    gained = sorted(c for c in old if new[c] and not old[c])
    lost = sorted(c for c in old if old[c] and not new[c])
    total = len(old)
    p = paired_p(len(gained), len(lost))
    lines = [
        *warnings,
        f"before: {before.get('agent', '?')}  {rate(sum(old.values()), total)}",
        f"after:  {after.get('agent', '?')}  {rate(sum(new.values()), total)}",
        f"fixed:  {len(gained)}  {', '.join(gained) or '-'}",
        f"broken: {len(lost)}  {', '.join(lost) or '-'}",
        f"paired test on the {len(gained) + len(lost)} changed cases: p = {p:.3f}",
    ]
    if p >= SIGNIFICANT:
        lines.append("the difference could be noise: more cases or more runs are needed")
    return "\n".join(lines), True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    args = parser.parse_args(argv)
    text, same_cases = compare(load(args.before), load(args.after))
    print(text)
    return 0 if same_cases else 1


if __name__ == "__main__":
    sys.exit(main())
