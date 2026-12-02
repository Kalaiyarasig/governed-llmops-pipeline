"""Versioned prompt registry.

Prompts live in prompts/<name>/<version>.md. Each file has a small header
(version, owner, change_note) above a '---' line, then the template.
Prompts are never edited in place: a change is a new version file.
"""

from dataclasses import dataclass
from functools import lru_cache

from app.config import ROOT


@dataclass(frozen=True)
class Prompt:
    prompt_id: str
    version: str
    owner: str
    change_note: str
    template: str

    def render(self, context: str) -> str:
        # str.replace instead of str.format so braces in policy text are safe.
        return self.template.replace("{context}", context)


@lru_cache(maxsize=16)
def load_prompt(prompt_id: str) -> Prompt:
    path = ROOT / "prompts" / f"{prompt_id}.md"
    if not path.exists():
        raise FileNotFoundError(f"Prompt not found: {prompt_id}")
    header, sep, template = path.read_text().partition("\n---\n")
    if not sep:
        raise ValueError(f"Prompt {prompt_id} has no '---' header separator")
    meta = {}
    for line in header.splitlines():
        key, _, value = line.partition(":")
        meta[key.strip()] = value.strip()
    if "{context}" not in template:
        raise ValueError(f"Prompt {prompt_id} must contain a {{context}} placeholder")
    return Prompt(
        prompt_id=prompt_id,
        version=meta.get("version", "unknown"),
        owner=meta.get("owner", "unknown"),
        change_note=meta.get("change_note", ""),
        template=template.strip(),
    )
