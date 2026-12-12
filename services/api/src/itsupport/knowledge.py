"""Knowledge-base retrieval: hybrid search, fusion and reranking.

Two searchers share one interface (ADR 0003). ``AzureSearcher`` queries the
Terraform-owned Azure AI Search index: keyword plus server-vectorized
vector search (hybrid) for every rewritten query, the semantic ranker on
the primary query, and reciprocal rank fusion across the lists.
``LocalSearcher`` is the Development stand-in over ``kb/``: BM25 for the
keyword side, character-trigram TF-IDF cosine for the vector side, the
same fusion, and a lexical cross-scorer as the reranker. Both report what
they did, so the visible steps describe the real work.

Index documents carry the section heading as the first line of
``content`` and a section anchor on ``url`` (see services/ingest); a
document without them (an index filled before that change) still parses,
with an empty section.
"""

from __future__ import annotations

import asyncio
import logging
import math
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Protocol

logger = logging.getLogger(__name__)

_TITLE = re.compile(r"^title:\s*(.+?)\s*$", re.MULTILINE)
_HEADING = re.compile(r"^## (.+)$", re.MULTILINE)
_WORD = re.compile(r"[a-z0-9][a-z0-9\-]*")
RRF_K = 60

STOPWORDS = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "but",
        "by",
        "can",
        "do",
        "does",
        "for",
        "from",
        "how",
        "i",
        "if",
        "in",
        "into",
        "is",
        "it",
        "its",
        "me",
        "my",
        "of",
        "on",
        "or",
        "our",
        "so",
        "that",
        "the",
        "their",
        "them",
        "then",
        "there",
        "these",
        "this",
        "to",
        "up",
        "was",
        "we",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "will",
        "with",
        "you",
        "your",
        "yours",
        "not",
        "no",
        "should",
        "would",
        "could",
        "get",
        "got",
        "have",
        "has",
        "had",
        "am",
        "im",
        "i'm",
        "dont",
        "don't",
        "cant",
        "can't",
        "please",
        "help",
        "need",
        "want",
    ]
)


@dataclass(frozen=True)
class Passage:
    """One section of one knowledge-base article."""

    id: str
    title: str
    section: str
    text: str
    url: str
    score: float | None = None

    @property
    def article(self) -> str:
        """The article's file name, as the evaluation gate derives it."""
        tail = self.url.split("://", 1)[-1].rsplit("/", 1)[-1]
        return tail.split("?", 1)[0].split("#", 1)[0]


def github_anchor(heading: str) -> str:
    """The anchor GitHub gives a Markdown heading."""
    lowered = heading.strip().lower()
    kept = re.sub(r"[^\w\- ]", "", lowered)
    return kept.replace(" ", "-")


def passage_from_document(document: dict, score: float | None = None) -> Passage:
    """Read an index document; the first content line is the section heading."""
    content = str(document.get("content") or "")
    url = str(document.get("url") or "")
    section, text = "", content
    if "#" in url:
        first, _, rest = content.partition("\n")
        if rest.strip():
            section, text = first.strip(), rest.strip()
    return Passage(
        id=str(document.get("id") or ""),
        title=str(document.get("title") or ""),
        section=section,
        text=text,
        url=url,
        score=score,
    )


def load_kb(kb_dir: Path, base_url: str = "kb/") -> list[Passage]:
    """Chunk ``kb/`` the way services/ingest does, for the local stand-in."""
    passages: list[Passage] = []
    for path in sorted(kb_dir.glob("*.md")):
        raw = path.read_text(encoding="utf-8")
        match = _TITLE.search(raw)
        title = match.group(1) if match else path.stem
        headings = list(_HEADING.finditer(raw))
        number = 0
        for index, heading in enumerate(headings):
            end = headings[index + 1].start() if index + 1 < len(headings) else len(raw)
            body = raw[heading.end() : end].strip()
            if not body:
                continue
            number += 1
            name = heading.group(1).strip()
            passages.append(
                Passage(
                    id=f"{path.stem}-{number}",
                    title=title,
                    section=name,
                    text=body,
                    url=f"{base_url}{path.name}#{github_anchor(name)}",
                )
            )
    return passages


