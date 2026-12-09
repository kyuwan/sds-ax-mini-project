# CLAUDE.md

Jenkins → GitHub Actions 전환 Agent 프로젝트입니다.
서비스 명세는 [SERVICE.md](SERVICE.md)에 있습니다. 명세와 코드가 다르면 명세를 따르고, 명세를 바꿀 때는 먼저 사용자에게 확인합니다.

## 개발 규칙

- **LLM 호출**
  - LLM은 `langchain_aws.ChatBedrockConverse`로만 호출합니다.
  - 모델 ID와 리전은 코드에 하드코딩하지 않고 `.env`에서 읽습니다.
- **비밀값 관리**
  - 비밀값은 `.env`에만 둡니다.
  - 다음 위치에는 실제 비밀값을 넣지 않습니다.
    - 코드, 테스트 fixture
    - 로그, 커밋
    - PR 본문
  - `.env`는 커밋하지 않습니다. 변수를 추가하면 `.env.example`도 함께 고칩니다.
- **마스킹**
  - LLM, tool, 로그로 나가는 모든 텍스트는 마스킹 미들웨어를 거칩니다.
  - 이 경로를 우회하는 코드를 만들지 않습니다.
- **GitHub MCP**
  - SERVICE.md 4.2절의 allowlist에 있는 tool만 등록합니다.
  - merge, 삭제, 설정 변경 tool은 추가하지 않습니다.
  - GitHub tool은 PR Publisher 노드에만 넘깁니다. LLM 서브 에이전트(Converter, QA)에는 넘기지 않습니다.
  - PR을 만들기 전에는 반드시 Human Review 노드(`interrupt()`)에서 사람의 승인을 받습니다.
    - 승인을 건너뛰는 옵션(`--yes`, 자동 승인 등)은 만들지 않습니다.
    - 테스트 코드에서도 이 승인 단계를 우회하는 경로를 만들지 않습니다.
- **그래프 구조**
  - LangGraph `StateGraph`로 만들고, 슈퍼바이저는 라우터형(Guard 노드)으로 둡니다.
  - 순서가 정해진 작업(검증, PR 생성)은 LLM 에이전트가 아니라 코드 노드로 구현합니다.
  - 자세한 구성은 SERVICE.md 4.4절을 따릅니다.
- **변환**
  - 사내 가이드 md에 근거가 없는 매핑은 만들지 않습니다. 근거가 없으면 TODO로 남깁니다.
  - 출처 인용 규칙은 SERVICE.md 6절을 따릅니다.
- **평가**
  - `eval_set.json`은 평가에만 씁니다. 프롬프트 튜닝이나 RAG 튜닝에는 쓰지 않습니다.
- **재색인**
  - 사내 가이드 md를 바꾸면 `j2a index`를 실행합니다.
  - `j2a index`는 Chroma 색인, allowlist 생성, 해시 기록을 함께 합니다.
  - `data/actions_allowlist.yaml`은 직접 고치지 않습니다. 원본은 가이드 md입니다.

## 개발 환경

- **Python**
  - Python 3.14 venv를 씁니다. `uv venv --python 3.14`로 만듭니다.
  - 의존성은 `pyproject.toml`로 관리합니다.
- **코드 위치**: 코드는 `src/j2a/`에 두고, 웹 UI는 `ui/app.py`에 둡니다. 전체 구조는 SERVICE.md 13절에 있습니다.
- **명령**: 아직 구현 전입니다.
  - `j2a index`, `j2a convert`, `j2a ask`, `j2a pr`, `j2a resume`, `j2a eval`
  - 웹 UI는 `streamlit run ui/app.py`로 실행합니다.
- **UI 구현 원칙**
  - UI는 CLI와 같은 함수를 호출합니다.
  - 변환과 질의응답 로직을 UI 쪽에 따로 만들지 않습니다.
