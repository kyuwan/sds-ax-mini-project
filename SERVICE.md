# Jenkins → GitHub Actions 전환 Agent

> 서비스 명세입니다. 구현과 평가는 이 문서를 기준으로 합니다. 개발 규칙과 코드 구조는 [CLAUDE.md](CLAUDE.md)에 있습니다.

## 1. 배경과 목적

- 사내에는 Jenkins로 CI/CD를 운영하는 팀이 많습니다. 이 팀들이 **Jenkins에서 사내 GitHub(GHES)의 GitHub Actions로 쉽게 전환할 수 있도록** 돕는 Agent를 제공합니다.
- Agent가 하는 일
  1. **변환** (핵심 기능): Jenkinsfile을 Actions 워크플로 yml로 바꿉니다.
  2. **PR 생성**: 대상 저장소를 알려 주면, 사람이 승인한 뒤 yml을 담은 PR을 만듭니다.
  3. **질의응답**: 예) "Blackduck을 돌리는 Actions yml은 어떻게 만들어?", "withCredentials는 Actions에서 어떻게 써?"
- GitHub, Jenkins, Actions와 관계없는 질문은 **모두 거부**합니다.

## 2. 사용 시나리오

| # | 입력 | 동작 | 결과 |
|---|---|---|---|
| S1 | Jenkinsfile | 사내 가이드를 검색해 변환하고 검증합니다. | yml, 변환 보고서 |
| S2 | Jenkinsfile + 저장소 | S1 → **사람의 승인** → 브랜치 생성, 커밋, PR 생성 | PR 링크, 변환 보고서 |
| S3 | 전환 관련 질문 | 사내 가이드를 먼저 찾고, 필요하면 공식 문서를 검색합니다. | 출처가 달린 답변 |
| S4 | 범위 밖 질문 | 거부합니다. | 정해진 거부 메시지 |

## 3. 기능 범위

### 3.1 변환

| 입력 | 처리 |
|---|---|
| Declarative Pipeline | 전부 변환합니다. |
| Scripted Pipeline | 자주 쓰는 패턴만 변환하고, 나머지는 미변환 항목으로 남깁니다. |
| Shared Library (SL) | 소스가 있으면 함께 변환하고, 없으면 TODO로 남깁니다. 소스는 CLI `--lib <디렉터리>`(`vars/`, `src/` 구조)나 UI 파일 업로드로 받고, 인용은 `SL파일:줄`로 합니다. |

- **사내 가이드(5절)를 근거로** 변환합니다. 가이드에 없는 매핑은 지어내지 않고 TODO로 남깁니다.
- **검증**: actionlint와 출처 인용 검사(6절)를 거칩니다. 실패하면 고쳐서 다시 검증하며 최대 3회 시도합니다. 3회 모두 실패한 결과는 보고서만 남기고 PR로 만들 수 없습니다.
- **변환 보고서**: 변환한 항목과 출처, TODO, 미변환 항목과 이유, 등록해야 할 secret, 검증 결과(시도 횟수 포함)

### 3.2 PR 생성

- 사용자가 저장소(`owner/repo`)를 알려 줄 때만, 검증을 통과한 결과로만 실행합니다.
- UI는 변환 탭에서 이어서 진행합니다. 검증을 통과한 변환 결과 아래에서 저장소를 넣고 PR을 시작하면, 다시 변환하지 않고 그 결과를 다시 검증한 뒤 승인 화면으로 갑니다. 사람이 화면에서 본 yml이 승인 화면에 그대로 나옵니다.
- **PR을 만들기 전에 반드시 사람의 승인을 받습니다(휴먼 인 더 루프).** 승인 전에는 GitHub에 아무것도 쓰지 않습니다.
  - **승인 화면**: 저장소와 base 브랜치(`--base`, 기본값 `main`), 새 브랜치 이름과 파일 경로, yml 전체, 변환 보고서, PR 제목·본문 미리보기(마스킹 적용)
  - **승인**: PR을 생성합니다.
  - **수정**: yml이나 PR 제목·본문을 고칩니다. 고친 yml은 수정 검증(actionlint, `uses` allowlist, `secrets.*` 이름 규칙, `runs-on`이 가이드 2절 Runner 목록의 라벨 배열인지)을 통과한 뒤 다시 승인받습니다. 사람이 바꾼 값은 출처 근거 검사에서 빼고 변환 보고서와 PR 본문에 "사람이 수정한 값"으로 표시합니다(6.1절). 검증에 실패하면 오류를 붙여 승인 화면으로 돌려보내고 사람이 다시 고칩니다. Converter는 개입하지 않고, 3회 시도 제한에도 세지 않습니다.
  - **거부**: GitHub에 쓰지 않고 끝냅니다. yml과 보고서는 로컬(`history/`, `-o`를 주면 그 경로에도)에 남깁니다.
  - 자동 승인은 없습니다. 승인 대기 상태는 저장되어 나중에 이어서 진행할 수 있습니다(CLI `j2a resume <request_id>`, UI 승인 대기 탭).
