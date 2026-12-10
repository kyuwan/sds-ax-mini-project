"""masking.py 테스트. 모든 값은 가짜이며, 토큰 형태 값은 조립해서 만든다."""

from pathlib import Path

import pytest

from j2a.masking import MASK, Masker

GUIDE = Path(__file__).parent.parent / "data" / "guide" / "jenkins-to-actions.md"

FAKE_GH_BODY = "a1B2c3D4" * 5  # 40자
FAKE_AWS_KEY = "AKIA" + "TESTFAKE" * 2


@pytest.fixture
def masker() -> Masker:
    return Masker()


# --- 탐지 패턴별 ---


def test_private_key_block_body_is_masked(masker: Masker) -> None:
    text = (
        "-----BEGIN RSA PRIVATE KEY-----\nfakeLINE1abc\nfakeLINE2def\n-----END RSA PRIVATE KEY-----"
    )
    result = masker.mask(text)
    assert "fakeLINE" not in result
    assert result == f"-----BEGIN RSA PRIVATE KEY-----\n{MASK}\n\n-----END RSA PRIVATE KEY-----"


def test_private_key_masking_keeps_line_count(masker: Masker) -> None:
    # 줄 수가 같아야 마스킹한 Jenkinsfile의 줄 번호가 원본과 맞는다
    text = "a\n-----BEGIN PRIVATE KEY-----\nl1\nl2\nl3\n-----END PRIVATE KEY-----\nsh 'make'"
    result = masker.mask(text)
    assert len(result.splitlines()) == len(text.splitlines())
    assert result.splitlines()[-1] == "sh 'make'"
    assert "l2" not in result


def test_openssh_private_key_is_masked(masker: Masker) -> None:
    text = "-----BEGIN OPENSSH PRIVATE KEY-----\nfakebody\n-----END OPENSSH PRIVATE KEY-----"
    assert "fakebody" not in masker.mask(text)


@pytest.mark.parametrize("scheme", ["https", "http"])
def test_url_credentials_are_masked(masker: Masker, scheme: str) -> None:
    text = f"git clone {scheme}://fakeuser:fakepass9@git.example.com/repo.git"
    assert masker.mask(text) == f"git clone {scheme}://{MASK}:{MASK}@git.example.com/repo.git"


def test_url_without_credentials_is_kept(masker: Masker) -> None:
    text = "https://github.com/owner/repo and user@example.com"
    assert masker.mask(text) == text


@pytest.mark.parametrize("prefix", ["ghp_", "gho_", "ghu_", "ghs_", "ghr_"])
def test_github_tokens_are_masked(masker: Masker, prefix: str) -> None:
    token = prefix + FAKE_GH_BODY
    assert masker.mask(f"export GH={token} done") == f"export GH={MASK} done"


def test_github_fine_grained_pat_is_masked(masker: Masker) -> None:
    token = "github_pat_" + "11FAKE" + "_x" * 20
    assert masker.mask(f"use {token} now") == f"use {MASK} now"


@pytest.mark.parametrize("prefix", ["AKIA", "ASIA"])
def test_aws_access_key_is_masked(masker: Masker, prefix: str) -> None:
    key = prefix + FAKE_AWS_KEY[4:]
    assert masker.mask(f"key {key} end") == f"key {MASK} end"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("password=hunter2fake", f"password={MASK}"),
        ("token = 'abc-fake'", f"token = '{MASK}'"),
        ('SECRET: "fake value"', f'SECRET: "{MASK}"'),
        ("db_password: fakepw1", f"db_password: {MASK}"),
        ("aws_secret_access_key=fakeSecret123", f"aws_secret_access_key={MASK}"),
        ("api_key=fakekey", f"api_key={MASK}"),
        ('{"apiKey": "fakekey"}', f'{{"apiKey": "{MASK}"}}'),
        ("mvn -Dnexus.password=fakepw deploy", f"mvn -Dnexus.password={MASK} deploy"),
    ],
)
def test_key_value_secrets_are_masked(masker: Masker, text: str, expected: str) -> None:
    assert masker.mask(text) == expected


# --- 남겨야 하는 것 ---


@pytest.mark.parametrize(
    "text",
    [
        "credentialsId: 'nexus-deploy'",
        "usernamePassword(credentialsId: 'nexus-deploy', usernameVariable: 'U', "
        "passwordVariable: 'P')",
        "string(credentialsId: 'api-token', variable: 'TOKEN')",
        "TOKEN: ${{ secrets.API_TOKEN }}",
        "BLACKDUCK_TOKEN: ${{ secrets.BLACKDUCK_TOKEN }}",
        "mvn -Dnexus.password=$P deploy",
        'password: "${NEXUS_PASS}"',
        "PASSWORD = credentials('nexus')",
        "token: env.GH_TOKEN",
        "echo $PWD:/opt",
    ],
)
def test_references_and_identifiers_are_kept(masker: Masker, text: str) -> None:
    assert masker.mask(text) == text


# --- 질문에 말로 쓴 비밀값 ---


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("비밀번호는 Hunter2!@# 인데 왜 실패해?", f"비밀번호는 {MASK} 인데 왜 실패해?"),
        ("비밀번호는 Hunter2!@#인데 왜 실패해?", f"비밀번호는 {MASK}인데 왜 실패해?"),
        ("토큰: abc123def456 이야", f"토큰: {MASK} 이야"),
        ("패스워드가 fake-pw-9 맞나요", f"패스워드가 {MASK} 맞나요"),
        ("my token is abc123def456", f"my token is {MASK}"),
    ],
)
def test_spoken_secrets_are_masked(masker: Masker, text: str, expected: str) -> None:
    assert masker.mask(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "아래 secret은 사내 플랫폼팀이 등록했습니다.",
        "the token is required",
        "비밀번호는 abc12 입니다",  # 6자 미만
        "토큰은 ${{ secrets.API_TOKEN }} 으로 넘깁니다",
    ],
)
def test_ordinary_sentences_are_kept(masker: Masker, text: str) -> None:
    assert masker.mask(text) == text


# --- .env 실제 값 ---


def test_env_values_are_replaced() -> None:
    masker = Masker(["fake-env-secret-value", "short"])
    text = "value fake-env-secret-value and short word"
    assert masker.mask(text) == f"value {MASK} and short word"


def test_longer_env_value_replaced_first() -> None:
    masker = Masker(["fakeprefix", "fakeprefix-and-more"])
    assert masker.mask("x fakeprefix-and-more y") == f"x {MASK} y"


def test_empty_env_values_are_ignored() -> None:
    assert Masker([""]).mask("plain text") == "plain text"


# --- 공통 성질 ---


def test_mask_is_idempotent() -> None:
    masker = Masker(["fake-env-secret-value"])
    text = (
        f"password='pw-fake' url=https://u:p@h.example {FAKE_AWS_KEY} "
        "비밀번호는 Hunter2!@# fake-env-secret-value\n"
        "-----BEGIN PRIVATE KEY-----\nbody\n-----END PRIVATE KEY-----"
    )
    once = masker.mask(text)
    assert masker.mask(once) == once


def test_guide_is_unchanged() -> None:
    text = GUIDE.read_text(encoding="utf-8")
    assert Masker().mask(text) == text
