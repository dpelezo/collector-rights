"""A small BM25 retriever: deterministic, no model and no new dependency.

The same retriever serves both arms of the before/after eval (#130), so only what it
searches over differs: chunks of the raw source texts, or the reviewed release's rules.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass

STOP = frozenset(
    (
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "can",
        "do",
        "does",
        "for",
        "from",
        "has",
        "have",
        "i",
        "if",
        "in",
        "is",
        "it",
        "its",
        "me",
        "my",
        "of",
        "on",
        "or",
        "so",
        "than",
        "that",
        "the",
        "their",
        "them",
        "they",
        "this",
        "to",
        "was",
        "were",
        "what",
        "when",
        "where",
        "which",
        "who",
        "will",
        "with",
        "you",
        "your",
    )
)
SHORTEST_STEM = 3  # a stem keeps at least this many letters: "calls" -> "call", "bus" stays
SUFFIXES = ("ing", "ed", "es", "s")


def stem(word: str) -> str:
    """A light suffix strip, so "arrested", "arrests" and "arrest" match."""
    if word.endswith("ss"):
        return word
    for suffix in SUFFIXES:
        if word.endswith(suffix) and len(word) - len(suffix) >= SHORTEST_STEM:
            return word[: -len(suffix)]
    return word


def tokens(text: str) -> list[str]:
    """Lower-case word stems without stop words; "7am" reads as "7 am", "a.m." as "am"."""
    text = text.lower().replace("\u2019", "'").replace("a.m.", "am").replace("p.m.", "pm")
    text = re.sub(r"(\d)([a-z])", r"\1 \2", text)
    return [stem(w) for w in re.findall(r"[a-z0-9]+", text) if w not in STOP]


@dataclass(frozen=True)
class Doc:
    id: str
    text: str


class BM25:
    def __init__(self, docs: list[Doc], k1: float = 1.5, b: float = 0.75) -> None:
        self.docs = docs
        self.k1, self.b = k1, b
        self.terms = [Counter(tokens(d.text)) for d in docs]
        self.lengths = [sum(t.values()) for t in self.terms]
        self.average = sum(self.lengths) / len(docs) if docs else 0.0
        seen: Counter[str] = Counter()
        for terms in self.terms:
            seen.update(terms.keys())
        n = len(docs)
        self.idf = {t: math.log(1 + (n - df + 0.5) / (df + 0.5)) for t, df in seen.items()}

    def score(self, query: list[str], i: int) -> float:
        terms, length = self.terms[i], self.lengths[i]
        total = 0.0
        for term in query:
            tf = terms.get(term, 0)
            if tf:
                norm = 1 - self.b + self.b * length / self.average
                total += self.idf[term] * tf * (self.k1 + 1) / (tf + self.k1 * norm)
        return total

    def search(self, query: str, k: int) -> list[Doc]:
        """The k best documents with a positive score, best first; ties keep corpus order."""
        q = tokens(query)
        scored = [(self.score(q, i), -i) for i in range(len(self.docs))]
        best = sorted((s for s in scored if s[0] > 0), reverse=True)[:k]
        return [self.docs[-i] for _, i in best]
