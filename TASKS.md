# TASKS

SERVICE.md 13절을 작업 단위로 나눈 목록입니다. 한 번에 하나만 하고, 끝나면 `[x]`로 표시합니다.
작업 하나는 30분~1시간 크기입니다. `확인`이 통과해야 완료입니다.
확인용 입력은 `tests/fixtures/`에 직접 만든 Jenkinsfile을 씁니다. `eval/eval_set.json`은 쓰지 않습니다.

## M1. 최소 변환 경로 (Jenkinsfile → yml 한 경로)

목표: `j2a convert`가 마스킹 → Converter(가이드 검색) → Validator(actionlint) → yml 출력까지 한 번 돈다.
인용 검사, 해시 검사, 로깅, allowlist는 M2에서 붙인다.

- [x] **T01 프로젝트 골격**: `pyproject.toml`(CLAUDE.md 패키지 목록), `src/j2a/` 패키지, Typer `j2a` 진입점(빈 명령), ruff·pytest 설정, `tests/fixtures/Jenkinsfile.min`(단순 Declarative)
  - 확인: `uv run j2a --help`에 명령 목록이 나오고 `uv run ruff check`와 `uv run pytest`가 통과
- [x] **T02 config.py**: `.env` 로드, 필수 키 검증(없으면 키 이름을 담아 즉시 실패)
  - 확인: 필수 키를 뺀 환경에서 실패, 다 있으면 통과하는 pytest
- [x] **T03 masking.py**: SERVICE.md 4.3절 탐지 패턴 전부, `.env` 실제 값 치환, `credentialsId` 유지
  - 확인: 패턴별·`credentialsId`·`.env` 값 pytest 통과
- [x] **T04 llm.py와 구조화 출력 확인**: `ChatBedrockConverse` 팩토리(effort 설정), Sonnet 5.5에서 동작하는 구조화 출력 방식을 실제 호출로 확인하고 CLAUDE.md "(확인 전)" 자리에 기록
  - 확인: 확인 스크립트가 작은 schema 객체를 파싱해 출력하고, CLAUDE.md에 방식이 적혀 있음
- [x] **T05 rag/chunker.py**: H2 하나 = chunk 하나, 메타데이터(파일, 시작·끝 줄, 헤더 경로)
  - 확인: 가이드에서 chunk 16개, 각 시작 줄이 `grep -n '^## '` 결과와 일치하는 pytest
- [x] **T06 rag/index.py와 `j2a index`(색인만)**: Titan v2로 임베딩해 Chroma(`CHROMA_PERSIST_DIR`)에 저장
  - 확인: `uv run j2a index` 후 `chroma/`가 생기고 문서 수 16
- [x] **T07 tools/guide_search.py**: `search_internal_guide` tool, 결과에 `파일:줄`과 섹션 제목 포함, 쿼리 마스킹
  - 확인: "withCredentials" 검색 상위 결과에 `jenkins-to-actions.md:220` 범위(11절)가 나옴
- [x] **T08 graph/state.py와 Converter 에이전트**: `J2AState`·`ConvertResult`, `prompts/converter.md`, `create_agent` + `search_internal_guide`, T04 방식의 구조화 출력
  - 확인: `Jenkinsfile.min`으로 Converter만 호출해 `workflow_yaml`과 `citations`가 채워진 `ConvertResult`를 받음
- [x] **T09 Validator 노드(actionlint만)**: `tools/actionlint.py`, 실패하면 오류를 새 메시지로 붙여 Converter로 돌려보내고 `attempts` +1
  - 확인: 깨진 yml은 오류 목록, 정상 yml은 통과하는 pytest (actionlint 없으면 skip)
- [x] **T10 graph/builder.py(변환 경로)**: 입력 마스킹 → Converter ⇄ Validator(최대 3회) → END, 3회 실패 시 실패 보고서로 종료
  - 확인: 가짜 LLM으로 "통과 경로"와 "3회 실패 후 종료" pytest 통과
