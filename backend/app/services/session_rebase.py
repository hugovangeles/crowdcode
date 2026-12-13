"""Stale work, checkpoints and agent re-application: opencode's approach, applied to people working in parallel.

opencode (v1.x) handles several sessions editing one folder with two simple ideas:

* **Stale-read guard** (``FileTime.assert``): a write is refused when the file changed after the session read it;
  the agent must read the new version and re-apply its own change on top. Nothing is merged textually.
* **Snapshots** (``Snapshot.track`` / ``SessionRevert``): the working tree is snapshotted with a shadow git index
  every step, so any turn can be undone (and redone).

In CrowdCode every person works in their own worktree, so "the file changed under me" happens when the protected
branch moves. The same two ideas become:

* :func:`checkpoint` / :func:`undo_last_turn`: a checkpoint commit (kept under ``refs/crowdcode/checkpoints``) before
  every turn; "Undo last turn" restores files and the base and removes that turn from the conversation.
* :func:`rebase_onto_main`: when syncing with the protected branch conflicts, the session moves onto the new
  branch head and its change is re-applied with a 3-way merge, cheapest step first: mechanical hunks (same change
  on both sides, both sides only adding lines) are resolved without a model; the agent then gets a *resolve*
  request for the hunks that are left; only if that fails is the session reset onto the branch for a full *redo*
  of its intent (:func:`fall_back_to_full_redo`). Both intents are given as context.
  If the two intents really contradict each other the agent must not pick a winner: it calls
  ``report_intent_conflict`` (:func:`record_intent_contradiction`) and the team decides in a discussion room.

The same redo path serves the merge gate (L5): "Resolve with agent" on a task whose PR hit a git conflict sends the
change back to the session it came from (:func:`reopen_for_merge_conflict`).
"""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.git_vcs.service import GitOperationError, _git_env, _run_git
from app.models.agent_session import AgentSession, SessionMessage, WorkClaim
from app.models.conflict import Conflict, ConflictAnalysis, ConflictIntent, DiscussionMessage, DiscussionRoom
from app.models.consensus import Decision
from app.models.execution import ExecutionTask, PullRequest
from app.models.identity import User
from app.models.intent import Intent
from app.services.realtime import ws_manager

MARKER = re.compile(r"^<<<<<<< ", re.M)


def _git(wt: Path, args: list[str], *, index: str = "", stdin: str | None = None) -> subprocess.CompletedProcess:
    env = _git_env()
    if index:
        env = {**env, "GIT_INDEX_FILE": index}
    return subprocess.run(["git", *args], cwd=str(wt), capture_output=True, text=True, check=False, timeout=120,
                          env=env, input=stdin)


# ---------------------------------------------------------------------------
# Checkpoints (opencode: Snapshot.track / restore)
# ---------------------------------------------------------------------------


def checkpoint(session: AgentSession, label: str) -> dict[str, str]:
    """Commit the whole worktree (tracked + untracked, minus ignored) without touching HEAD or the index."""
    wt = Path(session.worktree_path)
    head = _run_git(wt, ["rev-parse", "HEAD"])
    with tempfile.TemporaryDirectory() as tmp:
        idx = str(Path(tmp) / "index")
        for args in (["read-tree", "HEAD"], ["add", "-A"]):
            proc = _git(wt, args, index=idx)
            if proc.returncode != 0:
                raise GitOperationError(f"checkpoint: git {args[0]} failed: {proc.stderr.strip()[:300]}")
        tree = _git(wt, ["write-tree"], index=idx).stdout.strip()
    commit = _run_git(wt, ["commit-tree", tree, "-p", head, "-m", f"crowdcode checkpoint: {label[:120]}"])
    _run_git(wt, ["update-ref", f"refs/crowdcode/checkpoints/{str(session.id)[:8]}/{label}", commit])
    return {"commit": commit, "head": head, "base_sha": session.base_sha}


def restore_checkpoint(session: AgentSession, cp: dict[str, str]) -> None:
    wt = Path(session.worktree_path)
    _run_git(wt, ["reset", "-q", "--soft", cp["head"]])
    _run_git(wt, ["add", "-A"])  # so files created after the checkpoint are removed by read-tree -u
    _run_git(wt, ["read-tree", "-u", "--reset", f"{cp['commit']}^{{tree}}"])
    _run_git(wt, ["reset", "-q"])
    session.base_sha = cp.get("base_sha") or cp["head"]


