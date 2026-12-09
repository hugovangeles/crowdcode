"""Realtime conflict detection while people code with their agents.

* **L3 claim table** (:class:`WorkClaim`): after every agent write, the session's real changes are read back from
  its git worktree and stored per file as changed line ranges (in base-file numbering) and touched symbols
  (functions, CSS selectors, HTML ids).
* **L4 Claim Guard** (:func:`guard_write`): runs *before* a write lands. It compares the write's line ranges with
  every other live session's claims on that file, applies opencode ``edit`` policies, and refuses writes while
  the session's intent sits in a blocking semantic conflict. Under ``strict`` sensitivity an edit to lines
  another session is changing is held until the person allows it; otherwise it goes through with a warning,
  and an overlap on the same lines or function opens an L4 conflict case so both people can talk.
* **Drift Watcher** (:class:`DriftWatcher`): a background thread that re-evaluates live sessions every few
  seconds: other sessions' claims, other intents' L2 footprints, commits that landed on the protected branch
  since the session started, and the session intent's own status (L1 conflicts raised by someone else later).

Each session keeps its current alert list; when an alert appears it is also written into the transcript (so the
model sees it on its next turn) and pushed over the project WebSocket so every open screen refreshes at once.
"""

from __future__ import annotations

import difflib
import hashlib
import re
import subprocess
import threading
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.agent_platform.opencode_config import evaluate_policy
from app.agent_platform.registry import project_config
from app.core.database import SessionLocal
from app.core.logging import logger
from app.git_vcs.service import GitOperationError, _git_env, _run_git
from app.models.agent_session import AgentSession, SessionMessage, WorkClaim
from app.models.conflict import Conflict, ConflictAnalysis, ConflictIntent, DiscussionMessage, DiscussionParticipant, DiscussionRoom
from app.models.identity import ProjectSettings, User
from app.models.intent import Intent
from app.services.footprint import ACTIVE_STATUSES, _open_conflict_between, latest_footprint
from app.services.notifications import notify_project_members
from app.services.realtime import ws_manager

LIVE_STATUSES = ("active", "handed_off")
MARGIN = 2  # lines: edits this close to each other count as the same spot

_DEF_RE = re.compile(
    r"^\s*(?:export\s+)?(?:async\s+)?(?:def|class|function|interface|type|struct|func)\s+([A-Za-z_][\w]*)"
    r"|^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_][\w]*)\s*=\s*(?:async\s*)?(?:function|\()"
)
_CSS_RE = re.compile(r"^\s*([#.]?[A-Za-z][\w\-#.: >,\[\]=\"']*?)\s*\{")
_HTML_ID_RE = re.compile(r"""<(\w+)[^>]*\bid=["']([\w\-]+)["']""")


# ---------------------------------------------------------------------------
# Line ranges and symbols
# ---------------------------------------------------------------------------


@dataclass
class ChangeShape:
    ranges: list[list[int]] = field(default_factory=list)
    symbols: list[str] = field(default_factory=list)
    added: int = 0
    removed: int = 0


def _enclosing_symbol(lines: list[str], idx: int, suffix: str) -> str:
    """Name of the code unit that contains 0-based line ``idx``."""
    for i in range(min(idx, len(lines) - 1), -1, -1):
        line = lines[i]
        if suffix in {".html", ".htm", ".vue", ".svelte"}:
            m = _HTML_ID_RE.search(line)
            if m:
                return f"#{m.group(2)}"
        elif suffix in {".css", ".scss", ".less"}:
            m = _CSS_RE.match(line)
            if m:
                return m.group(1).strip()
        else:
            m = _DEF_RE.match(line)
            if m:
                return (m.group(1) or m.group(2) or "") + "()"
    return ""


def change_shape(base_text: str, new_text: str, path: str) -> ChangeShape:
    """Which base-file lines a change touches, and in which functions / selectors / elements."""
    a, b = base_text.splitlines(), new_text.splitlines()
    suffix = Path(path).suffix.lower()
    shape = ChangeShape()
    syms: list[str] = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        start, end = (i1 + 1, i2) if i2 > i1 else (max(i1, 1), i1 + 1)
        shape.ranges.append([start, end])
        shape.removed += i2 - i1
        shape.added += j2 - j1
        for i in range(i1, max(i2, i1 + 1)):
            s = _enclosing_symbol(a, i, suffix) if a else ""
            if s:
                syms.append(s)
        for j in range(j1, j2):  # new definitions written by this change
            s = _enclosing_symbol(b[: j + 1], j, suffix)
            if s:
                syms.append(s)
    shape.symbols = list(dict.fromkeys(syms))[:20]
    return shape