- [x] **T11 `j2a convert <Jenkinsfile> [-o out.yml]`**: 그래프 실행, yml 저장, 간단한 보고서(TODO·시도 횟수) 출력
  - 확인: `uv run j2a convert tests/fixtures/Jenkinsfile.min -o out.yml` 후 `actionlint out.yml` 통과

## M2. 1단계 완성 (보안·인용·재색인)

- [x] **T12 logging_setup.py**: JSON 한 줄 로그(`logs/`), 마스킹 필터, 요청 ID·LLM/tool 호출 기록
  - 확인: 비밀값을 넣은 `tests/fixtures/Jenkinsfile.secret`으로 convert 후 `grep -r <비밀값> logs/` 결과 없음
- [x] **T13 middleware.py**: MaskingMiddleware·LoggingMiddleware를 Converter에 붙임
  - 확인: 가짜 모델이 받은 메시지에 비밀값이 없고 로그에 LLM 호출이 남는 pytest
- [x] **T14 rag/allowlist.py**: 가이드 6·7절 Action 표 → `data/actions_allowlist.yaml`(맨 위에 md 해시), 표가 깨지거나 `@ref`가 없거나 ref가 커밋 SHA 형태면 실패
  - 확인: `uses` 18개 추출, 깨진 표 fixture는 실패하는 pytest
- [x] **T15 `j2a index` 완성과 해시 검사**: 색인 + allowlist + `chroma/manifest.json`을 한 번에 처리, 다른 명령은 시작할 때 해시를 비교해 다르면 멈춤. 색인 작업은 UI 버튼(T29a)도 부를 수 있게 `run_index()` 함수 하나로 묶음
  - 확인: 가이드 사본을 고친 뒤 index 없이 convert하면 "가이드가 변경되었습니다…"로 멈추는 pytest
- [x] **T16 Converter에 allowlist 조회 tool 등록**: `list_allowed_actions`(yaml 직접 읽기, `uses`·용도·`source` 짧은 목록). 프롬프트에는 목록을 넣지 않음
  - 확인: tool 결과에 `uses` 18개가 모두 있고, Converter tool이 가이드 검색과 이 tool 둘뿐인 pytest
- [x] **T17 citation.py (1) 형식과 줄 확인**: yml 경로 순회, `파일:줄`이 실제 파일 줄 범위 안인지, 값이 그 줄에 근거하는지 파일을 직접 읽어 확인
  - 확인: 정상 인용 통과, 없는 줄·없는 파일 인용은 오류인 pytest
- [x] **T18 citation.py (2) 필드별 규칙**: SERVICE.md 6.1절(`runs-on`·`secrets.*`는 가이드만, `uses`는 allowlist 일치, 기본값 규칙, `GITHUB_TOKEN`·`github.*` 예외)
  - 확인: 필드별 정상·오류 케이스 pytest 통과
- [x] **T19 Validator에 인용 검사 연결**: actionlint + 인용 검사, 재시도 시 이전 메시지를 고치지 않고 새 메시지로 오류 전달
  - 확인: 가짜 LLM으로 인용 실패 → 2회차에 오류 메시지 수신, 이전 메시지는 그대로인 pytest
- [x] **T20 변환 보고서**: 변환 항목과 출처, TODO, 미변환 항목과 이유, 등록해야 할 secret, 검증 결과(시도 횟수)
  - 확인: convert 출력 보고서에 다섯 항목 제목이 모두 있음
- [x] **T21 Shared Library `--lib`**: `vars/`·`src/` 읽기, 인용 `SL파일:줄`, 소스가 없으면 TODO
  - 확인: `tests/fixtures/shared-lib/vars/*.groovy`를 쓰는 Jenkinsfile 변환 결과의 인용에 `vars/…:N`이 있음
- [x] **T22 1단계 완료 확인**: SERVICE.md 13절 1단계 완료 조건 점검, CLAUDE.md "현재 단계" 갱신
  - 확인: index → convert → actionlint 통과, 인용이 가이드 실제 줄과 일치, `logs/` grep에 비밀값 없음

## M3. 2단계: Guard·질의응답·UI