def undo_last_turn(db: Session, session: AgentSession) -> dict[str, Any]:
    """opencode's message revert: restore the files to before the last message and drop that turn."""
    from app.services.claims import add_event, refresh_claims, update_alerts

    redo = (session.handoff or {}).get("redo")
    if redo and redo.get("checkpoint"):  # synced but not redone yet: go back to before the sync
        restore_checkpoint(session, redo["checkpoint"])
        session.handoff = {k: v for k, v in (session.handoff or {}).items() if k != "redo"}
        refresh_claims(db, session)
        update_alerts(db, session)
        add_event(db, session, {"type": "info", "text": "Undid the sync: back on the previous base with your change as it was."})
        return {"text": ""}
    msgs = (
        db.query(SessionMessage)
        .filter(SessionMessage.session_id == session.id, SessionMessage.role == "user")
        .order_by(SessionMessage.seq.desc())
        .all()
    )
    target = next((m for m in msgs if (m.meta or {}).get("checkpoint")), None)
    if target is None:
        raise ValueError("Nothing to undo yet")
    from app.services.opencode_session import revert_turn

    revert_turn(db, session, (target.meta or {}).get("opencode_message_id", ""))
    restore_checkpoint(session, target.meta["checkpoint"])
    text = "".join(b.get("text", "") for b in target.blocks or [] if b.get("type") == "text")
    db.query(SessionMessage).filter(SessionMessage.session_id == session.id, SessionMessage.seq >= target.seq).delete()
    db.flush()
    refresh_claims(db, session)
    update_alerts(db, session)
    add_event(db, session, {"type": "info", "text": "Undid the last turn: files are back to how they were before it."})
    return {"text": text}


# ---------------------------------------------------------------------------
# Who changed the same code upstream, and why
# ---------------------------------------------------------------------------


def upstream_changes(db: Session, session: AgentSession, old_base: str, new_head: str, files: list[str]) -> list[dict[str, Any]]:
    """Commits on the protected branch since the session's base that touch ``files``, with the intent behind them."""
    wt = Path(session.worktree_path)
    try:
        log = _run_git(wt, ["log", "--first-parent", "--pretty=format:%H%x09%an%x09%s", f"{old_base}..{new_head}", "--", *files])
    except GitOperationError:
        return []
    out: list[dict[str, Any]] = []
    for line in log.splitlines()[:10]:
        sha, author, subject = (line.split("\t", 2) + ["", ""])[:3]
        item: dict[str, Any] = {"sha": sha[:10], "author": author, "subject": subject}
        if m := re.match(r"Merge PR #(\d+)", subject):
            pr = db.query(PullRequest).filter(PullRequest.project_id == session.project_id, PullRequest.pr_number == int(m.group(1))).first()
            task = db.query(ExecutionTask).filter(ExecutionTask.id == pr.task_id).first() if pr else None
            dec = db.query(Decision).filter(Decision.id == task.decision_id).first() if task else None
            if dec:
                item["decision"] = f"{dec.decision_code}: {dec.final_agreed_behavior[:400]}"
                for iid in dec.related_intent_ids or []:
                    try:
                        intent = db.query(Intent).filter(Intent.id == uuid.UUID(str(iid))).first()
                    except ValueError:
                        intent = None
                    if intent:
                        owner = db.query(User).filter(User.id == intent.contributor_id).first()
                        item.setdefault("intents", []).append(
                            {"id": str(intent.id), "title": intent.title, "by": owner.full_name if owner else ""}
                        )
        out.append(item)
    return out


def _upstream_lines(upstream: list[dict[str, Any]]) -> list[str]:
    if not upstream:
        return []
    lines = ["What changed upstream in those files:"]
    for u in upstream:
        who = ", ".join(f"\"{i['title']}\" ({i['by']})" for i in u.get("intents", [])) or u["author"]
        lines.append(f"- {u['sha']} {u['subject']} — intent: {who}" + (f"; decision {u['decision']}" if u.get("decision") else ""))
    return lines