def terms(text: str) -> list[str]:
    """Lower-cased content words with a light plural/verb-ending fold."""
    out = []
    for word in _WORD.findall(text.lower()):
        if word in STOPWORDS:
            continue
        for suffix in ("ing", "ed", "es", "s"):
            if len(word) > len(suffix) + 3 and word.endswith(suffix):
                word = word[: -len(suffix)]
                break
        out.append(word)
    return out


@dataclass(frozen=True)
class SearchReport:
    """What one retrieval round did, for the visible steps."""

    passages: list[Passage]
    candidates: int
    lists: int
    ranker: str
    method: str


class Searcher(Protocol):
    name: str

    async def search(self, queries: Sequence[str], top: int = 6) -> SearchReport: ...


def reciprocal_rank_fusion(rankings: Sequence[Sequence[Passage]]) -> list[Passage]:
    """Fuse ranked lists: score = sum of 1 / (k + rank) over the lists."""
    scores: dict[str, float] = {}
    first: dict[str, Passage] = {}
    for ranking in rankings:
        for rank, passage in enumerate(ranking, start=1):
            scores[passage.id] = scores.get(passage.id, 0.0) + 1.0 / (RRF_K + rank)
            first.setdefault(passage.id, passage)
    ordered = sorted(scores, key=lambda key: (-scores[key], key))
    return [replace(first[key], score=scores[key]) for key in ordered]


class LocalSearcher:
    """The Development stand-in: BM25 + trigram vectors + a lexical reranker."""

    name = "local"

    def __init__(self, passages: Sequence[Passage]):
        self.passages = list(passages)
        self._docs = [
            terms(f"{p.title} {p.section} {p.title} {p.section} {p.text}")
            for p in self.passages
        ]
        self._avg = sum(map(len, self._docs)) / max(1, len(self._docs))
        frequency: Counter[str] = Counter()
        for doc in self._docs:
            frequency.update(set(doc))
        n = len(self._docs)
        self._idf = {
            term: math.log(1 + (n - df + 0.5) / (df + 0.5))
            for term, df in frequency.items()
        }
        grams = [
            self._trigrams(f"{p.title} {p.section} {p.text}") for p in self.passages
        ]
        gram_df: Counter[str] = Counter()
        for g in grams:
            gram_df.update(set(g))
        self._gram_idf = {
            g: math.log((1 + n) / (1 + df)) + 1 for g, df in gram_df.items()
        }
        self._vectors = [self._vector(g) for g in grams]

    @classmethod
    def from_directory(cls, kb_dir: Path, base_url: str = "kb/") -> LocalSearcher:
        return cls(load_kb(kb_dir, base_url))

    @staticmethod
    def _trigrams(text: str) -> Counter[str]:
        padded = f" {' '.join(terms(text))} "
        return Counter(padded[i : i + 3] for i in range(len(padded) - 2))

    def _vector(self, grams: Counter[str]) -> dict[str, float]:
        weights = {g: c * self._gram_idf.get(g, 1.0) for g, c in grams.items()}
        norm = math.sqrt(sum(w * w for w in weights.values())) or 1.0
        return {g: w / norm for g, w in weights.items()}

    def bm25(self, query: str, k1: float = 1.4, b: float = 0.75) -> list[Passage]:
        q = terms(query)
        scored = []
        for index, doc in enumerate(self._docs):
            counts = Counter(doc)
            score = 0.0
            for term in q:
                tf = counts.get(term, 0)
                if tf:
                    idf = self._idf.get(term, 0.0)
                    score += (
                        idf
                        * tf
                        * (k1 + 1)
                        / (tf + k1 * (1 - b + b * len(doc) / self._avg))
                    )
            if score > 0:
                scored.append((score, index))
        scored.sort(key=lambda item: (-item[0], item[1]))
        return [self.passages[i] for _, i in scored[:20]]

    def vector(self, query: str) -> list[Passage]:
        qv = self._vector(self._trigrams(query))
        scored = []
        for index, dv in enumerate(self._vectors):
            score = sum(w * dv.get(g, 0.0) for g, w in qv.items())
            if score > 0.05:
                scored.append((score, index))
        scored.sort(key=lambda item: (-item[0], item[1]))
        return [self.passages[i] for _, i in scored[:20]]

    def rerank_score(self, queries: Sequence[str], passage: Passage) -> float:
        """Query-term coverage, with section and title matches weighted up."""
        head = set(terms(f"{passage.title} {passage.section}"))
        body = set(terms(passage.text))
        best = 0.0
        for query in queries:
            q = set(terms(query))
            if not q:
                continue
            weight = sum(self._idf.get(t, 1.0) for t in q)
            hit = sum(
                self._idf.get(t, 1.0) * (1.6 if t in head else 1.0)
                for t in q
                if t in head or t in body
            )
            best = max(best, hit / weight)
        return round(min(best, 1.6) / 1.6 * 4, 3)

    async def search(self, queries: Sequence[str], top: int = 6) -> SearchReport:
        rankings: list[list[Passage]] = []
        for query in queries:
            rankings.append(self.bm25(query))
            rankings.append(self.vector(query))
        fused = reciprocal_rank_fusion(rankings)
        candidates = fused[:20]
        reranked = sorted(
            (replace(p, score=self.rerank_score(queries, p)) for p in candidates),
            key=lambda p: -(p.score or 0.0),
        )
        return SearchReport(
            passages=reranked[:top],
            candidates=len(fused),
            lists=len(rankings),
            ranker="local lexical reranker (stand-in)",
            method="BM25 + trigram vectors, fused (stand-in)",
        )


