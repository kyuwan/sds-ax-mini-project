# Jenkins → GitHub Actions 전환 Agent

Jenkinsfile을 GitHub Actions 워크플로로 변환하고, 사람의 승인을 받아 PR까지 만들어 주는 Agent입니다. 전환 관련 질문에도 답합니다.

- 서비스 명세: [SERVICE.md](SERVICE.md)
- 개발 규칙과 코드 구조: [CLAUDE.md](CLAUDE.md)

> 현재 상태: 명세와 데이터만 있고, 코드는 아직 구현 전입니다.

## 준비

- [ ] AWS 계정: Bedrock 모델 접근 권한(Sonnet 5.5 global 프로필, Titan v2)과 리전 확인
- [x] Python 3.14 venv: `uv venv --python 3.14` (`.venv`, 3.14.8)
- [x] 의존성 설치: `uv sync` (목록은 `pyproject.toml`)
- [ ] `github-mcp-server`와 actionlint 바이너리 다운로드, 최소 권한 GitHub 토큰 발급
- [ ] Tavily API 키 발급
- [x] `.env.example`과 `.gitignore` 작성
- [ ] `.env.example`을 `.env`로 복사해 값 채우기
- [ ] PR 테스트용 본인 소유 저장소 1개 준비
- [x] 사내 전환 가이드 md 작성 (`data/guide/jenkins-to-actions.md`, 데모용 가상 데이터)
- [x] `eval/eval_set.json` 작성 (34건)
- [x] `eval/rag_samples.json` 작성 (20문항)
- [ ] 공개 저장소를 fork한 conversion 케이스 추가 (`run_check` 포함)

## 사용 (구현 예정)

```bash
j2a index                                        # 가이드 색인 + allowlist 생성
j2a convert Jenkinsfile [--lib ./shared-lib] -o ci.yml  # 변환 → ci.yml + ci.report.md (SL 소스는 선택)
j2a pr Jenkinsfile --repo owner/repo [--base main] [--name ci]  # 변환 → 승인 → PR
j2a resume <request_id>                          # 승인 대기 요청 이어서 진행
j2a ask "withCredentials는 Actions에서 어떻게 써?"
j2a eval                                         # 평가
streamlit run ui/app.py                          # 웹 UI
```