def redo_prompt(session: AgentSession, intent: Intent | None, branch: str, files: list[str], upstream: list[dict[str, Any]], where: str,
                auto_resolved: int = 0) -> str:
    """Step 1 (cheap): resolve only the conflict hunks that are left after the mechanical pass."""
    lines = [
        f"[CrowdCode, automatic] {branch} moved on while you worked, and {where} it changes the same lines as this session in: "
        + ", ".join(files) + ".",
        "The session has been rebased onto the latest " + branch + " and your change re-applied with a 3-way merge."
        + (f" {auto_resolved} mechanical conflict(s) (same change on both sides, or both sides only adding lines) were already "
           "resolved automatically." if auto_resolved else ""),
        "The conflicts that are left are marked in the files: between <<<<<<< and ======= is the current version, "
        "between ======= and >>>>>>> is this session's change.",
        "",
        "Resolve ONLY those marked hunks: for each one write the version that keeps the other change and re-applies this "
        "session's intent on top of it. Do not re-implement the feature or touch other code. Remove every conflict marker, "
        "then run run_checks and summarise what you kept from each side.",
        "If the two intents really contradict each other (both cannot be true at once, not just the same lines), do not "
        "pick a winner: call report_intent_conflict with a short explanation and stop.",
        "",
        f"This session's intent: \"{intent.title if intent else session.title}\".",
    ]
    return "\n".join(lines + _upstream_lines(upstream))


def full_redo_prompt(session: AgentSession, intent: Intent | None, branch: str, patch: str, upstream: list[dict[str, Any]]) -> str:
    """Step 2 (fallback): resolving the conflicts did not work, so implement the intent again on the new branch."""
    shown = patch if len(patch) <= 12_000 else patch[:12_000] + "\n… (truncated)"
    lines = [
        f"[CrowdCode, automatic] Resolving the conflicts with {branch} did not work (conflict markers were left), so the "
        f"session has been reset to the latest {branch} with none of its earlier edits.",
        "Implement this session's intent again from scratch on the current code: read the files as they are now, keep "
        "every change already on " + branch + ", and edit the existing files directly. Then run run_checks.",
        "If the intent now contradicts what is on " + branch + ", call report_intent_conflict with a short explanation and stop.",
        "",
        f"This session's intent: \"{intent.title if intent else session.title}\".",
        *_upstream_lines(upstream),
        "",
        "For reference only, the earlier change (made on the old base; do not apply it blindly):",
        "```diff",
        shown,
        "```",
    ]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Rebase the session onto the protected branch, leaving the rest to the agent
# ---------------------------------------------------------------------------


