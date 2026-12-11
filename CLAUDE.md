# CLAUDE.md

Jenkins → GitHub Actions 전환 Agent 프로젝트입니다. 서비스 명세는 [SERVICE.md](SERVICE.md)에 있습니다.
명세와 코드가 다르면 명세를 따르고, 명세를 바꿀 때는 먼저 사용자에게 확인합니다.

**현재 단계**: SERVICE.md 13절 4단계(평가)까지 완료. 평가 결과는 TASKS.md T48, 평가 뒤 개선과 재평가는 T41g에 있습니다. 지금 단계보다 뒤의 기능은 먼저 만들지 않습니다. 단계를 마치면 이 줄을 갱신합니다.

## 작업 방식

- **명세 기준**: 무엇을 만드는지는 SERVICE.md가 기준입니다. 애매하면 추측하지 말고 사용자에게 묻습니다.
- **한 번에 하나**: 한 번에 [TASKS.md](TASKS.md)의 작업 하나만 합니다. 끝나면 TASKS.md에 완료를 표시하고 멈춥니다.
- **브랜치와 PR**: 작업마다 최신 `main`에서 `task/<작업ID>-<짧은 설명>` 브랜치(예: `task/T01-skeleton`)를 만들어 진행합니다. `main`에 직접 커밋하지 않습니다. 확인을 통과하면 push하고 PR을 엽니다. merge는 사용자가 합니다.
- **레퍼런스**: 구현 전에 `ref/` 폴더의 코드(로컬 전용, 커밋하지 않음)나 GitHub의 괜찮은 공개 코드를 찾아 참고합니다. 무엇을 참고했는지 사용자에게 알립니다.
- **의존성**: 사용자의 허락 없이 새 프레임워크나 라이브러리를 들이지 않습니다. `pyproject.toml`에 없는 패키지면 먼저 묻습니다.
- **판정은 코드로**: 계산과 규칙 판정(검증, 인용 검사, 라우팅, 이름 규칙, 해시 비교 등)은 LLM이 아니라 파이썬 코드로 합니다. LLM 판정은 코드로 할 수 없는 부분에만 덧붙입니다(예: Guard의 주제 판정, qa 채점).

## 개발 규칙

- **LLM**: `langchain_aws.ChatBedrockConverse`로만 호출합니다. 모델 ID와 리전은 `.env`에서 읽고 하드코딩하지 않습니다.
- **비밀값**
  - API 키와 비밀값은 `.env`에만 두고 `config.py`를 통해 읽습니다. 코드, 테스트 fixture, 로그, 커밋, PR 본문에 실제 값을 넣지 않습니다.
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

## 코드 스타일

- **언어**: 문서, 주석, docstring, 프롬프트(`prompts/*.md`), 커밋 메시지는 한국어로 씁니다. 식별자는 영어입니다.
- **린트·포맷**: ruff를 씁니다. 커밋 전에 `uv run ruff check`와 `uv run ruff format`을 통과시킵니다.
- **타입 힌트**: 모듈 밖에서 부르는 공개 함수와 상태 타입에는 붙입니다. 내부 헬퍼는 자유입니다. 타입 검사기는 쓰지 않습니다.
- **커밋 메시지**: `feat|fix|docs|test|refactor|chore: 한국어 요약` 형식입니다.

## 개발 환경

- Python 3.14 venv (`uv venv --python 3.14`), 의존성은 [pyproject.toml](pyproject.toml)과 `uv.lock`으로 관리합니다. 설치는 `uv sync`, 명령은 `uv run`으로 실행합니다(예: `uv run pytest`, `uv run j2a convert ...`).
  - 패키지를 추가할 때는 `uv add`를 쓰고, 목록 밖의 패키지는 먼저 사용자에게 묻습니다.
- 외부 바이너리: `github-mcp-server`, actionlint (경로는 `.env`)
- CLI 명령과 사용 예시는 [README.md](README.md)에 있습니다.
- 커밋하지 않는 것(`.gitignore`): `.env`, `.venv/`, `chroma/`, `logs/`, `history/`, `checkpoints/`, `eval/results/`, `data/dev_samples/results/`, `bin/`, `ref/`

## 코드 구조