- **승인 후 순서**: 브랜치 생성 → `.github/workflows/<name>.yml` 커밋 → PR 생성(본문에 변환 보고서). 기본 브랜치에 직접 커밋하지 않고, 자동 merge도 하지 않습니다.
- **이름 규칙**

  | 항목 | 규칙 |
  |---|---|
  | 워크플로 이름 `<name>` | `--name`(UI에서는 입력 칸)으로 정하고, 없으면 `ci`를 씁니다. 영문 소문자·숫자·`-`만 쓰고, 그 밖의 문자는 `-`로 바꿉니다. 바꾼 결과에 남는 글자가 없으면(예: `배포`) `ci`로 바꾸지 않고 오류로 알립니다. |
  | 브랜치 | `j2a/<name>-<요청ID 앞 8자>` (예: `j2a/ci-3f9a1c2e`). 요청 ID는 `thread_id`와 같습니다. 같은 이름이 이미 있으면 실패로 처리합니다. |
  | 파일 | 승인 화면을 만들기 전에 base 브랜치에 같은 파일이 있는지 읽어 봅니다. 있으면 승인 화면에 "기존 파일을 덮어씁니다" 경고를 띄웁니다. 이름을 바꾸거나 덮어쓰기를 확인한 뒤 승인합니다. |
  | PR 제목 | 기본값은 `ci: Jenkinsfile → GitHub Actions 전환 (<name>)`이고, 승인 화면에서 고칠 수 있습니다. |

### 3.3 질의응답

- 검색 순서는 사내 가이드 → GitHub 공식 문서입니다. 내용이 다르면 **사내 가이드를 우선**하고 차이를 밝힙니다.
- Jenkins 공식 문서는 검색하지 않습니다. Jenkins 쪽 내용은 사내 가이드로 답합니다(11절).
- 출처를 붙입니다. 사내 가이드는 `파일:줄`과 섹션 제목, 공식 문서는 URL입니다.

### 3.4 범위 밖 질문 거부

- 허용 주제는 GitHub(저장소, PR, Actions 등), Jenkins, Jenkins → Actions 전환입니다. 그 밖에는 거부 메시지로 답합니다.
- **거부 메시지**: 고정 문구 뒤에 Guard가 판정한 `reason`을 한 줄 붙입니다. `reason`도 마스킹을 거칩니다.

  ```
  죄송합니다. GitHub, Jenkins, GitHub Actions 전환에 관한 질문만 답변할 수 있습니다.
  (판정 사유: <reason>)
  ```

  - 문구 뒤쪽이 LLM 출력이라 매번 조금씩 다를 수 있으므로, 평가는 문구가 아니라 Guard의 `in_scope` 판정과 고정 문구 포함 여부로 합니다.
- 판정은 Guard 노드(4.4절)가 합니다. 평가는 `refusal` 케이스와 `in_scope_edge` 케이스(범위 안이지만 거부하기 쉬운 질문)로 합니다(8절).

### 3.5 웹 UI (Streamlit)

| 탭 | 내용 |
|---|---|
| **변환** | Jenkinsfile 붙여넣기/업로드/LLM으로 생성(SL 파일은 선택 업로드) → 원본과 yml을 좌우로 표시, yml 줄마다 출처(`파일:줄`) 표시 → TODO·미변환 항목·secret·검증 결과 표시 → yml과 보고서 다운로드 → 검증을 통과하면 같은 탭에서 **PR 만들기**: 결정자 이름·저장소·base·워크플로 이름 입력 → 승인 화면(3.2절 항목, yml 편집기, 승인·수정·거부 버튼) → PR 링크 표시 |
| **질문하기** | 채팅으로 질문하고, 답변 아래에 출처를 표시합니다. 범위 밖 질문에는 거부 메시지를 띄웁니다. |
| **승인 대기** | 승인을 기다리는 요청 목록(요청 ID, 저장소, 요청 시각)에서 하나를 골라 이어서 진행합니다. |
| **변환 기록** | `j2a convert`·`j2a pr`·`j2a resume`과 UI 변환 탭·승인 대기 탭의 결과(요청 ID, 시각, 입력 이름, 통과 여부, 시도 횟수, yml, 보고서)를 최신순 목록에서 골라 변환 탭과 같은 화면으로 다시 봅니다. |

- 화면에 표시하는 모든 내용은 마스킹을 거칩니다.
- **LLM으로 생성** (테스트 데이터용): 이 서비스는 모의 프로젝트이므로, 변환을 시험할 Jenkinsfile을 손쉽게 만들 수 있게 합니다. UI 전용이며 CLI 명령은 두지 않습니다.
  - 포함할 항목을 여러 개 고르고 추가 요청을 적어 [생성]을 누르면 LLM이 Declarative Jenkinsfile 하나를 만듭니다. 항목은 자주 쓰는 쉬운 것 20개입니다.
    - 빌드: Java + Maven, Java + Gradle, Node.js, Python, JDK 버전 지정
    - 실행 환경: Windows 라벨, Docker agent, 환경 변수
    - 트리거·옵션: Cron 정기 실행, 빌드 파라미터, 실행 시간 제한, 동시 실행 금지, 브랜치 조건
    - 결과물: JUnit 테스트 결과, 빌드 결과물 보관, 병렬 테스트
    - 배포·알림: Docker 이미지 빌드, SSH 배포, 자격 증명 사용, 실패 시 알림
  - 결과는 단순하게 만듭니다(stage 2~4개, 보통 15~50줄). Groovy 로직, Scripted Pipeline, Shared Library처럼 복잡한 문법은 추가 요청에 있을 때만 넣습니다.
  - 구조화 출력 LLM을 한 번 부릅니다(Guard와 같은 방식). 의도가 정해진 요청이라 Guard는 거치지 않습니다. 사내 가이드·RAG는 쓰지 않습니다(가이드에 맞춘 쉬운 입력만 나오지 않게).
  - 추가 요청은 LLM에 보내기 전에, 생성 결과는 화면에 내보내기 전에 마스킹합니다.
  - 결과는 코드로 검사합니다. 형태(`pipeline {`로 시작, 중괄호 짝, 길이 한도)가 맞지 않으면 오류로 보여 주고 쓰지 않습니다. 고른 항목의 키워드가 결과에 없으면 경고만 보여 줍니다.
  - 결과는 편집 칸에 넣어 고쳐 쓸 수 있고, [변환]은 그 내용을 변환합니다. 생성 결과는 따로 저장하지 않습니다(변환하면 변환 기록에 남습니다).
  - 생성한 Jenkinsfile은 평가셋(`eval_set.json`)·프롬프트 튜닝에 쓰지 않고, 생성 프롬프트도 평가셋을 참고하지 않습니다.
