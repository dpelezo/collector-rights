# One image for every host (ADR 0001): hosting differences live in environment variables.
FROM python:3.14-slim

COPY --from=ghcr.io/astral-sh/uv:0.11.32 /uv /usr/local/bin/uv

WORKDIR /srv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONUNBUFFERED=1

# Dependencies first, so code changes don't reinstall them.
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project

COPY app ./app
# The fictional store the agent answers about (app/store.py reads it at startup).
COPY data ./data
# >>> recipe: knowledge
# The reviewed knowledge release the agent searches (app/knowledge.py), without the
# fetched pages and cached replies a local build may have.
COPY knowledge ./knowledge
RUN rm -rf knowledge/.cache
# <<< recipe: knowledge

# Hosts set PORT; 8000 locally.
EXPOSE 8000
CMD ["sh", "-c", "uv run --no-sync uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
