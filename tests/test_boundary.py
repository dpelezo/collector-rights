"""The knowledge boundary (docs/adr/0001): the pipeline writes knowledge, the agent only reads it.

Imports are read with `ast`, so a module is checked without being run.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[1]
# The only parts of app/ the pipeline may use: the model clients and tracing.
PIPELINE_MAY_USE = frozenset({"app.llm", "app.decisions", "app.telemetry"})


def imports(path: Path, root: Path = ROOT) -> set[str]:
    """Every module a file imports, as dotted names (relative imports resolved)."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    package = ".".join(path.relative_to(root).with_suffix("").parts[:-1])
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                parent = package.rsplit(".", node.level - 1)[0] if node.level > 1 else package
                base = f"{parent}.{base}" if base else parent
            found.add(base)
            found |= {f"{base}.{alias.name}" for alias in node.names}
    return found


def modules(folder: str) -> list[Path]:
    return sorted((ROOT / folder).rglob("*.py"))


def crossing(name: str, prefix: str) -> bool:
    return name == prefix or name.startswith(f"{prefix}.")


def test_the_agent_never_imports_the_pipeline() -> None:
    offenders = {
        f"{path.relative_to(ROOT)} imports {name}"
        for path in modules("app")
        for name in imports(path)
        if crossing(name, "knowledge")
    }
    assert not offenders, sorted(offenders)


def test_the_pipeline_uses_only_the_model_clients_and_tracing_from_app() -> None:
    offenders: set[str] = set()
    for path in modules("knowledge"):
        for name in imports(path):
            if crossing(name, "app") and name != "app":
                allowed = any(crossing(name, ok) for ok in PIPELINE_MAY_USE)
                # `from app import llm` names app.llm; the bare `app` it also yields is harmless.
                if not allowed:
                    offenders.add(f"{path.relative_to(ROOT)} imports {name}")
    assert not offenders, sorted(offenders)


def test_the_checker_sees_every_kind_of_import(tmp_path: Path) -> None:
    (tmp_path / "app").mkdir()
    sample = tmp_path / "app" / "bad.py"
    sample.write_text(
        "import knowledge.legal.sources\nfrom knowledge import release\nfrom .agent import run\n"
    )
    found = imports(sample, tmp_path)
    assert "knowledge.legal.sources" in found
    assert "knowledge.release" in found
    assert "app.agent.run" in found
