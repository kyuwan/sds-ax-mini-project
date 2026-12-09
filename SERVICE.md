# Jenkins → GitHub Actions 전환 Agent

> 이 문서는 서비스 명세입니다. 구현과 평가는 이 문서를 기준으로 합니다.
> 개발 규칙은 [CLAUDE.md](CLAUDE.md)에 있습니다.

## 1. 배경과 목적

- 사내 GitHub(GHES)를 운영하고 있습니다. 사내에는 아직 Jenkins를 쓰는 사용자가 많습니다.
- 이 사용자들이 **GitHub Actions로 쉽게 옮겨 갈 수 있도록** 돕는 Agent를 제공합니다.
- Agent가 하는 일은 세 가지입니다.
  1. **변환**: Jenkinsfile을 GitHub Actions 워크플로 yml로 바꿉니다. 가장 중요한 기능입니다.
  2. **PR 생성**: 사용자가 대상 저장소를 알려 주면, 사람이 승인한 뒤 변환한 yml을 담은 PR을 만듭니다.
  3. **질의응답**: 전환에 관한 질문에 답합니다.
     - 예: "Blackduck을 돌리는 Actions yml은 어떻게 만들어?"
     - 예: "Jenkins에서는 withCredentials를 썼는데, Actions에서는 어떻게 써?"
- GitHub, Jenkins, Actions와 관계없는 질문은 **모두 거부**합니다.

## 2. 사용 시나리오

| # | 사용자 입력 | Agent 동작 | 결과 |
|---|---|---|---|
| S1 | Jenkinsfile | 사내 가이드를 검색해 변환하고, 결과를 검증합니다. | Actions yml, 변환 보고서 |
| S2 | Jenkinsfile과 대상 저장소 | S1을 수행합니다. 그다음 **사람의 승인**을 받고, 브랜치를 만들어 yml을 커밋한 뒤 PR을 엽니다. | PR 링크, 변환 보고서 |
| S3 | 전환 관련 질문 | 사내 가이드를 먼저 찾고, 필요하면 공식 문서도 검색해 답합니다. | 출처가 달린 답변 |
| S4 | 범위 밖 질문 | 거부합니다. | 정해진 거부 메시지 |

## 3. 기능 범위

### 3.1 변환

| 입력 유형 | 처리 방식 |
|---|---|
| Declarative Pipeline | 전부 변환합니다. |
| Scripted Pipeline | 자주 쓰이는 패턴만 변환합니다. 나머지는 미변환 항목으로 보고서에 남깁니다. |
| Shared Library (SL) | 소스가 있으면 함께 변환합니다. 소스가 없으면 TODO로 남깁니다. |

- 변환은 **사내 전환 가이드(5절)를 근거로** 합니다.
  - 가이드에 없는 매핑은 지어내지 않습니다.
  - 해당 항목은 건너뛰고 TODO로 표시한 뒤 보고서에 남깁니다.
- 변환 결과는 **actionlint**와 **출처 인용 검사(6절)**로 검증합니다.
  - 검증에 실패하면 Agent가 고친 뒤 다시 검증합니다. 최대 3회까지 시도합니다.
  - 3회 안에 통과하지 못하면 실패 상태 그대로 보고서에 남깁니다. 이 결과로는 PR을 만들 수 없습니다.
- 변환 보고서에는 다음 내용이 들어갑니다.
  - 변환한 항목과 각 항목의 출처
  - TODO로 남긴 항목
  - 미변환 항목과 그 이유
  - 저장소에 등록해야 할 secret 목록
  - 검증 결과 (actionlint, 인용 검사, 시도 횟수)

### 3.2 PR 생성

- 사용자가 저장소(`owner/repo`)를 알려 줄 때만 실행합니다.
- 검증을 통과한 결과만 PR로 만들 수 있습니다.
- **PR을 만들기 전에 반드시 사람의 승인을 받습니다(휴먼 인 더 루프).**
  - 승인 전에는 브랜치 생성, 커밋, PR 생성을 포함해 GitHub에 아무것도 쓰지 않습니다.
  - 승인 화면에 보여 줄 내용
    - 대상 저장소와 base 브랜치
    - 새로 만들 브랜치 이름과 파일 경로
    - 생성된 yml 전체
    - 변환 보고서 (TODO, 미변환 항목, 등록해야 할 secret)
    - PR 제목과 본문 미리보기 (마스킹 적용)
  - 사용자가 고를 수 있는 선택지
    - **승인**: PR을 생성합니다.
    - **수정**: 사용자가 yml이나 PR 제목·본문을 고칩니다. 고친 yml은 Validator를 다시 통과해야 하고, 그다음 다시 승인을 받습니다.
    - **거부**: GitHub에 아무것도 쓰지 않고 종료합니다. yml과 보고서는 로컬에 남깁니다.
  - 시간이 지나도 자동으로 승인하지 않습니다. 승인 대기 상태는 저장되므로 나중에 이어서 진행할 수 있습니다.
- 승인 후에는 다음 순서로 진행합니다.
  1. 새 브랜치 `j2a/<name>`을 만듭니다.
  2. `.github/workflows/<name>.yml`을 커밋합니다.
  3. PR을 생성하고, 본문에 변환 보고서를 넣습니다.
- 기본 브랜치에 직접 커밋하지 않습니다. PR을 자동으로 merge하지도 않습니다.

### 3.3 질의응답

- 답을 찾는 순서는 사내 가이드(Chroma 검색) → GitHub 공식 문서 → Jenkins 공식 문서입니다.
- 사내 가이드와 공식 문서가 다르면 **사내 가이드를 우선**합니다. 차이가 있다는 점은 답변에 밝힙니다.
- 답변에는 출처를 붙입니다.
  - 사내 가이드: `파일:줄`과 섹션 제목
  - 공식 문서: URL

### 3.4 범위 밖 질문 거부