class AzureSearcher:
    """Azure AI Search: hybrid keyword + vector, semantic ranker, RRF across queries."""

    name = "azure"
    SELECT = ("id", "title", "content", "url")

    def __init__(self, client, semantic_configuration: str, vector_k: int = 12):
        self.client = client
        self.semantic_configuration = semantic_configuration
        self.vector_k = vector_k

    @classmethod
    def create(
        cls, endpoint: str, index_name: str, semantic_configuration: str
    ) -> AzureSearcher:
        from azure.identity.aio import DefaultAzureCredential
        from azure.search.documents.aio import SearchClient

        client = SearchClient(endpoint, index_name, DefaultAzureCredential())
        return cls(client, semantic_configuration)

    def _vector_query(self, text: str):
        from azure.search.documents.models import VectorizableTextQuery

        # The service embeds the text through the index's vectorizer, so the
        # API never calls the embedding deployment itself.
        return VectorizableTextQuery(
            text=text, k_nearest_neighbors=self.vector_k, fields="embedding"
        )

    async def _query(
        self, text: str, semantic: bool, top: int
    ) -> list[tuple[Passage, float | None]]:
        kwargs: dict = {
            "search_text": text,
            "vector_queries": [self._vector_query(text)],
            "select": list(self.SELECT),
            "top": top,
        }
        if semantic:
            kwargs.update(
                query_type="semantic",
                semantic_configuration_name=self.semantic_configuration,
            )
        results = await self.client.search(**kwargs)
        out = []
        async for result in results:
            reranker = result.get("@search.reranker_score")
            out.append((passage_from_document(result), reranker))
        return out

    async def search(self, queries: Sequence[str], top: int = 6) -> SearchReport:
        from azure.core.exceptions import HttpResponseError

        primary, *alternates = list(queries) or [""]
        ranker = "Azure AI Search semantic ranker"
        # The semantic ranker runs on the primary query only: the free tier
        # includes 1,000 semantic queries a month, and each round spends one.
        try:
            first = await self._query(primary, semantic=True, top=10)
        except HttpResponseError as error:
            logger.warning(
                "semantic query failed (%s); using hybrid order", error.status_code
            )
            ranker = "hybrid RRF order (semantic ranker unavailable)"
            first = await self._query(primary, semantic=False, top=10)
        others = await asyncio.gather(
            *(self._query(query, semantic=False, top=10) for query in alternates)
        )
        fused = reciprocal_rank_fusion(
            [[p for p, _ in first], *[[p for p, _ in o] for o in others]]
        )
        semantic_scores = {p.id: s for p, s in first if s is not None}
        if semantic_scores:
            # Semantic scores (0-4) order what the ranker saw; the rest keep
            # their fused order below them.
            fused.sort(
                key=lambda p: (-(semantic_scores.get(p.id, -1.0)), -(p.score or 0.0))
            )
            fused = [replace(p, score=semantic_scores.get(p.id)) for p in fused]
        return SearchReport(
            passages=fused[:top],
            candidates=len(fused),
            lists=1 + len(alternates),
            ranker=ranker,
            method="hybrid keyword + vector (Azure AI Search)",
        )
