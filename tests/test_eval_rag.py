"""evaluation/rag.py 테스트 (T42). 검색은 가짜 함수로 대체한다."""

import json
from pathlib import Path

import pytest

from j2a.evaluation.rag import (
    RAG_SAMPLES,
    RagSample,
    RagSamplesError,
    load_rag_samples,
    measure_recall,
    section_of,
)
from j2a.rag.chunker import chunk_file
from j2a.tools.guide_search import GuideHit


def _hit(title: str) -> GuideHit:
    return GuideHit("data/guide/x.md", 1, 2, title, f"가이드 > {title}", "본문")


def test_section_of():
    assert section_of("12. Black Duck 스캔") == "§12"
    assert section_of(" 3. Runner") == "§3"
    assert section_of("부록") is None


def test_measure_recall_counts_hits_in_top_k():
    samples = [
        RagSample("a", "q1", ("§1",)),
        RagSample("b", "q2", ("§2", "§5")),
        RagSample("c", "q3", ("§9",)),
    ]
    results = {
        "q1": [_hit("1. 규칙"), _hit("2. Runner"), _hit("3. 도구")],
        "q2": [_hit("4. 도구"), _hit("5. 도구"), _hit("6. Action")],
        # §9는 4번째라 top-3 밖
        "q3": [_hit("1. 규칙"), _hit("2. Runner"), _hit("3. 도구"), _hit("9. 매핑")],
    }
    report = measure_recall(samples, lambda q: results[q], threshold=0.9, k=3)
    assert report.hits == 2 and report.recall == pytest.approx(2 / 3)
    assert not report.passed
    assert [c.id for c in report.missed] == ["c"]
    assert report.missed[0].found == ["§1", "§2", "§3"]
    assert report.to_dict()["total"] == 3


def test_all_hits_pass_threshold():
    samples = [RagSample("a", "q", ("§1",))]
    report = measure_recall(samples, lambda q: [_hit("1. 규칙")], threshold=0.9)
    assert report.passed and report.recall == 1.0


def test_load_rag_samples_rejects_bad_files(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"_meta": {}, "samples": []}), encoding="utf-8")
    with pytest.raises(RagSamplesError):
        load_rag_samples(bad)
    dup = tmp_path / "dup.json"
    s = {"id": "x", "question": "q", "expected_sections": ["§1"]}
    dup.write_text(json.dumps({"_meta": {"pass_threshold": 0.9}, "samples": [s, s]}), "utf-8")
    with pytest.raises(RagSamplesError):
        load_rag_samples(dup)


def test_committed_samples_cover_every_guide_section():
    samples, threshold = load_rag_samples(RAG_SAMPLES)
    assert threshold == 0.9
    covered = {sec for s in samples for sec in s.expected_sections}
    sections = {
        section_of(c.title) for c in chunk_file(Path("data/guide/jenkins-to-actions.md"), Path("."))
    }
    assert sections <= covered