```
src/j2a/
  config.py          # .env 로드와 검증. 필수 키가 없으면 바로 실패
  llm.py             # ChatBedrockConverse 팩토리
  masking.py         # 비밀값 탐지와 치환
  logging_setup.py   # JSON 구조화 로그 (logs/), 마스킹 필터 적용
  middleware.py      # MaskingMiddleware, LoggingMiddleware (masking.py를 공유)
  citation.py        # 출처 인용 검사기
  value_rules.py     # 가이드 18절 값 변환 규칙 표 읽기와 계산(단위, cron KST→UTC)
  shared_lib.py      # --lib 디렉터리(UI는 zip)에서 vars/·src/ .groovy 읽기
  yaml_lines.py      # yml 경로 → 줄 번호 (UI 줄별 출처 표시)
  history.py         # 변환 기록 저장·목록 (history/, 마스킹, 최근 100개)
  naming.py          # PR 이름 규칙: <name> 정규화, 브랜치, 워크플로 경로, PR 제목 기본값
  sample_gen.py      # UI "LLM으로 생성": 테스트용 Jenkinsfile 생성과 형태·항목 검사 (CLI 없음)
  rag/               # chunker.py(H2 분할), index.py(색인), manifest.py(해시 검사), lock.py(색인 잠금), allowlist.py(Action 표 → yaml)
  tools/             # guide_search, allowlist_lookup, docs_search, actionlint, github_mcp
  graph/
    state.py         # J2AState, ConvertResult, ReviewDecision
    builder.py       # StateGraph 조립, 라우팅, 재시도 루프, checkpointer
    checkpoint.py    # SqliteSaver 열기, request_id = thread_id, 역직렬화 허용 목록(상태 모델만)
    nodes/           # guard, validator, human_review, pr_publisher
    agents/          # converter, qa (create_agent)
  prompts/           # guard.md, converter.md, qa.md, jenkinsfile_gen.md, qa_judge.md
  evaluation/        # rag.py(recall@3), runner.py(2/3 규칙), conversion·scope·pr·qa 판정, judges.py, fake_github.py
  cli.py             # Typer
ui/app.py            # Streamlit (설정은 .streamlit/config.toml: localhost 전용)
scripts/             # check_structured_output, check_github_tools, check_converter, dev_measure, make_dev_samples
data/guide/          # 사내 전환 가이드 md (원본)
data/dev_samples/    # 개선 측정용 Jenkinsfile (LLM 생성 후 고정, 평가셋과 분리), results/
eval/                # eval_set.json, rag_samples.json, results/
tests/
```

## 구현 메모

- **상태** (`graph/state.py`)

  ```python
  class J2AState(TypedDict):
      request_id: str               # = checkpointer thread_id
      intent: Literal["convert", "pr", "qa", "refuse"] | None  # 미리 정하면 Guard를 건너뜀
      user_input: str               # 마스킹을 거친 입력
      jenkinsfile: str | None
      shared_lib: dict[str, str] | None  # SL 파일 경로(vars/…, src/…) → 텍스트 (--lib)
      repo: str | None              # pr일 때 "owner/repo"
      guard: GuardDecision | None   # Guard 판정 {in_scope, intent, repo, reason} (보정 후)
      result: ConvertResult | None  # workflow_yaml, citations, todos, unconverted, secrets_to_register
      converter_messages: list[AnyMessage]  # Converter 대화 이력. 재시도 때 오류 메시지를 덧붙임
      validation_errors: list[str]
      attempts: int                 # 최대 3
      answer: str | None
      qa_result: QAResult | None    # qa 답변과 코드로 검사한 출처(가이드 출처에는 H2 섹션 제목)
      review: ReviewDecision | None  # decision: approve|edit|reject, approved_yaml_sha256, reviewer, decided_at
      pr_url: str | None
      # PR 경로 전용: pr_base, pr_name(원문), pr_target(base·name·branch·path·existing_sha),
      # pr_title·pr_body(사람이 고친 값), edit_errors, edited_paths, review_notice,
      # pr_status: waiting|created|rejected|failed
  ```

  - 의도가 정해진 요청(`j2a convert`, UI 변환 탭)은 Guard LLM을 부르지 않습니다. 자유 입력(`j2a ask`, UI 질문하기)만 Guard가 판정합니다. LLM 판정 뒤에는 코드로 보정합니다(범위 밖이면 `refuse`, 범위 안인데 `refuse`면 `qa`, 저장소는 `owner/repo` 형식만).
  - QA 출처는 코드로 검사합니다. 가이드 `파일:줄`은 이번 대화의 가이드 검색 결과 범위 안의 실제 줄만, 공식 문서 URL은 `search_github_docs`가 돌려준 것만 남깁니다. 가이드 검색 전의 공식 문서 검색은 `GuideFirstMiddleware`가 거부합니다.
  - `citations`는 `[{yaml_path, value, source: "file:line"}]` 형식입니다. SL 파일은 `vars/deployApp.groovy:12`처럼 lib 디렉터리 기준 경로로 인용합니다.
- **휴먼 인 더 루프**
  - Human Review는 `interrupt()`로 멈추고 `Command(resume=...)`로 이어 갑니다.
  - checkpointer는 SqliteSaver(`CHECKPOINT_DB`)입니다.
  - CLI는 `[a]승인 / [e]수정(에디터) / [r]거부`를 입력받습니다. CLI와 UI 모두 같은 그래프를 resume합니다.
