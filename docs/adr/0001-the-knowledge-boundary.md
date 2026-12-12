# ADR 0001: The pipeline writes knowledge; the agent only reads releases

- Status: accepted
- Date: 2026-12-05
- Tracks: dpelezo/agent-launchpad#124 (it becomes agent-launchpad's ADR 0009 when the knowledge-factory recipe lands, #131)

## Context

collector-rights answers questions about debt collection law from knowledge a pipeline builds out of source documents. Two things can go wrong at the seam between them:

- **The agent edits its own knowledge.** If the code that answers people can also write the facts it answers from, one bad reply can quietly change what every later reply says.
- **The pipeline acts on the world.** If the code that reads documents can also call the agent's tools, the API or the MCP server, then extracting a fact can act on a system, and a prompt injection in a source becomes an action.

## Decision

- **`knowledge/` is the pipeline.** It fetches sources, extracts facts with evidence, resolves them, runs review and publishes versioned releases. It never calls anything that acts on a system. From `app/` it may import only the model clients and tracing: `app.llm`, `app.decisions` and `app.telemetry`. Every model call still goes through one client per API shape.
- **`app/` is the runtime agent.** It reads the current published release and never writes knowledge. Its only way back into the pipeline is a gap: when it can't support an answer, it records the gap for the next review (#129). It never imports `knowledge/`.
- **The test is the rule.** `tests/test_boundary.py` reads every module's imports (with `ast`, without running it) and fails on any import across the line. Moving the line means changing this ADR, in its own pull request.

## Consequences

- The agent and the pipeline can't share code by accident. Anything both need, such as the release format, goes into a small shared module named here when it's written, and the test learns about it.
- A release is the only interface between them. The before-and-after comparison (#130) can swap the release for raw documents without touching the agent's code path.
- Gaps flow from `app/` to `knowledge/` as data (a file or a table), never as a function call.

## Update, 2026-12-11: the release format is the recipe's

The release format now comes from agent-launchpad's `knowledge` recipe (agent-launchpad#142). On the `knowledge/` side it's `knowledge/blocks.py`, which writes and checks blocks and releases. On the `app/` side it's `app/knowledge.py`, which reads the current release and checks its hash. The recipe keeps those two apart, as this ADR does, and its own boundary test agrees with ours. This project's legal pipeline lives in `knowledge/legal/`. The agent no longer reads releases from Postgres: Postgres publish was removed, and gaps stay in the agent's `rights_gaps` table. The line hasn't moved.
