# Jenkins → GitHub Actions 전환 Agent

Jenkinsfile을 GitHub Actions 워크플로로 변환하고, 사람의 승인을 받아 PR까지 만들어 주는 Agent입니다. 전환 관련 질문에도 답합니다.

- 서비스 명세: [SERVICE.md](SERVICE.md)
- 개발 규칙과 코드 구조: [CLAUDE.md](CLAUDE.md)
- 사내 전환 가이드(변환 규칙의 근거): [data/guide/jenkins-to-actions.md](data/guide/jenkins-to-actions.md)

> 현재 상태: 4단계(평가)까지 구현했습니다.
> - 첫 평가(34건)는 22/34(65%)였습니다(TASKS.md T48).
> - 평가 세트를 27건으로 줄이고 개선한 뒤, conversion 재평가는 4/5입니다. RAG recall@3은 0.91(20/22)입니다(TASKS.md T41g).

## 설치

1. **Python 환경**: Python 3.14와 [uv](https://docs.astral.sh/uv/)를 준비합니다.

   ```bash
   uv venv --python 3.14
   uv sync
   ```

2. **외부 바이너리**: 다음 두 개를 받아 `bin/`에 둡니다.
   - [github-mcp-server](https://github.com/github/github-mcp-server/releases) v2.3.0
   - [actionlint](https://github.com/rhysd/actionlint/releases)
3. **설정 파일**: `.env.example`을 `.env`로 복사하고 값을 채웁니다. `.env`는 커밋하지 않습니다.
   - AWS 인증과 리전: Bedrock에서 Sonnet 4.5(US 교차 리전 프로필)와 Titan v2 임베딩을 쓸 수 있어야 합니다.
   - GitHub 토큰: 최소 권한으로 발급합니다(contents·pull requests·workflows write, actions read).
   - 바이너리 경로(`GITHUB_MCP_SERVER_PATH`, `ACTIONLINT_PATH`)를 적습니다.
4. **설치 확인**
   - `uv run python scripts/check_github_tools.py`: MCP 서버에 등록된 tool이 allowlist 8개와 같으면 통과입니다.
   - `uv run j2a index`: 가이드를 색인합니다. 처음 한 번, 그리고 가이드를 고칠 때마다 실행합니다.

## 빠른 시작

```bash
uv run j2a index                              # 가이드 색인
uv run j2a convert Jenkinsfile -o ci.yml      # 변환 → ci.yml, ci.report.md
uv run streamlit run ui/app.py                # 웹 UI → http://localhost:8501
```

## CLI 명령

명령은 모두 `uv run j2a …`로 실행합니다.

| 명령 | 하는 일 |
|---|---|
| `j2a index` | 가이드를 색인하고 Action allowlist(`data/actions_allowlist.yaml`)를 만듭니다. |
| `j2a convert JENKINSFILE [-o 경로] [--lib 디렉터리]` | Jenkinsfile을 워크플로 yml로 변환합니다. |
| `j2a pr JENKINSFILE --repo owner/repo [옵션]` | 변환한 뒤 승인을 받아 PR을 만듭니다. |
| `j2a resume [요청 ID] [--reviewer 이름] [-o 경로]` | 승인 대기 중인 요청을 이어서 처리합니다. |
| `j2a ask "질문"` | 전환 관련 질문에 가이드 출처와 함께 답합니다. |
| `j2a eval [--type 유형]... [--id 케이스]... [--runs 1~3]` | 평가 세트로 평가합니다. |
| `j2a eval --rag` | 가이드 검색 recall@3을 잽니다. |

가이드를 고친 뒤 `j2a index`를 다시 실행하지 않으면, 다른 명령은 시작할 때 멈추고 재색인하라고 안내합니다.

### convert: 변환

```bash
uv run j2a convert Jenkinsfile                          # yml은 화면(표준 출력), 보고서는 표준 오류로
uv run j2a convert Jenkinsfile -o ci.yml                # ci.yml과 ci.report.md 저장
uv run j2a convert Jenkinsfile --lib ./shared-lib -o ci.yml   # Shared Library 소스(vars/, src/)도 함께
```

- 가이드에 근거가 없는 부분은 `# TODO(j2a): ...` 주석으로 남기고, 보고서의 "미변환 항목"에 적습니다.
- 보고서에는 줄별 출처, TODO, 등록해야 할 secret, 검증 결과가 있습니다.
- 검증(actionlint, 인용 검사)을 3번 시도해도 통과하지 못하면 yml을 저장하지 않고 종료 코드 1로 끝납니다.

### pr: 승인을 받아 PR 만들기

```bash
uv run j2a pr Jenkinsfile --repo owner/repo
uv run j2a pr Jenkinsfile --repo owner/repo --base main --name build --reviewer hong -o build.yml
```

| 옵션 | 뜻 | 기본값 |
|---|---|---|
| `--repo` | PR을 만들 저장소 (`owner/repo`) | 필수 |
| `--base` | PR base 브랜치 | `main` |
| `--name` | 워크플로 이름(영문 소문자·숫자·`-`). 파일은 `.github/workflows/<name>.yml` | `ci` |
| `--lib` | Shared Library 디렉터리 | 없음 |
| `--reviewer` | 결정자 이름 | OS 사용자 이름 |
| `-o`, `--output` | yml 저장 경로. 보고서는 옆에 `<이름>.report.md`로 | 없음 |

- 변환이 검증을 통과하면 승인 화면(저장소, 브랜치, 파일, yml, PR 본문)을 보여 주고 `[a]승인 / [e]수정 / [r]거부`를 입력받습니다.
  - `[a]`: 승인한 yml 그대로 브랜치를 만들고 커밋한 뒤 PR을 엽니다.
  - `[e]`: yml·PR 본문을 에디터(`VISUAL`/`EDITOR`, 없으면 Windows는 notepad)로 고치거나 제목·이름을 바꿉니다. 고친 yml은 수정 검증(actionlint, `uses` allowlist, secret 이름, `runs-on` 라벨)을 다시 거칩니다.
  - `[r]`: 아무것도 쓰지 않고 끝냅니다.
- **승인 전에는 GitHub에 아무것도 쓰지 않습니다.** merge는 하지 않습니다.
- 승인 화면에서 Ctrl+C로 끝내면 승인 대기로 남고(`checkpoints/`), `j2a resume`이나 UI 승인 대기 탭에서 이어 갈 수 있습니다.

### resume: 승인 대기 이어 가기

```bash
uv run j2a resume                 # 승인 대기 목록(요청 ID, 저장소, 요청 시각, 브랜치)
uv run j2a resume 3f9a1c2e-...    # 그 요청의 승인 화면을 다시 띄움
```

### ask: 질문하기

```bash
uv run j2a ask "withCredentials는 Actions에서 어떻게 써?"
```

- 사내 가이드를 먼저 찾고, 부족하면 GitHub 공식 문서를 찾습니다. 답에는 출처(가이드 `파일:줄`이나 문서 URL)가 붙습니다.
- Jenkins·Actions 전환과 관계없는 질문은 거부합니다.

### eval: 평가

```bash
uv run j2a eval                                 # 전체 (27건, 오래 걸림)
uv run j2a eval --type conversion               # 유형별 (여러 번 줄 수 있음)
uv run j2a eval --id conv-001 --id pr-001       # 케이스별 (여러 번 줄 수 있음)
uv run j2a eval --type qa --runs 1              # 케이스당 1번만
uv run j2a eval --rag                           # 가이드 검색 recall@3 (기준 0.9, 다른 옵션은 무시)
```

- 평가 세트는 `eval/eval_set.json`(conversion 5, qa 10, pr 3, refusal 5, in_scope_edge 4)입니다.
- 케이스마다 최대 3번 실행해 2번 이상 통과하면 성공입니다. 결과가 정해지면 남은 실행은 건너뜁니다. 결과는 `eval/results/`에 저장합니다.
- 판정 방법
  - conversion·refusal·in_scope_edge·pr: 코드로 판정합니다.
  - qa의 `expected_points`: judge LLM(Sonnet 4.5, `prompts/qa_judge.md`)으로 판정합니다.
  - pr: 가짜 GitHub로 쓰기 호출을 기록합니다. 그래프는 실제로 승인 화면에서 멈추고, 케이스에 적힌 결정을 넣어 이어 갑니다.

## 웹 UI

```bash
uv run streamlit run ui/app.py    # http://localhost:8501
```

UI는 CLI와 같은 함수를 부릅니다. localhost에서만 열리고 사용 통계를 보내지 않습니다(`.streamlit/config.toml`).

| 탭 | 하는 일 |
|---|---|
| 변환 | Jenkinsfile을 붙여넣기·업로드하거나 **LLM으로 생성**해서 변환합니다. 원본과 yml을 나란히 보여 주고, yml 줄마다 출처를 표시합니다. 검증을 통과하면 아래의 **이 결과로 PR 만들기**에서 같은 승인 화면으로 PR을 만듭니다. |
| 질문하기 | `j2a ask`와 같습니다. |
| 승인 대기 | 승인을 기다리는 요청을 골라 이어서 승인·수정·거부합니다. 브라우저를 새로 고쳤거나 `j2a pr`을 도중에 끝낸 요청도 나옵니다. |
| 변환 기록 | 최근 변환 100개를 다시 봅니다. |

- **LLM으로 생성**은 변환을 시험할 테스트용 Jenkinsfile을 만드는 기능입니다. 항목(Java + Maven, Node.js, Cron 정기 실행, SSH 배포 등)을 고르면 단순한 Jenkinsfile을 만들어 편집 칸에 넣습니다.
- PR 만들기와 승인 대기 탭에서는 결정자 이름을 넣어야 승인·거부 버튼을 누를 수 있습니다. 덮어쓰기와 거부는 체크로 한 번 더 확인합니다.
- 가이드가 바뀌어 색인이 맞지 않으면 모든 탭을 막고 **[다시 색인]** 버튼을 띄웁니다.

## 가이드 고치기

1. `data/guide/jenkins-to-actions.md`를 고칩니다. H2(`##`) 섹션 하나가 검색 단위이므로, 섹션마다 따로 읽어도 이해되게 씁니다.
2. `uv run j2a index`(또는 UI의 [다시 색인])로 재색인합니다. `data/actions_allowlist.yaml`도 다시 만들어집니다. 이 파일은 직접 고치지 않습니다.
3. 고친 md와 `actions_allowlist.yaml`을 함께 커밋합니다.

- 변환 규칙은 9절(문법 매핑) 등 각 절의 표에 있습니다. 단위·시간대처럼 계산이 필요한 변환은 18절 "값 변환 규칙" 표에 줄을 더하면, 인용 검사기도 그 표를 읽어 판정합니다.

## 남은 일

- [ ] 공개 저장소를 fork한 conversion 케이스 추가 (`run_check`로 실제 실행 결과 비교)
