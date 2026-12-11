"""개발용 샘플 Jenkinsfile을 만든다 (T41b). 실행: uv run python scripts/make_dev_samples.py

- UI "LLM으로 생성"과 같은 `generate_jenkinsfile`을 부른다(실제 Bedrock 호출).
- 결과는 `data/dev_samples/<id>.Jenkinsfile`로, 조합은 `manifest.json`으로 저장한다.
  LLM 결과는 매번 달라지므로 한 번 만든 뒤에는 고정해 두고 다시 만들지 않는다.
- 이미 있는 파일은 건너뛴다(`--force`로 다시 만든다). 평가셋(`eval_set.json`)은 보지 않는다.
"""

import argparse
import json
from pathlib import Path

from j2a.config import load_settings
from j2a.logging_setup import setup_logging
from j2a.sample_gen import GenerationError, generate_jenkinsfile

SAMPLE_DIR = Path("data/dev_samples")

# 10개 항목을 모두 한 번 이상 쓰고, 작은 것부터 큰 것까지 섞는다.
COMBOS: list[dict] = [
    {
        "id": "01-maven-artifact",
        "features": ["build_cache", "artifact"],
        "request": "Maven, stage 3개",
    },
    {
        "id": "02-credentials-docker",
        "features": ["credentials", "docker"],
        "request": "Docker 이미지를 빌드해 사내 레지스트리에 push",
    },
    {
        "id": "03-node-parallel-post",
        "features": ["build_cache", "parallel_matrix", "post"],
        "request": "Node 프로젝트, lint와 test를 parallel로",
    },
    {
        "id": "04-gradle-when-timeout",
        "features": ["build_cache", "when_branch", "timeout_retry"],
        "request": "Gradle, main과 release/* 브랜치 조건",
    },
    {
        "id": "05-unmapped-approval",
        "features": ["credentials", "unmapped"],
        "request": "배포 전에 input으로 승인받기",
    },
    {
        "id": "06-shared-lib-post",
        "features": ["shared_lib", "post"],
        "request": "Shared Library의 deployApp()로 배포",
    },
    {
        "id": "07-matrix-artifact-when",
        "features": ["parallel_matrix", "when_branch", "artifact", "post"],
        "request": "JDK 17·21 matrix 테스트",
    },
    {
        "id": "08-large-mixed",
        "features": [
            "build_cache",
            "credentials",
            "parallel_matrix",
            "when_branch",
            "post",
            "artifact",
            "docker",
            "timeout_retry",
        ],
        "request": "stage 6개 정도의 큰 파이프라인",
    },
]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--force", action="store_true", help="이미 있는 샘플도 다시 만든다")
    args = parser.parse_args()
    setup_logging(load_settings())
    SAMPLE_DIR.mkdir(parents=True, exist_ok=True)
    manifest = []
    for combo in COMBOS:
        path = SAMPLE_DIR / f"{combo['id']}.Jenkinsfile"
        entry = {**combo, "file": path.name}
        manifest.append(entry)
        if path.exists() and not args.force:
            print(f"건너뜀 {path.name} (이미 있음)")
            continue
        try:
            result = generate_jenkinsfile(combo["features"], combo["request"])
        except GenerationError as exc:
            print(f"실패 {combo['id']}: {exc}")
            continue
        path.write_text(result.jenkinsfile, encoding="utf-8")
        lines = len(result.jenkinsfile.splitlines())
        missing = f", 빠진 항목: {result.missing}" if result.missing else ""
        print(f"생성 {path.name} ({lines}줄{missing})")
    (SAMPLE_DIR / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
