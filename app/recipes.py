"""The recipes this project was generated with, in the order their hooks run (ADR 0006).

The generator (`tools/generate.py`) keeps the lines of the recipes chosen. Order matters:
postgres first, so the recipes after it can use the pool in their warm-up; tracing before
guards, so the chat span is still open when the guards record what a chat cost.
"""

from __future__ import annotations

from app.hooks import Recipe

RECIPES: list[Recipe] = []

# >>> recipe: postgres
from app import db  # noqa: E402

RECIPES.append(db.RECIPE)
# <<< recipe: postgres
# >>> recipe: tracing
from app import tracing  # noqa: E402

RECIPES.append(tracing.RECIPE)
# <<< recipe: tracing
# >>> recipe: guards
from app import guards  # noqa: E402

RECIPES.append(guards.RECIPE)
# <<< recipe: guards
# >>> recipe: knowledge
from app import knowledge  # noqa: E402

RECIPES.append(knowledge.RECIPE)
# <<< recipe: knowledge
# >>> recipe: demo
from app import demo  # noqa: E402

RECIPES.append(demo.RECIPE)
# <<< recipe: demo
