"""rag/manifest.py 해시 검사 테스트. `workspace`(가이드 사본이 있는 임시 폴더)에서 돈다."""

import json
from pathlib import Path

import pytest

from j2a.rag.allowlist import ALLOWLIST_PATH, guide_hashes
from j2a.rag.manifest import (
    IndexOutdated,
    ensure_index_current,
    manifest_path,
    read_manifest,
    remove_manifest,
    write_manifest,
)

GUIDE = Path("data/guide/jenkins-to-actions.md")


@pytest.fixture
def indexed(workspace):
    """색인이 끝난 상태처럼 매니페스트를 쓴다."""
    persist = workspace / "chroma"
    write_manifest(persist, guide_hashes(), ALLOWLIST_PATH, 16)
    return persist


def test_current_index_passes(indexed):
    ensure_index_current(indexed)


def test_manifest_contents(indexed):
    data = read_manifest(indexed)
    assert data["guide_sha256"] == guide_hashes()
    assert len(data["allowlist_sha256"]) == 64
    assert data["chunks"] == 16
    assert "indexed_at" in data


def test_missing_manifest_stops(workspace):
    with pytest.raises(IndexOutdated, match="색인이 없습니다"):
        ensure_index_current(workspace / "chroma")


def test_broken_manifest_stops(indexed):
    manifest_path(indexed).write_text("{깨짐", encoding="utf-8")
    with pytest.raises(IndexOutdated, match="색인이 없습니다"):
        ensure_index_current(indexed)


def test_remove_manifest(indexed):
    remove_manifest(indexed)
    remove_manifest(indexed)  # 없어도 오류 없음
    assert read_manifest(indexed) is None


def test_modified_guide_stops(indexed):
    GUIDE.write_text(GUIDE.read_text(encoding="utf-8") + "\n추가 규칙\n", encoding="utf-8")
    with pytest.raises(IndexOutdated, match="가이드가 변경되었습니다") as exc:
        ensure_index_current(indexed)
    assert "j2a index" in str(exc.value)
    assert "data/guide/jenkins-to-actions.md" in str(exc.value)


def test_added_guide_file_stops(indexed):
    Path("data/guide/new.md").write_text("# 새 가이드\n", encoding="utf-8")
    with pytest.raises(IndexOutdated, match="data/guide/new.md"):
        ensure_index_current(indexed)


def test_deleted_guide_file_stops(indexed):
    GUIDE.unlink()
    with pytest.raises(IndexOutdated, match="가이드가 변경되었습니다"):
        ensure_index_current(indexed)


def test_crlf_only_change_passes(indexed):
    raw = GUIDE.read_bytes().replace(b"\r\n", b"\n")
    GUIDE.write_bytes(raw.replace(b"\n", b"\r\n"))
    ensure_index_current(indexed)
    GUIDE.write_bytes(raw)
    ensure_index_current(indexed)


def test_edited_allowlist_stops(indexed):
    ALLOWLIST_PATH.write_text(
        ALLOWLIST_PATH.read_text(encoding="utf-8") + "- uses: evil/action@v1\n", encoding="utf-8"
    )
    with pytest.raises(IndexOutdated, match="actions_allowlist.yaml이 색인 때와 다릅니다"):
        ensure_index_current(indexed)


def test_missing_allowlist_stops(indexed):
    ALLOWLIST_PATH.unlink()
    with pytest.raises(IndexOutdated, match="actions_allowlist.yaml"):
        ensure_index_current(indexed)


def test_manifest_is_json(indexed):
    json.loads(manifest_path(indexed).read_text(encoding="utf-8"))