- **마스킹 적용 위치**
  - 진입 노드에서 입력을 한 번 마스킹합니다. 그래서 Guard도 마스킹된 입력만 봅니다.
  - 서브 에이전트에는 MaskingMiddleware와 LoggingMiddleware를 붙입니다.
  - 코드 노드는 같은 마스킹·로깅 모듈을 직접 호출합니다.
  - 최종 응답, 화면, PR 본문도 내보내기 전에 마스킹합니다.
- **Sonnet 4.5 (Bedrock US 교차 리전 프로필, `us-east-1`)**: 모델 제약은 SERVICE.md 4.1절에 있습니다. 구현할 때는 다음을 지킵니다.
  - 이 모델에는 `reasoning_effort`가 적용되지 않습니다(`langchain-aws`가 경고를 내고 값을 뺍니다). thinking 없이 동작하고 temperature는 모델 기본값입니다.
  - 구조화 출력은 Bedrock 네이티브 JSON 스키마 방식으로 통일합니다(Sonnet 5.5에서 2026-12-10, Sonnet 4.5에서 2026-12-11 확인, `scripts/check_structured_output.py`). 방식 이름은 `llm.STRUCTURED_OUTPUT_METHOD` 상수를 씁니다.
    - 단일 호출(Guard): `model.with_structured_output(스키마, method="json_schema")`
    - 에이전트(Converter, QA): `create_agent(..., response_format=ProviderStrategy(스키마))`로 명시합니다. tool 호출과 함께 동작합니다. 자동 선택에 맡기지 않는 이유는, 모델 프로필이 바뀌면 tool 강제 방식(`ToolStrategy`)으로 넘어갈 수 있기 때문입니다.
    - `function_calling`, `prompt_prefill`: Sonnet 4.5에서는 동작하지만 Sonnet 5.5에서는 각각 tool 강제가 빠지거나 실패했습니다. 모델을 바꿔도 같은 코드가 동작하도록 쓰지 않습니다.
    - 모델을 바꾸면 이 스크립트를 다시 실행합니다.
  - 재시도할 때 이전 메시지를 편집하지 말고 새 메시지를 덧붙입니다. thinking을 쓰는 모델에서는 thinking 블록이 대화 앞부분과 묶여 있어 이전 턴을 고치면 400 오류가 납니다.
- **인용 검사기와 allowlist**
  - 인용 검사기는 Chroma를 거치지 않고 파일을 직접 읽어 `파일:줄`을 확인합니다.
  - 계산해서 바꾼 값(timeout 단위, cron 시간대)은 가이드 18절 표가 정합니다. 새 계산 규칙은 코드가 아니라 표에 줄을 더해 추가합니다(`value_rules.py`에는 계산 종류만 있음).
  - `actions_allowlist.yaml` 맨 위에는 생성에 쓴 md 해시를 기록합니다.
  - allowlist는 RAG로 검색하지 않습니다. Converter는 `list_allowed_actions` tool로 짧은 목록(`uses`·용도·`source`)을 조회하고, 검사기는 파일 전체를 읽습니다. 프롬프트에는 목록을 넣지 않습니다.

## 테스트 (pytest)

테스트는 외부 네트워크를 호출하지 않습니다. LLM, 임베딩, GitHub 문서 검색 API, GitHub MCP는 가짜로 대체합니다. actionlint는 바이너리가 없으면 해당 테스트를 skip합니다. 다음은 반드시 테스트로 확인합니다.

- 마스킹: 탐지 패턴별 동작, `credentialsId` 유지, `.env` 실제 값 치환
- chunker 줄 범위, 인용 검사기(정상·오류 케이스)
- allowlist 생성: 가이드에서 `uses` 18개 추출, 표가 깨지면 실패
- 해시 검사: md를 고치고 `j2a index` 없이 실행하면 멈춤
- MCP allowlist 필터
- 그래프 라우팅: 의도별 경로, Validator 3회 실패 시 종료하고 Human Review로 가지 않음, 서브 에이전트에 GitHub tool 없음, 승인 전에는 GitHub 읽기 tool만 호출됨
- 휴먼 인 더 루프
  - 거부하면 GitHub 쓰기 호출이 없음
  - 수정한 yml은 수정 검증(actionlint, `uses` allowlist, secret 이름 규칙, `runs-on` 라벨)을 다시 거치고, 실패해도 Human Review로 돌아가며 `attempts`를 늘리지 않음
  - 커밋할 yml 해시가 승인한 해시와 다르면 PR Publisher가 중단함
- 이름 규칙: `<name>` 정규화(영문 소문자·숫자·`-`), 브랜치 이름이 이미 있으면 실패