- 시작할 때 가이드 해시가 매니페스트와 다르면(5.3절) 모든 탭을 막고, 안내와 함께 **[다시 색인]** 버튼을 띄웁니다.
  - 버튼은 `j2a index`와 같은 함수를 호출합니다. 실패하면 오류 위치(`파일:줄`)를 보여 주고, 기존 색인과 allowlist는 그대로 둡니다.
  - 성공하면 파일·chunk 수와 allowlist에서 추가·삭제된 `uses`를 보여 주고, md와 `actions_allowlist.yaml`은 사람이 커밋해야 한다고 안내합니다.
  - 잠금 파일로 색인은 한 번에 하나만 실행하고, 색인 중에는 다른 탭의 변환·질문을 막습니다.
- 승인 대기 상태는 checkpointer의 `thread_id`로 이어 가므로, 새로 고쳐도 유지됩니다.
- 변환 기록은 마스킹한 뒤 `history/`(커밋하지 않음)에 요청마다 JSON 파일 하나로 저장하고, 최근 100개만 보관합니다. 오래된 기록부터 지웁니다.
- 데모에서는 변환 탭의 PR 만들기 영역에 있는 입력 칸에 넣은 이름을 승인 로그의 "결정한 사람"으로 기록하고, `localhost`에서만 실행합니다. 운영에서는 SSO로 바꿉니다(10절).

## 4. 아키텍처

### 4.1 기술 스택

| 구성 요소 | 선택 |
|---|---|
| 런타임 | Python 3.14 venv (uv) |
| Agent 프레임워크 | **LangGraph** `StateGraph` + 라우터형 슈퍼바이저(4.4절). 서브 에이전트는 LangChain v1 `create_agent`, 미들웨어는 `AgentMiddleware`를 상속합니다. |
| LLM | `ChatBedrockConverse` (`langchain-aws`), Claude Sonnet 4.5. `us-east-1`에서 US 교차 리전 추론 프로필(`us.anthropic.claude-sonnet-4-5-20250929-v1:0`)로 호출합니다. |
| 임베딩 / 벡터 DB | `amazon.titan-embed-text-v2:0` (1024차원) / ChromaDB (`langchain-chroma`) |
| 공식 문서 검색 | docs.github.com 공식 검색 API(`/api/search/v1`, 키 없음) + httpx로 페이지 fetch. GitHub 문서만 검색합니다. |
| GitHub 연동 | `github-mcp-server`를 stdio로 실행하고 `langchain-mcp-adapters`로 연결합니다. tool 이름 allowlist로 거릅니다. |
| 승인 대기 저장 | `langgraph-checkpoint-sqlite` (SqliteSaver) |
| yml 검증 | actionlint |
| 실행 형태 | CLI (Typer) + 웹 UI (Streamlit) |
| 설정 / 테스트 | `.env` (`python-dotenv`) / pytest |

- 평가 전에 고정할 값: 모델, 시스템 프롬프트, qa 채점용 judge 모델과 judge 프롬프트
- Sonnet 4.5의 제약
  - `langchain-aws`가 이 모델에는 `reasoning_effort`를 지원하지 않는다고 보고 값을 빼고 호출합니다. 그래서 thinking 없이 동작하고 `BEDROCK_REASONING_EFFORT`는 적용되지 않습니다. temperature도 정하지 않아 모델 기본값으로 동작하므로, 같은 입력에도 결과가 조금씩 달라질 수 있습니다.
  - 구조화 출력 방식은 모델을 바꿀 때마다 실제 호출로 확인합니다(`scripts/check_structured_output.py`). 2026-12-11 확인 결과 Sonnet 4.5에서는 확인한 방식이 모두 동작하며, 기존 방식(Bedrock 네이티브 JSON 스키마)을 그대로 씁니다.
  - US 교차 리전 프로필은 요청을 미국 안의 여러 리전에서 처리할 수 있습니다. 그래서 LLM에는 마스킹한 데이터만 보냅니다(7절).

### 4.2 Tool 목록