def overlaps(r1: list[list[int]], r2: list[list[int]], margin: int = MARGIN) -> list[int] | None:
    for a in r1:
        for b in r2:
            if a[0] - margin <= b[1] and b[0] - margin <= a[1]:
                return [max(a[0], b[0]), min(a[1], b[1])] if max(a[0], b[0]) <= min(a[1], b[1]) else [min(a[0], b[0]), max(a[1], b[1])]
    return None


def _fmt_ranges(ranges: list[list[int]]) -> str:
    return ", ".join(f"{a}" if a == b else f"{a}-{b}" for a, b in ranges[:4]) + (" …" if len(ranges) > 4 else "")


# ---------------------------------------------------------------------------
# Claim table
# ---------------------------------------------------------------------------


def git_raw(cwd: Path, args: list[str]) -> str:
    """git output byte-exact (``_run_git`` strips it, which breaks file contents and patches)."""
    proc = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True, check=False, timeout=60, env=_git_env())
    if proc.returncode != 0:
        raise GitOperationError(f"git {' '.join(args[:3])} failed: {(proc.stderr or '').strip()[:300]}")
    return proc.stdout


def base_text(session: AgentSession, path: str, ref: str = "") -> str:
    try:
        return git_raw(Path(session.worktree_path), ["show", f"{ref or session.base_sha}:{path}"])
    except GitOperationError:
        return ""


def changed_paths(session: AgentSession) -> list[tuple[str, str]]:
    """(status, path) of every change in the worktree relative to the session base."""
    wt = Path(session.worktree_path)
    if not (wt / ".git").exists():
        return []
    out: dict[str, str] = {}
    try:
        for line in _run_git(wt, ["diff", "--name-status", session.base_sha]).splitlines():
            parts = line.split("\t")
            if len(parts) >= 2:
                out[parts[-1]] = parts[0][0]
        for line in _run_git(wt, ["ls-files", "--others", "--exclude-standard"]).splitlines():
            if line.strip():
                out[line.strip()] = "A"
    except GitOperationError:
        return []
    return sorted((s, p) for p, s in out.items())


def refresh_claims(db: Session, session: AgentSession) -> list[WorkClaim]:
    """Re-read the session's real changes from git into the claim table."""
    wt = Path(session.worktree_path)
    existing = {c.path: c for c in db.query(WorkClaim).filter(WorkClaim.session_id == session.id).all()}
    seen: set[str] = set()
    for status, path in changed_paths(session):
        seen.add(path)
        cur = ""
        if status != "D":
            p = wt / path
            try:
                cur = p.read_text(encoding="utf-8", errors="replace") if p.is_file() and p.stat().st_size < 400_000 else ""
            except OSError:
                cur = ""
        shape = change_shape(base_text(session, path) if status != "A" else "", cur, path)
        claim = existing.get(path)
        if claim is None:
            claim = WorkClaim(project_id=session.project_id, session_id=session.id, user_id=session.user_id, path=path)
            db.add(claim)
        claim.intent_id = session.intent_id
        claim.ranges = shape.ranges or [[1, 1]]
        claim.symbols = shape.symbols
        claim.lines_added, claim.lines_removed = shape.added, shape.removed
        claim.base_sha = session.base_sha
    for path, claim in existing.items():
        if path not in seen:
            db.delete(claim)
    db.flush()
    return db.query(WorkClaim).filter(WorkClaim.session_id == session.id).all()


def _user_label(db: Session, user_id: uuid.UUID, me: uuid.UUID) -> str:
    if user_id == me:
        return "Your other session"
    u = db.query(User).filter(User.id == user_id).first()
    return f"{u.full_name}'s session" if u else "Another session"


def _other_claims(db: Session, session: AgentSession, path: str) -> list[tuple[WorkClaim, AgentSession]]:
    rows = (
        db.query(WorkClaim, AgentSession)
        .join(AgentSession, AgentSession.id == WorkClaim.session_id)
        .filter(
            WorkClaim.project_id == session.project_id,
            WorkClaim.path == path,
            WorkClaim.session_id != session.id,
            AgentSession.status.in_(LIVE_STATUSES),
        )
        .all()
    )
    return [(c, s) for c, s in rows]


