"""L2 impact footprint + funnel layer 1 (deterministic overlap screening).

The Footprint Explorer reads the repository (read-only, at the protected branch) and records what an intent
will touch: files, symbols, API routes and tables, each with path:line evidence. Comparing footprints finds
*resource* conflicts (two intents touching the same code) and *ordering* dependencies (schema before API)
that comparing prompt text cannot see. This is layer 1 of the funnel: free and deterministic; the LLM Pair
Judge (layer 2) only ever sees the candidates this layer lets through.
"""

from __future__ import annotations

import re
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from app.core.logging import logger
from app.git_vcs.service import GitOperationError, branch_head, grep_repo, list_repo_files
from app.models.conflict import Conflict, ConflictAnalysis, ConflictIntent, DiscussionMessage, DiscussionParticipant, DiscussionRoom
from app.models.identity import ProjectSettings
from app.models.intent import Intent, IntentDependency, IntentFootprint, IntentImpact
from app.models.repository import Repository
from app.services.notifications import notify_project_members

EXPLORER_ID = "footprint-explorer/local-v1"
ACTIVE_STATUSES = ["Submitted", "Analyzing", "Ready", "Conflict Detected", "Discussion", "Approved", "Queued", "Implementing"]
CODE_EXT = {
    ".py", ".js", ".jsx", ".ts", ".tsx", ".go", ".java", ".kt", ".rb", ".rs", ".cs", ".php", ".sql", ".c", ".cc",
    ".cpp", ".h", ".hpp", ".swift", ".scala", ".vue", ".svelte", ".prisma", ".graphql", ".proto",
}
SKIP_DIRS = ("node_modules/", "vendor/", "dist/", "build/", ".next/", "__pycache__/", "migrations/versions/")

_STOP = {
    "the", "and", "for", "all", "any", "with", "that", "this", "from", "into", "our", "are", "its", "every", "each",
    "must", "should", "not", "when", "will", "can", "need", "needs", "make", "add", "new", "use", "using", "only",
    "before", "after", "returns", "return", "success", "system", "feature", "please", "want", "also", "have", "has",
    "able", "allow", "component", "components", "support", "change", "update", "because", "without", "while", "than", "then",
    "they", "them", "there", "their", "what", "which", "who", "how", "why", "were", "was", "been", "being", "does",
    "test", "tests", "core", "essential", "critical", "always", "never", "more", "less", "same", "other",
}
# Small domain synonym map so "login" finds auth code. A model-backed explorer replaces this later.
_SYNONYMS = {
    "login": ["auth", "signin", "session"], "logout": ["auth", "session"], "signin": ["auth", "login"],
    "authentication": ["auth"], "authenticated": ["auth"], "auth": ["authentication", "token"],
    "password": ["auth", "credential"], "checkout": ["cart", "order", "payment"], "payment": ["checkout", "billing"],
    "prediction": ["predict"], "predictions": ["predict"], "predict": ["prediction"],
    "database": ["store", "persist", "repository"], "persisted": ["persist", "store"], "persistence": ["persist", "store"],
    "latency": ["timeout", "async"], "cache": ["caching", "cached"], "email": ["mail", "notification"],
    "notification": ["notify"], "notifications": ["notify"],
}

_DEF_RE = re.compile(
    r"^\s*(?:export\s+)?(?:async\s+)?(?:def|class|function|interface|type|struct|func|const|let|var)\s+([A-Za-z_][\w]*)"
)
_ROUTE_RE = re.compile(r"""\.(get|post|put|patch|delete)\(\s*[fr]?["'`]([^"'`]+)["'`]""", re.IGNORECASE)
_TABLE_RES = [
    re.compile(r"""__tablename__\s*=\s*["']([\w]+)["']"""),
    re.compile(r"""create\s+table\s+(?:if\s+not\s+exists\s+)?["`]?([\w]+)""", re.IGNORECASE),
    re.compile(r"""create_table\(\s*["']([\w]+)["']"""),
    re.compile(r"""^\s*model\s+([A-Z]\w+)\s*\{"""),  # prisma
]

