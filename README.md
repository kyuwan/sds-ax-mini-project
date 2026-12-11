# Jenkins → GitHub Actions 전환 Agent

Jenkinsfile을 GitHub Actions 워크플로로 변환하고, 사람의 승인을 받아 PR까지 만들어 주는 Agent입니다. 전환 관련 질문에도 답합니다.

- 서비스 명세: [SERVICE.md](SERVICE.md)
- 개발 규칙과 코드 구조: [CLAUDE.md](CLAUDE.md)

> 현재 상태: 4단계(평가)까지 구현했습니다. 첫 평가 결과는 전체 22/34(65%), RAG recall@3 0.95입니다(TASKS.md T48).

## 준비

- [ ] AWS 계정: Bedrock 모델 접근 권한(Sonnet 4.5 US 교차 리전 프로필, Titan v2)과 리전 확인
- [x] Python 3.14 venv: `uv venv --python 3.14` (`.venv`, 3.14.8)
- [x] 의존성 설치: `uv sync` (목록은 `pyproject.toml`)
- [ ] `github-mcp-server`(v2.3.0)와 actionlint 바이너리 다운로드, 최소 권한 GitHub 토큰 발급
  - 서버에 등록된 GitHub tool 확인: `uv run python scripts/check_github_tools.py` (allowlist 8개와 같으면 통과)
- [x] `.env.example`과 `.gitignore` 작성
- [ ] `.env.example`을 `.env`로 복사해 값 채우기
- [ ] PR 테스트용 본인 소유 저장소 1개 준비
- [x] 사내 전환 가이드 md 작성 (`data/guide/jenkins-to-actions.md`, 데모용 가상 데이터)
- [x] `eval/eval_set.json` 작성 (34건 → 27건으로 축소)
- [x] `eval/rag_samples.json` 작성 (21문항)
- [ ] 공개 저장소를 fork한 conversion 케이스 추가 (`run_check` 포함)

## 사용

```bash
j2a index                                        # 가이드 색인 + allowlist 생성
j2a convert Jenkinsfile [--lib ./shared-lib] -o ci.yml  # 변환 → ci.yml + ci.report.md (SL 소스는 선택)
j2a pr Jenkinsfile --repo owner/repo [--base main] [--name ci] [-o ci.yml]  # 변환 → 승인 → PR
j2a resume [request_id]                          # 승인 대기 목록, ID를 주면 이어서 진행
j2a ask "withCredentials는 Actions에서 어떻게 써?"
j2a eval [--type qa] [--id pr-001] [--runs 1]    # eval_set.json 평가 → 유형별 통과율 표
j2a eval --rag                                   # 가이드 검색 recall@3 (eval/rag_samples.json)
uv run streamlit run ui/app.py                   # 웹 UI → http://localhost:8501
```

- 명령은 `uv run j2a …`처럼 `uv run`으로 실행합니다.
- 웹 UI는 변환·질문하기·승인 대기·변환 기록 탭이 있고, CLI와 같은 함수를 부릅니다. 가이드가 바뀌어 색인이 맞지 않으면 탭을 막고 [다시 색인] 버튼을 띄웁니다.
- UI 설정(`.streamlit/config.toml`)은 localhost에서만 열고 사용 통계를 보내지 않습니다.
- `j2a pr`은 승인 화면(저장소·브랜치·파일·yml·PR 본문)을 보여 주고 `[a]승인 / [e]수정 / [r]거부`를 입력받습니다. 승인 전에는 GitHub에 쓰지 않습니다.
  - `[e]`는 yml·PR 본문을 에디터(`VISUAL`/`EDITOR`, 없으면 Windows는 notepad)로 열거나 제목·이름을 고칩니다. 고친 yml은 수정 검증을 다시 거칩니다.
  - 결정자 이름은 `--reviewer`(기본: OS 사용자 이름)입니다. 결과는 `history/`에 남고, `-o`를 주면 그 경로에도 yml과 보고서를 씁니다.
  - 승인 화면에서 끝내면(Ctrl+C) 승인 대기로 남습니다(`checkpoints/`).
- UI 변환 탭에서 변환이 검증을 통과하면 결과 아래에 **이 결과로 PR 만들기** 영역이 나옵니다. 결정자 이름, 저장소·base·이름을 넣고 누르면 다시 변환하지 않고 결과를 다시 검증한 뒤 같은 승인 화면을 보여 줍니다. yml·PR 제목·본문·이름은 편집 칸에서 고쳐 [수정 반영]하고, [승인하고 PR 만들기]·[거부]는 결정자 이름이 있어야 누를 수 있습니다(덮어쓰기와 거부는 체크로 한 번 더 확인).
- `j2a resume`은 승인 대기 목록(요청 ID, 저장소, 요청 시각, 브랜치)을 보여 줍니다. `j2a resume <요청 ID>`는 같은 승인 화면을 다시 띄우고 `j2a pr`과 같이 결정을 받습니다(`--reviewer`, `-o`도 같음).
- `j2a eval`은 케이스마다 최대 3번 실행해 2번 이상 통과하면 성공으로 셉니다(결과가 정해지면 남은 실행은 건너뜀). 결과는 `eval/results/`에 저장합니다.
  - conversion·refusal·in_scope_edge·pr은 코드로, qa의 `expected_points`는 judge LLM(Sonnet 4.5, `prompts/qa_judge.md`)으로 판정합니다.
  - pr 케이스는 가짜 GitHub(`FakeGitHub`)로 쓰기 호출을 기록합니다. 그래프는 실제로 승인 화면에서 멈추고, 케이스의 `review_script` 결정을 하나씩 넣어 이어 갑니다.
  - 전체 실행은 변환이 많아 1시간 넘게 걸립니다. 개발 중에는 `--type`, `--id`, `--runs 1`로 일부만 돌립니다.
- UI **승인 대기** 탭은 같은 승인 대기 목록에서 요청을 골라 같은 승인 화면으로 이어 갑니다. 브라우저를 새로 고치거나 `j2a pr`을 도중에 끝낸 요청도 여기 나옵니다. 다른 화면이나 CLI에서 이미 처리한 요청에는 결정을 넣지 않고 안내만 띄웁니다.