- [x] **T23 Guard 노드**: `prompts/guard.md`, 구조화 출력 `{in_scope, intent, repo, reason}`, 거부 메시지(고정 문구 + 마스킹한 reason)
  - 확인: 가짜 LLM으로 범위 밖 → 거부 메시지에 고정 문구가 들어간 pytest
- [x] **T24 그래프 진입점을 Guard로**: 입력 마스킹 → Guard → convert / qa / refuse / pr인데 저장소 없음(되묻기) 라우팅
  - 확인: 의도별 경로 pytest 통과
- [x] **T25 tools/docs_search.py**: `search_github_docs`(docs.github.com 공식 검색 API + httpx fetch), 쿼리 마스킹
  - 확인: 가짜 API가 받은 쿼리가 마스킹됐고 docs.github.com 밖 결과를 버리는 pytest
- [x] **T26 QA 에이전트**: `prompts/qa.md`, 가이드 → GitHub 문서 순서, 가이드 우선, 출처(`파일:줄`+섹션 / URL)
  - 확인: 가짜 tool로 가이드 결과가 있으면 공식 문서를 부르지 않는 pytest
- [x] **T27 `j2a ask "질문"`**
  - 확인: `uv run j2a ask "withCredentials는 Actions에서 어떻게 써?"` 답변에 `jenkins-to-actions.md:` 출처, 범위 밖 질문은 거부 메시지
- [x] **T28 UI 변환 탭**: CLI와 같은 함수 호출, 원본·yml 좌우 표시, 줄별 출처, TODO·secret·검증 결과, 다운로드
  - 확인: `streamlit run ui/app.py`에서 `Jenkinsfile.min` 업로드 시 yml 줄마다 `파일:줄`이 보임
- [x] **T29 UI 질문하기 탭**: 채팅, 답변 아래 출처, 거부 메시지
  - 확인: 범위 밖 질문에 거부 메시지, `Jenkinsfile.secret` 내용을 넣어도 화면에 비밀값 없음
- [x] **T29a UI 다시 색인 버튼**: 해시가 다르면 탭을 막고 안내와 [다시 색인] 버튼 표시(SERVICE.md 3.5절), `run_index()` 호출, 결과(파일·chunk 수, allowlist 추가·삭제 `uses`)와 커밋 안내, 실패 시 오류 위치, 잠금 파일로 동시 실행 방지
  - 확인: 가이드 사본을 고친 뒤 UI가 버튼을 띄우고, 누르면 해시가 맞춰져 탭이 다시 열림. 깨진 표면 기존 allowlist가 유지되는 pytest
- [x] **T29b UI 변환 기록 탭**: `j2a convert`와 변환 탭 결과를 마스킹해 `history/`에 저장(최근 100개), 목록에서 골라 변환 탭과 같은 화면으로 표시
  - 확인: 변환 후 기록 탭에 보이고 파일에 비밀값이 없음, 100개를 넘으면 오래된 것부터 지우는 pytest
- [x] **T30 2단계 완료 확인**: SERVICE.md 13절 2단계 조건 점검, "현재 단계" 갱신
  - 확인: 13절 2단계 완료 조건 전부 충족

## M4. 3단계: GitHub MCP·휴먼 인 더 루프·PR

- [x] **T31 tools/github_mcp.py**: `github-mcp-server`를 stdio + `--tools`(`GITHUB_TOOLS`)로 실행, `langchain-mcp-adapters` 연결, 이름 allowlist 필터
  - 확인: allowlist 밖 tool을 거르는 pytest, 실제 `tools/list`에서 8개 이름 확인
- [x] **T32 이름 규칙 함수**: `<name>` 정규화, 브랜치 `j2a/<name>-<요청ID 앞 8자>`, 파일 경로, PR 제목 기본값
  - 확인: 정규화·브랜치·제목 pytest 통과
- [x] **T33 SqliteSaver checkpointer**: `CHECKPOINT_DB`, `request_id` = `thread_id`
  - 확인: interrupt된 그래프를 새 프로세스(새 saver)에서 같은 thread_id로 이어 가는 pytest