SENSITIVITY = {
    # blocking threshold for semantic conflicts, and what overlap makes a resource-conflict candidate
    "strict": {"semantic_block": 0.50, "min_shared_files": 1, "need_strong": False},
    "balanced": {"semantic_block": 0.60, "min_shared_files": 2, "need_strong": False},
    "quiet": {"semantic_block": 0.75, "min_shared_files": 99, "need_strong": True},
}


def sensitivity_profile(level: str | None) -> dict[str, Any]:
    return SENSITIVITY.get((level or "balanced").lower(), SENSITIVITY["balanced"])


def _singular(word: str) -> str:
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if word.endswith("s") and not word.endswith("ss") and len(word) > 3:
        return word[:-1]
    return word


def _is_code(path: str) -> bool:
    if any(seg in path for seg in SKIP_DIRS):
        return False
    dot = path.rfind(".")
    return dot != -1 and path[dot:].lower() in CODE_EXT


def extract_keywords(intent: Intent, impact: IntentImpact | None = None) -> list[str]:
    text = " ".join(
        [
            intent.title or "",
            intent.original_prompt or "",
            " ".join(intent.affected_modules or []),
            " ".join(intent.affected_entities or []),
            " ".join(intent.affected_apis or []),
        ]
    )
    # split camelCase and snake_case so "PredictionRecord" -> prediction, record
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", text).replace("_", " ").replace("/", " ")
    words = [w for w in re.findall(r"[a-z][a-z0-9]{2,}", text.lower()) if w not in _STOP]
    kws: list[str] = []
    for w in words:
        for k in [w, *(_SYNONYMS.get(w, []))]:
            if k not in kws and k not in _STOP:
                kws.append(k)
    for f in (impact.potential_files if impact else []) or []:
        stem = re.sub(r"\.\w+$", "", f.rsplit("/", 1)[-1]).lower()
        for part in stem.split("_"):
            if len(part) > 2 and part not in kws and part not in _STOP:
                kws.append(part)
    return kws[:24]


@dataclass
class Footprint:
    files: list[dict[str, Any]] = field(default_factory=list)
    symbols: list[dict[str, Any]] = field(default_factory=list)
    apis: list[dict[str, Any]] = field(default_factory=list)
    tables: list[dict[str, Any]] = field(default_factory=list)