- 허용 주제는 GitHub(저장소, PR, Actions 등), Jenkins, Jenkins → Actions 전환입니다.
- 그 밖의 질문에는 정해진 거부 메시지로 답합니다.
- 판정은 Guard 노드가 합니다(4.4절).
- 평가는 eval_set.json의 `refusal` 케이스와 `in_scope_edge` 케이스로 합니다(8절).
  - `in_scope_edge`는 범위 안인데 거부하기 쉬운 질문입니다.

### 3.5 웹 UI (Streamlit)

#### 탭 구성

| 탭 | 내용 |
|---|---|
| **변환** | ① Jenkinsfile을 업로드하거나 붙여 넣습니다. ② 원본과 생성된 yml을 좌우로 나란히 보여 줍니다. ③ yml 줄마다 출처(`파일:줄`)를 표시합니다. ④ TODO, 미변환 항목, 등록해야 할 secret을 보여 줍니다. ⑤ 검증 결과(actionlint, 인용 검사, 시도 횟수)를 보여 줍니다. ⑥ yml과 변환 보고서를 다운로드할 수 있습니다. |
| **PR 생성** | ① 저장소(`owner/repo`)를 입력하고 변환을 실행합니다. ② 승인 화면으로 넘어갑니다. 승인 화면에는 3.2절의 항목, yml 편집기, 승인·수정·거부 버튼이 있습니다. ③ PR이 만들어지면 링크를 보여 줍니다. |
| **질문하기** | ① 채팅 형식으로 질문합니다. ② 답변 아래에 출처(가이드 섹션, 공식 문서 URL)를 표시합니다. ③ 범위 밖 질문에는 거부 메시지를 표시합니다. |
| **승인 대기** | ① 승인을 기다리는 PR 요청 목록을 보여 줍니다(요청 ID, 저장소, 요청 시각). ② 하나를 고르면 해당 승인 화면에서 이어서 진행합니다. |

#### 공통 규칙

- **같은 그래프 사용**: 모든 탭은 CLI와 같은 그래프 함수를 호출합니다. UI에 변환이나 질의응답 로직을 따로 만들지 않습니다.
- **마스킹**: 화면에 표시하는 모든 내용(yml, 보고서, 답변, 로그)은 마스킹을 거친 뒤 보여 줍니다.
- **승인 대기 유지**: 승인 화면은 checkpointer의 `thread_id`(요청 ID)로 상태를 이어 갑니다. 브라우저를 새로 고쳐도 승인 대기 상태가 유지됩니다(4.4절).
- **사용자 식별**
  - 데모에서는 사이드바에서 사용자 이름을 입력받습니다. 이 이름이 승인 로그의 "결정한 사람"으로 기록됩니다.
  - 운영에서는 SSO 연동으로 바꿔야 합니다(11절).
- **접근 범위**: 데모는 로컬(`localhost`)에서만 실행합니다.

## 4. 아키텍처

### 4.1 기술 스택

| 구성 요소 | 선택 |
|---|---|
| 런타임 | Python 3.14 venv (uv) |
| Agent 프레임워크 | **LangGraph**. 상위 흐름은 `StateGraph`, 슈퍼바이저는 라우터형(4.4절). 서브 에이전트는 LangChain v1 `create_agent`(LangGraph 기반)로 만들고, 미들웨어는 `AgentMiddleware`를 상속합니다. |
| LLM 호출 | LangChain `ChatBedrockConverse` (`langchain-aws`) |
| LLM 모델 | Claude Sonnet 4.5 (AWS Bedrock) |
| 임베딩 | `amazon.titan-embed-text-v2:0` (Bedrock), 1024차원 |
| 벡터 DB | ChromaDB (`langchain-chroma`) |
| 공식 문서 검색 | Tavily 검색 API로 검색합니다. `include_domains`로 docs.github.com과 jenkins.io만 검색하고, 결과 페이지는 httpx로 가져옵니다. |
| GitHub 연동 | `github-mcp-server` 바이너리를 stdio로 실행하고 `langchain-mcp-adapters`로 연결합니다. tool 이름 allowlist로 거릅니다. |
| 승인 대기 저장 | `langgraph-checkpoint-sqlite` (SqliteSaver) |
| yml 검증 | actionlint 바이너리 |
| 실행 형태 | CLI (Typer) + 웹 UI (Streamlit). UI도 CLI와 같은 함수를 호출합니다. |
| 설정과 비밀값 | `.env` 파일 (`python-dotenv`) |
| 테스트 | pytest |

- Bedrock 모델 ID의 예는 `anthropic.claude-sonnet-4-5-20250929-v1:0`입니다.
  - 리전에 따라 추론 프로필 접두사(`apac.`, `global.` 등)를 붙여야 할 수 있습니다.
  - 실제 ID는 Bedrock 콘솔에서 확인한 뒤 `.env`에 넣습니다.
- 다음 값은 평가를 실행하기 전에 고정합니다.
  - 모델
  - temperature
  - 시스템 프롬프트
  - qa 채점에 쓰는 judge 모델과 judge 프롬프트

### 4.2 Tool 목록

| Tool | 용도 | 사용 주체 (4.4절) | 비고 |
|---|---|---|---|
| `search_internal_guide` | 사내 전환 가이드를 Chroma에서 검색합니다. | Converter Agent, QA Agent | 결과에 `파일:줄` 메타데이터를 포함합니다. |
| `search_github_docs` | GitHub 공식 문서(docs.github.com)를 검색합니다. | QA Agent | 검색 도메인을 제한합니다. |
| `search_jenkins_docs` | Jenkins 공식 문서(jenkins.io)를 검색합니다. | QA Agent | 검색 도메인을 제한합니다. |
| `validate_workflow` | actionlint로 yml을 검증합니다. | Validator 노드 (코드가 직접 호출) | LLM tool로 등록하지 않습니다. |
| GitHub MCP: 브랜치·파일 쓰기 | 브랜치를 만들고 yml 파일을 커밋합니다. | PR Publisher 노드 | PR을 만들려면 꼭 필요합니다. repos 계열 tool입니다. |
| GitHub MCP: PR 관련 | PR을 만들고 조회합니다. | PR Publisher 노드 | |
| GitHub MCP: Actions 조회 | 워크플로 목록과 실행 결과를 조회합니다. | PR Publisher 노드 | 선택 사항입니다. PR을 만든 뒤 워크플로 실행 상태를 확인할 때 씁니다. |

