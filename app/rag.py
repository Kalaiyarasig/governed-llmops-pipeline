"""Retrieval over the policy documents in knowledge/.

Uses BM25 keyword scoring in pure Python: no vector database, no embedding
calls, zero idle cost, and fully deterministic for tests. Swapping in
Bedrock Knowledge Bases or pgvector only changes this module.
"""

import math
import re
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache

from app.config import ROOT

STOPWORDS = {
    "a",
    "an",
    "the",
    "is",
    "are",
    "was",
    "of",
    "to",
    "in",
    "for",
    "on",
    "and",
    "or",
    "what",
    "how",
    "when",
    "which",
    "who",
    "do",
    "does",
    "can",
    "i",
    "we",
    "my",
    "our",
    "it",
    "be",
    "by",
    "with",
    "within",
    "this",
    "that",
    "at",
    "as",
    "from",
    "there",
    "much",
    "many",
    "long",
    "need",
    "any",
    "if",
    "after",
    "per",
    "s",
    # Domain stopwords: every document mentions the bank, so they carry no signal.
    "meridian",
    "bank",
}
K1, B = 1.5, 0.75


@dataclass(frozen=True)
class Chunk:
    doc_id: str
    section: str
    text: str


@dataclass(frozen=True)
class Hit:
    chunk: Chunk
    score: float


def tokenize(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9]+", text.lower())
    return [_stem(w) for w in words if w not in STOPWORDS]


def _stem(word: str) -> str:
    # Tiny plural stemmer: "disputes" -> "dispute", "payees" -> "payee".
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def _chunk_document(doc_id: str, text: str) -> list[Chunk]:
    chunks = []
    for block in re.split(r"\n(?=## )", text):
        lines = block.strip().splitlines()
        if not lines or not lines[0].startswith("## "):
            continue  # skip title and disclaimer
        body = " ".join(line.strip() for line in lines[1:] if line.strip())
        if body:
            chunks.append(Chunk(doc_id=doc_id, section=lines[0][3:].strip(), text=body))
    return chunks


class Index:
    def __init__(self, chunks: list[Chunk]):
        self.chunks = chunks
        self.docs_tokens = [tokenize(f"{c.section} {c.text}") for c in chunks]
        self.avg_len = sum(len(t) for t in self.docs_tokens) / max(len(chunks), 1)
        df = Counter()
        for tokens in self.docs_tokens:
            df.update(set(tokens))
        n = len(chunks)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def search(self, query: str, top_k: int) -> list[Hit]:
        q_terms = set(tokenize(query))
        hits = []
        for chunk, tokens in zip(self.chunks, self.docs_tokens, strict=False):
            tf = Counter(tokens)
            score = 0.0
            for term in q_terms:
                if term not in tf:
                    continue
                f = tf[term]
                norm = f * (K1 + 1) / (f + K1 * (1 - B + B * len(tokens) / self.avg_len))
                score += self.idf[term] * norm
            if score > 0:
                hits.append(Hit(chunk=chunk, score=round(score, 3)))
        hits.sort(key=lambda h: h.score, reverse=True)
        return hits[:top_k]


@lru_cache(maxsize=1)
def get_index() -> Index:
    chunks = []
    for path in sorted((ROOT / "knowledge").glob("*.md")):
        chunks.extend(_chunk_document(path.stem, path.read_text()))
    return Index(chunks)


def format_context(hits: list[Hit]) -> str:
    return "\n".join(f"[{h.chunk.doc_id}] {h.chunk.section}: {h.chunk.text}" for h in hits)
