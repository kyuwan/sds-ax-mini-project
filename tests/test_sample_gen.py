"""테스트용 Jenkinsfile 생성 테스트 (T41a). 가짜 모델을 쓰고 네트워크는 부르지 않는다."""

import pytest
from fakes import FakeGuardModel

from j2a.llm import STRUCTURED_OUTPUT_METHOD
from j2a.sample_gen import (
    FEATURES,
    MAX_REQUEST_CHARS,
    GeneratedJenkinsfile,
    GenerationError,
    build_request,
    generate_jenkinsfile,
    missing_features,
    shape_errors,
    strip_fence,
)

FAKE_TOKEN = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"

GOOD = """pipeline {
    agent any
    options { timeout(time: 10, unit: 'MINUTES') }
    stages {
        stage('Build') {
            steps {
                withCredentials([string(credentialsId: 'npm-token', variable: 'T')]) {
                    sh 'npm ci && npm run build'
                }
            }
        }
    }
    post { failure { echo 'failed' } }
}"""


def reply(text: str = GOOD, notes: str = "빌드와 알림을 넣었습니다.") -> GeneratedJenkinsfile:
    return GeneratedJenkinsfile(jenkinsfile=text, notes=notes)


def test_twenty_features_with_unique_ids():
    assert len(FEATURES) == 20
    assert len({f.id for f in FEATURES}) == 20


def test_structured_output_uses_same_method_as_guard():
    model = FakeGuardModel(reply())
    generate_jenkinsfile(["credentials"], model=model)
    assert model.schema is GeneratedJenkinsfile
    assert model.method == STRUCTURED_OUTPUT_METHOD


def test_selected_features_and_masked_request_reach_llm():
    model = FakeGuardModel(reply())
    generate_jenkinsfile(["parallel", "docker_build"], f"Gradle로, 토큰 {FAKE_TOKEN}", model=model)
    system, human = model.seen[0]
    assert "테스트용 Jenkinsfile" in system.content
    assert "parallel 블록" in human.content
    assert "docker build" in human.content
    assert "Gradle로" in human.content
    assert FAKE_TOKEN not in human.content


def test_no_feature_asks_for_basic_pipeline():
    assert "기본 파이프라인" in build_request([], "")


def test_result_is_masked():
    text = GOOD.replace("echo 'failed'", f"echo '{FAKE_TOKEN}'")
    result = generate_jenkinsfile([], model=FakeGuardModel(reply(text, f"노트 {FAKE_TOKEN}")))
    assert FAKE_TOKEN not in result.jenkinsfile
    assert FAKE_TOKEN not in result.notes


def test_missing_features_are_warnings_not_errors():
    result = generate_jenkinsfile(
        ["credentials", "notify", "docker_build", "cron"], model=FakeGuardModel(reply())
    )
    assert result.missing == ["Docker 이미지 빌드", "Cron 정기 실행"]
    assert result.jenkinsfile.startswith("pipeline {")


@pytest.mark.parametrize(
    "feature, text",
    [
        ("maven", "sh 'mvn -B package'"),
        ("gradle", "sh './gradlew build'"),
        ("node", "sh 'npm ci'"),
        ("python", "sh 'pytest tests'"),
        ("jdk", "tools { jdk 'jdk21' }"),
        ("windows", "agent { label 'windows' }"),
        ("docker_agent", "agent { docker { image 'node:20' } }"),
        ("env", "environment { APP = 'web' }"),
        ("cron", "triggers { cron('H 2 * * *') }"),
        ("parameters", "parameters { string(name: 'X') }"),
        ("timeout", "options { timeout(time: 10, unit: 'MINUTES') }"),
        ("no_concurrent", "options { disableConcurrentBuilds() }"),
        ("when_branch", "when { branch 'main' }"),
        ("junit", "junit 'reports/*.xml'"),
        ("artifact", "archiveArtifacts artifacts: 'a.jar'"),
        ("parallel", "parallel {"),
        ("docker_build", "sh 'docker build -t app .'"),
        ("ssh_deploy", "sshagent(['deploy-key']) { sh 'scp app.jar web:/opt' }"),
        ("credentials", "environment { T = credentials('x') }"),
        ("notify", "post {"),
    ],
)
def test_feature_keywords(feature, text):
    assert missing_features(text, [feature]) == []
    assert missing_features("pipeline { }", [feature]) != []


def test_code_fence_is_stripped():
    assert strip_fence(f"```groovy\n{GOOD}\n```") == GOOD
    assert strip_fence(GOOD) == GOOD


@pytest.mark.parametrize(
    "text",
    [
        "@Library('lib') _\n// 주석\npipeline {\n}",
        "/* 머리 주석\n여러 줄 */\nimport foo.Bar\npipeline { agent any }",
    ],
)
def test_shape_allows_library_import_and_comments(text):
    assert shape_errors(text) == []


@pytest.mark.parametrize(
    "text, message",
    [
        ("", "비어 있습니다"),
        ("node { sh 'make' }", "pipeline {"),
        ("죄송합니다. 시를 써 드릴게요.", "pipeline {"),
        ("pipeline {\n  stages {\n}", "중괄호"),
        ("pipeline {\n" + "// x\n" * 5000 + "}", "너무 깁니다"),
    ],
)
def test_shape_errors(text, message):
    assert any(message in e for e in shape_errors(text))


def test_bad_shape_raises():
    with pytest.raises(GenerationError, match="Jenkinsfile 형태가 아닙니다"):
        generate_jenkinsfile([], model=FakeGuardModel(reply("이건 Jenkinsfile이 아닙니다.")))


def test_llm_failure_raises():
    with pytest.raises(GenerationError, match="생성에 실패"):
        generate_jenkinsfile([], model=FakeGuardModel(RuntimeError("boom")))


def test_unknown_feature_and_long_request_fail_before_llm():
    model = FakeGuardModel(reply())
    with pytest.raises(GenerationError, match="알 수 없는 항목"):
        generate_jenkinsfile(["nope"], model=model)
    with pytest.raises(GenerationError, match="자까지"):
        generate_jenkinsfile([], "x" * (MAX_REQUEST_CHARS + 1), model=model)
    assert model.seen == []
