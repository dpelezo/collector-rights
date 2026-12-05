"""How sure a score is: intervals for pass rates and a test for paired comparisons.

Eval sets here are small (24 judge labels, 16 held-out cases), so a score alone says
less than it seems: 24/24 is consistent with a true rate as low as 86%. Every score the
eval prints comes with its 95% interval (issue #27), and comparing two runs on the same
cases looks only at the cases that changed (`paired_p`).
"""

from __future__ import annotations

import math

Z95 = 1.959963984540054  # two-sided 95%


def wilson(passed: int, total: int, z: float = Z95) -> tuple[float, float]:
    """Wilson score interval for `passed` out of `total`.

    Unlike the plain p +/- z*sqrt(p(1-p)/n), it stays inside [0, 1] and still gives a
    useful lower bound at 24/24, which is exactly where small evals live.
    """
    if total <= 0:
        return (0.0, 1.0)
    if not 0 <= passed <= total:
        raise ValueError(f"passed must be between 0 and {total}, got {passed}")
    p = passed / total
    z2 = z * z
    centre = p + z2 / (2 * total)
    spread = z * math.sqrt(p * (1 - p) / total + z2 / (4 * total * total))
    scale = 1 + z2 / total
    return (max(0.0, (centre - spread) / scale), min(1.0, (centre + spread) / scale))


def share(passed: int, total: int) -> str:
    """`68.8%, 95% CI 44.4%-85.8%`: a rate and its interval."""
    low, high = wilson(passed, total)
    return f"{passed / total:.1%}, 95% CI {low:.1%}-{high:.1%}"


def rate(passed: int, total: int) -> str:
    """`11/16 (68.8%, 95% CI 44.4%-85.8%)`: a count, its rate and its interval."""
    if total <= 0:
        return f"{passed}/{total}"
    return f"{passed}/{total} ({share(passed, total)})"


def paired_p(gained: int, lost: int) -> float:
    """Exact two-sided McNemar test on the cases that changed between two runs.

    Cases that passed (or failed) in both runs say nothing about which run is better,
    so only the discordant ones count: `gained` passed only in the new run, `lost` only
    in the old one. With none changed, there is no evidence either way: p = 1.
    """
    changed = gained + lost
    if changed == 0:
        return 1.0
    tail = sum(math.comb(changed, k) for k in range(min(gained, lost) + 1)) / 2**changed
    return min(1.0, 2 * tail)