def explore(repo: Repository, keywords: list[str], max_files: int = 12) -> tuple[Footprint, str]:
    """Deterministic read-only exploration. Every reported path exists at the explored ref."""
    if not keywords:
        return Footprint(), ""
    try:
        ref = branch_head(repo)
        all_files = set(list_repo_files(repo, ref))
        hits = grep_repo(repo, [re.escape(k) for k in keywords], ref)
    except (GitOperationError, OSError) as exc:
        logger.warning("footprint exploration failed", extra={"extra": {"error": str(exc)[:200]}})
        return Footprint(), ""

    score: dict[str, float] = defaultdict(float)
    reasons: dict[str, set[str]] = defaultdict(set)
    first_line: dict[str, int] = {}
    kw_lower = [k.lower() for k in keywords]
    for path in all_files:
        if not _is_code(path):
            continue
        p = path.lower()
        for k in kw_lower:
            if k in p:
                score[path] += 3
                reasons[path].add(f"path:{k}")
    per_file_kw: dict[str, set[str]] = defaultdict(set)
    for path, line, text in hits:
        if path not in all_files or not _is_code(path):
            continue
        low = text.lower()
        for k in kw_lower:
            if k in low:
                per_file_kw[path].add(k)
                first_line.setdefault(path, line)
    for path, kws in per_file_kw.items():
        score[path] += min(len(kws), 6)
        reasons[path] |= {f"text:{k}" for k in kws}

    # A file is in the footprint when its path names a keyword or it mentions at least two distinct keywords.
    ranked = sorted(
        (p for p, s in score.items() if s >= 2 and (len(per_file_kw.get(p, ())) >= 2 or any(r.startswith("path:") for r in reasons[p]))),
        key=lambda p: (-score[p], p),
    )[:max_files]
    chosen = set(ranked)
    fp = Footprint()
    fp.files = [
        {"path": p, "score": round(score[p], 1), "reasons": sorted(reasons[p])[:6], "line": first_line.get(p, 1)} for p in ranked
    ]

    seen_sym: set[tuple[str, str]] = set()
    for path, line, text in hits:
        if path not in chosen:
            continue
        m = _DEF_RE.match(text)
        if m and any(k in m.group(1).lower() for k in kw_lower) and (m.group(1), path) not in seen_sym:
            seen_sym.add((m.group(1), path))
            kind = "class" if re.search(r"\bclass\b", text) else "function"
            fp.symbols.append({"name": m.group(1), "kind": kind, "path": path, "line": line})
    fp.symbols = fp.symbols[:30]

    try:
        route_hits = grep_repo(repo, [r"\.(get|post|put|patch|delete)\("], ref)
        table_hits = grep_repo(repo, [r"__tablename__", r"create table", r"create_table\(", r"^\s*model\s+[A-Z]"], ref)
    except GitOperationError:
        route_hits, table_hits = [], []
    for path, line, text in route_hits:
        if not _is_code(path):
            continue
        for m in _ROUTE_RE.finditer(text):
            route = m.group(2)
            if path in chosen or any(k in route.lower() for k in kw_lower):
                fp.apis.append({"method": m.group(1).upper(), "route": route, "path": path, "line": line})
    fp.apis = fp.apis[:20]
    kw_stems = {_singular(k) for k in kw_lower}
    for path, line, text in table_hits:
        for rx in _TABLE_RES:
            m = rx.search(text)
            # A table belongs to the footprint only when the intent names it (orders <- "order"),
            # not merely because it is declared in a file the intent touches.
            if m and {_singular(t) for t in m.group(1).lower().split("_")} & kw_stems:
                fp.tables.append({"name": m.group(1), "path": path, "line": line})
                break
    fp.tables = fp.tables[:20]
    return fp, ref


def build_footprint(db: Session, intent: Intent) -> IntentFootprint | None:
    repo = db.query(Repository).filter(Repository.project_id == intent.project_id).first()
    if not repo or not repo.local_path:
        return None
    impact = (
        db.query(IntentImpact).filter(IntentImpact.intent_id == intent.id).order_by(IntentImpact.created_at.desc()).first()
    )
    keywords = extract_keywords(intent, impact)
    fp, ref = explore(repo, keywords)
    invariants = [*(intent.security_constraints or []), *(intent.data_requirements or []), *(intent.performance_constraints or [])]
    row = IntentFootprint(
        intent_id=intent.id,
        intent_version=intent.version,
        repo_ref=ref[:64],
        keywords=keywords,
        files=fp.files,
        symbols=fp.symbols,
        apis=fp.apis,
        tables=fp.tables,
        invariants=invariants[:20],
        explorer=EXPLORER_ID,
        notes="" if fp.files else "No repository code matched this intent's keywords yet (new code, or the prompt names no existing module).",
    )
    db.add(row)
    db.flush()
    return row


def latest_footprint(db: Session, intent: Intent) -> IntentFootprint | None:
    return (
        db.query(IntentFootprint)
        .filter(IntentFootprint.intent_id == intent.id, IntentFootprint.intent_version == intent.version)
        .order_by(IntentFootprint.created_at.desc())
        .first()
    )


def ensure_footprint(db: Session, intent: Intent) -> IntentFootprint | None:
    return latest_footprint(db, intent) or build_footprint(db, intent)


# ---------------------------------------------------------------------------
# Hot shared files: where many independent changes meet (router, config, registries)
# ---------------------------------------------------------------------------

