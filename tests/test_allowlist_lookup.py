"""tools/allowlist_lookup.py 테스트. 네트워크 없이 yaml 파일만 읽는다."""

from pathlib import Path

import pytest
import yaml

from j2a.rag.allowlist import ALLOWLIST_PATH, load_allowlist
from j2a.tools.allowlist_lookup import (
    HEADER,
    AllowlistMissing,
    format_allowed_actions,
    make_allowlist_tool,
)

ROOT = Path(__file__).parent.parent
REPO_ALLOWLIST = ROOT / ALLOWLIST_PATH
FAKE_TOKEN = "ghp_" + "a1B2c3D4" * 5


def _rows(text: str) -> list[list[str]]:
    lines = text.splitlines()
    assert lines[0] == HEADER
    return [[cell.strip() for cell in line.split(" | ")] for line in lines[1:]]


def test_tool_returns_all_18_uses_with_source():
    out = make_allowlist_tool(REPO_ALLOWLIST).invoke({})
    rows = _rows(out)
    actions = load_allowlist(REPO_ALLOWLIST)["actions"]
    assert len(rows) == len(actions) == 18
    for row, entry in zip(rows, actions, strict=True):
        assert row[0] == entry["uses"]
        assert row[1] == entry["columns"]["용도"]
        assert row[2] == entry["source"]


def test_short_list_has_three_columns_only():
    out = format_allowed_actions(REPO_ALLOWLIST)
    assert all(len(row) == 3 for row in _rows(out))
    assert "BLACKDUCK_TOKEN" not in out  # secret 열은 넣지 않음
    assert "project-name" not in out  # with 열은 넣지 않음


def test_tool_name_and_no_args():
    t = make_allowlist_tool(REPO_ALLOWLIST)
    assert t.name == "list_allowed_actions"
    assert t.args == {}


def test_output_is_masked(tmp_path):
    data = load_allowlist(REPO_ALLOWLIST)
    data["actions"][0]["columns"]["용도"] = f"토큰 {FAKE_TOKEN} 사용"
    path = tmp_path / "actions_allowlist.yaml"
    path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")

    out = format_allowed_actions(path)
    assert FAKE_TOKEN not in out
    assert "***" in out


def test_missing_file_says_run_index(tmp_path):
    with pytest.raises(AllowlistMissing, match="j2a index"):
        format_allowed_actions(tmp_path / "none.yaml")


def test_tool_reads_file_on_each_call(tmp_path):
    path = tmp_path / "actions_allowlist.yaml"
    data = load_allowlist(REPO_ALLOWLIST)
    path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    t = make_allowlist_tool(path)
    assert "actions/checkout@v4" in t.invoke({})

    data["actions"] = data["actions"][:1]
    path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    assert "actions/checkout@v4" not in t.invoke({})