def rebase_onto_main(db: Session, session: AgentSession, branch: str, *, where: str = "a teammate's merged change") -> dict[str, Any]:
    """Move the session onto ``branch`` and re-apply its change 3-way.

    Returns ``{"status": "rebased" | "needs_agent", ...}``. Three steps, cheapest first:

    1. rebase + 3-way merge; mechanical hunks are resolved here with no model call (:func:`resolve_mechanical`);
    2. what is left goes to the agent as a *resolve* request: fix only the marked hunks;
    3. only if that fails, :func:`fall_back_to_full_redo` resets onto the branch and asks for a full redo.

    The caller has already tried a plain merge and found conflicts. A checkpoint is taken first, so the person can
    always go back with "Undo". With auto-merge on, steps 2 and 3 start by themselves.
    """
    from app.services.agent_session import snapshot_patch
    from app.services.claims import add_event, refresh_claims, update_alerts

    wt = Path(session.worktree_path)
    new_head = _run_git(wt, ["rev-parse", branch])
    old_base = session.base_sha
    patch = snapshot_patch(session)
    changed = sorted(set(re.findall(r"^\+\+\+ b/(.+)$", patch, re.M)) | set(re.findall(r"^--- a/(.+)$", patch, re.M)))
    cp = checkpoint(session, f"before-sync-{new_head[:8]}")
    _run_git(wt, ["reset", "-q", "--hard", new_head])
    _run_git(wt, ["clean", "-fdq"])
    session.base_sha = new_head
    apply_err = ""
    if patch.strip():
        with tempfile.NamedTemporaryFile("w", suffix=".patch", delete=False, encoding="utf-8") as fh:
            fh.write(patch)
            pfile = fh.name
        try:
            proc = _git(wt, ["apply", "--3way", "--whitespace=nowarn", pfile])
            apply_err = proc.stderr.strip() if proc.returncode != 0 else ""
        finally:
            os.unlink(pfile)
        _run_git(wt, ["reset", "-q"])
    conflicted = [f for f in changed if (wt / f).is_file() and MARKER.search((wt / f).read_text(encoding="utf-8", errors="replace"))]
    if apply_err and not conflicted:
        # 3-way could not even start (e.g. a file was deleted upstream): go back, nothing is lost.
        restore_checkpoint(session, cp)
        raise GitOperationError(f"Could not re-apply this session's change on {branch}: {apply_err[:300]}")
    auto_resolved, remaining = (resolve_mechanical(wt, conflicted, old_base, new_head, cp["commit"]) if conflicted else (0, []))
    refresh_claims(db, session)
    update_alerts(db, session, branch)
    if not remaining:
        extra = f" {auto_resolved} mechanical conflict(s) in {', '.join(conflicted)} were resolved automatically." if auto_resolved else ""
        add_event(db, session, {"type": "info", "text": f"Moved onto {branch} at {new_head[:8]}; your change re-applied cleanly.{extra}"})
        return {"status": "rebased", "base_sha": new_head, "auto_resolved": auto_resolved}
    intent = db.query(Intent).filter(Intent.id == session.intent_id).first() if session.intent_id else None
    upstream = upstream_changes(db, session, old_base, new_head, remaining)
    prompt = redo_prompt(session, intent, branch, remaining, upstream, where, auto_resolved)
    session.handoff = {**(session.handoff or {}), "redo": {
        "mode": "resolve", "prompt": prompt, "files": remaining, "checkpoint": cp, "upstream": upstream,
        "auto_resolved": auto_resolved, "old_base": old_base, "branch": branch,
    }}
    auto = schedule_auto_redo(db, session)
    add_event(db, session, {
        "type": "alert", "key": f"redo:{new_head[:12]}", "kind": "sync_conflict", "severity": "high", "stage": "drift",
        "title": "Main changed the same lines: the agent resolves the conflicts on top",
        "detail": f"Rebased onto {branch}. Still conflicting: {', '.join(remaining)}"
        + (f" ({auto_resolved} mechanical conflict(s) already resolved)" if auto_resolved else "") + ". "
        + ("The agent is resolving them now (Undo goes back)." if auto else "Press \"Let the agent resolve it\" (or Undo to go back)."),
    })
    return {"status": "needs_agent", "mode": "resolve", "files": remaining, "prompt": prompt, "upstream": upstream,
            "auto_resolved": auto_resolved, "auto_started": auto}


def fall_back_to_full_redo(db: Session, session: AgentSession, reason: str) -> dict[str, Any]:
    """Resolving the hunks did not work: reset onto the branch head and ask for the intent to be implemented again."""
    from app.services.claims import add_event, git_raw, refresh_claims, update_alerts

    redo = dict((session.handoff or {}).get("redo") or {})
    cp = redo.get("checkpoint") or {}
    wt = Path(session.worktree_path)
    branch = redo.get("branch") or "main"
    old_base = redo.get("old_base") or cp.get("base_sha") or cp.get("head", "")
    try:
        patch = git_raw(wt, ["diff", "--binary", old_base, cp["commit"]]) if cp.get("commit") and old_base else ""
    except GitOperationError:
        patch = ""
    _run_git(wt, ["reset", "-q", "--hard", session.base_sha])
    _run_git(wt, ["clean", "-fdq"])
    intent = db.query(Intent).filter(Intent.id == session.intent_id).first() if session.intent_id else None
    prompt = full_redo_prompt(session, intent, branch, patch, redo.get("upstream") or [])
    changed = sorted(set(re.findall(r"^\+\+\+ b/(.+)$", patch, re.M)))
    session.handoff = {**(session.handoff or {}), "redo": {
        **{k: v for k, v in redo.items() if k not in {"started", "prompt"}},
        "mode": "redo", "prompt": prompt, "files": changed or redo.get("files") or [], "reason": reason,
    }}
    refresh_claims(db, session)
    update_alerts(db, session, branch)
    auto = schedule_auto_redo(db, session)
    add_event(db, session, {
        "type": "alert", "key": f"full-redo:{session.base_sha[:12]}", "kind": "sync_conflict", "severity": "high", "stage": "drift",
        "title": "Resolving the conflicts did not work: the agent redoes the change on the latest main",
        "detail": f"{reason} The session is back on {branch} with a clean tree; "
        + ("the agent is implementing the intent again now (Undo restores your earlier version)." if auto
           else "press \"Let the agent redo it\" (Undo restores your earlier version)."),
    })
    return {"status": "needs_agent", "mode": "redo", "files": changed, "prompt": prompt, "auto_started": auto}