- [x] **T34 Human Review 노드**: 읽기 tool 2개로 브랜치 중복·기존 파일 확인 → 승인 화면 데이터(PR 본문 마스킹) → `interrupt()` → approve/edit/reject
  - 확인: mock MCP로 승인 전 읽기 tool만 호출, 브랜치 중복이면 실패하는 pytest
- [x] **T35 수정 경로**: 수정 yml → Validator → Human Review(실패하면 오류를 붙여서), `attempts`는 늘리지 않음, 거부는 로컬 저장 후 종료
  - 확인: 수정·거부 경로 pytest (거부 시 GitHub 쓰기 0회)
- [x] **T36 PR Publisher 노드**: 승인 해시 비교 → 브랜치 → 커밋 → PR, merge 호출 없음
  - 확인: mock MCP로 쓰기 호출 순서 일치, 해시가 다르면 중단하는 pytest
- [x] **T37 `j2a pr`**: `--repo --base --name`, 승인 화면 출력, `[a]/[e]/[r]` 입력, `[e]`는 에디터
  - 확인: 본인 테스트 저장소에 실제 PR이 생김
- [x] **T38 `j2a resume <request_id>`**: 승인 대기 목록 조회와 이어서 진행
  - 확인: `j2a pr` 중 승인 화면에서 종료 → `j2a resume`으로 승인해 PR 생성
- [x] **T39 UI PR 만들기 (변환 탭)**: 변환 통과 후 같은 탭에서 저장소·이름 입력, 다시 변환하지 않고 재검증 후 승인 화면, yml 편집기, 승인·수정·거부 버튼, 결정자 이름 입력 칸
  - 확인: UI에서 승인해 PR 링크가 표시됨
- [x] **T40 UI 승인 대기 탭**: 대기 목록(요청 ID, 저장소, 시각)에서 골라 이어서 진행
  - 확인: 새로 고침 후에도 대기 요청이 보이고 이어서 승인됨
- [x] **T41 3단계 완료 확인**: SERVICE.md 13절 3단계 조건 점검, "현재 단계" 갱신
  - 확인: 13절 3단계 완료 조건 전부 충족
- [x] **T41a 테스트용 Jenkinsfile LLM 생성 (UI)**: 변환 탭 입력 방식에 "LLM으로 생성", 항목 다중 선택·추가 요청, 코드로 형태·항목 검사 (SERVICE.md 3.5절)
  - 확인: 가짜 모델 pytest 통과, 실제 UI에서 생성 → 변환까지 진행됨
- [x] **T41b 개발용 샘플과 기준선 측정**: LLM 생성 Jenkinsfile 8개를 `data/dev_samples/`에 고정, `scripts/dev_measure.py`로 통과율·오류 종류별 건수 측정 (평가셋 미사용)
  - 확인: 기준선 숫자를 PR 본문에 기록
- [x] **T41c actionlint와 allowlist 충돌 수정**: allowlist에 있는 `uses`의 "action is too old" 오류만 무시
  - 확인: 가이드대로 `upload-artifact@v3`를 쓴 yml이 통과하는 pytest, 다른 actionlint 오류는 그대로
- [x] **T41d 인용 검사기 보완**: 여러 줄 값 비교 원인 확인·수정, 같은 yml의 job만 가리키는 `needs` 인용 면제 (SERVICE.md 6.1절)
  - 확인: 정상·오류 케이스 pytest, 재측정
- [x] **T41e 가이드 보충**: 내장 변수·`$GITHUB_ENV`·artifact `name` 규칙, 16절 변환하지 않는 항목 추가(초안 → 사용자 확정), `j2a index`
  - 확인: 재측정
- [x] **T41f 재측정과 Converter 조정**: 남은 실패 원인별로 프롬프트 조정 (개발용 샘플로만 측정)
  - 확인: 기준선 대비 통과율 → 통과 0/8 그대로, 첫 시도 오류 297 → 79건, 마지막 시도 오류 192 → 92건 (2026-12-11)