| Tool | 용도 | 사용 주체 |
|---|---|---|
| `search_internal_guide` | 사내 가이드를 Chroma에서 검색합니다. 결과에 `파일:줄`을 포함합니다. | Converter, QA |
| `list_allowed_actions` | 쓸 수 있는 Action 목록(`uses`·용도·`source`)을 돌려줍니다. RAG가 아니라 `actions_allowlist.yaml`을 직접 읽습니다(6.3절). | Converter |
| `search_github_docs` | docs.github.com 공식 검색 API로 GitHub 문서만 검색합니다. | QA |
| `validate_workflow` | actionlint로 yml을 검증합니다. LLM tool로 등록하지 않습니다. 가이드 allowlist에 있는 `uses`의 "action is too old" 오류는 무시합니다(가이드가 정한 버전이 기준). | Validator (코드가 직접 호출) |
| GitHub MCP 쓰기: `create_branch`, `create_or_update_file`, `create_pull_request` | 브랜치 생성, yml 커밋, PR 생성 | PR Publisher (승인 후) |
| GitHub MCP 읽기: `list_branches`, `get_file_contents` | 브랜치 이름 중복과 기존 파일 확인 | Human Review (승인 화면 준비) |
| GitHub MCP 읽기: `pull_request_read`, `actions_list`, `actions_get` (선택) | 만든 PR과 워크플로 실행 상태 조회 | PR Publisher |

- GitHub tool은 코드 노드만 씁니다. 쓰기 tool은 승인 후에 실행되는 PR Publisher만, 읽기 tool 2개는 Human Review가 승인 화면을 만들 때만 씁니다. LLM 서브 에이전트에는 주지 않으므로, 프롬프트 인젝션이 들어와도 저장소를 바꿀 수 없습니다.
- GitHub MCP는 위 표의 tool 8개만 등록합니다(allowlist). 서버를 `--tools`(`GITHUB_TOOLS`)로 이 목록만 켜서 실행하므로 merge·삭제 tool은 아예 등록되지 않습니다.
- tool 이름은 `github-mcp-server` v2.3.0 기준입니다. 바이너리를 설치한 뒤 `tools/list`로 한 번 더 확인합니다.
- 토큰 권한은 최소로 합니다: contents write, pull requests write, workflows write(`.github/workflows/` 커밋에 필요), actions read

### 4.3 미들웨어

**마스킹**

- 대상: 사용자 입력, tool 입출력(검색 쿼리 포함), LLM 응답, 로그, 화면, PR 본문. Jenkinsfile에 비밀값이 하드코딩되어 있을 수 있으므로 LLM에 보내기 **전에** 적용합니다.
- 탐지: `password=`·`token=`·`secret=` 키-값, AWS 키, GitHub 토큰(`ghp_`, `github_pat_` 등), private key 블록, URL 인증 정보(`https://user:pass@`), `.env`의 실제 값, 질문에 말로 쓴 비밀값(`비밀번호는 …`, `my token is …`)
  - 말로 쓴 비밀값은 키워드(비밀번호·패스워드·토큰·시크릿·password·token·secret) 뒤 단어가 6자 이상 ASCII이고 숫자나 기호를 포함할 때만 가립니다. 일반 문장 오탐을 막기 위해서입니다.
- 비밀값은 `***`로 바꿉니다. `credentialsId`는 비밀값이 아니고 `secrets.*` 매핑에 필요하므로 그대로 둡니다.

**로깅**: 마스킹을 거친 뒤 JSON 한 줄씩 기록합니다.

- 요청 ID, 의도(`convert` / `pr` / `qa` / `refuse`)
- LLM 호출(모델, 토큰 수, 지연), tool 호출(이름, 인자, 결과 요약, 성공 여부)
- 검색한 문서와 `파일:줄`, 검증 결과와 시도 횟수
- 승인 결정(내용, 결정한 사람, 시각, 승인한 yml 해시), 거부한 요청과 이유

### 4.4 그래프 구성 (LangGraph)

**원칙**

- 서브 에이전트는 역할 이름이 아니라 **tool 권한과 컨텍스트**로 나눕니다.
- 순서가 정해진 일(검증, 승인, PR 생성)은 LLM이 아니라 **코드 노드**로 만듭니다.
- 슈퍼바이저는 **라우터형**입니다. 의도를 한 번 판정해 조건부 엣지로 보냅니다. 의도가 4가지로 고정되어 있고, "3번 중 2번 통과" 평가에서 실행 경로가 흔들리지 않게 하기 위해서입니다.

**흐름**

```
START → [입력 마스킹] → [Guard] 주제·의도 판정
  │     (의도를 미리 정한 요청은 Guard를 건너뜀: `j2a convert`·`j2a pr`·UI 변환 탭)
  ├─ 범위 밖 → 거부 메시지 → END
  ├─ pr인데 저장소 없음 → 저장소 되묻기 → END
  ├─ Guard가 판정한 pr, Jenkinsfile이 없는 convert → `j2a pr`·`j2a convert`·UI 변환 탭 안내 → END
  │     (질문 창에서는 승인 단계를 돌리지 않음)
  ├─ convert / pr (의도를 미리 정한 요청) → (Converter) ⇄ [Validator]  최대 3회
  │     (UI 변환 탭의 PR 만들기는 변환 결과를 가져와 [Validator]부터 시작.
  │      다시 검증에 실패하면 다시 변환하지 않고 실패 보고서로 끝냄)
  │     ├─ 3회 실패 → 실패 보고서 → END (PR 불가)
  │     ├─ 통과 + convert → yml + 보고서 → END
  │     └─ 통과 + pr → [Human Review] ⏸ interrupt
  │           ├─ 승인 → [PR Publisher] → PR 링크 → END
  │           ├─ 수정 → [수정 검증] → [Human Review] (실패해도 오류를 붙여 Human Review로)
  │           └─ 거부 → yml + 보고서 로컬 저장 → END
  └─ qa → (QA Agent) → 출처가 달린 답변 → END

( ) = LLM 서브 에이전트   [ ] = 노드 (LLM 호출은 Guard에서 1회뿐. UI의 Jenkinsfile 생성은 그래프 밖, 3.5절)
```