def sensitivity(db: Session, project_id: uuid.UUID) -> str:
    ps = db.query(ProjectSettings).filter(ProjectSettings.project_id == project_id).first()
    return (ps.conflict_sensitivity if ps else "balanced") or "balanced"


# ---------------------------------------------------------------------------
# L4 Claim Guard
# ---------------------------------------------------------------------------


@dataclass
class GuardVerdict:
    allowed: bool
    notes: list[str] = field(default_factory=list)  # told to the model in the tool result
    alerts: list[dict[str, Any]] = field(default_factory=list)
    blocked_reason: str = ""


def guard_write(db: Session, session: AgentSession, path: str, new_text: str | None) -> GuardVerdict:
    """Check a write before it is applied. ``new_text`` None means delete."""
    # opencode policies: a deny on edit from any tier (IT, project, user, CrowdCode) is final.
    try:
        cfg = project_config(db, session.project_id)
        decision = evaluate_policy(cfg.policies, "edit", path)
        if not decision.allowed:
            return GuardVerdict(False, blocked_reason=decision.reason("edit", path))
    except Exception:  # noqa: BLE001 - config problems must not stop the guard itself
        logger.warning("Policy evaluation failed in Claim Guard", exc_info=True)

    intent = db.query(Intent).filter(Intent.id == session.intent_id).first() if session.intent_id else None
    if intent is not None and intent.status == "Conflict Detected":
        return GuardVerdict(
            False,
            blocked_reason=(
                "Claim Guard: this session's intent is in a blocking conflict (L1). Writing code is paused until the "
                "conflict is resolved in Conflicts; you can keep reading files and planning."
            ),
        )

    level = sensitivity(db, session.project_id)
    shape = change_shape(base_text(session, path), new_text or "", path)
    verdict = GuardVerdict(True)
    for claim, other in _other_claims(db, session, path):
        hit = overlaps(shape.ranges, claim.ranges)
        shared_syms = sorted(set(shape.symbols) & set(claim.symbols))
        who = _user_label(db, other.user_id, session.user_id)
        other_title = other.title
        if hit or shared_syms:
            where = f"lines {_fmt_ranges([hit])}" if hit else f"{', '.join(shared_syms[:3])}"
            msg = f"{who} (\"{other_title}\") is changing {path} at {where}, the same spot as this edit."
            if level == "strict" and path not in (session.overrides or []):
                verdict.allowed = False
                verdict.blocked_reason = (
                    f"Claim Guard (L4, strict): {msg} The write was NOT applied. Tell the user and ask whether to wait, "
                    "pick a different approach, or allow it (they can press 'Allow anyway' in the session)."
                )
                verdict.alerts.append({"kind": "claim_blocked", "path": path, "other_session_id": str(other.id)})
                return verdict
            verdict.notes.append(f"Claim Guard warning (L4): {msg} Mention this to the user; the edits will collide at merge.")
            if level != "quiet" and session.intent_id and other.intent_id and session.intent_id != other.intent_id:
                record_l4_conflict(db, session, other, path, hit, shared_syms)
        else:
            verdict.notes.append(
                f"Note: {who} (\"{other_title}\") is also editing {path} (lines {_fmt_ranges(claim.ranges)}), "
                "a different part of the file."
            )
    return verdict