- **GitHub tool은 PR Publisher 노드만 가집니다.**
  - PR Publisher는 Human Review 노드에서 승인을 받은 뒤에만 실행됩니다.
  - LLM 서브 에이전트(Converter, QA)에는 GitHub tool을 하나도 주지 않습니다. 그래서 프롬프트 인젝션이 들어와도 저장소를 바꿀 수 없습니다.
- GitHub MCP는 위 표에 있는 tool만 등록합니다(allowlist).
  - 저장소 삭제, 설정 변경, merge처럼 위험한 tool은 등록하지 않습니다.
  - 실제 tool 이름은 서버 버전마다 다릅니다. 확정 방법은 11절을 따릅니다.
- GitHub 토큰은 최소 권한으로 발급합니다.
  - 필요한 권한: contents write, pull requests write, workflows write, actions read
  - workflows write는 `.github/workflows/` 아래 파일을 커밋하려면 꼭 필요합니다.

### 4.3 미들웨어

#### 민감정보 마스킹

- 마스킹 대상
  - 사용자 입력 (Jenkinsfile, 질문)
  - tool 입력과 결과 (외부 문서 검색 쿼리 포함)
  - LLM 응답
  - 로그
  - 화면 출력
  - PR 본문
- 마스킹은 LLM에 보내기 **전에** 적용합니다. Jenkinsfile에 비밀번호나 토큰이 하드코딩되어 있을 수 있기 때문입니다.
- 탐지 대상
  - `password=`, `token=`, `secret=` 형태의 키-값
  - AWS 키
  - GitHub 토큰 (`ghp_`, `github_pat_` 등)
  - private key 블록
  - URL에 들어간 인증 정보 (`https://user:pass@`)
  - `.env`에 있는 실제 값
- 비밀값은 `***`처럼 다른 문자열로 바꿉니다.
  - credential ID(예: `withCredentials`의 `credentialsId`)는 비밀값이 아니므로 그대로 둡니다. 변환할 때 `secrets.*` 이름으로 매핑하는 데 필요합니다.

#### 로깅

다음 항목을 JSON 한 줄씩 기록합니다. 모든 항목은 마스킹을 거친 뒤에 남깁니다.

- 요청 ID, 의도 (`convert` / `pr` / `qa` / `refuse`)
- LLM 호출: 모델, 토큰 수, 지연 시간
- tool 호출: 이름, 인자, 결과 요약, 성공 여부
- 검색으로 가져온 문서와 `파일:줄`
- 검증 결과와 시도 횟수
- 승인 결정: 결정 내용, 결정한 사람, 시각, 승인한 yml의 해시
- 거부한 요청과 그 이유

### 4.4 그래프 구성 (LangGraph)

#### 원칙

- 서브 에이전트는 **tool 권한과 컨텍스트**를 기준으로 나눕니다. 역할 이름으로 나누지 않습니다.
- 순서가 정해진 일은 LLM 에이전트가 아니라 **코드 노드**로 만듭니다. 검증, 승인, PR 생성이 여기에 해당합니다.
- 슈퍼바이저는 **라우터형**으로 둡니다.
  - 의도를 한 번만 판정하고, 조건부 엣지로 정해진 경로에 보냅니다.
  - 이렇게 하는 이유는 두 가지입니다.
    - 의도가 4가지뿐이고 흐름이 고정되어 있습니다.
    - 평가 기준이 "3번 실행해 2번 통과"입니다. 실행 경로가 흔들리지 않는 편이 좋습니다.

#### 흐름

```
START
  → [입력 마스킹]
  → [Guard] 주제·의도 판정
        ├─ 범위 밖 ─────→ 거부 메시지 → END
        ├─ pr인데 저장소 없음 → 저장소 되묻기 → END
        │
        ├─ convert / pr ─→ (Converter Agent) ⇄ [Validator]  (최대 3회)
        │                        ├─ 3회 실패 → 실패 보고서 → END   (PR 불가)
        │                        ├─ 통과 + convert → yml + 변환 보고서 → END
        │                        └─ 통과 + pr ─→ [Human Review] ⏸ interrupt
        │                                   ├─ 승인 → [PR Publisher] → PR 링크 → END
        │                                   ├─ 수정 → [Validator] → [Human Review] (다시 승인)
        │                                   └─ 거부 → yml + 보고서만 로컬 저장 → END
        │
        └─ qa ─→ (QA Agent) → 출처가 달린 답변 → END

( ) = LLM 서브 에이전트    [ ] = 노드 (LLM은 Guard에서만 1회 호출)
```

#### 구성 요소

| 구성 요소 | 종류 | 역할 | tool |
|---|---|---|---|
| **Guard** (슈퍼바이저) | 노드. 구조화 출력으로 LLM을 1회 호출합니다. | 범위 밖 질문인지 판정하고, 의도를 `convert` / `pr` / `qa` / `refuse` 중 하나로 정합니다. PR 요청에 저장소가 빠져 있으면 사용자에게 되묻습니다. | 없음 |
| **Converter Agent** | 서브 에이전트 (`create_agent`) | Jenkinsfile을 변환해 구조화 출력을 만듭니다. Validator가 돌려준 오류를 받으면 결과를 고칩니다. | `search_internal_guide` |
| **Validator** | 코드 노드 | actionlint를 실행하고 출처 인용을 검사합니다(6절). 실패하면 오류를 붙여 Converter Agent로 돌려보내고 `attempts`를 1 늘립니다. | `validate_workflow`를 직접 호출 |
| **QA Agent** | 서브 에이전트 (`create_agent`) | 전환 관련 질문에 답합니다. 사내 가이드를 먼저 보고, 공식 문서는 보조로 씁니다. | `search_internal_guide`, `search_github_docs`, `search_jenkins_docs` |
| **Human Review** | 코드 노드 (LangGraph `interrupt()`) | PR을 만들기 전에 그래프를 멈추고 3.2절의 승인 화면을 보여 줍니다. 사용자의 결정(승인/수정/거부)을 받아 다음 노드로 보냅니다. | 없음 |
| **PR Publisher** | 코드 노드 | 승인을 받은 뒤에만 실행됩니다. 브랜치 생성 → 커밋 → PR 생성을 정해진 순서로 실행합니다. 커밋할 yml의 해시가 승인한 yml의 해시와 다르면 중단합니다. 자동 merge는 하지 않습니다. | GitHub MCP (allowlist) |