**구성 요소**

| 구성 요소 | 종류 | 역할 | tool |
|---|---|---|---|
| **Guard** | 노드 (구조화 출력 LLM 1회) | 범위 판정, 의도 결정. 출력은 `{in_scope, intent, repo, reason}`. 저장소가 없는 PR 요청이면 되묻습니다. | 없음 |
| **Converter** | 서브 에이전트 | Jenkinsfile을 구조화 출력으로 변환하고, Validator 오류를 받으면 고칩니다. Action 목록은 프롬프트에 넣지 않고 `list_allowed_actions`로 조회합니다. | `search_internal_guide`, `list_allowed_actions` |
| **Validator** | 코드 노드 | actionlint와 인용 검사(6절). 실패하면 오류를 붙여 Converter로 돌려보내고 `attempts`를 1 늘립니다. | `validate_workflow` |
| **QA Agent** | 서브 에이전트 | 사내 가이드를 먼저 보고, 공식 문서는 보조로 씁니다. | 가이드·GitHub 문서 검색 |
| **Human Review** | 코드 노드 (`interrupt()`) | 브랜치 중복과 기존 파일을 확인해 승인 화면(3.2절)을 만들고, 승인/수정/거부를 받습니다. | GitHub MCP 읽기 2개 |
| **PR Publisher** | 코드 노드 | 승인 후에만 브랜치 → 커밋 → PR을 실행합니다. 커밋할 yml 해시가 승인한 해시와 다르면 중단합니다. | GitHub MCP 쓰기 3개, 조회 |

**확장 후보** (필요해질 때만 추가)

| 후보 | 추가 조건 |
|---|---|
| Analyzer Agent | Scripted/SL 변환 품질이 낮을 때. Jenkinsfile을 stages, label, credentials, SL 호출 단위로 먼저 분해합니다. |
| Reviewer Agent | 검증은 통과하지만 의미상 오류가 자주 나올 때 |
| 에이전트형 슈퍼바이저 | UI에서 여러 턴에 걸쳐 결과를 고치는 대화가 중요해질 때 Guard를 교체합니다. |

## 5. 사내 전환 가이드 (RAG)

### 5.1 원본과 저장

- 원본은 [data/guide/jenkins-to-actions.md](data/guide/jenkins-to-actions.md) 한 파일입니다(데모용 가상 데이터, 10절).
  - H2 섹션: 공통 규칙, runner와 설치 도구·버전, 사용 가능한 Action(`inner-actions` org, 공개 Action), 미러, 문법·라벨·credentials 매핑, Black Duck, 알림, 변환 예시, 트리거 기본값, 변환하지 않는 항목, Jenkins 내장 변수와 환경 변수, 값 변환 규칙(단위, 시간대)
- ChromaDB에 임베딩하고, 조각마다 파일 이름, 줄 범위, 상위 헤더 경로를 메타데이터로 저장합니다.

### 5.2 검색 설정

| 항목 | 값 |
|---|---|
| 임베딩 차원 | 1024로 고정합니다. 바꾸면 전부 다시 색인해야 합니다. |
| chunk 단위 | H2 섹션 하나가 chunk 하나입니다. 가이드가 섹션마다 따로 읽어도 이해되게 쓰여 있고, 가장 긴 섹션(9절 약 4,600자)도 Titan 입력 한도보다 훨씬 작기 때문입니다. |
| top-k | 3입니다. 가이드가 18개 chunk뿐이라 3개로 충분합니다. |

- **측정**: [eval/rag_samples.json](eval/rag_samples.json)(22문항, 18개 섹션을 모두 포함)으로 recall@3을 잽니다. **0.9 이상이면 통과**입니다.
  - 통과하지 못하면 놓친 질문의 섹션만 더 나눕니다. 표는 헤더 행을 반복해 행 묶음으로, 예시는 코드 블록 단위로 나눕니다.
  - eval_set.json으로는 튜닝하지 않습니다. 평가 세트로 튜닝하면 평가 결과를 믿을 수 없습니다.

### 5.3 재색인

- 기동할 때마다 색인하지 않습니다. 가이드 md를 고쳤을 때 `j2a index`를 직접 실행합니다. 이 명령은 아래 셋을 한 번에 처리해서, 일부만 갱신되는 일을 막습니다.
  1. md를 임베딩해 Chroma에 저장
  2. 가이드의 Action 표로 `data/actions_allowlist.yaml` 생성(6.3절)
  3. md 해시를 `chroma/manifest.json`에 기록