def record_l4_conflict(
    db: Session, a: AgentSession, b: AgentSession, path: str, hit: list[int] | None, symbols: list[str]
) -> Conflict | None:
    ia = db.query(Intent).filter(Intent.id == a.intent_id).first()
    ib = db.query(Intent).filter(Intent.id == b.intent_id).first()
    if not ia or not ib or _open_conflict_between(db, a.project_id, ia.id, ib.id):
        return None
    count = db.query(Conflict).filter(Conflict.project_id == a.project_id).count()
    target = symbols[0] if symbols else f"{path}:{hit[0]}" if hit else path
    topic = f"Two live sessions edit {target}"[:200]
    conflict = Conflict(
        project_id=a.project_id,
        conflict_code=f"CONFLICT #{count + 1:03d}",
        title=topic,
        topic=topic,
        conflict_category="Resource Conflict",
        severity="Medium",
        status="Needs Clarification",
        affected_modules=list(dict.fromkeys([*(ia.affected_modules or []), *(ib.affected_modules or [])]))[:10],
        detected_stage="L4",
        detected_by="claim-guard",
    )
    db.add(conflict)
    db.flush()
    for iid in (ia.id, ib.id):
        conflict.intent_links.append(ConflictIntent(intent_id=iid, role_in_conflict="live_edit_overlap"))
    where = f"lines {_fmt_ranges([hit])}" if hit else ", ".join(symbols[:3])
    summary = (
        f"Two agent sessions are editing the same code right now ({path}, {where}). Caught while coding, "
        "before either change reached a pull request."
    )
    db.add(
        ConflictAnalysis(
            conflict_id=conflict.id,
            summary=summary,
            actual_disagreement="Not necessarily a disagreement: both changes touch the same lines.",
            factual_vs_preference="Factual: read from both sessions' git worktrees.",
            hidden_assumptions=["Each person assumes nobody else is editing this code at the same time."],
            potential_consequences="A git merge conflict, or one change silently undoing the other.",
            recommended_resolution="Agree who goes first, or fold both changes into one session.",
            confidence_score=0.9 if hit else 0.7,
            evidence=[{"path": path, "lines": hit, "symbols": symbols, "sessions": [str(a.id), str(b.id)]}],
            provider_used="claim-guard/local-v1",
            tokens_used=0,
            conflict_type="direct_code_overlap",
            recommended_next_step="Decide the order in the discussion room.",
        )
    )
    room = DiscussionRoom(project_id=a.project_id, conflict_id=conflict.id, title=f"{conflict.conflict_code}: {topic}", status="Active", ai_summary=summary)
    db.add(room)
    db.flush()
    db.add(
        DiscussionMessage(
            room_id=room.id,
            sender_type="ai_facilitator",
            message_type="summary",
            content=(
                f"**{conflict.conflict_code} — caught at L4 (Claim Guard), while coding**\n\n"
                f"- \"{ia.title}\"\n- \"{ib.title}\"\n\nBoth sessions change `{path}` at {where}. Nothing is blocked; "
                "please agree on an order or merge the two changes."
            ),
        )
    )
    for uid in {a.user_id, b.user_id}:
        db.add(DiscussionParticipant(room_id=room.id, user_id=uid, role_label="stakeholder"))
    notify_project_members(
        db,
        project_id=a.project_id,
        user_ids=list({a.user_id, b.user_id}),
        event_type="conflict.clarification_requested",
        title=f"{conflict.conflict_code}: {topic}"[:250],
        body=summary,
        resource_type="conflict",
        resource_id=str(conflict.id),
        dedup_prefix=f"conflict:{conflict.id}:v1",
    )
    return conflict


# ---------------------------------------------------------------------------
# Alerts (shared by Claim Guard follow-up and the Drift Watcher)
# ---------------------------------------------------------------------------


def _conflict_for_intent(db: Session, intent_id: uuid.UUID) -> Conflict | None:
    return (
        db.query(Conflict)
        .join(ConflictIntent, ConflictIntent.conflict_id == Conflict.id)
        .filter(ConflictIntent.intent_id == intent_id, Conflict.status.in_(["Open", "In Discussion", "Needs Clarification"]))
        .order_by(Conflict.detected_at.desc())
        .first()
    )