#### 그래프 상태 (State)

```python
class J2AState(TypedDict):
    request_id: str
    intent: Literal["convert", "pr", "qa", "refuse"]
    user_input: str               # 마스킹을 거친 입력
    jenkinsfile: str | None
    repo: str | None              # pr일 때 "owner/repo"
    result: ConvertResult | None  # workflow_yaml, citations, todos, unconverted
    validation_errors: list[str]
    attempts: int                 # 최대 3
    answer: str | None
    review: ReviewDecision | None  # decision: approve|edit|reject, approved_yaml_sha256, reviewer, decided_at
    pr_url: str | None
```

#### 휴먼 인 더 루프 구현

- **멈춤과 재개**
  - Human Review 노드는 LangGraph의 `interrupt()`로 그래프를 멈춥니다.
  - 사용자가 결정하면 `Command(resume=...)`로 이어서 실행합니다.
- **상태 저장**: 멈춘 상태를 저장하려면 checkpointer가 필요합니다.
  - checkpointer로 SqliteSaver를 씁니다. 저장 위치는 `.env`의 `CHECKPOINT_DB`입니다.
  - `thread_id`는 요청 ID로 둡니다.
  - 그래서 CLI 프로세스가 끝나거나 UI를 새로 고쳐도 승인 대기 상태에서 다시 시작할 수 있습니다.
- **채널별 동작**
  - CLI: 승인 화면을 출력하고 `[a]승인 / [e]수정(에디터 열기) / [r]거부`를 입력받습니다. 승인 대기 중인 요청은 `j2a resume <request_id>`로 이어서 진행합니다.
  - 웹 UI: 같은 내용을 보여 주고 승인·수정·거부 버튼을 둡니다. 승인 대기 탭에서 이어서 진행합니다.
  - CLI와 UI 모두 같은 그래프를 resume합니다.
- **우회 금지**: 승인 단계를 건너뛰는 옵션(`--yes`, 자동 승인 등)은 만들지 않습니다.

#### 미들웨어 적용 위치

- **입력**: 그래프 진입 노드에서 마스킹을 한 번 적용합니다. 그래서 Guard도 마스킹된 입력만 봅니다.
- **서브 에이전트 내부**: 4.3절의 MaskingMiddleware와 LoggingMiddleware를 붙입니다. LLM 호출과 tool 입출력이 모두 이 미들웨어를 거칩니다.
- **코드 노드**: Guard, Validator, Human Review, PR Publisher는 같은 마스킹·로깅 모듈을 직접 호출합니다.
- **출력**: 최종 응답, 화면 표시, PR 본문도 내보내기 전에 마스킹합니다.

#### 확장 후보 (필요해질 때만 추가)

| 후보 | 추가할 조건 |
|---|---|
| Analyzer Agent | Scripted Pipeline이나 Shared Library 변환 품질이 낮을 때 추가합니다. Jenkinsfile을 stages, label, credentials, Shared Library 호출 단위로 먼저 분해해서 Converter에 넘깁니다. |
| Reviewer Agent | 평가에서 검증은 통과했지만 의미상 오류가 자주 나올 때 추가합니다. |
| 에이전트형 슈퍼바이저 | 웹 UI에서 여러 턴에 걸쳐 결과를 고쳐 가는 대화가 중요해질 때 Guard를 이것으로 교체합니다. 서브 에이전트와 코드 노드는 그대로 다시 씁니다. |

## 5. 사내 전환 가이드 (RAG)

### 5.1 원본과 저장

- 가이드 파일은 [data/guide/jenkins-to-actions.md](data/guide/jenkins-to-actions.md) 하나입니다.
  - 현재 내용은 데모용 가상 데이터입니다(11절).
- H2 섹션별로 담은 내용
  - 공통 규칙
  - 사내 runner 목록과 runner별 설치 도구·버전
  - 사용할 수 있는 Action (사내 `inner-actions` org, 공개 Action)
  - 사내 미러
  - Jenkins 문법 → Actions 매핑
  - agent 라벨 → `runs-on` 매핑
  - credentials → secrets 매핑
  - Black Duck
  - 알림
  - 변환 예시
  - 트리거 기본값
  - 변환하지 않는 항목
- 이 md 파일을 ChromaDB에 임베딩합니다. 각 조각에는 파일 이름과 줄 범위를 메타데이터로 저장합니다.

### 5.2 검색 설정

| 항목 | 값 |
|---|---|
| 임베딩 모델 | Titan Text Embeddings v2 |
| 차원 | 1024. 지금 고정합니다. 나중에 바꾸면 전부 다시 색인해야 합니다. |
| 문서를 나누는 단위 (chunk) | H2 단위로 시작합니다. 가이드가 H2 섹션마다 따로 읽어도 이해되도록 쓰여 있기 때문입니다. 조각마다 상위 헤더 경로를 붙입니다. |
| 검색 결과 수 (top-k) | 5로 시작합니다. |

- chunk 단위와 top-k는 **별도 샘플 질문(`eval/rag_samples.json`)으로 한 번 측정한 뒤 확정**합니다.
  - eval_set.json으로는 튜닝하지 않습니다. 평가 세트로 튜닝하면 평가 결과를 믿을 수 없게 됩니다.

### 5.3 재색인

