"""pytest 공용 설정."""

import logging

import pytest

from j2a import logging_setup


@pytest.fixture(autouse=True)
def isolated_logs(tmp_path, monkeypatch):
    """테스트가 실제 `logs/`에 기록하지 않도록 로그 경로를 임시 폴더로 바꾼다."""
    log_dir = tmp_path / "logs"
    monkeypatch.setattr(logging_setup, "LOG_DIR", log_dir)
    yield log_dir
    logger = logging.getLogger(logging_setup.LOGGER_NAME)
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()


@pytest.fixture(autouse=True)
def isolated_history(tmp_path, monkeypatch):
    """테스트가 실제 `history/`에 변환 기록을 남기지 않도록 경로를 임시 폴더로 바꾼다."""
    from j2a import history

    history_dir = tmp_path / "history"
    monkeypatch.setattr(history, "HISTORY_DIR", history_dir)
    return history_dir


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    """가이드와 allowlist 사본이 있는 임시 작업 폴더로 옮긴다.

    색인 테스트가 저장소의 data/ 파일을 고치지 않게 한다.
    """
    import shutil
    from pathlib import Path

    root = Path(__file__).parent.parent
    shutil.copytree(root / "data" / "guide", tmp_path / "data" / "guide")
    shutil.copy(root / "data" / "actions_allowlist.yaml", tmp_path / "data")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CHROMA_PERSIST_DIR", str(tmp_path / "chroma"))
    return tmp_path
