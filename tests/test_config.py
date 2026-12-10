import pytest

from j2a.config import REQUIRED_GROUPS, ConfigError, load_settings

TOOLS = (
    "create_branch,create_or_update_file,create_pull_request,list_branches,"
    "get_file_contents,pull_request_read,actions_list,actions_get"
)

# 실제 값처럼 보이지 않는 가짜 값
FULL_ENV = {
    "AWS_ACCESS_KEY_ID": "test-access-key",
    "AWS_SECRET_ACCESS_KEY": "test-secret-key",
    "AWS_DEFAULT_REGION": "test-region",
    "BEDROCK_MODEL_ID": "test-model",
    "BEDROCK_EMBEDDING_MODEL_ID": "test-embedding",
    "GITHUB_PERSONAL_ACCESS_TOKEN": "test-github-token",
    "GITHUB_TOOLS": TOOLS,
    "GITHUB_MCP_SERVER_PATH": "bin/github-mcp-server",
    "ACTIONLINT_PATH": "bin/actionlint",
}


def write_env(tmp_path, values):
    path = tmp_path / ".env"
    path.write_text("".join(f"{k}={v}\n" for k, v in values.items()), encoding="utf-8")
    return path


def test_all_groups_pass_when_full(tmp_path):
    settings = load_settings(write_env(tmp_path, FULL_ENV), environ={})
    settings.require(*REQUIRED_GROUPS)


@pytest.mark.parametrize(
    ("group", "key"),
    [(group, key) for group, keys in REQUIRED_GROUPS.items() for key in keys],
)
def test_missing_key_fails_with_name_only(tmp_path, group, key):
    values = {k: v for k, v in FULL_ENV.items() if k != key}
    settings = load_settings(write_env(tmp_path, values), environ={})
    with pytest.raises(ConfigError) as exc:
        settings.require(group)
    message = str(exc.value)
    assert key in message
    for secret in settings.secret_values():
        assert secret not in message


def test_reports_all_missing_keys_at_once(tmp_path):
    settings = load_settings(write_env(tmp_path, {}), environ={})
    with pytest.raises(ConfigError) as exc:
        settings.require("bedrock", "actionlint")
    for key in REQUIRED_GROUPS["bedrock"] + REQUIRED_GROUPS["actionlint"]:
        assert key in str(exc.value)


def test_other_groups_not_required(tmp_path):
    values = {k: v for k, v in FULL_ENV.items() if k not in ("GITHUB_TOOLS",)}
    settings = load_settings(write_env(tmp_path, values), environ={})
    settings.require("bedrock", "actionlint")


def test_empty_string_is_missing(tmp_path):
    settings = load_settings(
        write_env(tmp_path, {**FULL_ENV, "AWS_DEFAULT_REGION": ""}), environ={}
    )
    with pytest.raises(ConfigError, match="AWS_DEFAULT_REGION"):
        settings.require("bedrock")


def test_defaults(tmp_path):
    settings = load_settings(write_env(tmp_path, {}), environ={})
    assert settings.chroma_persist_dir == "chroma"
    assert settings.checkpoint_db == "checkpoints/j2a.sqlite"
    assert settings.log_level == "INFO"
    assert settings.aws_session_token is None
    assert settings.github_host is None
    assert settings.github_tools == ()


def test_missing_env_file_is_ok(tmp_path):
    settings = load_settings(tmp_path / "없는파일.env", environ=FULL_ENV)
    settings.require(*REQUIRED_GROUPS)


def test_environ_overrides_env_file(tmp_path):
    path = write_env(tmp_path, FULL_ENV)
    settings = load_settings(path, environ={"BEDROCK_MODEL_ID": "test-model-from-env"})
    assert settings.bedrock_model_id == "test-model-from-env"
    assert settings.aws_default_region == "test-region"


def test_github_tools_parsed(tmp_path):
    settings = load_settings(write_env(tmp_path, FULL_ENV), environ={})
    assert len(settings.github_tools) == 8
    assert settings.github_tools[0] == "create_branch"
    assert settings.github_tools[-1] == "actions_get"


def test_secret_values_only_secrets(tmp_path):
    env = {**FULL_ENV, "AWS_SESSION_TOKEN": "test-session"}
    settings = load_settings(write_env(tmp_path, env), environ={})
    secrets = settings.secret_values()
    assert set(secrets) == {
        "test-access-key",
        "test-secret-key",
        "test-session",
        "test-github-token",
    }
    for not_secret in ("test-model", "test-region", "bin/actionlint"):
        assert not_secret not in secrets


def test_unknown_group_raises_value_error(tmp_path):
    settings = load_settings(write_env(tmp_path, FULL_ENV), environ={})
    with pytest.raises(ValueError):
        settings.require("없는묶음")


def test_reasoning_effort_default_medium(tmp_path):
    settings = load_settings(write_env(tmp_path, {}), environ={})
    assert settings.bedrock_reasoning_effort == "medium"


def test_reasoning_effort_from_env(tmp_path):
    path = write_env(tmp_path, {"BEDROCK_REASONING_EFFORT": "High"})
    assert load_settings(path, environ={}).bedrock_reasoning_effort == "high"


def test_invalid_reasoning_effort_raises(tmp_path):
    path = write_env(tmp_path, {"BEDROCK_REASONING_EFFORT": "extreme"})
    with pytest.raises(ConfigError, match="BEDROCK_REASONING_EFFORT"):
        load_settings(path, environ={})


def test_max_tokens_default(tmp_path):
    settings = load_settings(write_env(tmp_path, {}), environ={})
    assert settings.bedrock_max_tokens == 32000


def test_max_tokens_from_env(tmp_path):
    path = write_env(tmp_path, {"BEDROCK_MAX_TOKENS": "16000"})
    assert load_settings(path, environ={}).bedrock_max_tokens == 16000


@pytest.mark.parametrize("bad", ["0", "-1", "많이"])
def test_invalid_max_tokens_raises(tmp_path, bad):
    path = write_env(tmp_path, {"BEDROCK_MAX_TOKENS": bad})
    with pytest.raises(ConfigError, match="BEDROCK_MAX_TOKENS"):
        load_settings(path, environ={})
