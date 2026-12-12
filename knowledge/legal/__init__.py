"""The knowledge factory: sources become reviewed, versioned knowledge the agent reads.

This package writes knowledge and never acts on any system; `app/` reads published releases
and never imports from here (ADR 0009, enforced by a test once the agent reads releases).
"""
