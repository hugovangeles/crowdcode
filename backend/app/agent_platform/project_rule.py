"""Project rule: the project's standing instructions (like CLAUDE.md), synced into the repo as AGENTS.md.

opencode (and most coding agents) read AGENTS.md automatically, so the same rule reaches CrowdCode's own
agents (injected into their context) and anyone running opencode on the repository. Only the section between
the CrowdCode markers is managed; anything else already in AGENTS.md is kept.
"""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy.orm import Session

from app.git_vcs.service import (
    GitOperationError,
    commit_file_to_default_branch,
    ensure_project_repository,
    has_remote,
    push_protected_branch,
    read_repo_file,
)
from app.models.identity import Project, ProjectSettings
from app.models.repository import Repository

START = "<!-- crowdcode:project-rule:start -->"
END = "<!-- crowdcode:project-rule:end -->"
AGENTS_FILE = "AGENTS.md"


def managed_section(rule: str) -> str:
    return (
        f"{START}\n"
        "<!-- Managed by CrowdCode. Edit the project rule in CrowdCode settings; changes here are overwritten. -->\n\n"
        f"{rule.strip()}\n\n"
        f"{END}"
    )


def merge_into_agents_md(existing: str, rule: str, project_name: str) -> str:
    return _merge(existing, rule, project_name).rstrip() + "\n"


def _merge(existing: str, rule: str, project_name: str) -> str:
    section = managed_section(rule)
    if START in existing and END in existing:
        return re.sub(re.escape(START) + r".*?" + re.escape(END), lambda _m: section, existing, count=1, flags=re.DOTALL)
    if existing.strip():
        return existing.rstrip() + "\n\n## Project rule (CrowdCode)\n\n" + section + "\n"
    return f"# {project_name}\n\n## Project rule (CrowdCode)\n\n{section}\n"


def sync_agents_md(db: Session, project: Project, settings: ProjectSettings) -> dict[str, Any]:
    repo = db.query(Repository).filter(Repository.project_id == project.id).first()
    if repo is None:
        repo = ensure_project_repository(
            db, project_id=project.id, project_slug=project.slug, project_name=project.name, default_branch=project.canonical_branch
        )
    if not repo.local_path:
        return {"synced": False, "reason": "No repository is connected to this project."}
    try:
        existing = read_repo_file(repo, AGENTS_FILE)
    except (FileNotFoundError, GitOperationError):
        existing = ""
    content = merge_into_agents_md(existing, settings.project_rule or "", project.name)
    try:
        sha = commit_file_to_default_branch(repo, AGENTS_FILE, content, "Sync project rule to AGENTS.md (CrowdCode)")
    except (GitOperationError, OSError, PermissionError) as exc:
        return {"synced": False, "reason": f"{type(exc).__name__}: {exc}"[:300]}
    pushed = False
    push_error = ""
    if sha and has_remote(repo):
        try:
            pushed = push_protected_branch(db, repo)
        except GitOperationError as exc:
            push_error = str(exc)[:300]
    if sha:
        settings.project_rule_synced_sha = sha[:64]
    return {
        "synced": True,
        "changed": bool(sha),
        "commit_sha": sha or settings.project_rule_synced_sha,
        "branch": repo.default_branch,
        "pushed": pushed,
        "push_error": push_error,
    }


# ---------------------------------------------------------------------------
# L0 Draft Copilot: hints while typing. Compares the draft only with approved decisions and the project
# rule, never with other people's intents (those are compared at L1, after submission).
# ---------------------------------------------------------------------------


def rule_statements(rule: str) -> list[str]:
    out = []
    for line in (rule or "").splitlines():
        t = re.sub(r"^\s*(?:[-*+]|\d+[.)])\s*", "", line).strip()
        if t and not t.startswith("#") and len(t) > 8:
            out.append(t)
    return out[:200]


def draft_precheck(draft: str, decisions: list[dict[str, Any]], rule: str) -> list[dict[str, Any]]:
    from app.ai.orchestrator import _detect_stance, _polarity_contradiction

    hints: list[dict[str, Any]] = []
    text = draft.strip()
    if len(text) < 12:
        return hints
    stance = _detect_stance(text)

    def _tradeoff(other: str) -> bool:
        o = _detect_stance(other)
        return bool(
            (stance["sync_persist"] and o["async_low_latency"])
            or (stance["async_low_latency"] and o["sync_persist"])
            or (stance["require_auth"] and o["public_open"])
            or (stance["public_open"] and o["require_auth"])
        )

    for d in decisions:
        behaviour = d.get("behavior") or ""
        if not behaviour:
            continue
        contra = _polarity_contradiction(text, behaviour)
        if contra or _tradeoff(behaviour):
            hints.append(
                {
                    "kind": "decision",
                    "ref": d.get("decision_code", ""),
                    "message": f"May contradict {d.get('decision_code', 'an approved decision')}: \"{behaviour[:160]}\"",
                    "subject": contra[1] if contra else "",
                }
            )
    for stmt in rule_statements(rule):
        contra = _polarity_contradiction(text, stmt)
        if contra or _tradeoff(stmt):
            hints.append(
                {"kind": "project_rule", "ref": "project rule", "message": f"May violate the project rule: \"{stmt[:160]}\"",
                 "subject": contra[1] if contra else ""}
            )
    return hints[:8]
