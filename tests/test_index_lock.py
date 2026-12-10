"""색인 잠금 테스트 (T29a)."""

import os
import time

import pytest
from langchain_core.embeddings import DeterministicFakeEmbedding
from typer.testing import CliRunner

from j2a.cli import app
from j2a.rag import lock as lock_mod
from j2a.rag.index import run_index
from j2a.rag.lock import IndexBusy, index_lock, index_running, lock_path


def test_lock_blocks_second_holder_and_releases(tmp_path):
    with index_lock(tmp_path):
        assert index_running(tmp_path)
        with pytest.raises(IndexBusy):
            with index_lock(tmp_path):
                pass
    assert not index_running(tmp_path)
    assert not lock_path(tmp_path).exists()


def test_lock_released_after_error(tmp_path):
    with pytest.raises(RuntimeError):
        with index_lock(tmp_path):
            raise RuntimeError("boom")
    assert not lock_path(tmp_path).exists()


def test_stale_lock_is_ignored(tmp_path):
    path = lock_path(tmp_path)
    path.write_text("pid=1\n")
    old = time.time() - lock_mod.STALE_SECONDS - 10
    os.utime(path, (old, old))

    assert not index_running(tmp_path)
    with index_lock(tmp_path):
        assert index_running(tmp_path)


def test_run_index_refuses_while_locked(workspace):
    persist = workspace / "chroma"
    with index_lock(persist):
        with pytest.raises(IndexBusy):
            run_index(DeterministicFakeEmbedding(size=8), str(persist))


def test_cli_index_fails_while_locked(workspace, monkeypatch):
    import j2a.cli as cli

    monkeypatch.setattr(cli, "get_embeddings", lambda s: DeterministicFakeEmbedding(size=8))
    with index_lock(workspace / "chroma"):
        result = CliRunner().invoke(app, ["index"])
    assert result.exit_code == 1
    assert "다른 색인이 실행 중" in result.output
