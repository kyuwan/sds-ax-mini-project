"""`j2a eval --rag` CLI 테스트 (T42). 검색은 가짜로 대체한다."""

import json

from typer.testing import CliRunner

import j2a.cli as cli
import j2a.evaluation.rag as rag_mod
import j2a.rag.index as index_mod
import j2a.tools.guide_search as gs
from j2a.cli import app
from j2a.tools.guide_search import GuideHit

runner = CliRunner()


def _patch(monkeypatch, tmp_path, titles):
    samples = {
        "_meta": {"pass_threshold": 0.9},
        "samples": [
            {"id": "r1", "question": "q1", "expected_sections": ["§1"]},
            {"id": "r2", "question": "q2", "expected_sections": ["§2"]},
        ],
    }
    path = tmp_path / "rag.json"
    path.write_text(json.dumps(samples), encoding="utf-8")
    load = rag_mod.load_rag_samples
    monkeypatch.setattr(rag_mod, "load_rag_samples", lambda: load(path))
    monkeypatch.setattr(cli, "ensure_index_current", lambda d: None)
    monkeypatch.setattr(cli, "get_embeddings", lambda s: object())
    monkeypatch.setattr(cli, "EVAL_RESULTS_DIR", tmp_path / "results")
    monkeypatch.setattr(index_mod, "open_index", lambda e, d: object())
    hits = {q: [GuideHit("g.md", 1, 2, t, t, "") for t in ts] for q, ts in titles.items()}
    monkeypatch.setattr(gs, "search_guide", lambda q, store: hits[q])


def test_eval_unknown_type_stops_before_running():
    result = runner.invoke(app, ["eval", "--type", "nope"])
    assert result.exit_code == 1 and "알 수 없는 유형" in result.output


def test_eval_cases_prints_table_and_saves(monkeypatch, tmp_path):
    import j2a.evaluation.judges as judges_mod
    from j2a.evaluation.runner import RunOutcome

    monkeypatch.setattr(cli, "ensure_index_current", lambda d: None)
    monkeypatch.setattr(cli, "EVAL_RESULTS_DIR", tmp_path / "results")
    calls = []

    def fake_build(types, log_dir, cases=None):
        def judge(case):
            calls.append(case["id"])
            return RunOutcome(case["id"] != "ref-002", ["거부하지 않았습니다."])

        return {t: judge for t in types}

    monkeypatch.setattr(judges_mod, "build_judges", fake_build)
    result = runner.invoke(app, ["eval", "--type", "refusal", "--runs", "1"])
    assert result.exit_code == 0, result.output
    assert "통과 ref-001 (refusal) 1/1" in result.output
    assert "실패 ref-002 (refusal) 0/1" in result.output
    assert "| refusal | 4 | 5 | 80% |" in result.output
    assert len(calls) == 5
    assert len(list((tmp_path / "results").glob("eval-*.json"))) == 1


def test_eval_rag_passes_and_saves(monkeypatch, tmp_path):
    _patch(monkeypatch, tmp_path, {"q1": ["1. 규칙"], "q2": ["2. Runner"]})
    result = runner.invoke(app, ["eval", "--rag"])
    assert result.exit_code == 0, result.output
    assert "1.00 (2/2)" in result.output and "통과" in result.output
    saved = list((tmp_path / "results").glob("rag-*.json"))
    assert len(saved) == 1 and json.loads(saved[0].read_text("utf-8"))["passed"] is True


def test_eval_rag_below_threshold_lists_missed(monkeypatch, tmp_path):
    _patch(monkeypatch, tmp_path, {"q1": ["1. 규칙"], "q2": ["9. 매핑"]})
    result = runner.invoke(app, ["eval", "--rag"])
    assert result.exit_code == 1
    assert "0.50 (1/2)" in result.output and "미달" in result.output
    assert "놓침 r2" in result.output
