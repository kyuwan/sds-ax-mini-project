"""`j2a resume` 테스트 (T38). `j2a pr` 테스트와 같은 가짜 의존성과 임시 SqliteSaver를 쓴다.

명령마다 SqliteSaver 연결을 새로 열고 닫으므로, 프로세스를 다시 시작한 것과 같은 조건이다.
"""

import test_cli_pr
from test_cli_pr import WRITES, run_pr
from test_human_review import BRANCH, REQUEST_ID
from typer.testing import CliRunner

from j2a.cli import app
from j2a.history import list_records

runner = CliRunner()
pr_env = test_cli_pr.pr_env  # `j2a pr` 테스트의 fixture를 그대로 쓴다


def resume(*args, input=""):
    return runner.invoke(app, ["resume", *args], input=input)


def leave_waiting():
    """승인 화면에서 입력 없이 끝내 승인 대기로 남긴다 (Ctrl+C와 같은 경로)."""
    result = run_pr("--reviewer", "kim", input="")
    assert result.exit_code == 1
    assert f"j2a resume {REQUEST_ID}" in result.output
    return result


def test_no_pending_requests(pr_env):
    result = resume()
    assert result.exit_code == 0, result.output
    assert "승인 대기 요청이 없습니다" in result.output


def test_waiting_request_is_listed(pr_env):
    leave_waiting()
    result = resume()
    assert result.exit_code == 0, result.output
    assert REQUEST_ID in result.output
    assert "octo/app" in result.output
    assert BRANCH in result.output
    # 승인 전이므로 GitHub 쓰기는 없다
    assert not set(WRITES) & set(pr_env["github"].names)


def test_resume_and_approve_creates_pr(pr_env):
    leave_waiting()
    reads = list(pr_env["github"].names)

    result = resume(REQUEST_ID, "--reviewer", "lee", input="a\n")

    assert result.exit_code == 0, result.output
    assert "승인 화면" in result.output
    assert "https://github.com/octo/app/pull/7" in result.output
    # 이어 갈 때 GitHub 읽기를 다시 하지 않고 바로 쓰기만 한다
    assert pr_env["github"].names == [*reads, *WRITES]
    record = list_records()[0]
    assert record["pr"]["status"] == "created"
    assert record["pr"]["reviewer"] == "lee"
    assert REQUEST_ID not in resume().output  # 끝난 요청은 목록에서 빠진다


def test_resume_and_reject_has_no_writes(pr_env):
    leave_waiting()
    result = resume(REQUEST_ID, "--reviewer", "lee", input="r\ny\n")
    assert result.exit_code == 0, result.output
    assert not set(WRITES) & set(pr_env["github"].names)
    assert "승인 대기 요청이 없습니다" in resume().output


def test_leaving_resume_keeps_request_waiting(pr_env):
    leave_waiting()
    result = resume(REQUEST_ID, input="")
    assert result.exit_code == 1
    assert f"j2a resume {REQUEST_ID}" in result.output
    assert REQUEST_ID in resume().output


def test_unknown_request_fails(pr_env):
    result = resume("00000000-0000-0000-0000-000000000000")
    assert result.exit_code == 1
    assert "승인 대기 중인 요청이 아닙니다" in result.output
