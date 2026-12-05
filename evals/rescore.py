"""Score a recorded eval run again, with no model calls.

When an eval case, a scorer or the judge's labels change, the replies a paid run already
produced can be scored again for free:

    uv run python -m evals.rescore --recording agent.jsonl --agent live --split tuning \\
        --runs 3 --judge <the judge the run used> --out rescored.json

`--recording` is the agent.jsonl a run uploads as an artifact. Every other argument goes
to `evals.run` and must match the recorded run: the same split, runs and judge. The
environment must match too (LLM_MODEL, LLM_EXTRA_BODY, DECISIONS_EXTRA_BODY,
JUDGE_CHAT_EXTRA_BODY), because they are part of each request, and a request that wasn't
recorded can't be replayed. Replay hands each request's replies back in recorded order
(app.llm.Recordings), so run 2 gets run 2's reply.

Check it first: re-scored on the unchanged cases, the totals must equal the original
run's. Only then does a different total come from the change you made.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from app.llm import NotRecordedError
from evals import run

EXIT_NOT_RECORDED = 2
HINT = (
    "a request wasn't in the recording. Re-scoring needs the recorded run's settings: "
    "the same split, runs and judge, and the same LLM_MODEL, LLM_EXTRA_BODY, "
    "DECISIONS_EXTRA_BODY and JUDGE_CHAT_EXTRA_BODY. A prompt change also changes "
    "every request, so only a run recorded on this commit's prompt can be re-scored."
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Score a recorded eval run again, for free.")
    parser.add_argument("--recording", type=Path, required=True, help="a run's agent.jsonl")
    args, rest = parser.parse_known_args(argv)
    if not args.recording.is_file():
        parser.error(f"no recording at {args.recording}")
    os.environ["LLM_RECORDING"] = "replay"
    os.environ["LLM_RECORDING_PATH"] = str(args.recording)
    try:
        run.main(rest)
    except NotRecordedError as error:
        print(f"rescore: {error}\n{HINT}", file=sys.stderr)
        return EXIT_NOT_RECORDED
    return 0


if __name__ == "__main__":
    sys.exit(main())
