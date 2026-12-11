"""RAG recall@3 측정 (SERVICE.md 5.2절).

`eval/rag_samples.json`의 질문마다 가이드를 검색해, 상위 k개 chunk의 섹션(§N) 가운데
`expected_sections`가 하나라도 있으면 hit로 센다. 판정은 코드로 한다.
이 파일은 RAG 파라미터 측정 전용이다. `eval_set.json`은 쓰지 않는다.
"""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from j2a.tools.guide_search import TOP_K, GuideHit

RAG_SAMPLES = Path("eval/rag_samples.json")
_SECTION_NO = re.compile(r"^(\d+)\.")


class RagSamplesError(ValueError):
    """샘플 파일 형식이 맞지 않을 때 발생한다."""


@dataclass(frozen=True)
class RagSample:
    id: str
    question: str
    expected_sections: tuple[str, ...]


@dataclass
class RagCaseResult:
    id: str
    question: str
    expected: list[str]
    found: list[str]
    hit: bool


@dataclass
class RagReport:
    k: int
    threshold: float
    cases: list[RagCaseResult] = field(default_factory=list)

    @property
    def hits(self) -> int:
        return sum(c.hit for c in self.cases)

    @property
    def recall(self) -> float:
        return self.hits / len(self.cases) if self.cases else 0.0

    @property
    def passed(self) -> bool:
        return bool(self.cases) and self.recall >= self.threshold

    @property
    def missed(self) -> list[RagCaseResult]:
        return [c for c in self.cases if not c.hit]

    def to_dict(self) -> dict:
        return {
            "k": self.k,
            "threshold": self.threshold,
            "recall": round(self.recall, 4),
            "hits": self.hits,
            "total": len(self.cases),
            "passed": self.passed,
            "cases": [c.__dict__ for c in self.cases],
        }


def section_of(title: str) -> str | None:
    """H2 제목(`12. Black Duck 스캔`)에서 `§12`를 뽑는다. 번호가 없으면 None."""
    m = _SECTION_NO.match(title.strip())
    return f"§{m.group(1)}" if m else None


def load_rag_samples(path: Path = RAG_SAMPLES) -> tuple[list[RagSample], float]:
    """샘플과 통과 기준(`_meta.pass_threshold`)을 읽는다."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    try:
        threshold = float(data["_meta"]["pass_threshold"])
        samples = [
            RagSample(s["id"], s["question"], tuple(s["expected_sections"]))
            for s in data["samples"]
        ]
    except (KeyError, TypeError) as exc:
        raise RagSamplesError(f"RAG 샘플 형식이 맞지 않습니다: {exc}") from exc
    ids = [s.id for s in samples]
    if not samples or len(set(ids)) != len(ids):
        raise RagSamplesError("RAG 샘플이 비었거나 id가 겹칩니다.")
    return samples, threshold


def measure_recall(
    samples: list[RagSample],
    search: Callable[[str], list[GuideHit]],
    threshold: float,
    k: int = TOP_K,
) -> RagReport:
    """질문마다 검색해 상위 k개의 섹션으로 hit를 판정한다."""
    report = RagReport(k=k, threshold=threshold)
    for s in samples:
        hits = search(s.question)[:k]
        found = [sec for h in hits if (sec := section_of(h.title))]
        report.cases.append(
            RagCaseResult(
                id=s.id,
                question=s.question,
                expected=list(s.expected_sections),
                found=found,
                hit=any(sec in s.expected_sections for sec in found),
            )
        )
    return report