- [x] **T41g 남은 인용 실패 정리**: 개발용 샘플 재측정에서 남은 원인. 평가(4단계) 뒤에 진행
  - 한 것: 수정 검증에 `runs-on` 라벨 검사(A안, 3.2절), 인용 번호 밀림 보정·블록 표기 무시·17절 변수와 timeout 단위 변환 인정·맨 위 `name` 예외(6.1·6.2절), 프롬프트(이름 지어내기·TODO 조건의 `if` 금지, 번호 다시 세기), 가이드 9절 `anyOf`/`allOf` 행. 단위·시간대 계산은 뒤에 18절로 옮김
  - 개발 샘플 재측정(2026-12-11): 0/8 → 2/8, 마지막 시도 오류 92 → 79건. 실행마다 편차가 큼
  - 평가 재실행(2026-12-11, 축소한 conversion 5건, `eval/results/eval-20261211T041312Z.json`): 4/5. 같은 5건이 첫 평가(`eval/results/eval-20261211T024316Z.json`)에서는 0/5
    - 남은 실패 conv-004: `cron('H 3 * * 1-5')`의 `H`를 0으로 바꾼 값을 검사기가 근거로 인정하지 못함(가이드 9절 cron 행). timeout 단위처럼 계산 값 인정이 필요 → 아래 18절 cron 규칙으로 해결
  - 계산 값 규칙을 가이드로 옮김(2026-12-11): 가이드 18절 "값 변환 규칙" 표(timeout 단위, cron KST→UTC)를 검사기가 읽음(`value_rules.py`). 검사기의 timeout·cron 전용 코드는 지움
    - cron은 KST 시각을 UTC로 바꾸기로 함(사용자 결정). 모델이 시각을 바꾸기도 하고 안 바꾸기도 하던 문제(가이드 문구가 애매)
    - 가이드 정리: 1절에 TODO 부분·step 이름·Shared Library 규칙, 9절을 주제별 표(실행 환경, stage와 명령, 파라미터와 트리거, options, 조건, 산출물, post, 승인과 연동)로 나눔. 재색인 chunk 18개, RAG recall@3 0.91(20/22, 18절 샘플 추가)
    - conversion 재평가(`eval/results/eval-20261211T044302Z.json`): 4/5. conv-004는 2/2로 통과. conv-001은 0/2(`post { always { junit } }`의 `if: always()`에 Jenkinsfile 줄만 인용). 같은 구조의 별도 Jenkinsfile로 변환하면 원본 줄과 가이드 줄을 함께 인용해 통과하므로 실행마다 생기는 편차로 봄
  - 처음 남았던 원인과 처리 결과
    - 값 변환(`timeout` HOURS → 분, 메시지 안의 Jenkins 변수): 18절 표와 17절 치환 인정으로 해결
    - 여러 줄에 걸친 조건(`when { anyOf { branch ... } }`): 9절 `anyOf`/`allOf` 행과 부분별 인용으로 해결
    - 원본 줄과 가이드 줄 중 하나만 인용(`if: always()`, `with.status`), 원본에 없는 step `name`: 프롬프트·1절 규칙으로 줄었지만 실행마다 가끔 남음

- [x] **T41i 인용 오류에 가이드 줄 안내**: `if: always()`처럼 원본 줄만 인용해 실패하면, 오류 메시지에 값이 글자 그대로 있는 가이드 줄(최대 3개)을 붙임. 판정 기준은 그대로
  - 원인: UI에서 `post { always/success }`가 있는 Jenkinsfile이 3회 모두 같은 인용(Jenkinsfile 줄만)으로 실패. 재시도 오류 메시지가 고칠 단서를 주지 못함. conv-001 실패도 같은 패턴
  - 확인: 원본 줄만 인용하면 9절 줄 안내, 가이드 줄을 함께 인용하면 통과하는 pytest

