"""Index over the 7 markdown skill packs.

The skill packs are vocabulary, not engines: each skill is one
``<repo>/<skill>/SKILL.md`` file that starts with an H1 title and has no
YAML frontmatter.  This module builds a small in-memory index (title,
first paragraph summary, headings, size, content hash) and answers the
two lookups the pipeline exposes:

    skills_index(pack=None, query=None)  -> package + skill listing
    skill_get(skill_id | pack+skill)     -> one skill's metadata + text

Read-only: nothing here edits a skill pack.
"""
from __future__ import annotations

import hashlib
import re
import threading
from pathlib import Path

import loader

SKILL_FILENAME = "SKILL.md"

_H1_RE = re.compile(r"^#\s+(.+?)\s*$")
_HEADING_RE = re.compile(r"^(#{2,3})\s+(.+?)\s*$")
_RULE_LINES = {"---", "***", "___"}

_INDEX_LOCK = threading.RLock()
_INDEX: list[dict] | None = None


def _summarise(text: str) -> tuple[str, str, list[str]]:
    """Return (title, first-paragraph summary, headings) from SKILL.md text."""
    title = ""
    headings: list[str] = []
    summary_lines: list[str] = []
    seen_title = False
    summary_done = False
    for raw in text.splitlines():
        line = raw.strip()
        if not seen_title:
            m = _H1_RE.match(line)
            if m:
                title = m.group(1).strip()
                seen_title = True
            continue
        m = _HEADING_RE.match(line)
        if m:
            headings.append(f"{m.group(1)} {m.group(2).strip()}")
            if summary_lines:
                summary_done = True
            continue
        if summary_done:
            continue
        if not line or line in _RULE_LINES:
            if summary_lines:
                summary_done = True
            continue
        if line.startswith("#"):
            # deeper heading (#### ...) is not paragraph text
            if summary_lines:
                summary_done = True
            continue
        summary_lines.append(line)
    return title, " ".join(summary_lines).strip(), headings


def _scan() -> list[dict]:
    entries: list[dict] = []
    for pack, root in loader.skill_pack_dirs().items():
        for skill_md in sorted(root.glob(f"*/{SKILL_FILENAME}")):
            skill = skill_md.parent.name
            if skill.startswith("."):
                continue
            text = skill_md.read_text(encoding="utf-8")
            title, summary, headings = _summarise(text)
            entries.append({
                "id": f"{pack}/{skill}",
                "pack": pack,
                "skill": skill,
                "title": title or skill,
                "summary": summary,
                "headings": headings,
                "path": f"{root.name}/{skill}/{SKILL_FILENAME}",
                "chars": len(text),
                "hash": hashlib.sha256(text.encode("utf-8")).hexdigest()[:12],
                "_file": str(skill_md),
            })
    return entries


def _all(force: bool = False) -> list[dict]:
    global _INDEX
    with _INDEX_LOCK:
        if _INDEX is None or force:
            _INDEX = _scan()
        return _INDEX


def _public(entry: dict) -> dict:
    return {k: v for k, v in entry.items() if not k.startswith("_")}


def _body(entry: dict) -> str:
    return Path(entry["_file"]).read_text(encoding="utf-8")


def skills_index(pack: str | None = None, query: str | None = None) -> dict:
    """List indexed skills (all skills in the 7 packs by default), optionally filtered.

    ``pack``  — one of the 7 skill-pack repo names.
    ``query`` — case-insensitive substring over id, title, summary,
                headings and full skill text.
    """
    entries = _all()
    if pack is not None and pack not in loader.SKILL_PACK_REPOS:
        raise ValueError(
            f"unknown skill pack '{pack}'; known: "
            + ", ".join(loader.SKILL_PACK_REPOS)
        )
    if pack is not None:
        entries = [e for e in entries if e["pack"] == pack]
    if query:
        needle = str(query).strip().lower()
        if needle:
            def matches(entry: dict) -> bool:
                haystack = " ".join([
                    entry["id"], entry["title"], entry["summary"],
                    " ".join(entry["headings"]), _body(entry),
                ]).lower()
                return needle in haystack
            entries = [e for e in entries if matches(e)]
    packs: dict[str, dict] = {}
    for name in loader.SKILL_PACK_REPOS:
        selected = [e for e in entries if e["pack"] == name]
        packs[name] = {
            "skill_count": len(selected),
            "skills": [e["skill"] for e in selected],
        }
    return {
        "schema": "skills-index/1",
        "tool": "film-pipeline",
        "count": len(entries),
        "filter": {"pack": pack, "query": query},
        "packs": packs,
        "skills": [_public(e) for e in entries],
    }


def _parse_id(skill_id: str) -> tuple[str, str]:
    raw = str(skill_id).strip()
    if raw.startswith("skill://"):
        raw = raw[len("skill://"):]
    raw = raw.strip("/")
    if raw.endswith("/" + SKILL_FILENAME):
        raw = raw[: -(len(SKILL_FILENAME) + 1)]
    if raw.lower().endswith(".md"):
        raw = raw[:-3]
    parts = [p for p in raw.split("/") if p]
    if len(parts) == 2:
        return parts[0], parts[1]
    raise ValueError(
        "skill_id must look like '<pack>/<skill>' (e.g. "
        "'affectskill/facial-facs'); use skills_index() to list ids"
    )


def skill_get(skill_id: str | None = None, pack: str | None = None,
              skill: str | None = None,
              include_content: bool = True) -> dict:
    """Return one skill's metadata and (optionally) its full SKILL.md text."""
    if skill_id is not None:
        pack, skill = _parse_id(skill_id)
    if not pack or not skill:
        raise ValueError("give skill_id='<pack>/<skill>' or both pack and skill")
    for entry in _all():
        if entry["pack"] == pack and entry["skill"] == skill:
            out = {"schema": "skill/1", "tool": "film-pipeline"}
            out.update(_public(entry))
            out["content"] = _body(entry) if include_content else None
            return out
    known = [e["id"] for e in _all() if e["pack"] == pack]
    raise KeyError(
        f"unknown skill '{pack}/{skill}'. "
        + (f"Skills in {pack}: {', '.join(k for k in known)}" if known
           else f"Unknown pack '{pack}'. Known packs: "
                + ", ".join(loader.SKILL_PACK_REPOS))
    )


def skill_text(pack: str, skill: str) -> str:
    """Full markdown body for the MCP ``skill://{pack}/{skill}`` resource."""
    return skill_get(pack=pack, skill=skill, include_content=True)["content"]


def stats() -> dict:
    entries = _all()
    per_pack = {p: sum(1 for e in entries if e["pack"] == p)
                for p in loader.SKILL_PACK_REPOS}
    return {"total": len(entries), "per_pack": per_pack}