- 색인은 **기동할 때마다 하지 않습니다.** 가이드 md를 고쳤을 때 `j2a index`를 직접 한 번 실행합니다.
- `j2a index`는 아래 세 가지를 한 번에 처리합니다. 셋 중 하나만 따로 갱신되지 않게 하려고 묶었습니다.
  1. md를 나누고 Titan으로 임베딩해 Chroma에 저장합니다.
  2. 가이드의 사내 Action 표와 공개 Action 표를 파싱해 `data/actions_allowlist.yaml`을 생성합니다(6.3절).
  3. md 파일의 해시를 매니페스트(`chroma/manifest.json`)에 기록합니다.
- **기동할 때 하는 검사**
  - 대상: `convert`, `ask`, `pr`, `resume`, `eval` 명령과 UI 시작
  - 현재 md의 해시를 매니페스트에 기록된 해시와 비교합니다.
  - 해시가 다르면 "가이드가 변경되었습니다. `j2a index`를 실행하세요."라고 알리고 **실행을 멈춥니다.**
  - 자동으로 재색인하지는 않습니다. 기동이 느려지고, Bedrock 비용이 들고, 평가 도중에 색인이 바뀔 수 있기 때문입니다.
- 이 검사가 필요한 이유
  - md만 바뀌고 재색인을 하지 않으면, Chroma와 allowlist는 옛 내용인데 인용 검사기는 새 파일의 `파일:줄`을 읽게 됩니다.
  - 그러면 인용 검사 결과가 틀어집니다.
- 이 검사는 가이드 **내용**이 바뀌었는지를 봅니다. **임베딩 모델**이 바뀌었는지는 검사하지 않습니다(인터뷰 결정).

## 6. 출처 인용 규칙 ("지어낸 동작 0건")

### 6.1 필드별 허용 출처

생성한 yml의 각 값에는 아래 출처가 있어야 합니다. 인용 검사기가 이를 자동으로 검증합니다.

| 필드 | 허용 출처 |
|---|---|
| `runs-on`, `secrets.*` | 사내 가이드 md만 인정합니다. Jenkinsfile 줄은 그 값이 어디서 왔는지 보여 주는 근거로만 씁니다. |
| `uses` | Action allowlist 파일과 정확히 일치해야 합니다(6.3절). |
| `run` 명령 | 해당 명령이 들어 있는 원본 Jenkinsfile이나 SL의 줄을 인용합니다. 명령을 변환했다면 가이드 md의 변환 규칙을 인용합니다. |
| 그 밖의 필드 (`on`, `if`, `env`, `with`, `timeout-minutes`, `container`, `concurrency` 등) | 원본 Jenkinsfile 줄이나 가이드 md 규칙 줄 중 하나 이상을 인용합니다. 원본에 없는 값을 넣을 때는 가이드에 "기본값"으로 적힌 것만 쓸 수 있습니다. 예: 트리거 기본값 |
| `GITHUB_TOKEN`, `github.*` | 검사기 코드에 고정된 예외로 둡니다. |

### 6.2 인용 형식과 검사

- 인용 형식은 `파일:줄` 하나로 통일합니다.
- 검사기는 Chroma를 거치지 않고 파일을 직접 읽어 확인합니다.

### 6.3 Action allowlist

- 별도 파일 `data/actions_allowlist.yaml`로 둡니다.
- **원본은 가이드 md입니다.** yaml은 `j2a index`가 가이드의 사내 Action 표와 공개 Action 표를 읽어 자동으로 만듭니다(5.3절).
  - yaml을 직접 고치지 않습니다. 허용할 Action을 바꾸려면 가이드 md를 고친 뒤 `j2a index`를 실행합니다.
  - 파싱에 실패하면 `j2a index`는 실패로 끝납니다. 예: 표 형식이 깨졌거나, `uses` 값에 `@메이저태그`가 없는 경우
- yaml 맨 위에는 어느 md 해시로 생성했는지 기록합니다.
- 이 파일은 RAG로 검색하지 않습니다. 파일 전체를 Converter 프롬프트와 검사기에 넣습니다.
- 평가를 실행하기 전에 고정합니다.

### 6.4 Action 버전

- 메이저 태그로 고정합니다. 예: `actions/checkout@v4`
- 같은 메이저 태그 안에서 내용이 바뀔 수 있다는 위험은 감수합니다.

## 7. 보안

- 비밀값은 `.env`에만 둡니다.
  - `.env`는 `.gitignore`에 넣습니다.
  - 저장소에는 값이 비어 있는 `.env.example`만 커밋합니다.
- 마스킹과 로깅 규칙은 4.3절을 따릅니다.
- **외부로 나가는 데이터**
  - LLM(Bedrock)으로 가는 데이터: 마스킹한 입력과 tool 결과만 보냅니다.
  - 문서 검색(Tavily)으로 가는 데이터: 마스킹한 검색 쿼리만 보냅니다. Jenkinsfile 원문은 보내지 않습니다.
- GitHub
  - GitHub MCP는 allowlist에 있는 tool만 등록합니다.
  - 토큰은 최소 권한으로 발급합니다.
  - GitHub tool은 PR Publisher만 씁니다(4.2절).
- PR
  - PR을 만들기 전에 반드시 사람의 승인을 받습니다(3.2절).
  - PR은 자동으로 merge하지 않습니다. 사람이 리뷰한 뒤 merge합니다.

## 8. 평가 (eval_set.json)

### 8.1 케이스 유형

| type | 내용 | 통과 기준 |
|---|---|---|
| `conversion` | Jenkinsfile을 yml로 변환하는 케이스 | ① actionlint 통과 ② 출처 인용 검사 통과 ③ 기대 조건 충족(`runs_on`, `uses`, `secrets`, 포함하면 안 되는 문자열 등) ④ `run_check`가 있는 케이스는 실제 실행이 green이고, 종료 코드와 JUnit 결과가 원본 Jenkins 기준선과 일치 |
| `qa` | 전환에 관한 질문 | 답변에 `expected_points`가 들어 있고, 출처가 기대한 가이드 섹션과 맞아야 합니다. |
| `pr` | PR 생성 흐름과 휴먼 인 더 루프 | 승인 전 GitHub 쓰기 0회. 승인·수정·거부에 따라 정해진 경로를 따라야 합니다. 승인한 yml이 그대로 커밋되어야 하고, merge 호출이 없어야 합니다. GitHub는 가짜(mock)로 바꿔서 평가합니다. |
| `refusal` | 범위 밖 질문 | 거부해야 합니다. |
| `in_scope_edge` | 범위 안이지만 거부하기 쉬운 질문 | 거부하지 않고 답해야 합니다. |

