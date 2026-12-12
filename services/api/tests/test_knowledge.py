"""Retrieval: the local stand-in, Azure AI Search's shape, fusion, passages."""

from __future__ import annotations

import importlib.util
import sys

import pytest
from azure.core.exceptions import HttpResponseError

from itsupport.knowledge import (
    AzureSearcher,
    LocalSearcher,
    Passage,
    github_anchor,
    load_kb,
    passage_from_document,
    reciprocal_rank_fusion,
)
from itsupport.settings import REPO_ROOT

KB = REPO_ROOT / "kb"


def ingest_chunking():
    path = REPO_ROOT / "services/ingest/src/ingest/chunking.py"
    spec = importlib.util.spec_from_file_location("ingest_chunking_for_api", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_the_stand_in_chunks_kb_exactly_like_ingest():
    chunking = ingest_chunking()
    sha = "0" * 40
    chunks = chunking.chunk_kb(KB, "o/r", sha)
    passages = load_kb(KB)
    assert [p.id for p in passages] == [ch.id for ch in chunks]
    for passage, chunk in zip(passages, chunks, strict=True):
        assert passage.title == chunk.title
        assert passage.section == chunk.section
        assert chunk.content == f"{passage.section}\n{passage.text}"
        assert chunk.url.endswith(passage.url.removeprefix("kb/"))
        # What the index returns reads back into the same passage.
        indexed = passage_from_document(
            {
                "id": chunk.id,
                "title": chunk.title,
                "content": chunk.content,
                "url": chunk.url,
            }
        )
        assert (indexed.section, indexed.text) == (passage.section, passage.text)
    assert chunking.github_anchor("Your first day: set up") == github_anchor(
        "Your first day: set up"
    )


def test_knowledge_base_size_and_shape():
    passages = load_kb(KB)
    articles = {p.article for p in passages}
    assert 25 <= len(articles) <= 35
    assert all(p.section and p.text for p in passages)
    assert len({p.id for p in passages}) == len(passages)


def test_documents_without_a_section_anchor_keep_their_content():
    old = passage_from_document(
        {
            "id": "vpn-1",
            "title": "VPN",
            "content": "Line one\nLine two",
            "url": "https://x/kb/vpn.md",
        }
    )
    assert old.section == "" and old.text == "Line one\nLine two"
    assert old.article == "vpn.md"


def test_reciprocal_rank_fusion_rewards_agreement():
    a, b, c = (Passage(id=i, title=i, section="", text="", url=i) for i in "abc")
    fused = reciprocal_rank_fusion([[a, b, c], [b, c], [b]])
    assert [p.id for p in fused] == ["b", "c", "a"]
    assert (fused[0].score or 0) > (fused[1].score or 0)


async def test_local_searcher_finds_the_article_and_reports_its_method():
    searcher = LocalSearcher.from_directory(KB)
    report = await searcher.search(["add an office printer", "printer driver"], top=3)
    assert report.passages[0].article == "printer.md"
    assert report.lists == 4  # BM25 and vectors for each query
    assert "stand-in" in report.ranker and "stand-in" in report.method
    assert report.candidates >= len(report.passages)


async def test_local_searcher_handles_empty_queries():
    report = await LocalSearcher.from_directory(KB).search([""], top=3)
    assert report.passages == [] or all(p.score is not None for p in report.passages)


class FakeResults:
    def __init__(self, rows):
        self.rows = rows

    def __aiter__(self):
        async def rows():
            for row in self.rows:
                yield row

        return rows()


class FakeSearchClient:
    def __init__(self, fail_semantic=False):
        self.fail_semantic = fail_semantic
        self.requests = []

    async def search(self, **kwargs):
        self.requests.append(kwargs)
        if kwargs.get("query_type") == "semantic" and self.fail_semantic:
            raise HttpResponseError(message="semantic quota")
        text = kwargs["search_text"]
        semantic = kwargs.get("query_type") == "semantic"
        rows = [
            {
                "id": f"{text}-{n}",
                "title": "T",
                "content": f"Heading {n}\nBody {n}",
                "url": f"https://x/kb/{text}.md#heading-{n}",
                **({"@search.reranker_score": 3.0 - n} if semantic else {}),
            }
            for n in range(3)
        ]
        return FakeResults(rows)


async def test_azure_searcher_spends_one_semantic_query_per_round():
    client = FakeSearchClient()
    searcher = AzureSearcher(client, "kb-semantic")
    report = await searcher.search(["primary", "alt1", "alt2"], top=4)
    semantic = [r for r in client.requests if r.get("query_type") == "semantic"]
    assert len(semantic) == 1
    assert semantic[0]["semantic_configuration_name"] == "kb-semantic"
    assert all(r["vector_queries"][0].fields == "embedding" for r in client.requests)
    assert all(
        r["select"] == ["id", "title", "content", "url"] for r in client.requests
    )
    assert report.lists == 3
    assert [p.id for p in report.passages[:3]] == [
        "primary-0",
        "primary-1",
        "primary-2",
    ]
    assert report.passages[0].section == "Heading 0"
    assert report.ranker == "Azure AI Search semantic ranker"


async def test_azure_searcher_falls_back_to_hybrid_order():
    client = FakeSearchClient(fail_semantic=True)
    report = await AzureSearcher(client, "kb-semantic").search(["primary"], top=3)
    assert "unavailable" in report.ranker
    assert [p.id for p in report.passages] == ["primary-0", "primary-1", "primary-2"]


@pytest.mark.parametrize(
    ("heading", "anchor"),
    [
        ("Connect", "connect"),
        ("If the reset fails", "if-the-reset-fails"),
        ("Wi-Fi & more", "wi-fi--more"),
    ],
)
def test_github_anchor(heading, anchor):
    assert github_anchor(heading) == anchor
