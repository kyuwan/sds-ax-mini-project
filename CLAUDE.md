# CLAUDE.md

Jenkins → GitHub Actions 전환 Agent 프로젝트입니다. 서비스 명세는 [SERVICE.md](SERVICE.md)에 있습니다.
명세와 코드가 다르면 명세를 따르고, 명세를 바꿀 때는 먼저 사용자에게 확인합니다.

## 개발 규칙

- **LLM**: `langchain_aws.ChatBedrockConverse`로만 호출합니다. 모델 ID와 리전은 `.env`에서 읽고 하드코딩하지 않습니다.
- **비밀값**
  - `.env`에만 둡니다. 코드, 테스트 fixture, 로그, 커밋, PR 본문에 실제 값을 넣지 않습니다.
  - `.env`는 커밋하지 않습니다. 변수를 추가하면 `.env.example`에 용도 주석과 함께 넣습니다.
- **마스킹**: LLM, tool, 로그, 화면으로 나가는 모든 텍스트는 마스킹 모듈을 거칩니다(SERVICE.md 4.3절). 우회하는 코드를 만들지 않습니다.
- **GitHub MCP**
  - SERVICE.md 4.2절 allowlist의 tool 8개만 `GITHUB_TOOLS`로 등록합니다. merge, 삭제, 설정 변경 tool은 추가하지 않습니다.
  - 쓰기 tool은 PR Publisher 노드에만, 읽기 tool(`list_branches`, `get_file_contents`)은 Human Review 노드에만 넘깁니다. LLM 서브 에이전트(Converter, QA)에는 GitHub tool을 하나도 넘기지 않습니다.
- **휴먼 인 더 루프**: PR 생성 전에는 반드시 Human Review 노드(`interrupt()`)에서 승인을 받습니다. 승인을 건너뛰는 옵션(`--yes`, 자동 승인 등)이나 경로는 테스트 코드를 포함해 어디에도 만들지 않습니다.
  - 평가와 테스트는 그래프가 `interrupt()`에서 실제로 멈춘 뒤 `Command(resume=...)`로 결정을 넣습니다. 이것은 허용합니다. Human Review 노드 자체를 건너뛰는 것은 금지합니다.
- **그래프**: LangGraph `StateGraph` + 라우터형 슈퍼바이저(Guard). 순서가 정해진 작업(검증, 승인, PR 생성)은 코드 노드로 구현합니다. 구성은 SERVICE.md 4.4절을 따릅니다.
- **변환**: 사내 가이드 md에 근거가 없는 매핑은 만들지 않고 TODO로 남깁니다. 출처 인용 규칙은 SERVICE.md 6절을 따릅니다.
- **평가**: `eval_set.json`은 평가에만 씁니다. 프롬프트·RAG 튜닝에는 쓰지 않습니다. RAG 파라미터는 `eval/rag_samples.json`으로만 측정합니다.
- **재색인**: 가이드 md를 바꾸면 `j2a index`를 실행합니다. `data/actions_allowlist.yaml`은 생성물이므로 직접 고치지 않습니다.
- **UI**: `ui/app.py`는 CLI와 같은 함수를 호출합니다. 변환·질의응답 로직을 UI에 따로 만들지 않습니다.

## 개발 환경

- Python 3.14 venv (`uv venv --python 3.14`), 의존성은 `pyproject.toml`로 관리합니다.
  - 주요 패키지: `langgraph`, `langchain`, `langchain-aws`, `langchain-chroma`, `chromadb`, `langchain-mcp-adapters`, `langgraph-checkpoint-sqlite`, `tavily-python`, `httpx`, `typer`, `streamlit`, `python-dotenv`, `pyyaml`, `pytest`
- 외부 바이너리: `github-mcp-server`, actionlint (경로는 `.env`)
- 명령 (구현 전): `j2a index | convert | ask | pr | resume | eval`, 웹 UI는 `streamlit run ui/app.py`
- 커밋하지 않는 것(`.gitignore`): `.env`, `.venv/`, `chroma/`, `logs/`, `checkpoints/`, `eval/results/`, `bin/`

## 코드 구조