HOT_HISTORY = 80  # recent commits on the protected branch
HOT_MIN_TOUCHES = 4  # changes (merged commits, active footprints, live sessions) that touch the file
HOT_MIN_SHARE = 0.15  # ...and at least this share of all of them
_BULK_COMMIT = 40  # commits touching more files than this are bulk edits (formatting, renames): not a signal
_LOCKFILES = {"package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "uv.lock", "Cargo.lock", "go.sum", "Gemfile.lock",
              "composer.lock", "Pipfile.lock"}


def split_suggestion(path: str) -> tuple[str, str]:
    """(kind, suggestion) for a hot file, from its name. Deterministic, no model call."""
    name = path.rsplit("/", 1)[-1].lower()
    stem = re.sub(r"\.\w+$", "", name)
    if re.search(r"rout|urls|endpoint|api$", stem) or name in {"main.py", "app.py", "server.py", "server.ts", "app.ts", "app.tsx"}:
        return "registry", ("Registration hub: every feature adds a line here. Let each feature register itself from its own module "
                            "(e.g. include every routes/*.py in a loop, or a plugin list per feature) so this file stops changing.")
    if re.search(r"config|setting|constant|env", stem):
        return "config", ("Shared configuration: give each feature its own settings section or file and load them from here, "
                          "so features stop editing the same block.")
    if name in {"__init__.py", "index.ts", "index.tsx", "index.js", "mod.rs"}:
        return "barrel", "Barrel file: import from the module directly instead of re-exporting everything here, or keep one export line per feature."
    if re.search(r"model|schema|types|entities", stem):
        return "models", "Many entities in one file: split it by domain (one module per entity or table)."
    return "shared", "Many independent changes meet in this file: split it by feature so parallel work touches different files."


def hot_files(db: Session, project_id: uuid.UUID, *, limit: int = 20) -> list[dict[str, Any]]:
    """Files that many independent changes touch, from three footprints of change: recent merges on the protected
    branch, the L2 footprints of active intents, and the files live agent sessions are changing (L3 claims).

    Such a file is shared by design (a router, a config, a registry), so two changes touching it is expected and
    is not by itself a conflict: :func:`compare` leaves it out of the file overlap, and each one comes with a
    suggestion for splitting it.
    """
    from pathlib import Path

    from app.git_vcs.service import _run_git
    from app.models.agent_session import AgentSession, WorkClaim

    changes: list[tuple[str, set[str]]] = []
    repo = db.query(Repository).filter(Repository.project_id == project_id).first()
    if repo and repo.local_path and (Path(repo.local_path) / ".git").exists():
        try:
            log = _run_git(Path(repo.local_path), ["log", "--first-parent", "-m", f"-n{HOT_HISTORY}", "--name-only",
                                                   "--pretty=format:@@%H", repo.default_branch or "HEAD"])
        except GitOperationError:
            log = ""
        for chunk in log.split("@@")[1:]:
            _sha, *paths = [x for x in chunk.splitlines() if x.strip()]
            if 0 < len(paths) <= _BULK_COMMIT:
                changes.append(("merged", set(paths)))
    intents = (
        db.query(Intent)
        .filter(Intent.project_id == project_id, Intent.deleted_at.is_(None), Intent.status.in_(ACTIVE_STATUSES))
        .all()
    )
    for it in intents:
        fp = latest_footprint(db, it)
        if fp and fp.files:
            changes.append(("planned", {f["path"] for f in fp.files}))
    claims: dict[uuid.UUID, set[str]] = defaultdict(set)
    for c in (
        db.query(WorkClaim)
        .join(AgentSession, AgentSession.id == WorkClaim.session_id)
        .filter(WorkClaim.project_id == project_id, AgentSession.status.in_(["active", "handed_off"]))
        .all()
    ):
        claims[c.session_id].add(c.path)
    changes += [("live", paths) for paths in claims.values()]
    if not changes:
        return []

    count: dict[str, dict[str, int]] = defaultdict(lambda: {"merged": 0, "planned": 0, "live": 0})
    for kind, paths in changes:
        for p in paths:
            count[p][kind] += 1
    total = len(changes)
    out = []
    for path, c in count.items():
        n = sum(c.values())
        if path.rsplit("/", 1)[-1] in _LOCKFILES or n < HOT_MIN_TOUCHES or n / total < HOT_MIN_SHARE:
            continue
        kind, suggestion = split_suggestion(path)
        out.append({"path": path, "touches": n, "share": round(n / total, 2), "merged": c["merged"], "planned": c["planned"],
                    "live": c["live"], "kind": kind, "suggestion": suggestion})
    out.sort(key=lambda x: (-x["touches"], x["path"]))
    return out[:limit]


