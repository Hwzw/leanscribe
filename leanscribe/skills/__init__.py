"""Agent Skills — tactic patterns as modular, discoverable units (progressive disclosure).

Instead of stuffing every tactic recipe into one giant prompt, each closing strategy is a
small Markdown 'skill card' under ./tactics with a machine-readable `triggers:` line. The
repair agent loads only the cards whose triggers match the current goal state — the
Progressive Disclosure pattern the course teaches — keeping context small and relevant.
"""
from __future__ import annotations

from pathlib import Path
from typing import Dict, List

_TACTICS_DIR = Path(__file__).parent / "tactics"


def _parse_triggers(text: str) -> List[str]:
    for line in text.splitlines():
        if line.lower().startswith("triggers:"):
            return [t.strip().lower() for t in line.split(":", 1)[1].split(",") if t.strip()]
    return []


def list_skills() -> List[str]:
    return sorted(p.stem for p in _TACTICS_DIR.glob("*.md"))


def load_skill(name: str) -> str:
    return (_TACTICS_DIR / f"{name}.md").read_text(encoding="utf-8")


def relevant_skills(goal_state: str, limit: int = 2) -> Dict[str, str]:
    """Progressive disclosure: return the skill cards whose triggers fire for this goal."""
    g = (goal_state or "").lower()
    matched: Dict[str, str] = {}
    for name in list_skills():
        text = load_skill(name)
        if any(trig in g for trig in _parse_triggers(text)):
            matched[name] = text
            if len(matched) >= limit:
                break
    return matched