```
src/j2a/
  config.py          # .env 로드와 검증. 필수 키가 없으면 바로 실패
  llm.py             # ChatBedrockConverse 팩토리
  masking.py         # 비밀값 탐지와 치환
  logging_setup.py   # JSON 구조화 로그 (logs/), 마스킹 필터 적용
  middleware.py      # MaskingMiddleware, LoggingMiddleware (masking.py를 공유)
  citation.py        # 출처 인용 검사기
  rag/               # chunker.py(H2 분할), index.py(색인·해시 검사), allowlist.py(Action 표 → yaml)
  tools/             # guide_search, docs_search, actionlint, github_mcp
  graph/
    state.py         # J2AState, ConvertResult, ReviewDecision
    builder.py       # StateGraph 조립, 라우팅, 재시도 루프, checkpointer
    nodes/           # guard, validator, human_review, pr_publisher
    agents/          # converter, qa (create_agent)
  prompts/           # guard.md, converter.md, qa.md
  cli.py             # Typer
ui/app.py            # Streamlit
data/guide/          # 사내 전환 가이드 md (원본)
eval/                # eval_set.json, rag_samples.json, results/
tests/
```

## 구현 메모

- **상태** (`graph/state.py`)

  ```python
  class J2AState(TypedDict):
      request_id: str               # = checkpointer thread_id
      intent: Literal["convert", "pr", "qa", "refuse"]
      user_input: str               # 마스킹을 거친 입력
      jenkinsfile: str | None
      repo: str | None              # pr일 때 "owner/repo"
      result: ConvertResult | None  # workflow_yaml, citations, todos, unconverted, secrets_to_register
      validation_errors: list[str]
      attempts: int                 # 최대 3
      answer: str | None
      review: ReviewDecision | None  # decision: approve|edit|reject, approved_yaml_sha256, reviewer, decided_at
      pr_url: str | None
  ```

  - `citations`는 `[{yaml_path, value, source: "file:line"}]` 형식입니다.
- **휴먼 인 더 루프**
  - Human Review는 `interrupt()`로 멈추고 `Command(resume=...)`로 이어 갑니다.
  - checkpointer는 SqliteSaver(`CHECKPOINT_DB`)입니다.
  - CLI는 `[a]승인 / [e]수정(에디터) / [r]거부`를 입력받습니다. CLI와 UI 모두 같은 그래프를 resume합니다.
- **마스킹 적용 위치**
  - 진입 노드에서 입력을 한 번 마스킹합니다. 그래서 Guard도 마스킹된 입력만 봅니다.
  - 서브 에이전트에는 MaskingMiddleware와 LoggingMiddleware를 붙입니다.
  - 코드 노드는 같은 마스킹·로깅 모듈을 직접 호출합니다.
  - 최종 응답, 화면, PR 본문도 내보내기 전에 마스킹합니다.
- **Sonnet 5.5 (Bedrock global 프로필)**
  - adaptive thinking을 끌 수 없습니다. temperature를 고정하지 말고 effort를 설정으로 고정합니다.
  - `tool_choice`는 `auto`/`none`만 됩니다. `with_structured_output`이 강제 tool 호출을 쓰면 실패하므로, 1단계에서 JSON schema 방식 등 실제로 동작하는 방식을 확인하고 그 방식으로 통일합니다.
  - thinking 블록은 대화 앞부분과 묶여 있어서, 이전 턴 메시지를 고치면 400 오류가 날 수 있습니다. 재시도할 때 이전 메시지를 편집하지 말고 새 메시지를 덧붙입니다.
- **인용 검사기와 allowlist**
  - 인용 검사기는 Chroma를 거치지 않고 파일을 직접 읽어 `파일:줄`을 확인합니다.
  - `actions_allowlist.yaml` 맨 위에는 생성에 쓴 md 해시를 기록합니다.
  - allowlist는 RAG로 검색하지 않습니다. 파일 전체를 Converter 프롬프트와 검사기에 넣습니다.

## 테스트 (pytest)

LLM과 GitHub MCP는 가짜로 대체합니다. 다음은 반드시 테스트로 확인합니다.

- 마스킹: 탐지 패턴별 동작, `credentialsId` 유지, `.env` 실제 값 치환
- chunker 줄 범위, 인용 검사기(정상·오류 케이스)
- allowlist 생성: 가이드에서 `uses` 18개 추출, 표가 깨지면 실패
- 해시 검사: md를 고치고 `j2a index` 없이 실행하면 멈춤
- MCP allowlist 필터
- 그래프 라우팅: 의도별 경로, Validator 3회 실패 시 종료하고 Human Review로 가지 않음, 서브 에이전트에 GitHub tool 없음, 승인 전에는 GitHub 읽기 tool만 호출됨