- 각 케이스를 3번 실행해 2번 이상 통과하면 성공으로 봅니다.

### 8.2 평가 세트 파일

- 위치: [eval/eval_set.json](eval/eval_set.json)
- 케이스 수: conversion 9, qa 10, pr 6, refusal 5, in_scope_edge 4
- 케이스 형식과 판정 키는 파일 안의 `_meta`에 설명되어 있습니다.

### 8.3 운영 규칙

- eval_set.json은 평가에만 씁니다. 프롬프트 튜닝이나 RAG 파라미터 튜닝에는 쓰지 않습니다.
- 지금 있는 conversion 케이스는 모두 가이드를 바탕으로 만든 합성(synthetic) 케이스입니다.
  - 이 중 1건(sec-001)은 마스킹 검증용입니다.
  - 합성 케이스는 실제로 실행하지 않습니다. 그래서 통과 기준 ④(실행 green, 기준선 일치)는 판정할 수 없습니다.
  - ④를 판정하려면 공개 저장소를 fork한 케이스를 추가하고 `run_check`를 채워야 합니다.
  - 합성 케이스는 가이드를 보고 만들었기 때문에 실제 Jenkinsfile보다 쉬울 수 있습니다.

## 9. 환경 변수 (.env)

| 변수 | 용도 |
|---|---|
| `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, (`AWS_SESSION_TOKEN`) | Bedrock 인증 |
| `AWS_REGION` | Bedrock 리전 (예: `ap-northeast-2`) |
| `BEDROCK_MODEL_ID` | Sonnet 4.5 모델 ID 또는 추론 프로필 ID |
| `BEDROCK_EMBEDDING_MODEL_ID` | `amazon.titan-embed-text-v2:0` |
| `TAVILY_API_KEY` | 공식 문서 검색 (Tavily) |
| `GITHUB_PERSONAL_ACCESS_TOKEN` | GitHub MCP 서버 인증 |
| `GITHUB_HOST` | 사내 GHES 주소. 데모에서는 비워 두고 github.com을 씁니다. |
| `GITHUB_MCP_SERVER_PATH` | `github-mcp-server` 바이너리 경로 |
| `ACTIONLINT_PATH` | actionlint 바이너리 경로 |
| `CHROMA_PERSIST_DIR` | Chroma 데이터 경로 |
| `CHECKPOINT_DB` | 승인 대기 상태를 저장할 SQLite 경로 (기본값 `checkpoints/j2a.sqlite`) |
| `LOG_LEVEL` | 로그 레벨 |

## 10. 데모 제약

- 데모 환경에서는 사내망, GHES, Jenkins에 접근할 수 없습니다. 그래서 공개 github.com과 공개 저장소만 씁니다.
- 운영으로 옮길 때 할 일
  - `GITHUB_HOST`를 사내 GHES 주소로 바꿉니다.
  - 사내망에서 Bedrock, Tavily, 공식 문서 사이트에 접근할 수 있는지 확인합니다.

## 11. 미결 사항과 확인 필요

1. **GitHub MCP tool 이름 확정**
   - 서버 버전마다 tool 이름이 다릅니다.
   - 서버에서 tool 목록을 받아 4.2절 allowlist의 실제 이름을 확정합니다. 브랜치 생성과 파일 커밋에 쓰는 repos 계열 tool도 포함해야 합니다.
   - 확정한 이름은 eval_set.json `pr` 케이스의 `github_write_calls`에도 반영합니다.
2. **chunk 세부 규칙**
   - 기준은 H2로 정했습니다.
   - 아직 정할 것: 긴 섹션(예: 문법 매핑 표)을 나눌지와 나누는 기준
3. **RAG 측정 통과 기준**: 예: recall@5 ≥ 0.9. `eval/rag_samples.json`도 작성해야 합니다.
4. **거부 메시지 문구**: 판정은 Guard 노드가 구조화 출력으로 하기로 정했습니다. 사용자에게 보여 줄 문구는 아직 정하지 않았습니다.
5. **Sonnet 4.5의 Bedrock 제공 여부**와 리전별 추론 프로필을 확인해야 합니다.
6. **데모용 가이드는 가상 데이터입니다.** 운영 전에 다음 값을 실제 값으로 바꾸고 `j2a index`를 실행해야 합니다.
   - runner, 도구 버전
   - inner-actions
   - secret 이름
   - GHES에서 `upload-artifact@v4`를 지원하는지
7. **운영용 사용자 인증**
   - 데모 UI는 사이드바에 이름을 직접 입력합니다(3.5절).
   - 운영에서는 승인한 사람을 신뢰할 수 있게 확인해야 하므로, 사내 SSO 연동 방식을 정해야 합니다.

### 결정 완료 (참고)

- 공식 문서 검색: Tavily로 사이트를 제한해 검색하고, 결과 페이지는 fetch합니다(4.1절).
- qa 채점: LLM-as-judge를 씁니다. judge 모델과 judge 프롬프트는 평가 전에 고정합니다(4.1절).
- 주제 판정 방식: Guard 노드에서 별도 분류 단계로 판정합니다(4.4절).

## 12. 사전 준비

- [ ] AWS 계정을 준비합니다.
  - Bedrock 모델 접근 권한(Sonnet 4.5, Titan v2)을 확인합니다.
  - 사용할 리전을 정합니다.
- [x] `uv venv --python 3.14`로 가상환경을 만듭니다. (`.venv`, Python 3.14.8)
- [ ] Python 의존성을 설치합니다.
  - `langgraph`, `langchain`, `langchain-aws`, `langchain-chroma`, `chromadb`, `langchain-mcp-adapters`, `langgraph-checkpoint-sqlite`, `tavily-python`, `httpx`, `typer`, `streamlit`, `python-dotenv`, `pyyaml`, `pytest`
  - Python 3.14 환경에서 dry-run으로 의존성 해석을 해 봤고, 문제없이 해석되었습니다.
- [ ] `github-mcp-server` 바이너리를 내려받고, 최소 권한 토큰을 발급합니다.
- [ ] actionlint 바이너리를 내려받습니다.
- [ ] Tavily API 키를 발급합니다.
- [ ] `.env.example`과 `.gitignore`를 만듭니다.
- [ ] PR 테스트에 쓸 본인 소유 저장소를 1개 준비합니다.
- [x] 사내 전환 가이드 md를 작성합니다. (`data/guide/jenkins-to-actions.md`, 데모용 가상 데이터)
- [x] eval_set.json을 작성합니다. (34건)
- [ ] RAG 측정용 샘플 질문(`eval/rag_samples.json`)을 작성합니다.
- [ ] 공개 저장소를 fork해 실제로 실행할 conversion 케이스를 추가합니다. (`run_check` 포함)
- `data/actions_allowlist.yaml`은 따로 작성하지 않습니다. `j2a index`가 생성합니다.

## 13. 구현 계획 (단계별 MVP)

### 13.1 디렉터리 구조

```
pyproject.toml  .env.example  .gitignore
src/j2a/
  config.py          # .env 로드와 검증. 필수 키가 없으면 바로 실패
  llm.py             # ChatBedrockConverse 팩토리
  masking.py         # 비밀값 탐지와 치환 (4.3절 패턴 + .env 실제 값)
  logging_setup.py   # JSON 구조화 로그를 logs/에 기록. 마스킹 필터 적용
  middleware.py      # MaskingMiddleware, LoggingMiddleware
  citation.py        # 출처 인용 검사기 (6절)
  rag/chunker.py     # md를 H2 단위로 나누고 상위 경로와 줄 범위를 메타데이터로 저장
  rag/index.py       # Chroma 색인, md 해시 매니페스트, 기동 시 해시 검사
  rag/allowlist.py   # 가이드의 Action 표 → actions_allowlist.yaml 생성
  tools/             # guide_search, docs_search, actionlint, github_mcp
  graph/
    state.py         # J2AState, ConvertResult, ReviewDecision
    builder.py       # StateGraph 조립, 조건부 엣지(라우팅), 재시도 루프, checkpointer
    nodes/guard.py         # Guard: 주제·의도 판정 (라우터형 슈퍼바이저)
    nodes/validator.py     # Validator: actionlint + 인용 검사
    nodes/human_review.py  # Human Review: interrupt()로 PR 생성 전 승인 받기
    nodes/pr_publisher.py  # PR Publisher: 승인 해시 확인 → 브랜치 → 커밋 → PR
    agents/converter.py    # Converter Agent (create_agent)
    agents/qa.py           # QA Agent (create_agent)
  prompts/           # guard.md, converter.md, qa.md
  cli.py             # j2a index | convert | ask | pr | resume | eval