def compare(a: IntentFootprint, b: IntentFootprint, hot: set[str] | None = None) -> dict[str, Any]:
    """Overlap of two footprints. Shared *hot* files (see :func:`hot_files`) are reported apart and do not count as
    a file overlap: everyone touches the router. Symbols, API routes and tables in them still do."""
    hot = hot or set()
    files_a = {f["path"] for f in a.files}
    files_b = {f["path"] for f in b.files}
    sym_a = {(s["name"], s["path"]) for s in a.symbols}
    sym_b = {(s["name"], s["path"]) for s in b.symbols}
    api_a = {(x["method"], x["route"]) for x in a.apis}
    api_b = {(x["method"], x["route"]) for x in b.apis}
    tab_a = {t["name"].lower() for t in a.tables}
    tab_b = {t["name"].lower() for t in b.tables}
    return {
        "files": sorted((files_a & files_b) - hot),
        "hot_files": sorted(files_a & files_b & hot),
        "symbols": [{"name": n, "path": p} for n, p in sorted(sym_a & sym_b)],
        "apis": [{"method": m, "route": r} for m, r in sorted(api_a & api_b)],
        "tables": sorted(tab_a & tab_b),
    }


def is_candidate(overlap: dict[str, Any], profile: dict[str, Any]) -> tuple[bool, str]:
    strong = bool(overlap["symbols"] or overlap["apis"] or overlap["tables"])
    if strong:
        return True, "Medium"
    if profile["need_strong"]:
        return False, ""
    if len(overlap["files"]) >= profile["min_shared_files"]:
        return True, "Low"
    return False, ""


def _open_conflict_between(db: Session, project_id: uuid.UUID, a: uuid.UUID, b: uuid.UUID) -> Conflict | None:
    rows = (
        db.query(Conflict)
        .join(ConflictIntent, ConflictIntent.conflict_id == Conflict.id)
        .filter(
            Conflict.project_id == project_id,
            Conflict.status.in_(["Open", "In Discussion", "Needs Clarification"]),
            ConflictIntent.intent_id.in_([a, b]),
        )
        .all()
    )
    for c in rows:
        linked = {ci.intent_id for ci in c.intent_links}
        if a in linked and b in linked:
            return c
    return None


def _overlap_lines(overlap: dict[str, Any]) -> list[str]:
    lines = []
    if overlap["tables"]:
        lines.append("Tables: " + ", ".join(f"`{t}`" for t in overlap["tables"]))
    if overlap["apis"]:
        lines.append("API routes: " + ", ".join(f"`{x['method']} {x['route']}`" for x in overlap["apis"]))
    if overlap["symbols"]:
        lines.append("Symbols: " + ", ".join(f"`{s['name']}` ({s['path']})" for s in overlap["symbols"][:8]))
    if overlap["files"]:
        lines.append("Files: " + ", ".join(f"`{f}`" for f in overlap["files"][:10]))
    if overlap.get("hot_files"):
        lines.append("Also both in shared hot files (not counted as a conflict): " + ", ".join(f"`{f}`" for f in overlap["hot_files"][:5]))
    return lines