def compute_alerts(db: Session, session: AgentSession, default_branch: str = "") -> list[dict[str, Any]]:
    alerts: list[dict[str, Any]] = []
    claims = db.query(WorkClaim).filter(WorkClaim.session_id == session.id).all()

    intent = db.query(Intent).filter(Intent.id == session.intent_id).first() if session.intent_id else None
    if intent is not None:
        conflict = _conflict_for_intent(db, intent.id)
        if intent.status == "Conflict Detected":
            alerts.append({
                "key": f"l1:{intent.id}:{conflict.id if conflict else ''}",
                "kind": "semantic_conflict", "severity": "high", "stage": "L1",
                "title": "Your intent conflicts with another intent",
                "detail": (f"{conflict.conflict_code}: {conflict.topic}. " if conflict else "")
                + "Code writes are paused until the conflict is resolved; reading and planning still work.",
                "conflict_id": str(conflict.id) if conflict else None,
            })
        elif conflict is not None:
            alerts.append({
                "key": f"case:{conflict.id}",
                "kind": "open_conflict", "severity": "medium", "stage": conflict.detected_stage,
                "title": f"{conflict.conflict_code} involves this intent",
                "detail": f"{conflict.topic} ({conflict.status}). Nothing is blocked.",
                "conflict_id": str(conflict.id),
            })
        if intent.status == "Draft":
            alerts.append({
                "key": f"draft:{intent.id}", "kind": "needs_clarification", "severity": "info", "stage": "L1",
                "title": "The intent needs clarification",
                "detail": "The analyser could not read the request clearly, so semantic conflict checks are limited. "
                "Describe the goal in a sentence or two (English works best offline).",
            })

    my_paths = {c.path for c in claims}
    for claim in claims:
        for other_claim, other in _other_claims(db, session, claim.path):
            hit = overlaps(claim.ranges, other_claim.ranges)
            shared = sorted(set(claim.symbols) & set(other_claim.symbols))
            who = _user_label(db, other.user_id, session.user_id)
            base = {"path": claim.path, "other_session_id": str(other.id), "other": who, "other_title": other.title}
            if hit or shared:
                where = f"lines {_fmt_ranges([hit])}" if hit else ", ".join(shared[:3])
                alerts.append({
                    **base, "key": f"same:{other.id}:{claim.path}", "kind": "same_lines", "severity": "high", "stage": "L4",
                    "title": f"{who} is editing the same code",
                    "detail": f"\"{other.title}\" changes {claim.path} at {where}. These edits will collide at merge.",
                })
            else:
                alerts.append({
                    **base, "key": f"file:{other.id}:{claim.path}", "kind": "same_file", "severity": "medium", "stage": "L3",
                    "title": f"{who} is editing {claim.path}",
                    "detail": f"\"{other.title}\" changes lines {_fmt_ranges(other_claim.ranges)}; you change "
                    f"{_fmt_ranges(claim.ranges)}. Different parts of the file, so git can usually merge both.",
                })

    # Planned work: other active intents whose L2 footprint names a file this session is changing.
    if my_paths:
        live_intents = {
            s.intent_id for s in db.query(AgentSession).filter(AgentSession.project_id == session.project_id, AgentSession.status.in_(LIVE_STATUSES)).all()
        }
        others = (
            db.query(Intent)
            .filter(Intent.project_id == session.project_id, Intent.deleted_at.is_(None), Intent.status.in_(ACTIVE_STATUSES))
            .all()
        )
        for oi in others:
            if oi.id == session.intent_id or oi.id in live_intents:
                continue
            fp = latest_footprint(db, oi)
            if not fp:
                continue
            hits = sorted(my_paths & {f["path"] for f in fp.files})
            if hits:
                who = "Your intent" if oi.contributor_id == session.user_id else _user_label(db, oi.contributor_id, session.user_id).replace("'s session", "'s intent")
                alerts.append({
                    "key": f"planned:{oi.id}:{','.join(hits)}", "kind": "planned_overlap", "severity": "low", "stage": "L2",
                    "path": hits[0], "intent_id": str(oi.id),
                    "title": f"{who} plans to change {', '.join(hits[:2])}",
                    "detail": f"\"{oi.title}\" ({oi.status}) has these files in its impact footprint but nobody is coding it yet.",
                })

    # Drift: the protected branch moved since this session started and touched the same files.
    if my_paths and default_branch and session.base_sha:
        wt = Path(session.worktree_path)
        try:
            head = _run_git(wt, ["rev-parse", default_branch])
            if head and head != session.base_sha:
                upstream = set(_run_git(wt, ["diff", "--name-only", session.base_sha, head]).splitlines())
                for path in sorted(my_paths & upstream):
                    mine = next(c for c in claims if c.path == path)
                    up = change_shape(base_text(session, path), base_text(session, path, head), path)
                    hit = overlaps(mine.ranges, up.ranges, margin=0)
                    alerts.append({
                        "key": f"drift:{head[:12]}:{path}", "kind": "upstream_changed", "path": path,
                        "severity": "high" if hit else "medium", "stage": "drift",
                        "title": f"{default_branch} changed {path} since this session started",
                        "detail": ("The same lines changed upstream: sync now and resolve before handing off."
                                   if hit else "Different lines changed upstream; sync with main to stay current."),
                        "action": "sync",
                    })
        except (GitOperationError, StopIteration):
            pass
    return alerts


