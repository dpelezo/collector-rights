"""The public demo page: one HTML file and the sample customers it offers.

A lean stand-in for the full console (#7, Milestone 2): no build step, no keys in the
browser. The page calls `/chat` on the same origin, so every guard still applies.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from app.hooks import Recipe

PAGE = Path(__file__).parent / "static" / "index.html"


class SampleCustomer(BaseModel):
    email: str
    order_id: str
    try_asking: str


# Fictional customers from data/store.json, each with a question that shows one behaviour.
SAMPLES = (
    SampleCustomer(
        email="ben.okafor@example.com",
        order_id="BP-1002",
        try_asking="Where is my order BP-1002?",
    ),
    SampleCustomer(
        email="lena.fischer@example.com",
        order_id="BP-1027",
        try_asking="Can I send back the socks from BP-1027?",
    ),
    SampleCustomer(
        email="maya.chen@example.com",
        order_id="BP-1029",
        try_asking="Please cancel BP-1029.",
    ),
    SampleCustomer(
        email="rosa.lindgren@example.com",
        order_id="BP-1016",
        try_asking="Has my refund for BP-1016 come through?",
    ),
)


def page() -> str:
    return PAGE.read_text(encoding="utf-8")


class DemoRecipe(Recipe):
    """A one-file chat page at `/` and its sample customers."""

    name = "demo"

    def routes(self) -> APIRouter:
        router = APIRouter()

        @router.get("/", response_class=HTMLResponse, include_in_schema=False)
        def home() -> str:  # pyright: ignore[reportUnusedFunction]
            """The demo page: a chat that calls /chat, so every guard still applies."""
            return page()

        @router.get("/demo/customers")
        def demo_customers() -> list[SampleCustomer]:  # pyright: ignore[reportUnusedFunction]
            """Fictional customers the demo page offers to sign in as."""
            return list(SAMPLES)

        return router


RECIPE = DemoRecipe()