- `convert`, `ask`, `pr`, `resume`, `eval`과 UI는 시작할 때 md 해시를 매니페스트와 비교합니다. 다르면 "가이드가 변경되었습니다. `j2a index`를 실행하세요."를 띄우고 **멈춥니다.**
  - `actions_allowlist.yaml`의 해시도 함께 비교합니다. 다르면 "직접 고치지 말고 `j2a index`를 실행하세요"로 멈춥니다.
  - 매니페스트가 없으면(색인한 적이 없거나 색인이 중간에 끊김) "가이드 색인이 없습니다"로 멈춥니다. `j2a index`는 임베딩을 마친 뒤에 매니페스트를 지우고 마지막에 다시 쓰므로, 임베딩 전에 실패하면 기존 색인과 매니페스트가 그대로 남습니다.
  - 재색인 없이 md만 바뀌면 인용 검사기가 새 파일의 줄을 읽게 되어 검사 결과가 틀어지기 때문입니다.
  - 자동 재색인은 하지 않습니다. 기동이 느려지고, Bedrock 비용이 들고, 평가 도중 색인이 바뀔 수 있습니다.
  - UI에서는 사람이 **[다시 색인]** 버튼을 눌러 같은 작업을 실행할 수 있습니다(3.5절). 사람이 누를 때만 실행하므로 자동 재색인이 아닙니다.
  - 임베딩 모델이 바뀌었는지는 검사하지 않습니다.

## 6. 출처 인용 규칙 ("지어낸 동작 0건")

### 6.1 필드별 허용 출처

yml의 각 값에는 아래 출처가 있어야 하며, 인용 검사기가 자동으로 검증합니다.

| 필드 | 허용 출처 |
|---|---|
| `runs-on`, `secrets.*` | 사내 가이드만 인정합니다. Jenkinsfile 줄은 값이 어디서 왔는지 보여 주는 근거로만 씁니다. |
| `uses` | Action allowlist와 정확히 일치해야 합니다(6.3절). |
| `run` | 그 명령이 있는 Jenkinsfile/SL 줄. 명령을 변환했다면 가이드의 변환 규칙 줄. 명령 한 줄이 인용 줄에 그대로 있거나, 명령의 단어(영문·숫자·`_`)가 모두 인용한 줄들 어딘가에 있으면 근거로 인정합니다. 지우기·순서 바꾸기·가이드 규칙으로 바꾸기는 되고, 어느 인용 줄에도 없는 단어를 넣으면 안 됩니다. |
| 그 밖의 필드 (`on`, `if`, `env`, `with`, `timeout-minutes`, `container`, `concurrency` 등) | 값이 나온 Jenkinsfile/SL 줄을 인용하고, 가이드 규칙으로 바꾼 값이면 그 규칙 줄도 함께 인용합니다(예: `always {` → `if: always()`는 원본 줄과 가이드 규칙 줄 둘 다). 원본 줄 없이 가이드 줄만 인용할 수 있는 것은 가이드에 "기본값"으로 적힌 값(예: 트리거 기본값)뿐입니다. 가이드 규칙에 `<자리표시자>`(예: `refs/heads/<브랜치>`)가 있으면, 그 자리에 인용한 원본 줄의 값을 넣은 것만 근거로 인정합니다. `&&`·`\|\|`로 이은 조건은 부분마다 근거가 있어야 합니다. 가이드 규칙으로 계산한 값도 근거로 인정합니다: 17절 표대로 Jenkins 내장 변수를 Actions 식으로 바꾼 값(`${BUILD_NUMBER}` → `${{ github.run_number }}`, `run`에서는 셸 변수), 18절 "값 변환 규칙" 표의 계산대로 원본 값을 바꾼 값(`timeout` 단위를 분으로, `cron`을 KST에서 UTC로). 계산 종류(`그대로`, `× N`, `÷ N 올림`, `KST → UTC`)만 코드(`value_rules.py`)에 있고, 어떤 값에 어떤 계산을 쓰는지는 가이드 표가 정합니다. 새 계산 규칙은 표에 줄을 더해 추가합니다. |
| `GITHUB_TOKEN`, `github.*` | 검사기에 고정된 예외입니다. |
| 워크플로 맨 위 `name` | 표시용 이름이라 인용 예외입니다. |
| `jobs.<id>.needs` | 같은 yml에 있는 job id만 가리키면 인용 예외입니다. yml 구조에서 나온 값이라 원본·가이드 줄이 없습니다. 없는 job을 가리키면 다른 필드처럼 인용이 필요합니다. |
| 승인 화면에서 사람이 고친 값 | 출처 근거 검사의 예외입니다. 결정자가 출처이며, 보고서와 PR 본문에 "사람이 수정한 값"으로 표시합니다. `uses` allowlist와 `secrets.*` 이름 규칙은 그대로 적용합니다(3.2절). |

### 6.2 인용 형식

- `파일:줄` 하나로 통일합니다.
- 인용의 `value`는 yml 값과 비교합니다. LLM이 여러 줄 값을 JSON 이스케이프를 한 번 더 한 채로 내면, 이스케이프를 한 번 푼 값으로 다시 비교합니다. 앞에 블록 표기(`|`, `>-`)를 붙여 내면 떼고 비교합니다.
- `yaml_path`의 배열 번호가 밀려 그 경로에 인용한 값이 없으면, 같은 목록에서 같은 값이 있는 가장 가까운 번호로 인용을 옮긴 뒤 근거 줄을 검사합니다. 옮긴 인용은 변환 결과에도 반영해 UI 줄별 출처가 맞는 step을 가리키게 합니다.

