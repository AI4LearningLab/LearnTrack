"""Version-controlled prompt templates with content hashes (product spec section 18).

Each file under prompts/ has a front-matter block with prompt_id and version. The SHA-256 of the
full file is the content hash recorded with every LLM run. Persisting to `prompt_versions`
refuses to reuse a (prompt_id, version) pair for different content.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

PROMPTS_DIR = Path(__file__).resolve().parents[3] / "prompts"
_FRONT = re.compile(r"^---\n(.*?)\n---\n(.*)$", re.S)


@dataclass(frozen=True)
class PromptTemplate:
    prompt_id: str
    version: str
    sha256: str
    body: str
    raw: str


def load_prompt(name: str, directory: Path = PROMPTS_DIR) -> PromptTemplate:
    raw = (directory / f"{name}.md").read_text(encoding="utf-8")
    m = _FRONT.match(raw)
    if not m:
        raise ValueError(f"prompt {name} lacks front matter")
    meta = dict(line.split(":", 1) for line in m.group(1).splitlines() if ":" in line)
    meta = {k.strip(): v.strip() for k, v in meta.items()}
    return PromptTemplate(meta["prompt_id"], meta["version"], hashlib.sha256(raw.encode()).hexdigest(), m.group(2).strip(), raw)


def persist_prompt(session, tpl: PromptTemplate):
    from sqlalchemy import select

    from app import models as m

    row = session.scalar(select(m.PromptVersion).where(m.PromptVersion.prompt_id == tpl.prompt_id, m.PromptVersion.version == tpl.version))
    if row is not None:
        if row.sha256 != tpl.sha256:
            raise ValueError(f"{tpl.prompt_id} {tpl.version} already stored with different content; bump the version")
        return row
    row = m.PromptVersion(prompt_id=tpl.prompt_id, version=tpl.version, sha256=tpl.sha256, content=tpl.raw)
    session.add(row)
    session.flush()
    return row
