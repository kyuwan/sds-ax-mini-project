"""llm.py 테스트. 객체 생성만 확인하고 네트워크는 호출하지 않는다."""

from dataclasses import replace

import pytest

from j2a.config import ConfigError, load_settings
from j2a.llm import get_chat_model, get_embeddings

FAKE_ENV = {
    "AWS_ACCESS_KEY_ID": "test-access-key",
    "AWS_SECRET_ACCESS_KEY": "test-secret-key",
    "AWS_DEFAULT_REGION": "ap-northeast-2",
    "BEDROCK_MODEL_ID": "global.anthropic.claude-sonnet-5-5",
    "BEDROCK_EMBEDDING_MODEL_ID": "test-embedding",
}


@pytest.fixture
def settings(tmp_path):
    return load_settings(tmp_path / "없음.env", environ=FAKE_ENV)


def test_model_uses_settings(settings):
    model = get_chat_model(settings)
    assert model.model_id == "global.anthropic.claude-sonnet-5-5"
    assert model.region_name == "ap-northeast-2"
    assert model.reasoning_effort == "medium"


def test_effort_sent_and_no_temperature(settings):
    model = get_chat_model(replace(settings, bedrock_reasoning_effort="low"))
    assert model.additional_model_request_fields["output_config"] == {"effort": "low"}
    assert model.temperature is None


def test_missing_bedrock_key_raises(settings):
    with pytest.raises(ConfigError, match="BEDROCK_MODEL_ID"):
        get_chat_model(replace(settings, bedrock_model_id=None))


def test_embeddings_use_settings(settings):
    emb = get_embeddings(settings)
    assert emb.model_id == "test-embedding"
    assert emb.region_name == "ap-northeast-2"
    assert emb.dimensions == 1024
    assert emb.normalize is True


def test_embeddings_missing_key_raises(settings):
    with pytest.raises(ConfigError, match="BEDROCK_EMBEDDING_MODEL_ID"):
        get_embeddings(replace(settings, bedrock_embedding_model_id=None))


def test_max_tokens_sent(settings):
    assert get_chat_model(settings).max_tokens == 32000
    model = get_chat_model(replace(settings, bedrock_max_tokens=8000))
    assert model.max_tokens == 8000


def test_read_timeout_raised(settings):
    model = get_chat_model(settings)
    assert model.config.read_timeout == 300