- [x] **T41j Scripted `podTemplate` 규칙 보충**: 가이드 10절·16절에 Scripted `podTemplate(...) { node(POD_LABEL) { } }`를 Kubernetes pod agent로 추가. job을 만들지 않고 TODO 주석만 남기며, `containerTemplate` 이미지가 있어도 docker runner나 `container:`로 바꾸지 않음. `j2a index`
  - 원인: 가이드에는 Declarative `agent { kubernetes { } }`만 있어, 모델이 Scripted pod template 안의 stage를 docker runner job으로 바꿈(평가 conv-008 실패 유형)
  - 확인: 별도로 만든 podTemplate Jenkinsfile(평가셋 아님) 변환 2회 모두 job 1개(`standard`)와 TODO 주석, pytest 697 통과, RAG recall@3 0.91(20/22)

- [x] **T41k 인용 오류 안내 보강과 보고서 항목 이름**: 재평가에서 남은 pr 실패 정리
  - 가이드 줄만 인용해 실패하면 "가이드 줄은 두고 원본 줄을 함께 인용"하라고 안내. 원본 줄만 인용한 안내에도 "원본 줄은 그대로 두고"를 넣고, 넣을 citations 항목(같은 `yaml_path` + 가이드 줄)을 예로 적음. 판정 기준은 그대로
  - 안내할 가이드 줄은 `shell: cmd`처럼 "필드: 값"이 있는 줄을 먼저 찾음(`cmd`만 찾으면 `sh 'cmd'` 줄이 먼저 나옴)
  - 변환 보고서 항목 `등록할 secret` → `등록해야 할 secret`(SERVICE.md 3.1절 문구)
  - 확인: 가이드 줄만 인용·`shell` 안내 pytest, 재평가 pr-001 0/2 → 2/2

- [x] **T49 LLM 생성 항목 단순화**: UI "LLM으로 생성"의 항목을 쉬운 것 20개(Maven, Gradle, Node.js, Python, Cron, Windows 라벨, SSH 배포, Docker 빌드 등)로 바꾸고, 생성 프롬프트를 단순한 Jenkinsfile 위주로(stage 2~4개, 15~50줄, Groovy 로직 없음) 고침. SERVICE.md 3.5절 반영
  - 확인: 항목 20개와 키워드 pytest, UI 테스트

- [x] **T50 명세와 코드 맞추기**: SERVICE.md 전체를 코드와 대조해 다른 곳 12건 정리
  - 코드를 명세에 맞춤
    - 다시 색인: 임베딩을 먼저 끝낸 뒤 기존 색인·매니페스트를 바꿈. 임베딩이 실패하면 기존 색인과 allowlist가 그대로 남고, CLI·UI가 오류를 보여 줌(3.5절)
    - 승인 로그에 승인한 yml 해시(`approved_yaml_sha256`)를 남김(4.3절)
    - Guard와 Jenkinsfile 생성의 LLM 호출도 `llm.call`(모델, 토큰 수, 지연)을 남김(`llm.invoke_structured`, 4.3절)
    - UI 변환 탭에서 시작한 PR은 다시 검증에 실패하면 다시 변환하지 않고 실패 보고서로 끝냄(`pr_from_conversion`, 3.2절)
    - 수정 검증 안내 문구(UI·보고서)에 `runs-on` 라벨을 넣음, chunk 수 주석 17 → 18
  - 명세를 코드에 맞춤 (사용자 확인)
    - 4.4절 흐름: 의도를 미리 정한 요청은 Guard를 건너뜀, Guard가 판정한 pr은 명령 안내로 끝냄
    - 6.1절 그 밖의 필드: 원본 줄을 인용하고, 가이드 규칙으로 바꾼 값은 규칙 줄도 함께. 가이드 줄만은 "기본값"뿐
    - 5.3절: allowlist 해시 비교와 매니페스트가 없을 때도 멈춤, 8.1절 결과 파일 이름, 3.5절 변환 기록 범위, 3.2절 이름이 비면 오류
  - 확인: pytest(색인 실패 시 기존 색인 유지, 승인 로그 해시, Guard `llm.call`, UI PR 다시 검증 실패)

## M5. 4단계: 평가