def begin_redo_turn(session: AgentSession, text: str | None = None) -> None:
    """A turn is starting while a resolve/redo request is open: that turn answers it (checked by :func:`after_redo_turn`).
    A request to match a team decision is answered only by the turn that carries it: a question typed meanwhile
    ("so what was decided?") must not count as having aligned the branch."""
    redo = (session.handoff or {}).get("redo")
    if redo and redo.get("mode") == "decision" and text is not None and text != redo.get("prompt"):
        return
    if redo and not redo.get("started"):
        session.handoff = {**session.handoff, "redo": {**redo, "started": True}}


def after_redo_turn(db: Session, session: AgentSession) -> dict[str, Any] | None:
    """After the turn that answered a resolve/redo request: done, or fall back from *resolve* to a full *redo*."""
    from app.services.claims import add_event

    redo = (session.handoff or {}).get("redo")
    if not redo or not redo.get("started"):
        return None
    intent = db.query(Intent).filter(Intent.id == session.intent_id).first() if session.intent_id else None
    wt = Path(session.worktree_path)
    left = [f for f in redo.get("files") or [] if (wt / f).is_file() and MARKER.search((wt / f).read_text(encoding="utf-8", errors="replace"))]
    if intent is not None and intent.status == "Conflict Detected":
        session.handoff = {k: v for k, v in session.handoff.items() if k != "redo"}
        return {"status": "contradiction"}
    if left and redo.get("mode", "resolve") == "resolve":
        return fall_back_to_full_redo(db, session, f"Conflict markers were still left in {', '.join(left)} after the agent's turn.")
    session.handoff = {k: v for k, v in session.handoff.items() if k != "redo"}
    if left:
        add_event(db, session, {"type": "alert", "key": f"redo-left:{session.base_sha[:12]}", "kind": "sync_conflict", "severity": "high",
                                "stage": "drift", "title": "Conflict markers are still in the files",
                                "detail": f"{', '.join(left)} still contain conflict markers. Ask the agent to fix them; nothing ships until they are gone."})
        return {"status": "markers_left", "files": left}
    add_event(db, session, {"type": "info", "text": "Conflicts with main resolved" + (" by redoing the change." if redo.get("mode") == "redo" else ".")})
    return {"status": "resolved", "mode": redo.get("mode", "resolve")}


def schedule_auto_redo(db: Session, session: AgentSession) -> bool:
    """With auto-merge on (the project default) the agent takes the resolve/redo request by itself; otherwise the
    person presses the button. Returns whether a turn was started."""
    from app.services import agent_session as svc

    redo = (session.handoff or {}).get("redo") or {}
    if not redo.get("prompt") or not svc._auto_merge_on(db, session.project_id) or not svc.agent_can_run(db, session):
        return False
    svc.start_auto_turn(session.id, session.user_id, redo["prompt"])
    return True


# ---------------------------------------------------------------------------
# Mechanical conflicts: resolved without the agent (no tokens)
# ---------------------------------------------------------------------------

_OURS, _BASE, _SEP, _THEIRS = "<<<<<<< current\n", "||||||| base\n", "=======\n", ">>>>>>> this session\n"


def _norm(lines: list[str]) -> list[str]:
    return [ln.strip() for ln in lines if ln.strip()]


def _contains_block(hay: list[str], needle: list[str]) -> bool:
    n = len(needle)
    return n == 0 or any(hay[i:i + n] == needle for i in range(len(hay) - n + 1))


