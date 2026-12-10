"""LLM 시스템 프롬프트(md 파일) 로더."""

from pathlib import Path

PROMPT_DIR = Path(__file__).parent


def load_prompt(name: str) -> str:
    """`prompts/<name>.md`를 읽어 돌려준다."""
    return (PROMPT_DIR / f"{name}.md").read_text(encoding="utf-8")
