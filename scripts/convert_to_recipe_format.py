"""Convert the published release to the agent-launchpad `knowledge` recipe's format, once.

agent-launchpad#142, PR 4. Every block keeps its id, statement, quotes, topics, related
rules, eval cases, version and approval. Only where things are written changes:

    citation            -> cite
    kind                -> fields.kind
    explains            -> fields.explains           (when not empty)
    sources[].passage   -> sources[].source
    sources[].citation  -> fields.source_citations   (one per source, when any is set)
    approved.on         -> approved.date
    file name           -> the recipe's: the id, lower case, other characters as "-"

`releases.jsonl` keeps its history with the recipe's key names (`rules` -> `blocks`,
`on` -> `date`); the recorded hashes stay as they were. A new release line then names
the converted content, superseding the current one.

    uv run python scripts/convert_to_recipe_format.py --pr N [--date DATE]

It refuses to run on blocks that are already converted.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1] / "knowledge"


def old_block(text: str) -> dict[str, Any]:
    match = re.match(r"^---\n(.*?)\n---\n(.*)$", text, re.S)
    if match is None:
        raise ValueError("not a block")
    front: dict[str, Any] = yaml.safe_load(match.group(1)) or {}
    return {**front, "statement": match.group(2).strip()}


def convert(old: dict[str, Any]) -> dict[str, Any]:
    """One block, old format to the recipe's, as the dict `Block.model_validate` takes."""
    if "cite" in old or "fields" in old or "kind" not in old:
        raise ValueError(f"{old.get('id')}: not in the old format")
    fields: dict[str, Any] = {"kind": old["kind"]}
    if old.get("explains"):
        fields["explains"] = list(old["explains"])
    citations = [s.get("citation") for s in old["sources"]]
    if any(citations):
        fields["source_citations"] = citations
    new: dict[str, Any] = {
        "id": old["id"],
        "topics": list(old["topics"]),
        "sources": [
            {"source": s["passage"], "evidence": list(s["evidence"])} for s in old["sources"]
        ],
        "related": list(old.get("related", [])),
        "eval_cases": list(old.get("eval_cases", [])),
        "fields": fields,
        "version": old.get("version", 1),
        "statement": old["statement"],
    }
    if old.get("citation") is not None:
        new["cite"] = old["citation"]
    if old.get("approved"):
        a = old["approved"]
        new["approved"] = {"by": a["by"], "pr": a["pr"], "date": a["on"]}
    return new


def meaning(block: dict[str, Any]) -> tuple[Any, ...]:
    """Everything a block says, in either format, for the before/after comparison."""
    if "fields" in block or "cite" in block:
        fields = block.get("fields", {})
        cites = fields.get("source_citations") or [None] * len(block["sources"])
        sources = [
            (s["source"], c, tuple(s["evidence"]))
            for s, c in zip(block["sources"], cites, strict=True)
        ]
        kind, citation, explains = fields["kind"], block.get("cite"), fields.get("explains", [])
        approved = block.get("approved")
        stamp = (approved["by"], approved["pr"], approved["date"]) if approved else None
    else:
        sources = [
            (s["passage"], s.get("citation"), tuple(s["evidence"])) for s in block["sources"]
        ]
        kind, citation, explains = block["kind"], block.get("citation"), block.get("explains", [])
        approved = block.get("approved")
        stamp = (approved["by"], approved["pr"], approved["on"]) if approved else None
    return (
        block["id"],
        kind,
        citation,
        tuple(block["topics"]),
        tuple(sources),
        tuple(block.get("related", [])),
        tuple(explains),
        tuple(block.get("eval_cases", [])),
        block.get("version", 1),
        stamp,
        block["statement"],
    )


def main(argv: list[str] | None = None, root: Path = ROOT) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pr", type=int, required=True)
    parser.add_argument("--date", default=dt.date.today().isoformat())
    args = parser.parse_args(argv)

    sys.path.insert(0, str(root.parent))
    from knowledge.legal.blocks import (  # noqa: PLC0415 - the new format, after this checkout
        Block,
        load_releases,
        next_release,
        read_blocks,
        render,
    )

    published = root / "published"
    before: dict[str, tuple[Any, ...]] = {}
    paths = sorted(published.rglob("*.md"))
    converted: list[Block] = []
    for path in paths:
        old = old_block(path.read_text(encoding="utf-8"))
        before[old["id"]] = meaning(old)
        converted.append(Block.model_validate(convert(old)))
    for path in paths:
        path.unlink()
    for block in converted:
        target = published / block.topic / block.filename
        if target.exists():
            raise SystemExit(f"{block.id}: two blocks would share {target.name}")
        target.write_text(render(block), encoding="utf-8")

    after = {b.id: meaning(b.data()) for b in read_blocks(published)}
    if after != before:
        changed = sorted(i for i in before.keys() | after.keys() if before.get(i) != after.get(i))
        raise SystemExit(f"meaning changed for {len(changed)} blocks: {changed[:5]}")

    lines_path = root / "releases.jsonl"
    rows = [json.loads(line) for line in lines_path.read_text().splitlines() if line.strip()]
    renamed = [
        {("blocks" if k == "rules" else "date" if k == "on" else k): v for k, v in row.items()}
        for row in rows
    ]
    compact = "".join(json.dumps(r, separators=(",", ":")) + "\n" for r in renamed)
    lines_path.write_text(compact, encoding="utf-8")
    line = next_release(load_releases(lines_path), read_blocks(published), args.pr, args.date)
    with lines_path.open("a", encoding="utf-8") as out:
        out.write(line.model_dump_json() + "\n")
    print(
        f"{len(converted)} blocks converted, meaning unchanged; "
        f"release {line.id} ({line.hash[:12]})."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