def run_footprint_stage(
    db: Session,
    intent: Intent,
    *,
    skip_intent_ids: set[uuid.UUID] | None = None,
) -> dict[str, Any]:
    """Build the intent's footprint, screen it against other active intents, and record what is found."""
    settings = db.query(ProjectSettings).filter(ProjectSettings.project_id == intent.project_id).first()
    profile = sensitivity_profile(settings.conflict_sensitivity if settings else "balanced")
    mine = build_footprint(db, intent)
    out: dict[str, Any] = {"footprint_id": str(mine.id) if mine else None, "resource_conflicts": [], "dependencies": [], "candidates": 0}
    if mine is None or not mine.files:
        return out

    hot = {h["path"] for h in hot_files(db, intent.project_id, limit=200)}
    others = (
        db.query(Intent)
        .filter(
            Intent.project_id == intent.project_id,
            Intent.id != intent.id,
            Intent.deleted_at.is_(None),
            Intent.status.in_(ACTIVE_STATUSES),
        )
        .all()
    )
    for other in others:
        if skip_intent_ids and other.id in skip_intent_ids:
            continue
        theirs = ensure_footprint(db, other)
        if theirs is None or not theirs.files:
            continue
        overlap = compare(mine, theirs, hot)
        ok, severity = is_candidate(overlap, profile)
        if not ok:
            if overlap["hot_files"]:
                out.setdefault("hot_overlaps", []).append({"with_intent_id": str(other.id), "hot_files": overlap["hot_files"]})
            continue
        out["candidates"] += 1
        if _open_conflict_between(db, intent.project_id, intent.id, other.id):
            continue

        # Ordering, not conflict: a schema change and another intent on the same table -> schema first.
        schema_first = None
        if overlap["tables"]:
            if intent.intent_category == "Data Model Change" and other.intent_category != "Data Model Change":
                schema_first = (intent, other)
            elif other.intent_category == "Data Model Change" and intent.intent_category != "Data Model Change":
                schema_first = (other, intent)
        if schema_first:
            first, then = schema_first
            exists = (
                db.query(IntentDependency)
                .filter(IntentDependency.intent_id == then.id, IntentDependency.depends_on_intent_id == first.id)
                .first()
            )
            if not exists:
                db.add(IntentDependency(intent_id=then.id, depends_on_intent_id=first.id, dependency_type="ordering"))
                notify_project_members(
                    db,
                    project_id=intent.project_id,
                    user_ids=list({first.contributor_id, then.contributor_id}),
                    event_type="intent.ordering_detected",
                    title=f"Ordered after a schema change: {then.title}"[:250],
                    body=f"Both intents touch {', '.join(overlap['tables'])}. The schema change runs first; no discussion needed.",
                    resource_type="intent",
                    resource_id=str(then.id),
                    dedup_prefix=f"order:{first.id}:{then.id}",
                )
            out["dependencies"].append({"intent_id": str(then.id), "depends_on": str(first.id), "tables": overlap["tables"]})
            continue

        conflict = _record_resource_conflict(db, intent, other, overlap, severity, mine, theirs)
        out["resource_conflicts"].append({"conflict_id": str(conflict.id), "with_intent_id": str(other.id), "overlap": overlap})
    return out