def resolve_hunk(ours: list[str], base: list[str], theirs: list[str]) -> list[str] | None:
    """One diff3 hunk: return the merged lines when the conflict is mechanical, ``None`` when it needs judgement.

    Mechanical means: both sides made the same change (maybe formatted differently), or both only *inserted* lines
    at the same place (two imports, two routes registered, two entries appended to a list). Inserted blocks are
    kept in order, the protected branch's first. Anything that edits or deletes the same base lines differently
    is left for the agent.
    """
    if ours == theirs or _norm(ours) == _norm(theirs):
        return ours
    if _contains_block(ours, theirs) and theirs:
        return ours
    if _contains_block(theirs, ours) and ours:
        return theirs
    if not _norm(base):  # both sides only added lines here
        return ours + theirs
    n = len(base)
    if ours[:n] == base and theirs[:n] == base:  # both appended after the same base lines
        return base + ours[n:] + theirs[n:]
    if ours[len(ours) - n:] == base and theirs[len(theirs) - n:] == base:  # both inserted before them
        return ours[: len(ours) - n] + theirs[: len(theirs) - n] + base
    return None


def mechanical_merge(ours: str, base: str, theirs: str) -> tuple[str, int, int]:
    """3-way merge of one file. Returns ``(text, auto_resolved, left)``; unresolved hunks keep two-way markers
    (``<<<<<<< current`` / ``=======`` / ``>>>>>>> this session``) for the agent."""
    with tempfile.TemporaryDirectory() as tmp:
        paths = []
        for name, text in (("ours", ours), ("base", base), ("theirs", theirs)):
            p = Path(tmp) / name
            p.write_bytes(text.encode("utf-8", "surrogateescape"))
            paths.append(str(p))
        proc = subprocess.run(
            ["git", "merge-file", "-p", "--diff3", "-L", "current", "-L", "base", "-L", "this session", *paths],
            capture_output=True, check=False, timeout=60, env=_git_env(),
        )
    if proc.returncode < 0 or proc.returncode > 127:
        raise GitOperationError(f"git merge-file failed: {proc.stderr.decode(errors='replace')[:300]}")
    lines = proc.stdout.decode("utf-8", "surrogateescape").splitlines(keepends=True)
    out: list[str] = []
    auto = left = 0
    i = 0
    while i < len(lines):
        if lines[i] != _OURS:
            out.append(lines[i])
            i += 1
            continue
        sections: dict[str, list[str]] = {"ours": [], "base": [], "theirs": []}
        cur, j = "ours", i + 1
        while j < len(lines) and lines[j] != _THEIRS:
            if lines[j] == _BASE and cur == "ours":
                cur = "base"
            elif lines[j] == _SEP and cur in {"ours", "base"}:
                cur = "theirs"
            else:
                sections[cur].append(lines[j])
            j += 1
        merged = resolve_hunk(sections["ours"], sections["base"], sections["theirs"])
        if merged is None:
            left += 1
            out += [_OURS, *sections["ours"], _SEP, *sections["theirs"], _THEIRS]
        else:
            auto += 1
            out += merged
        i = j + 1
    return "".join(out), auto, left


def _blob(wt: Path, ref: str, path: str) -> str | None:
    proc = subprocess.run(["git", "show", f"{ref}:{path}"], cwd=str(wt), capture_output=True, check=False, timeout=60, env=_git_env())
    return proc.stdout.decode("utf-8", "surrogateescape") if proc.returncode == 0 else None


def resolve_mechanical(wt: Path, files: list[str], old_base: str, new_head: str, mine: str) -> tuple[int, list[str]]:
    """Redo the 3-way merge of ``files`` with diff3 and resolve the mechanical hunks. Returns (hunks resolved,
    files that still have conflicts). ``mine`` is a commit holding this session's version of the files."""
    auto = 0
    still: list[str] = []
    for f in files:
        ours, theirs = _blob(wt, new_head, f), _blob(wt, mine, f)
        base = _blob(wt, old_base, f) or ""
        if ours is None or theirs is None:
            still.append(f)
            continue
        text, n, left = mechanical_merge(ours, base, theirs)
        (wt / f).write_bytes(text.encode("utf-8", "surrogateescape"))
        auto += n
        if left:
            still.append(f)
    return auto, still


# ---------------------------------------------------------------------------
# The agent found a real contradiction: hand it to the team (never auto-resolve)
# ---------------------------------------------------------------------------