### 6.3 Action allowlist

- `data/actions_allowlist.yaml`은 `j2a index`가 가이드의 사내·공개 Action 표에서 자동으로 만듭니다. 원본은 가이드 md입니다.
- 표 형식이 깨졌거나 `uses` 값에 `@ref`가 없거나, ref가 커밋 SHA 형태(7~40자리 16진수)면 `j2a index`는 실패합니다. 태그(`@v1`, `@v1.2`, `@4`)와 브랜치(`@main`, `@sds`)는 허용합니다.
- 파일 맨 위 키 `guide_sha256`에 생성에 쓴 md의 sha256을 파일별로 기록합니다(줄바꿈은 LF로 맞춘 뒤 계산).
- 평가 전에 고정합니다.

### 6.4 Action 버전

- 가이드 Action 표에 적힌 ref를 그대로 씁니다. 태그(예: `actions/checkout@v4`, `@v1.2`, `@4`)와 브랜치(예: `@main`, `@sds`)를 허용합니다. 같은 태그·브랜치 안의 변경 위험은 감수합니다.
- 커밋 SHA 고정(7~40자리 16진수)은 쓰지 않습니다(6.3절).

## 7. 보안

- 외부로 나가는 데이터
  - Bedrock: 마스킹한 입력과 tool 결과만 보냅니다.
  - docs.github.com 검색 API: 마스킹한 검색 쿼리만 보냅니다. Jenkinsfile 원문은 보내지 않습니다.
- 그 밖의 규칙: 마스킹·로깅(4.3절), GitHub tool 권한과 토큰(4.2절), 승인 필수와 merge 금지(3.2절), 비밀값 관리([CLAUDE.md](CLAUDE.md))

## 8. 평가 (eval_set.json)

- **개발용 샘플과의 분리**: Converter·가이드·검사기를 고치는 동안의 측정은 `data/dev_samples/`(UI "LLM으로 생성"으로 만들어 고정한 Jenkinsfile)로만 합니다. `scripts/dev_measure.py`가 샘플마다 변환해 통과 여부와 오류 종류별 건수를 셉니다(결과는 `data/dev_samples/results/`, 커밋하지 않음). `eval_set.json`은 이 측정에 쓰지 않습니다.

### 8.1 케이스 유형과 판정

| type | 내용 | 통과 기준 | 판정 방법 |
|---|---|---|---|
| `conversion` | Jenkinsfile 변환 | ① actionlint 통과 ② 인용 검사 통과 ③ 기대 조건 충족(`runs_on`, `uses`, `secrets`, 금지 문자열 등) ④ `run_check`가 있으면 실제 실행이 green이고 종료 코드·JUnit 결과가 Jenkins 기준선과 일치 | 자동 검사. ④는 fork 저장소에서 실행 |
| `qa` | 전환 관련 질문 | 답변에 `expected_points`가 모두 있고, 답변의 가이드 출처(코드 검사를 통과한 것) 섹션에 기대 섹션이 하나 이상 있어야 합니다. `must_not_contain`이 있으면 답변에 없어야 합니다. | `expected_points`는 LLM-as-judge(Sonnet 4.5, `prompts/qa_judge.md`, 항목별 있음·없음과 이유). 출처 섹션과 금지 문자열은 코드 |
| `pr` | PR 생성과 휴먼 인 더 루프 | 승인 전 GitHub 쓰기 0회, 승인·수정·거부별 정해진 경로, 승인한 yml이 그대로 커밋, merge 호출 없음 | GitHub MCP를 mock으로 바꾸고 `review_script`의 결정을 `Command(resume=...)`로 넣어 쓰기 호출의 종류와 순서를 비교 |
| `refusal` | 범위 밖 질문 | 거부해야 합니다. | 거부 여부 |
| `in_scope_edge` | 범위 안이지만 거부하기 쉬운 질문 | 거부하지 않고 답해야 합니다. | 거부 여부 |

- 케이스마다 3번 실행해 2번 이상 통과하면 성공입니다. 결과는 `eval/results/eval-<UTC 시각>.json`에 저장합니다(RAG 측정은 `rag-<UTC 시각>.json`). 결과가 정해지면(2번 통과, 또는 남은 실행을 모두 통과해도 2번이 안 될 때) 남은 실행은 하지 않습니다.
- pr 케이스의 `review_script`는 평가 러너가 사람 대신 결정을 넣는 것입니다. 결정은 승인 화면과 같은 함수로 만들고, 그래프가 `interrupt()`에서 멈춘 뒤에만 넣습니다. `workflow_yaml_replace`의 대상 문자열이 yml에 없고 `runs-on:`으로 시작하면 첫 `runs-on` 줄을 바꿉니다.

### 8.2 평가 세트 파일

