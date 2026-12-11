"""그래프 상태와 Converter 출력 스키마 (CLAUDE.md "구현 메모").

`ConvertResult`는 Converter 에이전트의 구조화 출력(ProviderStrategy) 스키마이기도 하다.
필드 설명은 모델이 스키마만 보고도 무엇을 채울지 알 수 있게 한국어로 적는다.
"""

from typing import Literal, TypedDict

from langchain_core.messages import AnyMessage
from pydantic import BaseModel, Field


class Citation(BaseModel):
    """yml 값 하나와 그 근거 줄."""

    yaml_path: str = Field(
        description="yml 안의 위치. 배열 번호는 0부터 센다. 예: jobs.build.steps[1].run"
    )
    value: str = Field(description="그 위치에 쓴 값")
    source: str = Field(
        description="근거 `파일:줄` 하나. 예: data/guide/jenkins-to-actions.md:239, Jenkinsfile:5"
    )


class UnconvertedItem(BaseModel):
    """변환하지 못한 원본 항목."""

    item: str = Field(description="변환하지 못한 Jenkinsfile 원본 내용")
    reason: str = Field(description="변환하지 못한 이유")


class ConvertResult(BaseModel):
    """Jenkinsfile 변환 결과."""

    workflow_yaml: str = Field(description="GitHub Actions 워크플로 yml 전체")
    citations: list[Citation] = Field(description="yml 값마다 근거가 되는 `파일:줄` 인용")
    todos: list[str] = Field(description="가이드에 매핑이 없어 `# TODO(j2a):` 주석으로 남긴 항목")
    unconverted: list[UnconvertedItem] = Field(description="변환하지 못한 항목과 이유")
    secrets_to_register: list[str] = Field(
        description="저장소에 새로 등록해야 할 secret 이름. 값은 적지 않는다"
    )


Intent = Literal["convert", "pr", "qa", "refuse"]


class GuardDecision(BaseModel):
    """Guard의 주제·의도 판정 (SERVICE.md 4.4절). 구조화 출력 스키마이기도 하다."""

    in_scope: bool = Field(
        description=(
            "질문이 GitHub(저장소, PR, Actions 등), Jenkins, "
            "Jenkins → Actions 전환에 관한 것이면 true"
        )
    )
    intent: Intent = Field(
        description="convert: Jenkinsfile 변환, pr: 변환 후 PR 생성, qa: 질문 답변, refuse: 범위 밖"
    )
    repo: str | None = Field(
        description="PR을 만들 저장소 `owner/repo`. 입력에 없으면 null. 추측하지 않는다"
    )
    reason: str = Field(description="판정 이유 한 문장")


class QASource(BaseModel):
    """답변의 근거 하나."""

    kind: Literal["guide", "docs"] = Field(
        description="guide: 사내 가이드, docs: GitHub 공식 문서(search_github_docs 결과)"
    )
    ref: str = Field(
        description=(
            "guide면 근거 줄 하나를 `파일:줄`로(예: data/guide/jenkins-to-actions.md:239), "
            "docs면 검색 결과에 나온 URL 그대로"
        )
    )


class QAOutput(BaseModel):
    """QA 에이전트의 구조화 출력."""

    answer: str = Field(description="한국어 답변 본문. 출처 목록은 넣지 않는다")
    sources: list[QASource] = Field(description="답변의 근거. tool 결과에 실제로 나온 것만")


class CheckedSource(BaseModel):
    """코드 검사를 통과한 출처. 가이드 출처에는 섹션 제목을 코드가 붙인다."""

    kind: Literal["guide", "docs"]
    ref: str
    title: str | None = None


class QAResult(BaseModel):
    """검사를 마친 QA 결과."""

    answer: str
    sources: list[CheckedSource]
    dropped: list[str]  # 검사에서 뺀 출처와 이유


class ReviewDecision(TypedDict):
    """Human Review의 최종 결정(승인·거부). 수정은 승인 화면으로 돌아가므로 여기 남기지 않는다."""

    decision: Literal["approve", "edit", "reject"]
    approved_yaml_sha256: str | None
    reviewer: str
    decided_at: str


class PRTarget(TypedDict):
    """review_prepare가 GitHub 읽기로 확인한 PR 대상 (SERVICE.md 3.2절 이름 규칙)."""

    base: str
    name: str  # 정규화한 워크플로 이름
    branch: str  # j2a/<name>-<요청ID 앞 8자>
    path: str  # .github/workflows/<name>.yml
    existing_sha: str | None  # base에 같은 파일이 있으면 그 blob sha (덮어쓰기 경고)


PRStatus = Literal["waiting", "created", "rejected", "failed"]


class J2AState(TypedDict):
    request_id: str  # = checkpointer thread_id
    intent: Intent | None  # 미리 정하면(CLI 변환 등) Guard를 건너뛴다
    user_input: str  # 마스킹을 거친 입력
    jenkinsfile: str | None
    shared_lib: dict[str, str] | None  # SL 파일 경로(`vars/…`, `src/…`) → 텍스트. 없으면 None
    repo: str | None  # pr일 때 "owner/repo"
    guard: GuardDecision | None  # Guard 판정(보정 후). Guard를 건너뛰면 None
    result: ConvertResult | None
    converter_messages: list[AnyMessage]  # Converter 대화 이력(마스킹된 내용만). 재시도 때 덧붙임
    validation_errors: list[str]
    attempts: int  # 최대 3
    answer: str | None
    qa_result: QAResult | None  # qa일 때 답변과 검사한 출처
    review: ReviewDecision | None
    pr_url: str | None
    # --- PR 경로 (`j2a pr`, UI 변환 탭의 PR 만들기). 그 밖의 요청에서는 비어 있다 ---
    pr_base: str | None  # --base (기본 main)
    pr_name: str | None  # --name 원문. 정규화는 review_prepare가 한다
    pr_target: PRTarget | None
    pr_title: str | None  # 사람이 고친 PR 제목. 없으면 기본값
    pr_body: str | None  # 사람이 고친 PR 본문. 없으면 변환 보고서로 만든다
    edit_errors: list[str]  # 사람이 고친 yml의 수정 검증 오류. 있으면 승인할 수 없다
    edited_paths: list[str]  # 사람이 바꿔 출처 근거가 없는 yml 경로
    review_notice: str | None  # 승인 화면에 띄울 안내(잘못된 입력, 덮어쓰기 확인 필요 등)
    pr_status: PRStatus | None
    pr_from_conversion: bool  # UI 변환 결과로 시작한 PR. 다시 검증에 실패해도 다시 변환하지 않음