def record_intent_contradiction(db: Session, session: AgentSession, explanation: str) -> Conflict | None:
    redo = (session.handoff or {}).get("redo") or {}
    mine = db.query(Intent).filter(Intent.id == session.intent_id).first() if session.intent_id else None
    if mine is None:
        return None
    others: list[Intent] = []
    for u in redo.get("upstream") or []:
        for i in u.get("intents") or []:
            other = db.query(Intent).filter(Intent.id == uuid.UUID(i["id"])).first()
            if other and other.id != mine.id and other not in others:
                others.append(other)
    count = db.query(Conflict).filter(Conflict.project_id == session.project_id).count()
    files = redo.get("files") or [c.path for c in db.query(WorkClaim).filter(WorkClaim.session_id == session.id).all()]
    topic = f"Contradicting intents in {', '.join(files[:2]) or 'the same code'}"[:200]
    conflict = Conflict(
        project_id=session.project_id, conflict_code=f"CONFLICT #{count + 1:03d}", title=topic, topic=topic,
        conflict_category="Requirement Conflict", severity="High", status="Needs Clarification",
        affected_modules=list(dict.fromkeys([*(mine.affected_modules or []), *(x for o in others for x in (o.affected_modules or []))]))[:10],
        detected_stage="L5", detected_by="build-agent",
    )
    db.add(conflict)
    db.flush()
    for intent in [mine, *others]:
        conflict.intent_links.append(ConflictIntent(intent_id=intent.id, role_in_conflict="contradicting_change"))
    summary = (
        f"While re-applying \"{mine.title}\" on top of the latest branch, the build agent found that it contradicts "
        + (", ".join(f"\"{o.title}\"" for o in others) or "a change already merged")
        + f". It did not pick a winner. Agent's explanation: {explanation[:1500]}"
    )
    db.add(ConflictAnalysis(
        conflict_id=conflict.id, summary=summary, actual_disagreement=explanation[:2000],
        factual_vs_preference="Needs a team decision: the code cannot satisfy both intents as written.",
        hidden_assumptions=["Each change was made without knowing about the other."],
        potential_consequences="Merging either change as-is silently undoes the other.",
        recommended_resolution="Decide which behaviour is wanted (or a combination), then let the agent redo the change.",
        confidence_score=0.75, evidence=[{"files": files, "upstream": redo.get("upstream") or [], "session": str(session.id)}],
        provider_used="build-agent", tokens_used=0, conflict_type="intent_contradiction",
        recommended_next_step="Discuss in the room, approve a decision, then continue the session.",
    ))
    room = DiscussionRoom(project_id=session.project_id, conflict_id=conflict.id, title=f"{conflict.conflict_code}: {topic}",
                          status="Active", ai_summary=summary)
    db.add(room)
    db.flush()
    db.add(DiscussionMessage(room_id=room.id, sender_type="ai_facilitator", message_type="summary",
                             content=f"**{conflict.conflict_code} — found while re-applying a change (L5)**\n\n{summary}"))
    mine.status = "Conflict Detected"
    db.flush()
    ws_manager.emit_sync(str(session.project_id), "conflict.created", {"conflict_id": str(conflict.id), "stage": "L5"})
    return conflict


# ---------------------------------------------------------------------------
# Merge gate (L5): send a conflicted hand-off back to its session
# ---------------------------------------------------------------------------


def reopen_for_merge_conflict(db: Session, task: ExecutionTask, user: User) -> tuple[AgentSession, dict[str, Any]]:
    from app.services.agent_session import _project_branch, ensure_worktree, handed_off_session_for

    dec = db.query(Decision).filter(Decision.id == task.decision_id).first()
    session = handed_off_session_for(db, (dec.related_intent_ids if dec else None) or [])
    if session is None:
        raise ValueError("This task did not come from an agent session; use Retry instead")
    if session.user_id != user.id:
        owner = db.query(User).filter(User.id == session.user_id).first()
        raise PermissionError(f"Only {owner.full_name if owner else 'the session owner'} can reopen their session")
    session.status = "active"
    session.handoff = {"reopened_for_task": str(task.id)}
    ensure_worktree(db, session)
    branch = _project_branch(db, session.project_id)
    wt = Path(session.worktree_path)
    _run_git(wt, ["reset", "-q"])
    pr = (db.query(PullRequest).filter(PullRequest.task_id == task.id).order_by(PullRequest.created_at.desc()).first())
    where = f"the merge gate of PR #{pr.pr_number} found that a change merged meanwhile" if pr else "the merge gate found that a merged change"
    result = rebase_onto_main(db, session, branch, where=where)
    return session, result