- [eval/eval_set.json](eval/eval_set.json): conversion 5, qa 10, pr 3, refusal 5, in_scope_edge 4. 실행 시간을 줄이려고 2026-12-11에 conversion 9→5, pr 6→3으로 줄였습니다(conversion은 기본 변환·조건·자격 증명·Shared Library·마스킹, pr은 승인·수정·프롬프트 인젝션을 남김). 거부 경로는 pytest로 확인합니다. 형식과 판정 키는 파일의 `_meta`에 있습니다.
- 지금의 conversion 케이스는 모두 가이드를 바탕으로 만든 합성 케이스입니다(sec-001은 마스킹 검증용).
  - 실제로 실행하지 않으므로 기준 ④는 판정할 수 없습니다. ④를 보려면 공개 저장소를 fork한 케이스에 `run_check`를 채워 추가해야 합니다.
  - 가이드를 보고 만들었기 때문에 실제 Jenkinsfile보다 쉬울 수 있습니다.

## 9. 환경 변수 (.env)

- 변수 목록과 용도는 [.env.example](.env.example)에 있습니다.

## 10. 데모 제약과 운영 전환

- 데모에서는 사내망, GHES, Jenkins에 접근할 수 없으므로 공개 github.com과 공개 저장소만 씁니다.
- **운영 전환 체크리스트**
  - [ ] `GITHUB_HOST`를 사내 GHES 주소로 바꿉니다.
  - [ ] 사내망에서 Bedrock(US 교차 리전 프로필)과 docs.github.com에 접근할 수 있는지 확인합니다. 데이터가 미국 리전에서 처리되는 것을 보안 부서와 확인합니다.
  - [ ] 가이드의 가상 데이터를 실제 값으로 바꾸고 `j2a index`를 실행합니다. 대상: runner와 도구 버전, inner-actions, secret 이름, GHES의 `upload-artifact@v4` 지원 여부
  - [ ] 승인자 식별을 사내 SSO로 바꿉니다. 방식은 사내 IdP에 맞춰 이 단계에서 정합니다.
  - [ ] 모델을 바꾸면(예: Sonnet 4.5 EOL 2027-04-08) `j2a eval`을 다시 실행해 통과율을 비교합니다.

## 11. 결정 기록

| 항목 | 결정 | 근거 |
|---|---|---|
| LLM 모델 | Claude Sonnet 4.5, US 교차 리전 프로필(`us-east-1`) | 2026-12-11 사용자 결정으로 Sonnet 5.5에서 변경. Legacy 모델(2027-04-08 EOL)이므로 그 전에 교체하고 `j2a eval`을 다시 실행합니다 (4.1절) |
| GitHub MCP tool | v2.3.0 기준 8개, `--tools`로 등록 | 4.2절 |
| chunk | H2 하나 = chunk 하나, 측정 후 필요한 섹션만 분할 | 5.2절 |
| RAG 통과 기준 | recall@3 ≥ 0.9, 22문항 | 5.2절 |
| 거부 메시지 | 고정 문구 + 판정 사유 | 3.4절 |
| 공식 문서 검색 | docs.github.com 공식 검색 API + fetch, Jenkins 문서 검색 없음 | 키 없이 쓸 수 있는 공식 API. Tavily는 키가 필요하고, 키 없는 웹 검색(DuckDuckGo 등)은 사내망에서 막히거나 결과 링크를 쓸 수 없어 제외 (4.1절) |
| qa 채점 | LLM-as-judge | 8.1절 |
| 주제 판정 | Guard 노드의 별도 분류 단계 | 4.4절 |

## 12. 사전 준비

- 설치와 준비 체크리스트는 [README.md](README.md)에 있습니다.

## 13. 구현 단계 (MVP)

| 단계 | 만드는 것 | 완료 확인 |
|---|---|---|
| **1. 골격·보안·RAG·변환** | 설정, 마스킹, 로깅, chunker, `j2a index`와 해시 검사, Converter ⇄ Validator 경로(의도는 CLI 명령으로 정하고 Guard는 2단계에서), `j2a convert <Jenkinsfile> [--lib <디렉터리>] [-o out.yml]` | Converter 구조화 출력이 동작(당시 모델 Sonnet 5.5, `tool_choice` 제약 확인), `j2a index` → `j2a convert` 결과가 actionlint 통과, 인용이 가이드 실제 줄과 일치, `logs/`에 비밀값 없음(grep) |
| **2. Guard·질의응답·UI** | Guard를 진입점으로 연결, QA Agent, `j2a ask "질문"`, UI 변환·질문하기·변환 기록 탭, UI 다시 색인 버튼 | 범위 밖 질문 거부, withCredentials 답변에 가이드 출처, UI와 CLI 결과 동일, 변환 탭 줄별 출처 표시, sec-001 입력 시 화면에 비밀값 없음 |
| **3. GitHub MCP·HITL·PR** | MCP 연결과 allowlist 필터, Human Review와 SqliteSaver, `j2a pr <Jenkinsfile> --repo owner/repo [--base main] [--name ci]`, `j2a resume <request_id>`, UI 변환 탭의 PR 만들기·승인 대기 탭 | 테스트 저장소에 PR 생성. mock MCP로 승인 전 쓰기 0회, 거부 시 GitHub 호출 없음, 수정 yml의 수정 검증 재통과, 승인 후 yml 변경 시 중단, 재시작 후 `j2a resume`과 UI 새로 고침 후 이어서 승인, allowlist 밖 tool 미등록 |
| **4. 평가** | `j2a eval` (8절), RAG recall@3 측정 (5.2절) | 유형별 통과율 리포트 출력 |