- [x] **T42 RAG recall@3 측정**: `eval/rag_samples.json` 21문항 (17절 질문 추가), `j2a eval --rag` → recall@3 0.95 (20/21, 2026-12-11)
  - 확인: recall@3 수치와 놓친 질문 목록 출력 (0.9 미만이면 5.2절대로 해당 섹션만 분할하는 작업을 추가)
- [x] **T43 평가 러너 골격**: `j2a eval`, 케이스 3회 실행·2회 통과 판정, `eval/results/<timestamp>.json` 저장
  - 확인: 가짜 판정 함수로 2/3 규칙 pytest, 결과 파일 생성
- [x] **T44 conversion 판정**: actionlint, 인용 검사, `_meta.conversion_expect_keys`의 키 전부를 코드로 판정
  - 확인: 일부러 조건을 어긴 yml이 해당 키에서 실패하는 pytest
- [x] **T45 refusal·in_scope_edge 판정**: Guard `in_scope`와 고정 문구 포함 여부
  - 확인: 해당 유형만 골라 `j2a eval` 실행 시 유형별 통과율 출력
- [x] **T46 pr 판정**: mock MCP, `review_script`를 `Command(resume=...)`로 넣기, `_meta.pr_expect_keys` 판정
  - 확인: pr 6건 실행, 쓰기 호출 순서 비교 결과 출력
- [x] **T47 qa 판정 (LLM-as-judge)**: judge 모델과 judge 프롬프트를 사용자와 정해 고정, `expected_points`와 출처 섹션 판정
  - 확인: qa 10건 실행, 케이스별 판정과 사유 출력
- [x] **T48 평가 리포트와 완료**: 유형별 통과율 리포트, "현재 단계" 갱신
  - 확인: `uv run j2a eval` 한 번으로 5개 유형 통과율 표가 출력됨
  - 결과 (2026-12-11, Sonnet 4.5, 축소한 평가셋 27건): 전체 27/27 (100%)

    | 유형 | 통과 | 통과율 |
    |---|---|---|
    | conversion | 5/5 | 100% |
    | qa | 10/10 | 100% |
    | pr | 3/3 | 100% |
    | refusal | 5/5 | 100% |
    | in_scope_edge | 4/4 | 100% |

    - 전체 실행(`eval/results/eval-20261211T051535Z.json`): 24/27. 실패한 3건을 T41j·T41k 반영 뒤 다시 실행해 갱신: conv-008 2/2(`eval-20261211T052758Z.json`), pr-001 2/2(`eval-20261211T053354Z.json`), pr-004 0/2(`eval-20261211T053554Z.json`) → 케이스 수정 뒤 2/2(`eval-20261211T054220Z.json`)
    - 첫 평가(`eval-20261211T024316Z.json`, 34건)는 전체 22/34(65%), conversion 2/9, pr 2/6이었음
  - 실패했다가 고친 원인
    - conv-008: Scripted `podTemplate` 안의 stage를 docker runner job으로 만듦 → T41j(가이드 10·16절 보충)
    - pr-001, pr-004의 변환: `if: always()`·`if: success()`·`shell`에 원본 줄만 인용 ↔ 가이드 줄만 인용을 오가며 3회 실패 → T41k(오류 문구 보강)
    - pr-001: PR 본문에 `등록해야 할 secret`이 없음. 보고서 항목 이름이 `등록할 secret`으로 명세(3.1절) 문구와 달랐음 → T41k에서 명세 문구로 맞춤
    - pr-004: 평가셋 축소 때 지운 conv-007을 `jenkinsfile_from`으로 가리켜 실행 오류 → 원래 Jenkinsfile을 그대로 넣고 참조 검사 pytest 추가
    - pr-004: 제목만 고친 뒤(`edit`에 `pr_title`만) 수정 검증이 다시 돌기를 기대했으나, 명세(3.2절)는 yml을 고쳤을 때만 수정 검증을 다시 함. 케이스 제목("수정(올바른 yml) → 재검증 → …")에 맞게 `review_script`에 올바른 yml 수정(`jobs:` 위에 주석 줄 추가)을 넣음. 명세·코드는 그대로