def _record_resource_conflict(
    db: Session,
    intent: Intent,
    other: Intent,
    overlap: dict[str, Any],
    severity: str,
    mine: IntentFootprint,
    theirs: IntentFootprint,
) -> Conflict:
    count = db.query(Conflict).filter(Conflict.project_id == intent.project_id).count()
    target = (overlap["tables"] and f"table {overlap['tables'][0]}") or (overlap["apis"] and f"{overlap['apis'][0]['method']} {overlap['apis'][0]['route']}") or (
        overlap["symbols"] and overlap["symbols"][0]["name"]
    ) or overlap["files"][0]
    topic = f"Both intents change {target}"[:200]
    conflict = Conflict(
        project_id=intent.project_id,
        conflict_code=f"CONFLICT #{count + 1:03d}",
        title=topic,
        topic=topic,
        conflict_category="Resource Conflict",
        severity=severity,
        status="Needs Clarification",
        affected_modules=list(dict.fromkeys([*(intent.affected_modules or []), *(other.affected_modules or [])]))[:10],
        detected_stage="L2",
        detected_by="footprint-explorer",
    )
    db.add(conflict)
    db.flush()
    for iid in (intent.id, other.id):
        conflict.intent_links.append(ConflictIntent(intent_id=iid, role_in_conflict="resource_overlap"))

    def _ev(fp: IntentFootprint, label: str) -> list[dict[str, Any]]:
        shared = set(overlap["files"])
        return [{"intent_id": str(fp.intent_id), "role": label, "path": f["path"], "line": f["line"]} for f in fp.files if f["path"] in shared][:10]

    summary = (
        "These intents do not contradict each other in words, but their footprints overlap in the repository, "
        "so implementing them independently is likely to collide at merge time."
    )
    db.add(
        ConflictAnalysis(
            conflict_id=conflict.id,
            summary=summary,
            actual_disagreement="None stated: this is a resource overlap, not a disagreement about behaviour.",
            factual_vs_preference="Factual: both footprints include the code listed in the evidence.",
            hidden_assumptions=["Each contributor assumes nobody else is changing this code at the same time."],
            potential_consequences="Parallel implementation leads to a git merge conflict or one change silently undoing the other.",
            recommended_resolution="Agree on an order (run one after the other), or merge the two intents into one change.",
            confidence_score=0.8 if severity == "Medium" else 0.6,
            evidence=[*_ev(mine, "new"), *_ev(theirs, "existing"), {"overlap": overlap}],
            provider_used=EXPLORER_ID,
            tokens_used=0,
            conflict_type="direct_code_overlap",
            recommended_next_step="Confirm whether the two changes can run one after the other.",
        )
    )
    room = DiscussionRoom(
        project_id=intent.project_id,
        conflict_id=conflict.id,
        title=f"{conflict.conflict_code}: {topic}",
        status="Active",
        ai_summary=summary,
    )
    db.add(room)
    db.flush()
    body = (
        f"**{conflict.conflict_code} — caught at L2 (impact footprint), before any code was written**\n\n"
        f"- New: \"{intent.title}\"\n- Existing: \"{other.title}\"\n\n"
        "Both footprints include:\n" + "\n".join(f"- {line}" for line in _overlap_lines(overlap)) + "\n\n"
        "Nothing is blocked. Please confirm whether these can run one after the other, or should become one change."
    )
    db.add(DiscussionMessage(room_id=room.id, sender_type="ai_facilitator", message_type="summary", content=body))
    for uid in {intent.contributor_id, other.contributor_id}:
        db.add(DiscussionParticipant(room_id=room.id, user_id=uid, role_label="stakeholder"))
    notify_project_members(
        db,
        project_id=intent.project_id,
        user_ids=list({intent.contributor_id, other.contributor_id}),
        event_type="conflict.clarification_requested",
        title=f"{conflict.conflict_code}: {topic}"[:250],
        body="Two intents touch the same code. Caught before implementation.",
        resource_type="conflict",
        resource_id=str(conflict.id),
        dedup_prefix=f"conflict:{conflict.id}:v1",
    )
    return conflict


def footprint_out(fp: IntentFootprint | None) -> dict[str, Any] | None:
    if fp is None:
        return None
    return {
        "id": str(fp.id),
        "intent_id": str(fp.intent_id),
        "intent_version": fp.intent_version,
        "repo_ref": fp.repo_ref,
        "keywords": fp.keywords,
        "files": fp.files,
        "symbols": fp.symbols,
        "apis": fp.apis,
        "tables": fp.tables,
        "invariants": fp.invariants,
        "explorer": fp.explorer,
        "notes": fp.notes,
        "created_at": fp.created_at.isoformat() if fp.created_at else None,
    }