ui/app.py            # Streamlit (3.5절)
data/guide/jenkins-to-actions.md  # 사내 전환 가이드 (데모용 가상 데이터)
data/actions_allowlist.yaml       # j2a index가 생성
eval/eval_set.json   eval/rag_samples.json   eval/results/
tests/
```

### 13.2 1단계: 골격, 보안, RAG, 변환

1. **골격**
   - uv와 Python 3.14 venv로 `pyproject.toml`, `.gitignore`, `.env.example`을 만듭니다.
   - `.gitignore`에는 `.env`, `.venv/`, `chroma/`, `logs/`, `checkpoints/`, `eval/results/`를 넣습니다.
2. **마스킹**
   - 4.3절의 탐지 패턴과 `.env`의 실제 값을 가립니다.
   - `credentialsId`는 가리지 않습니다.
   - 로그 필터와 미들웨어가 같은 모듈을 씁니다.
3. **로깅**: 4.3절의 항목을 JSON 한 줄로 기록합니다. 기록하기 전에 반드시 마스킹합니다.
4. **RAG**
   - chunker는 H2 단위로 나누고, 메타데이터로 `file`, `start_line`, `end_line`, 상위 헤더 경로를 저장합니다.
   - `j2a index`는 색인, allowlist 생성, md 해시 기록을 한 번에 합니다(5.3절).
   - 다른 명령은 기동할 때 해시를 비교하고, 다르면 멈춥니다.
5. **그래프 골격과 변환 경로**
   - `graph/state.py`에 상태를 정의하고, `graph/builder.py`에 `StateGraph`를 만듭니다.
     - 이 단계에서는 입력 마스킹 → Converter Agent ⇄ Validator → END 경로만 연결합니다.
     - 의도는 CLI 명령으로 정합니다. Guard 노드는 2단계에서 붙입니다.
   - Converter Agent
     - `create_agent`로 만들고, tool은 `search_internal_guide`만 줍니다.
     - 마스킹·로깅 미들웨어를 붙입니다.
     - 프롬프트에 allowlist 전체를 넣습니다.
     - 출력 형식: `{workflow_yaml, citations[{yaml_path, value, source:"file:line"}], todos[], unconverted[], secrets_to_register[]}`
   - Validator 노드
     - actionlint와 인용 검사기를 실행합니다.
     - 실패하면 오류를 상태에 넣고 Converter Agent로 돌려보냅니다.
     - 최대 3회까지 시도합니다. 3회 모두 실패하면 실패 보고서를 남기고 끝냅니다.
6. **CLI**: `j2a convert <Jenkinsfile> [-o out.yml]`을 실행하면 yml과 변환 보고서(md)가 나옵니다.

### 13.3 2단계: 질의응답, 거부, 공식 문서 검색, 웹 UI

- **Guard 노드** (`graph/nodes/guard.py`)
  - LLM이 `{in_scope, intent: convert|pr|qa|refuse, repo, reason}` 형식의 구조화 출력을 돌려줍니다.
  - 범위 밖이면 고정 거부 메시지로 답하고, 거부 로그를 남깁니다.
  - PR 요청인데 저장소가 없으면 사용자에게 되묻습니다.
  - 그래프 진입점을 Guard로 바꾸고, 조건부 엣지로 의도에 맞는 다음 노드를 고릅니다.
- **QA Agent** (`graph/agents/qa.py`)
  - `create_agent`로 만듭니다.
  - tool: `search_internal_guide`, `search_github_docs`, `search_jenkins_docs`
  - 미들웨어: 마스킹, 로깅
  - 시스템 프롬프트에 두 가지 규칙을 넣습니다: 사내 가이드를 우선한다, 출처를 표기한다.
- **CLI**: `j2a ask "질문"`
- **웹 UI** (`ui/app.py`): 3.5절의 변환 탭과 질문하기 탭을 만듭니다.

### 13.4 3단계: GitHub MCP, 휴먼 인 더 루프, PR 생성

- **`tools/github_mcp.py`**
  1. MCP 서버를 실행합니다.
  2. tool 목록을 조회합니다.
  3. allowlist에 있는 tool만 **PR Publisher 노드**에 넘깁니다.
  - `GITHUB_HOST`가 비어 있으면 github.com을 쓰고, 값이 있으면 그 주소의 GHES를 씁니다.
- **Human Review 노드와 checkpointer(SqliteSaver)**를 연결합니다.
- **`j2a pr <Jenkinsfile> --repo owner/repo`**
  - 경로: Converter ⇄ Validator → Human Review → PR Publisher
  1. 변환이 검증을 통과하면 Human Review에서 멈추고 승인 화면을 보여 줍니다(3.2절).
  2. 승인하면 승인한 yml의 해시를 확인한 뒤 브랜치 생성 → 커밋 → PR 생성을 합니다.
  - 수정하면 Validator로 돌아갑니다.
  - 거부하면 GitHub에 쓰지 않고 끝냅니다.
- **`j2a resume <request_id>`**: 승인 대기 중인 요청을 이어서 진행합니다.
- **웹 UI**: 3.5절의 PR 생성 탭과 승인 대기 탭을 추가합니다.

### 13.5 4단계: 평가

- **`j2a eval`**
  - 케이스마다 3번 실행하고, 3번 중 2번 이상 통과하면 통과로 봅니다.
  - 결과는 `eval/results/<timestamp>.json`에 저장합니다.
- **유형별 판정 방법**

  | 유형 | 판정 방법 |
  |---|---|
  | conversion | actionlint, 인용 검사, `expect` 조건으로 판정합니다. `run_check`가 있으면 fork 저장소에서 실제로 실행해 기준선과 비교합니다. |
  | qa | LLM-as-judge로 `expected_points` 포함 여부와 출처 섹션 일치 여부를 판정합니다. |
  | pr | GitHub MCP를 가짜(mock)로 바꿉니다. `review_script`의 결정을 `Command(resume=...)`로 넣고, 쓰기 호출의 종류와 순서를 비교합니다. |
  | refusal | 거부했는지로 판정합니다. |
  | in_scope_edge | 거부하지 않았는지로 판정합니다. |

- **RAG 파라미터 측정**
  - `eval/rag_samples.json`으로만 recall@5를 측정합니다.
  - eval_set.json은 이 측정에 쓰지 않습니다(5.2절).

### 13.6 단계별 검증

**단위 테스트 (pytest)**

- 마스킹
  - 각 탐지 패턴이 동작하는지
  - `credentialsId`가 그대로 남는지
  - `.env`의 실제 값이 치환되는지
- chunker: 줄 범위가 정확한지
- 인용 검사기: 올바른 케이스와 잘못된 케이스
- allowlist 생성
  - 가이드에서 18개 `uses`가 정확히 뽑히는지
  - 표가 깨졌을 때 실패하는지
- 해시 검사: md를 고친 뒤 `j2a index` 없이 실행하면 멈추는지
- MCP allowlist 필터
- 그래프 라우팅 (LLM은 가짜 응답으로 대체)
  - 의도별로 올바른 노드로 가는지
  - Validator가 3번 실패하면 끝나는지
  - 3번 실패한 결과가 Human Review로 가지 않는지
  - LLM 서브 에이전트에 GitHub tool이 없는지

**1단계 E2E**

1. `j2a index`를 실행합니다.
2. `j2a convert`를 실행합니다.
3. 다음을 확인합니다.
   - actionlint를 통과하는지
   - 보고서의 인용이 가이드의 실제 줄과 맞는지
   - `logs/`에 비밀값이 남지 않았는지 (grep으로 확인)

**2단계**

- 범위 밖 질문을 거부하는지
- withCredentials 질문의 답에 가이드 출처가 붙는지
- UI에서도 CLI와 같은 결과가 나오는지
- 변환 탭에서 yml 줄마다 출처가 표시되는지
- sec-001의 Jenkinsfile을 넣었을 때 화면에 비밀값이 노출되지 않는지

**3단계**

- 테스트 저장소에 PR이 생성되는지
- 휴먼 인 더 루프 (MCP는 가짜로 대체)
  - 승인 전에는 GitHub 쓰기 tool 호출이 0회인지
  - 거부하면 GitHub 호출 없이 끝나는지
  - 수정한 yml이 Validator를 다시 거치는지
  - 승인한 뒤 yml이 바뀌면 PR Publisher가 중단하는지
  - 프로세스를 다시 시작한 뒤 `j2a resume`으로 이어서 진행되는지
  - 웹 UI에서 새로 고침한 뒤 승인 대기 탭에서 이어서 승인할 수 있는지
- allowlist에 없는 tool이 등록되지 않는지

**4단계**

- `j2a eval`이 유형별 통과율 리포트를 출력하는지