def _digest(alerts: list[dict[str, Any]]) -> str:
    return hashlib.sha1("|".join(sorted(a["key"] for a in alerts)).encode()).hexdigest()[:16] if alerts else ""


def add_event(db: Session, session: AgentSession, payload: dict[str, Any]) -> SessionMessage:
    seq = (db.query(func.max(SessionMessage.seq)).filter(SessionMessage.session_id == session.id).scalar() or 0) + 1
    msg = SessionMessage(session_id=session.id, seq=seq, role="event", blocks=[payload], meta={})
    db.add(msg)
    db.flush()
    return msg


def update_alerts(db: Session, session: AgentSession, default_branch: str = "") -> list[dict[str, Any]]:
    """Recompute; store; write new ones into the transcript; push to screens. Returns the newly raised alerts."""
    alerts = compute_alerts(db, session, default_branch)
    digest = _digest(alerts)
    if digest == session.alert_digest:
        return []
    old = {a["key"] for a in session.alerts or []}
    new = [a for a in alerts if a["key"] not in old]
    session.alerts = alerts
    session.alert_digest = digest
    for a in new:
        if a["severity"] in {"high", "medium"} or a["kind"] in {"planned_overlap", "needs_clarification"}:
            add_event(db, session, {"type": "alert", **a})
    db.flush()
    ws_manager.emit_sync(
        str(session.project_id),
        "session.alerts",
        {"session_id": str(session.id), "user_id": str(session.user_id), "new": [a["key"] for a in new], "count": len(alerts)},
    )
    return new


def refresh_related(db: Session, project_id: uuid.UUID, paths: set[str], exclude: uuid.UUID, default_branch: str = "") -> None:
    """After a session changes files, re-evaluate every other live session that touches them (both sides see it)."""
    if not paths:
        return
    ids = {
        c.session_id
        for c in db.query(WorkClaim).filter(WorkClaim.project_id == project_id, WorkClaim.path.in_(paths), WorkClaim.session_id != exclude).all()
    }
    for s in db.query(AgentSession).filter(AgentSession.id.in_(ids), AgentSession.status.in_(LIVE_STATUSES)).all() if ids else []:
        update_alerts(db, s, default_branch)


def claims_board(db: Session, project_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = (
        db.query(WorkClaim, AgentSession, User)
        .join(AgentSession, AgentSession.id == WorkClaim.session_id)
        .join(User, User.id == WorkClaim.user_id)
        .filter(WorkClaim.project_id == project_id, AgentSession.status.in_(LIVE_STATUSES))
        .order_by(WorkClaim.path, WorkClaim.updated_at.desc())
        .all()
    )
    return [
        {
            "path": c.path,
            "ranges": c.ranges,
            "symbols": c.symbols,
            "lines_added": c.lines_added,
            "lines_removed": c.lines_removed,
            "session_id": str(s.id),
            "session_title": s.title,
            "session_status": s.status,
            "user": {"id": str(u.id), "full_name": u.full_name, "avatar_color": u.avatar_color},
            "updated_at": c.updated_at.isoformat() if c.updated_at else None,
        }
        for c, s, u in rows
    ]


# ---------------------------------------------------------------------------
# Drift Watcher
# ---------------------------------------------------------------------------


class DriftWatcher:
    def __init__(self, interval: float = 6.0) -> None:
        self.interval = interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.last_error = ""
        self.ticks = 0

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="crowdcode-drift-watcher", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 3.0) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout)

    def tick(self) -> int:
        from app.models.repository import Repository
        from app.services.agent_session import session_busy

        db = SessionLocal()
        changed = 0
        try:
            sessions = db.query(AgentSession).filter(AgentSession.status.in_(LIVE_STATUSES)).all()
            branches = {
                r.project_id: r.default_branch or "main"
                for r in db.query(Repository).filter(Repository.project_id.in_({s.project_id for s in sessions})).all()
            } if sessions else {}
            for s in sessions:
                if session_busy(s.id):
                    continue  # the running turn refreshes its own alerts
                if update_alerts(db, s, branches.get(s.project_id, "main")):
                    changed += 1
            db.commit()
        finally:
            db.close()
        self.ticks += 1
        return changed

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
                self.last_error = ""
            except Exception as exc:  # noqa: BLE001 - the watcher must never die
                self.last_error = str(exc)[:300]
                logger.exception("Drift watcher tick failed")
            self._stop.wait(self.interval)


drift_watcher = DriftWatcher()
