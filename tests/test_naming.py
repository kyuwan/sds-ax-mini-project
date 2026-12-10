"""PR 이름 규칙 테스트 (SERVICE.md 3.2절)."""

import pytest

from j2a.naming import (
    InvalidName,
    branch_name,
    default_pr_title,
    normalize_name,
    workflow_path,
)

REQUEST_ID = "3f9a1c2e-7b4d-4e1a-9c3b-0123456789ab"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("ci", "ci"),
        ("Deploy", "deploy"),
        ("my app", "my-app"),
        ("build_and_test", "build-and-test"),
        ("api.v2", "api-v2"),
        ("  release  ", "release"),
        ("a--b__c", "a-b-c"),
        ("-ci-", "ci"),
        ("배포-prod", "prod"),
        ("백엔드 api", "api"),
        ("CI-2026", "ci-2026"),
    ],
)
def test_normalize_name(raw, expected):
    assert normalize_name(raw) == expected


@pytest.mark.parametrize("raw", [None, "", "   "])
def test_empty_name_uses_default(raw):
    assert normalize_name(raw) == "ci"


@pytest.mark.parametrize("raw", ["배포", "___", "!!!", "-"])
def test_name_without_valid_chars_fails(raw):
    with pytest.raises(InvalidName, match="쓸 수 있는 글자"):
        normalize_name(raw)


def test_branch_name_uses_first_eight_chars_of_request_id():
    assert branch_name("ci", REQUEST_ID) == "j2a/ci-3f9a1c2e"
    assert branch_name("My App", REQUEST_ID) == "j2a/my-app-3f9a1c2e"


@pytest.mark.parametrize("request_id", ["", "abc", "3f9a/1c2e-xyz"])
def test_branch_name_rejects_bad_request_id(request_id):
    with pytest.raises(InvalidName, match="요청 ID"):
        branch_name("ci", request_id)


def test_workflow_path():
    assert workflow_path("ci") == ".github/workflows/ci.yml"
    assert workflow_path("Build Test") == ".github/workflows/build-test.yml"
    assert workflow_path("") == ".github/workflows/ci.yml"


def test_default_pr_title():
    assert default_pr_title("ci") == "ci: Jenkinsfile → GitHub Actions 전환 (ci)"
    assert default_pr_title("Deploy App") == "ci: Jenkinsfile → GitHub Actions 전환 (deploy-app)"
