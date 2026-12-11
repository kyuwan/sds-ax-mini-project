"""tools/actionlint.py 테스트. 실제 actionlint가 필요한 테스트는 바이너리가 없으면 skip한다."""

from pathlib import Path

import pytest

from j2a.config import load_settings
from j2a.tools import actionlint as actionlint_mod
from j2a.tools.actionlint import (
    GUIDE_FILE,
    ActionlintMissing,
    guide_runner_labels,
    validate_workflow,
)

FAKE_TOKEN = "ghp_" + "a1B2c3D4" * 5
_path = load_settings().actionlint_path
needs_actionlint = pytest.mark.skipif(
    not _path or not Path(_path).is_file(), reason="actionlint 바이너리 없음 (ACTIONLINT_PATH)"
)

VALID = """\
on:
  push:
    branches: [main]
  pull_request:
jobs:
  build:
    runs-on: [self-hosted, linux, x64, standard]
    steps:
      - uses: actions/checkout@v4
      - name: Build
        run: make build
      - name: Test
        run: make test
"""


def test_guide_runner_labels_from_section_2():
    labels = guide_runner_labels(GUIDE_FILE.read_text("utf-8"))
    assert "self-hosted" not in labels
    for label in ("standard", "docker", "large", "gpu", "msbuild", "xcode", "security"):
        assert label in labels


def test_guide_runner_labels_fails_without_table():
    with pytest.raises(ValueError):
        guide_runner_labels("# 가이드\n\n## 2. 사내 Runner 목록\n\n표 없음\n\n## 3. 다음\n")
    with pytest.raises(ValueError):
        guide_runner_labels("# 가이드\n\n## 1. 다른 섹션\n")


def test_missing_path_raises(tmp_path):
    with pytest.raises(ActionlintMissing):
        validate_workflow(VALID, actionlint_path=str(tmp_path / "nope.exe"))


def test_missing_setting_raises(monkeypatch):
    class NoActionlint:
        def require(self, *groups):
            raise RuntimeError("필수 설정이 없습니다: ACTIONLINT_PATH")

    monkeypatch.setattr(actionlint_mod, "load_settings", lambda: NoActionlint())
    with pytest.raises(ActionlintMissing):
        validate_workflow(VALID)


@needs_actionlint
def test_valid_workflow_passes():
    assert validate_workflow(VALID) == []


@needs_actionlint
def test_broken_workflow_returns_errors():
    broken = """\
on: push
jobs:
  build:
    steps:
      - run: echo ${{ foo.bar }}
    bogus: 1
"""
    errors = validate_workflow(broken)
    assert len(errors) == 3
    assert any(e.startswith("3:3: ") and '"runs-on" section is missing' in e for e in errors)
    assert any(e.startswith("5:") and 'undefined variable "foo"' in e for e in errors)
    assert any(e.startswith("6:") and 'unexpected key "bogus"' in e for e in errors)


@needs_actionlint
def test_unknown_runner_label_fails():
    errors = validate_workflow(VALID.replace("standard", "not-in-guide"))
    assert len(errors) == 1 and "[runner-label]" in errors[0]


@needs_actionlint
def test_errors_are_masked():
    broken = f"on: push\njobs:\n  build:\n    {FAKE_TOKEN}: 1\n"
    errors = validate_workflow(broken)
    assert errors
    assert all(FAKE_TOKEN not in e for e in errors)
    assert any("***" in e for e in errors)


ARTIFACT_V3 = """\
on: push
jobs:
  build:
    runs-on: [self-hosted, linux, x64, standard]
    steps:
      - uses: actions/checkout@v4
      - uses: actions/upload-artifact@v3
        with:
          name: dist
          path: dist/
"""


def test_is_allowed_too_old_only_for_allowlisted_action_kind():
    msg = 'the runner of "{}" action is too old to run on GitHub Actions. update it'
    allowed = {"actions/upload-artifact@v3"}
    ok = {"kind": "action", "message": msg.format("actions/upload-artifact@v3")}
    assert actionlint_mod.is_allowed_too_old(ok, allowed)
    other = {"kind": "action", "message": msg.format("actions/setup-node@v1")}
    assert not actionlint_mod.is_allowed_too_old(other, allowed)
    wrong_kind = {"kind": "expression", "message": ok["message"]}
    assert not actionlint_mod.is_allowed_too_old(wrong_kind, allowed)


@needs_actionlint
def test_allowlisted_old_action_is_not_an_error():
    # 가이드 9절이 정한 v3를 actionlint가 낡았다고 막아도 allowlist에 있으면 통과한다.
    assert validate_workflow(ARTIFACT_V3) == []


@needs_actionlint
def test_old_action_outside_allowlist_still_fails():
    errors = validate_workflow(ARTIFACT_V3.replace("upload-artifact@v3", "upload-artifact@v2"))
    assert len(errors) == 1 and "too old" in errors[0] and "[action]" in errors[0]


@needs_actionlint
def test_allowlisted_old_action_fails_with_other_allowlist(tmp_path):
    other = tmp_path / "allow.yaml"
    other.write_text("actions:\n- uses: actions/checkout@v4\n", encoding="utf-8")
    errors = validate_workflow(ARTIFACT_V3, allowlist_path=other)
    assert len(errors) == 1 and "too old" in errors[0]
