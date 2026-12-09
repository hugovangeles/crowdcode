"""Guided tutorial: a sandbox project where simulated teammates (Jimmy, Bear, Olivia) act alongside the learner.

The walkthrough follows docs/tutorial-html-landing-page.md: several people change one HTML landing page and
CrowdCode catches an L0 draft hint, an L1 semantic conflict, two L2 footprint overlaps, an L4 live edit overlap between
two agent sessions and an L5 merge conflict.

Everything runs on the offline `local_dev` rules, so the tutorial never needs an LLM key. The limits of those rules
are handled here instead of being left to the learner:
- prompts are offered pre-written in English (the local analyser only reads English words);
- the sandbox repository ships an `app.js` with one setup function per page section, so L2 has code to compare;
- the L5 merge conflict is staged automatically: a teammate commits to `main` directly once PR #2 is waiting.

Progress is evaluated lazily: every read of the tutorial state runs `tick()`, which checks whether the learner's
current step is done, lets the teammates react, and moves on. Each step can also be done for the learner
("do it for me"), which is what the automated test uses to run the whole walkthrough.
"""

from __future__ import annotations

import re
import threading
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.api.deps import get_project_with_roles
from app.core.config import get_settings
from app.git_vcs.service import _run_git
from app.models.conflict import Conflict, ConflictIntent
from app.models.consensus import Decision, DecisionApproval, ResolutionProposal
from app.models.execution import ExecutionTask, PullRequest
from app.models.identity import OrganizationMember, Project, ProjectMember, ProjectSettings, User
from app.models.intent import Intent
from app.models.repository import Repository
from app.models.tutorial import TutorialSession
from app.services.footprint import latest_footprint
from app.services.intent_engine import create_intent_record

PROJECT_RULE = "- The page must not load external scripts from a CDN."

TEAMMATES = {
    "jimmy": {"name": "Jimmy", "role": "Front-end engineer (developer)"},
    "bear": {"name": "Bear", "role": "Product owner (product_owner, developer)"},
    "observer": {"name": "Olivia", "role": "Observer (read-only)"},
}

PROMPTS = {
    "cdn": "The page must load external scripts from a CDN for an image carousel.",
    "footer": "Add a contact form with name and email fields to the site footer.",
    "header": "Change the site header background colour to dark blue and make the title text white.",
    "footer_dup": "Add a contact form with name, email and message fields to the site footer.",
    "popup_open": "The newsletter popup must open automatically when the page loads.",
    "popup_not": "The newsletter popup must not open automatically when the page loads; show a subscribe button instead.",
    "search": "Add a search box to the site header next to the logo.",
    "olivia": "Make the hero headline bigger on the landing page.",
    "live_edit": "Make the header text dark grey instead of black: in style.css replace `color: #111111` with `color: #333333`",
}

STEP_ORDER = [
    "welcome",
    "l0_draft",
    "submit_footer",
    "duplicate",
    "l1_conflict",
    "vote",
    "l2_header",
    "l4_live",
    "approve_footer",
    "execute_footer",
    "merge_pr1",
    "ship_header",
    "l5_merge",
    "analytics",
    "done",
]

_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


def _lock(session_id: uuid.UUID) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(str(session_id), threading.Lock())


class TutorialError(ValueError):
    pass


# ---------------------------------------------------------------------------
# Sandbox repository
# ---------------------------------------------------------------------------

INDEX_HTML = """<!DOCTYPE html>
<html lang="zh-Hant">
<head><meta charset="utf-8"><title>CrowdCode Landing Page</title><link rel="stylesheet" href="style.css"></head>
<body>
  <header id="site-header"><img src="logo.png" alt="logo" class="logo"><h1 class="title">CrowdCode</h1></header>
  <section id="hero"><h2 class="headline">Align intent before you write code</h2><button id="cta">Get started</button></section>
  <section id="newsletter"><div id="newsletter-popup" hidden>Subscribe to our newsletter</div></section>
  <footer id="site-footer"><p>&copy; 2026 CrowdCode</p></footer>
  <script src="app.js"></script>
</body>
</html>
"""

STYLE_CSS = """#site-header { background: #ffffff; color: #111111; display: flex; gap: 1rem; }
.headline { font-size: 2rem; }
#site-footer { padding: 1rem; color: #666666; }
"""

APP_JS = """// Landing page behaviour. Each section has its own setup function.
function setupHeader() {
  const header = document.getElementById("site-header");
  header.dataset.ready = "true";
}

function setupHero() {
  const cta = document.getElementById("cta");
  cta.addEventListener("click", () => window.scrollTo(0, 600));
}

function setupNewsletter() {
  const popup = document.getElementById("newsletter-popup");
  popup.hidden = true;
}

function setupFooter() {
  const footer = document.getElementById("site-footer");
  footer.dataset.year = String(new Date().getFullYear());
}

setupHeader();
setupHero();
setupNewsletter();
setupFooter();
"""


def _tutorial_repo_dir(project: Project) -> Path:
    return Path(get_settings().managed_repos_dir) / f"tutorial-{str(project.id)[:8]}"


def _create_sandbox_repo(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    (path / "index.html").write_text(INDEX_HTML, encoding="utf-8")
    (path / "style.css").write_text(STYLE_CSS, encoding="utf-8")
    (path / "app.js").write_text(APP_JS, encoding="utf-8")
    (path / ".gitignore").write_text("__pycache__/\n.pytest_cache/\n", encoding="utf-8")
    _run_git(path, ["init"])
    _run_git(path, ["add", "."])
    _run_git(path, ["commit", "-m", "Initial landing page"])
    if _run_git(path, ["rev-parse", "--abbrev-ref", "HEAD"]) != "main":
        _run_git(path, ["branch", "-M", "main"])


# ---------------------------------------------------------------------------
# Creating a tutorial
# ---------------------------------------------------------------------------


def _teammate_users(db: Session) -> dict[str, User]:
    users = {u.username: u for u in db.query(User).filter(User.username.in_(list(TEAMMATES))).all()}
    missing = [u for u in TEAMMATES if u not in users]
    if missing:
        raise TutorialError(
            "Demo accounts not found: " + ", ".join(missing) + ". Run `.venv/bin/python -m app.seed` in backend/ first."
        )
    return users


def start_tutorial(db: Session, user: User) -> TutorialSession:
    if user.username in TEAMMATES:
        raise TutorialError(
            f"In the tutorial, {TEAMMATES[user.username]['name']} is a simulated teammate. "
            "Start the tutorial as ben or with an account you registered yourself."
        )
    mates = _teammate_users(db)
    om = (
        db.query(OrganizationMember)
        .filter(
            OrganizationMember.user_id == user.id,
            OrganizationMember.role.in_(["organization_owner", "project_admin", "product_owner", "developer"]),
        )
        .order_by(OrganizationMember.created_at)
        .first()
    )
    if not om:
        raise TutorialError("You are not in an organization where you can create projects, so the tutorial cannot start.")

    # Previous tutorials of this user stay as they are, but only the newest one is "active".
    for old in db.query(TutorialSession).filter(TutorialSession.user_id == user.id, TutorialSession.status == "active").all():
        old.status = "dismissed"

    from app.api.routes.orgs_projects import create_project
    from app.schemas.identity import ProjectCreateRequest

    count = db.query(TutorialSession).filter(TutorialSession.user_id == user.id).count()
    out = create_project(
        ProjectCreateRequest(
            organization_id=om.organization_id,
            name=f"Tutorial: HTML Landing Page{f' #{count + 1}' if count else ''}",
            description="Tutorial sandbox: simulated teammates Jimmy, Bear and Olivia edit one HTML page with you.",
        ),
        current_user=user,
        db=db,
    )
    project = db.query(Project).filter(Project.id == out.id).first()

    for uname, roles in (("jimmy", ["developer"]), ("bear", ["product_owner", "developer"]), ("observer", ["observer"])):
        db.add(ProjectMember(project_id=project.id, user_id=mates[uname].id, roles=roles))

    ps = db.query(ProjectSettings).filter(ProjectSettings.project_id == project.id).first()
    ps.project_rule = PROJECT_RULE
    ps.preferred_llm_provider = "local_dev"  # deterministic: the tutorial must behave the same with or without keys
    ps.preferred_coding_agent = "local_workspace_agent"  # likewise: never depends on opencode being installed
    ps.conflict_sensitivity = "balanced"
    ps.execution_mode = "strict_sequential"

    repo_dir = _tutorial_repo_dir(project)
    _create_sandbox_repo(repo_dir)
    db.add(
        Repository(
            project_id=project.id,
            provider="local_git",
            repo_name=f"tutorial/{project.slug}",
            remote_url="",
            local_path=str(repo_dir),
            default_branch="main",
            protected_branches=["main"],
            is_connected=True,
            last_synced_at=datetime.now(UTC),
        )
    )

    ts = TutorialSession(user_id=user.id, project_id=project.id, step_key="welcome", status="active", state={}, messages=[])
    db.add(ts)
    db.flush()
    ctx = _Ctx(db, ts)
    ctx.say(
        "system",
        "Tutorial project ready: a small site with index.html, style.css and app.js. "
        "Project rule: the page must not load external scripts from a CDN.",
    )
    ctx.say("jimmy", "Hi! I'm Jimmy, I do the front end. A few of us are working on this landing page together today.")
    ctx.say("bear", "I'm Bear, the product owner. I can vote on decisions, and I'll review PRs too.")
    ctx.say("observer", "I'm Olivia. I'm just watching: my account is read-only.")
    _enter_step(ctx)
    db.commit()
    db.refresh(ts)
    return ts


def active_session(db: Session, user: User) -> TutorialSession | None:
    return (
        db.query(TutorialSession)
        .filter(TutorialSession.user_id == user.id, TutorialSession.status.in_(["active", "completed"]))
        .order_by(TutorialSession.created_at.desc())
        .first()
    )


def session_for_project(db: Session, project_id: uuid.UUID) -> TutorialSession | None:
    return db.query(TutorialSession).filter(TutorialSession.project_id == project_id).first()


def note_l0_hints(db: Session, project_id: uuid.UUID, user: User, hints: list[dict[str, Any]]) -> None:
    """Called by the L0 precheck endpoint: remembers that the learner saw a project-rule hint."""
    ts = session_for_project(db, project_id)
    if not ts or ts.user_id != user.id or ts.status != "active":
        return
    if any(h.get("kind") == "project_rule" for h in hints) and not ts.state.get("l0_seen"):
        ts.state = {**ts.state, "l0_seen": True}
        db.commit()


# ---------------------------------------------------------------------------
# Step machinery
# ---------------------------------------------------------------------------


class _Ctx:
    def __init__(self, db: Session, ts: TutorialSession) -> None:
        self.db = db
        self.ts = ts
        self._users: dict[str, User] = {}

    # --- people -------------------------------------------------------------
    @property
    def me(self) -> User:
        return self.db.query(User).filter(User.id == self.ts.user_id).first()

    def mate(self, uname: str) -> User:
        if uname not in self._users:
            self._users[uname] = self.db.query(User).filter(User.username == uname).first()
        return self._users[uname]

    @property
    def project_id(self) -> uuid.UUID:
        return self.ts.project_id

    # --- state --------------------------------------------------------------
    def get(self, key: str, default: Any = None) -> Any:
        return (self.ts.state or {}).get(key, default)

    def set(self, **kwargs: Any) -> None:
        self.ts.state = {**(self.ts.state or {}), **kwargs}

    def say(self, who: str, text: str, tone: str = "info") -> None:
        msgs = list(self.ts.messages or [])
        msgs.append(
            {
                "id": uuid.uuid4().hex[:12],
                "who": who,
                "text": text,
                "tone": tone,
                "step": self.ts.step_key,
                "at": datetime.now(UTC).isoformat(),
            }
        )
        self.ts.messages = msgs[-200:]

    # --- lookups ------------------------------------------------------------
    def intent(self, key: str) -> Intent | None:
        iid = self.get(f"intent_{key}")
        return self.db.query(Intent).filter(Intent.id == uuid.UUID(iid)).first() if iid else None

    def conflict(self, key: str) -> Conflict | None:
        cid = self.get(f"conflict_{key}")
        return self.db.query(Conflict).filter(Conflict.id == uuid.UUID(cid)).first() if cid else None

    def intent_ids(self) -> set[str]:
        return {str(i.id) for i in self.db.query(Intent.id).filter(Intent.project_id == self.project_id).all()}

    def decision_for(self, intent: Intent | None) -> Decision | None:
        if not intent:
            return None
        for d in (
            self.db.query(Decision)
            .filter(Decision.project_id == self.project_id)
            .order_by(Decision.created_at.desc())
            .all()
        ):
            if str(intent.id) in (d.related_intent_ids or []):
                return d
        return None

    def task_for(self, decision: Decision | None) -> ExecutionTask | None:
        if not decision:
            return None
        return (
            self.db.query(ExecutionTask)
            .filter(ExecutionTask.decision_id == decision.id)
            .order_by(ExecutionTask.created_at.desc())
            .first()
        )

    def pr_for(self, task: ExecutionTask | None) -> PullRequest | None:
        if not task:
            return None
        return (
            self.db.query(PullRequest).filter(PullRequest.task_id == task.id).order_by(PullRequest.pr_number.desc()).first()
        )

    # --- teammate actions ---------------------------------------------------
    def submit_as(self, uname: str, prompt_key: str, state_key: str) -> tuple[Intent, dict[str, Any] | None]:
        intent, analysis = create_intent_record(
            self.db,
            project_id=self.project_id,
            contributor_id=self.mate(uname).id,
            original_prompt=PROMPTS[prompt_key],
            priority="medium",
        )
        self.db.flush()
        self.set(**{f"intent_{state_key}": str(intent.id)})
        return intent, analysis


def _conflicts_with(db: Session, intent_id: uuid.UUID, stage: str | None = None) -> list[Conflict]:
    links = db.query(ConflictIntent).filter(ConflictIntent.intent_id == intent_id).all()
    if not links:
        return []
    q = db.query(Conflict).filter(Conflict.id.in_([l.conflict_id for l in links]))
    if stage:
        q = q.filter(Conflict.detected_stage == stage)
    return q.order_by(Conflict.detected_at).all()


def _footprint_summary(db: Session, intent: Intent | None) -> str:
    if not intent:
        return ""
    fp = latest_footprint(db, intent)
    if not fp:
        return "no footprint found"
    files = sorted({f.get("path", "") for f in (fp.files or []) if f.get("path")})
    syms = sorted({s.get("name", "") for s in (fp.symbols or []) if s.get("name")})
    parts = []
    if files:
        parts.append("files " + ", ".join(files[:4]))
    if syms:
        parts.append("functions " + ", ".join(syms[:4]))
    return "; ".join(parts) or "no footprint found"


def _has_cjk(text: str) -> bool:
    return bool(re.search(r"[㐀-鿿]", text or ""))


def _new_user_intents(ctx: _Ctx) -> list[Intent]:
    seen = set(ctx.get("seen_intents", []))
    rows = (
        ctx.db.query(Intent)
        .filter(Intent.project_id == ctx.project_id, Intent.contributor_id == ctx.ts.user_id)
        .order_by(Intent.created_at)
        .all()
    )
    return [i for i in rows if str(i.id) not in seen]


def _react_to_wrong_prompt(ctx: _Ctx, intent: Intent, expected_key: str) -> None:
    """Feedback when the learner submits their own wording instead of the tutorial's prompt."""
    commented = set(ctx.get("commented_intents", []))
    if str(intent.id) in commented:
        return
    commented.add(str(intent.id))
    ctx.set(commented_intents=sorted(commented))
    if _has_cjk(intent.original_prompt):
        ctx.say(
            "system",
            f"Got your prompt, but it isn't in English, so it ended up as {intent.status}. Without an LLM key "
            "the local rules only read English. Use \"Fill the prompt box\" in the panel for this step.",
            "warning",
        )
    else:
        ctx.say(
            "system",
            f"Got your prompt (status {intent.status}), but it isn't the one this step needs. The local rules "
            f"match keywords, so press \"Fill the prompt box\" and submit: {PROMPTS[expected_key]}",
            "warning",
        )


class Step:
    def __init__(
        self,
        key: str,
        title: str,
        body: Callable[[_Ctx], str],
        *,
        stage: str = "",
        kind: str = "action",  # action | observe | wait
        prefill: str | None = None,
        prefill_zh: str = "",
        goto: Callable[[_Ctx], tuple[str, str] | None] | None = None,
        enter: Callable[[_Ctx], None] | None = None,
        check: Callable[[_Ctx], bool] | None = None,
        complete: Callable[[_Ctx], None] | None = None,
        auto: Callable[[_Ctx], None] | None = None,
        waiting: Callable[[_Ctx], str] | None = None,
    ) -> None:
        self.key = key
        self.title = title
        self.body = body
        self.stage = stage
        self.kind = kind
        self.prefill = prefill
        self.prefill_zh = prefill_zh
        self.goto = goto
        self.enter = enter
        self.check = check
        self.complete = complete
        self.auto = auto
        self.waiting = waiting


# --- step: l0 ---------------------------------------------------------------


def _l0_check(ctx: _Ctx) -> bool:
    return bool(ctx.get("l0_seen"))


def _l0_complete(ctx: _Ctx) -> None:
    ctx.say(
        "jimmy",
        "See the yellow L0 hint? I wanted to load a carousel library from a CDN, but that breaks the project rule. "
        "Good thing I was warned while still typing, so I'm dropping the idea. L0 only checks as you type: nothing "
        "is stored and nobody is notified. Clear the box, no need to submit it.",
        "success",
    )


def _l0_auto(ctx: _Ctx) -> None:
    ctx.set(l0_seen=True)


# --- step: submit footer -----------------------------------------------------


def _footer_enter(ctx: _Ctx) -> None:
    ctx.set(seen_intents=sorted(ctx.intent_ids()))


def _footer_check(ctx: _Ctx) -> bool:
    for intent in _new_user_intents(ctx):
        text = intent.original_prompt.lower()
        if "footer" in text and ("contact" in text or "form" in text) and intent.status not in {"Draft"}:
            ctx.set(intent_footer=str(intent.id))
            return True
        _react_to_wrong_prompt(ctx, intent, "footer")
    return False


def _footer_complete(ctx: _Ctx) -> None:
    mine = ctx.intent("footer")
    ctx.say(
        "system",
        f"Your prompt is in: status {mine.status if mine else '?'}, no conflicts. L2 footprint: "
        f"{_footprint_summary(ctx.db, mine)}. CrowdCode works out which code a request will touch before anyone writes any.",
        "success",
    )
    header, _ = ctx.submit_as("jimmy", "header", "header")
    ctx.say(
        "jimmy",
        f"I submitted one too: dark blue header with white title text. My footprint is {_footprint_summary(ctx.db, header)}, "
        "which doesn't overlap your footer, so both requests are Ready and we can work in parallel.",
    )


def _footer_auto(ctx: _Ctx) -> None:
    _submit_as_me(ctx, "footer")


def _submit_as_me(ctx: _Ctx, prompt_key: str) -> None:
    create_intent_record(ctx.db, project_id=ctx.project_id, contributor_id=ctx.ts.user_id, original_prompt=PROMPTS[prompt_key], priority="medium")
    ctx.db.flush()


# --- step: duplicate ----------------------------------------------------------


def _dup_enter(ctx: _Ctx) -> None:
    dup, analysis = ctx.submit_as("bear", "footer_dup", "footer_dup")
    l2 = _conflicts_with(ctx.db, dup.id, "L2")
    if l2:
        ctx.set(conflict_footer=str(l2[-1].id))
    rel = (analysis or {}).get("relationship", "")
    dup_note = "CrowdCode flagged it as a possible duplicate of yours. " if rel == "duplicate" else ""
    code = l2[-1].conflict_code if l2 else "an L2 conflict"
    ctx.say(
        "bear",
        f"I just submitted \"{PROMPTS['footer_dup']}\" without noticing you already had. {dup_note}"
        f"We both change the footer, so the L2 footprint check opened {code} (Resource Conflict). "
        "It doesn't block anyone, it just tells us to coordinate before code is written. Have a look on the Conflicts page.",
        "warning",
    )


def _dup_goto(ctx: _Ctx) -> tuple[str, str] | None:
    c = ctx.conflict("footer")
    return (f"/conflicts/{c.id}", f"Open {c.conflict_code}") if c else ("/conflicts", "Open Conflicts")


# --- step: l1 conflict --------------------------------------------------------


def _l1_enter(ctx: _Ctx) -> None:
    ctx.submit_as("jimmy", "popup_open", "popup_open")
    ctx.set(seen_intents=sorted(ctx.intent_ids()))
    ctx.say(
        "jimmy",
        f"New request from me: \"{PROMPTS['popup_open']}\" Pop the newsletter up as soon as the page loads, "
        "sign-ups will go way up!",
    )


def _l1_check(ctx: _Ctx) -> bool:
    for intent in _new_user_intents(ctx):
        text = intent.original_prompt.lower()
        if "newsletter" in text or "popup" in text:
            l1 = _conflicts_with(ctx.db, intent.id, "L1")
            if l1:
                ctx.set(intent_popup_not=str(intent.id), conflict_popup=str(l1[-1].id))
                return True
        _react_to_wrong_prompt(ctx, intent, "popup_not")
    return False


def _l1_complete(ctx: _Ctx) -> None:
    c = ctx.conflict("popup")
    ctx.say(
        "jimmy",
        f"Uh-oh, we directly contradict each other: {c.conflict_code if c else 'a conflict'}, an L1 semantic conflict "
        f"({c.conflict_category if c else ''}). It was caught the moment you submitted: both requests are on hold as "
        "Conflict Detected, so nobody can send them to the coding agent. The AI facilitator opened a discussion room with some options.",
        "warning",
    )


def _l1_auto(ctx: _Ctx) -> None:
    _submit_as_me(ctx, "popup_not")


# --- step: vote ---------------------------------------------------------------


def _latest_proposal(ctx: _Ctx, conflict: Conflict | None) -> ResolutionProposal | None:
    if not conflict:
        return None
    return (
        ctx.db.query(ResolutionProposal)
        .filter(ResolutionProposal.conflict_id == conflict.id)
        .order_by(ResolutionProposal.version.desc())
        .first()
    )


def _my_vote(ctx: _Ctx, proposal: ResolutionProposal | None) -> DecisionApproval | None:
    if not proposal:
        return None
    return (
        ctx.db.query(DecisionApproval)
        .filter(
            DecisionApproval.proposal_id == proposal.id,
            DecisionApproval.user_id == ctx.ts.user_id,
            DecisionApproval.proposal_version == proposal.version,
        )
        .first()
    )


def _vote_check(ctx: _Ctx) -> bool:
    proposal = _latest_proposal(ctx, ctx.conflict("popup"))
    vote = _my_vote(ctx, proposal)
    if not vote:
        return False
    if vote.decision_choice != "approve":
        if not ctx.get("vote_reject_noted"):
            ctx.set(vote_reject_noted=True)
            ctx.say("jimmy", "You rejected it, so the proposal went back to discussion. We still need to agree on something: pick an option and press Approve.", "warning")
        return False
    return True


def _vote_complete(ctx: _Ctx) -> None:
    from app.services.consensus import cast_proposal_vote

    proposal = _latest_proposal(ctx, ctx.conflict("popup"))
    vote = _my_vote(ctx, proposal)
    option = vote.selected_option_key or proposal.recommended_option_key or ""
    _, roles = get_project_with_roles(ctx.db, ctx.project_id, ctx.mate("jimmy"))
    res = cast_proposal_vote(
        ctx.db,
        proposal=proposal,
        user=ctx.mate("jimmy"),
        user_roles=roles,
        choice="approve",
        selected_option_key=option or None,
        comment="Tutorial teammate: agreed",
    )
    agree = " (the one the AI recommended)" if option and option == proposal.recommended_option_key else ""
    ctx.say("jimmy", f"You picked Option {option}{agree}. Works for me, I voted Approve too.")
    decision = res.get("decision")
    if decision:
        ctx.set(decision_popup=str(decision.id))
        ctx.say(
            "system",
            f"Both parties (you and Jimmy) agreed and a product owner approved, so the proposal passed and became the "
            f"immutable decision record {decision.decision_code}. The AI's recommendation is only advice: human votes are what count.",
            "success",
        )
    else:
        ev = res.get("evaluation", {})
        ctx.say("system", f"Proposal status: {res.get('proposal_status')}. Still missing: {ev.get('missing_roles')} {ev.get('missing_stakeholders')}", "warning")


def _vote_auto(ctx: _Ctx) -> None:
    from app.services.consensus import cast_proposal_vote

    proposal = _latest_proposal(ctx, ctx.conflict("popup"))
    if not proposal:
        raise TutorialError("No proposal found for this conflict")
    _, roles = get_project_with_roles(ctx.db, ctx.project_id, ctx.me)
    cast_proposal_vote(
        ctx.db,
        proposal=proposal,
        user=ctx.me,
        user_roles=roles,
        choice="approve",
        selected_option_key=proposal.recommended_option_key or None,
    )


def _vote_goto(ctx: _Ctx) -> tuple[str, str] | None:
    c = ctx.conflict("popup")
    return (f"/conflicts/{c.id}", f"Open {c.conflict_code}") if c else ("/conflicts", "Open Conflicts")


# --- step: l2 header + Olivia ------------------------------------------------


def _l2_enter(ctx: _Ctx) -> None:
    search, _ = ctx.submit_as("bear", "search", "search")
    l2 = _conflicts_with(ctx.db, search.id, "L2")
    if l2:
        ctx.set(conflict_header=str(l2[-1].id))
    code = l2[-1].conflict_code if l2 else "an L2 conflict"
    overlap = _footprint_summary(ctx.db, search)
    ctx.say(
        "bear",
        f"I want a search box in the header. CrowdCode says my request and Jimmy's header colours touch the same code "
        f"({overlap}) and opened {code}. That's L2: we know we'll collide before any code exists. My request is still Ready, nothing is blocked.",
        "warning",
    )
    try:
        get_project_with_roles(ctx.db, ctx.project_id, ctx.mate("observer"), required_roles={"project_admin", "product_owner", "developer"})
        ctx.say("observer", "Wait, I could submit a request? That shouldn't happen.", "warning")
    except HTTPException as exc:
        ctx.say(
            "observer",
            f"I tried to suggest \"{PROMPTS['olivia']}\" and got blocked ({exc.status_code}: {exc.detail}). "
            "Observers can look but can't submit, vote or merge.",
        )


def _l2_goto(ctx: _Ctx) -> tuple[str, str] | None:
    c = ctx.conflict("header")
    return (f"/conflicts/{c.id}", f"Open {c.conflict_code}") if c else ("/conflicts", "Open Conflicts")


# --- step: l4 live edit (agent sessions) -------------------------------------


def _l4_enter(ctx: _Ctx) -> None:
    """Jimmy codes his header colours in an agent session: his edit to style.css becomes a live claim."""
    from app.models.agent_session import AgentSession
    from app.services.agent_session import add_message, create_session, run_tool
    from app.services.claims import refresh_claims

    header = ctx.intent("header")
    s = create_session(ctx.db, ctx.project_id, ctx.mate("jimmy"), "Dark blue header with white title")
    s.intent_id = header.id if header else None
    add_message(ctx.db, s, "user", [{"type": "text", "text": PROMPTS["header"]}])
    out = run_tool(ctx.db, s, "edit_file", {"path": "style.css", "old_string": "background: #ffffff", "new_string": "background: #0b1f44"})
    refresh_claims(ctx.db, s)
    ctx.set(jimmy_session=str(s.id), seen_sessions=[str(x.id) for x in ctx.db.query(AgentSession).filter(AgentSession.project_id == ctx.project_id).all()])
    ctx.say(
        "jimmy",
        "I'm coding my header colours right now in an agent session (Prompts). My agent just changed "
        f"line 1 of style.css ({'ok' if not out.get('is_error') else out.get('content')}). You can see it on the claim board on the right.",
    )


def _learner_live_sessions(ctx: _Ctx) -> list:
    from app.models.agent_session import AgentSession

    return (
        ctx.db.query(AgentSession)
        .filter(AgentSession.project_id == ctx.project_id, AgentSession.user_id == ctx.ts.user_id)
        .all()
    )


def _l4_check(ctx: _Ctx) -> bool:
    return any(any(a.get("kind") == "same_lines" for a in (s.alerts or [])) for s in _learner_live_sessions(ctx))


def _l4_complete(ctx: _Ctx) -> None:
    from app.models.agent_session import AgentSession
    from app.services.agent_session import close_session

    ctx.say(
        "system",
        "That red L4 alert came from Claim Guard while your agent was editing, not at merge time: two live sessions changed "
        "the same line of style.css. Both of you got the alert at once, and the transcript tells the agent too.",
        "success",
    )
    js = ctx.db.query(AgentSession).filter(AgentSession.id == uuid.UUID(ctx.get("jimmy_session"))).first() if ctx.get("jimmy_session") else None
    if js:
        close_session(ctx.db, js)
    for s in _learner_live_sessions(ctx):
        close_session(ctx.db, s)
    ctx.say(
        "jimmy",
        "Saw it on my side too. Let's not race: I closed my session and you can close yours (I did it for both of us). "
        "The header colours will go through the normal approve-and-execute path in a minute.",
    )


def _l4_auto(ctx: _Ctx) -> None:
    from app.services.agent_session import add_message, create_session, run_tool
    from app.services.claims import refresh_claims, refresh_related, update_alerts

    s = create_session(ctx.db, ctx.project_id, ctx.me, "")
    intent, _ = create_intent_record(ctx.db, project_id=ctx.project_id, contributor_id=ctx.ts.user_id, original_prompt=PROMPTS["live_edit"], priority="medium")
    s.intent_id, s.title = intent.id, intent.title
    add_message(ctx.db, s, "user", [{"type": "text", "text": PROMPTS["live_edit"]}])
    run_tool(ctx.db, s, "edit_file", {"path": "style.css", "old_string": "color: #111111", "new_string": "color: #333333"})
    refresh_claims(ctx.db, s)
    update_alerts(ctx.db, s, "main")
    refresh_related(ctx.db, ctx.project_id, {"style.css"}, s.id, "main")
    ctx.db.flush()


# --- step: approve footer -----------------------------------------------------


def _approve_footer_check(ctx: _Ctx) -> bool:
    d = ctx.decision_for(ctx.intent("footer"))
    if d:
        ctx.set(decision_footer=str(d.id))
    return bool(d)


def _approve_footer_complete(ctx: _Ctx) -> None:
    d = ctx.decision_for(ctx.intent("footer"))
    ctx.say(
        "bear",
        f"Nice: the footer request had no semantic conflict, so you approved it directly as product owner and got "
        f"{d.decision_code}. The overlap with my duplicate is only an L2 heads-up, it doesn't block approval.",
        "success",
    )


def _approve_intent_as_me(ctx: _Ctx, intent: Intent | None) -> None:
    from app.api.routes.intents import approve_non_conflicting_intent

    if not intent:
        raise TutorialError("Could not find the request to approve")
    approve_non_conflicting_intent(intent.id, current_user=ctx.me, db=ctx.db)


# --- step: execute footer -----------------------------------------------------


def _execute_check(ctx: _Ctx, intent_key: str) -> bool:
    return bool(ctx.task_for(ctx.decision_for(ctx.intent(intent_key))))


def _execute_as_me(ctx: _Ctx, intent_key: str) -> None:
    from app.api.routes.execution import ExecuteDecisionRequest, execute_decision

    d = ctx.decision_for(ctx.intent(intent_key))
    if not d:
        raise TutorialError("This request has no decision record yet")
    if not ctx.task_for(d):
        execute_decision(d.id, ExecuteDecisionRequest(auto_run=False), current_user=ctx.me, db=ctx.db)


def _execute_footer_complete(ctx: _Ctx) -> None:
    ctx.say(
        "system",
        "The task is queued. The Central Coding Agent works on its own branch and worktree, runs the tests and opens "
        "a PR, in about 10-20 seconds. Without an LLM key it generates code from a template, so the PR only adds "
        "src/decision_*.py and a test file and leaves index.html alone. That's expected.",
    )


# --- step: merge PR #1 --------------------------------------------------------


def _pr_ready(pr: PullRequest | None) -> bool:
    return bool(pr and pr.merge_gate_status == "passed" and pr.status in {"Open", "Approved"})


def _bear_reviews(ctx: _Ctx, pr: PullRequest, note: str) -> None:
    from app.services.execution_engine import approve_pull_request

    if "bear" in (pr.human_approved_by or []):
        return
    approve_pull_request(ctx.db, pr=pr, user=ctx.mate("bear"))
    ctx.say("bear", note)


def _task_problem(ctx: _Ctx, task: ExecutionTask | None, flag: str) -> str:
    if task and task.status in {"Failed", "Cancelled"}:
        if not ctx.get(flag):
            ctx.set(**{flag: True})
            ctx.say(
                "system",
                f"The coding task is {task.status}: {(task.error_details or '')[:200]}. You can retry it from Execution → Tasks.",
                "warning",
            )
        return f"Task {task.status}: retry it from Execution → Tasks"
    return ""


def _merge1_check(ctx: _Ctx) -> bool:
    task = ctx.task_for(ctx.decision_for(ctx.intent("footer")))
    pr = ctx.pr_for(task)
    if _pr_ready(pr):
        _bear_reviews(
            ctx,
            pr,
            f"I reviewed PR #{pr.pr_number}: tests pass, merge gate passed, and I approved it. Merging needs a product "
            "owner or admin, so over to you: press Execute Merge Gate.",
        )
    return bool(pr and pr.status == "Merged")


def _merge1_waiting(ctx: _Ctx) -> str:
    task = ctx.task_for(ctx.decision_for(ctx.intent("footer")))
    problem = _task_problem(ctx, task, "task1_problem_noted")
    if problem:
        return problem
    pr = ctx.pr_for(task)
    if not pr:
        return f"Coding agent working: {task.status if task else 'queued'} ({task.progress if task else 0}%)"
    if pr.status == "Approved" or "bear" in (pr.human_approved_by or []):
        return f"PR #{pr.pr_number} approved by Bear, waiting for you to merge"
    return f"PR #{pr.pr_number}: {pr.status}, merge gate {pr.merge_gate_status}"


def _merge1_complete(ctx: _Ctx) -> None:
    pr = ctx.pr_for(ctx.task_for(ctx.decision_for(ctx.intent("footer"))))
    ctx.say(
        "system",
        f"PR #{pr.pr_number} is merged into main. Before merging, CrowdCode brought the latest main into the branch "
        "and ran the tests again; it only merges when they pass.",
        "success",
    )


def _merge_as_me(ctx: _Ctx, intent_key: str) -> None:
    from app.services.execution_engine import merge_pull_request

    pr = ctx.pr_for(ctx.task_for(ctx.decision_for(ctx.intent(intent_key))))
    if not _pr_ready(pr):
        raise TutorialError("The PR isn't ready yet: wait for the coding agent to finish and Bear to review it")
    if not pr.human_approved_by:
        _bear_reviews(ctx, pr, f"I reviewed PR #{pr.pr_number} first: approved.")
    merge_pull_request(ctx.db, pr=pr, user=ctx.me)


# --- step: ship header --------------------------------------------------------


def _ship_header_check(ctx: _Ctx) -> bool:
    d = ctx.decision_for(ctx.intent("header"))
    dispatched = _execute_check(ctx, "header")
    if d and not ctx.get("header_approved_noted"):
        ctx.set(header_approved_noted=True, decision_header=str(d.id))
        tail = "" if dispatched else " Don't forget to send it to the coding agent from History → Decisions."
        ctx.say("jimmy", f"Thanks for approving my header request ({d.decision_code})!{tail}")
    return dispatched


def _ship_header_auto(ctx: _Ctx) -> None:
    if not ctx.decision_for(ctx.intent("header")):
        _approve_intent_as_me(ctx, ctx.intent("header"))
        ctx.db.flush()
    _execute_as_me(ctx, "header")


def _ship_header_complete(ctx: _Ctx) -> None:
    ctx.say("jimmy", "The coding agent is on my header now. When PR #2 shows up, don't rush to merge: watch what happens next.")


# --- step: l5 merge -----------------------------------------------------------


def _hotfix_path(decision: Decision) -> str:
    return f"src/decision_{decision.decision_code.lower().replace('-', '_')}.py"


def _stage_hotfix(ctx: _Ctx, pr: PullRequest) -> None:
    """A teammate bypasses CrowdCode and commits straight to main, touching the same file as PR #2."""
    if ctx.get("hotfix_done"):
        return
    decision = ctx.decision_for(ctx.intent("header"))
    repo = ctx.db.query(Repository).filter(Repository.project_id == ctx.project_id).first()
    if not decision or not repo:
        return
    root = Path(repo.local_path)
    rel = _hotfix_path(decision)
    target = root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("# Hotfix committed directly on main, outside CrowdCode\nHEADER_COLOUR = \"navy\"\n", encoding="utf-8")
    _run_git(root, ["add", rel])
    _run_git(
        root,
        ["-c", "user.name=Bear Wang", "-c", "user.email=bear@crowdcode.dev", "commit", "-m", "Hotfix header colour directly on main"],
    )
    ctx.set(hotfix_done=True, hotfix_file=rel)
    ctx.say(
        "bear",
        f"Oops. I couldn't resist and committed a hotfix straight to main, bypassing CrowdCode. It touches {rel}, "
        f"the same file as PR #{pr.pr_number}...",
        "warning",
    )


def _l5_check(ctx: _Ctx) -> bool:
    task = ctx.task_for(ctx.decision_for(ctx.intent("header")))
    pr = ctx.pr_for(task)
    if _pr_ready(pr):
        _stage_hotfix(ctx, pr)
        _bear_reviews(
            ctx,
            pr,
            f"I reviewed and approved PR #{pr.pr_number}. Go ahead and press Execute Merge Gate as usual, and see how "
            "CrowdCode deals with my hotfix.",
        )
    if pr and pr.status == "Merged":
        if not ctx.get("l5_missed_noted"):
            ctx.set(l5_missed_noted=True)
            ctx.say("system", "The PR merged without a git conflict (the hotfix may not have been created). Counting this step as done.", "warning")
        return True
    return bool(pr and pr.status == "Conflict")


def _l5_waiting(ctx: _Ctx) -> str:
    task = ctx.task_for(ctx.decision_for(ctx.intent("header")))
    problem = _task_problem(ctx, task, "task2_problem_noted")
    if problem:
        return problem
    pr = ctx.pr_for(task)
    if not pr:
        return f"Coding agent working: {task.status if task else 'queued'} ({task.progress if task else 0}%)"
    return f"PR #{pr.pr_number}: {pr.status}, merge gate {pr.merge_gate_status}"


def _l5_complete(ctx: _Ctx) -> None:
    pr = ctx.pr_for(ctx.task_for(ctx.decision_for(ctx.intent("header"))))
    if pr and pr.status == "Conflict":
        ctx.say(
            "system",
            f"Merge stopped: PR #{pr.pr_number} and main conflict in {ctx.get('hotfix_file', 'the same file')} (L5). "
            "CrowdCode overwrote neither side, main stays clean, and the task is now Requires Human Input until someone decides.",
            "success",
        )
        ctx.say("bear", "That's the price of skipping the process. L0 to L2 were all caught before any code was written; only my hotfix slipped through to merge time.")


# --- step: analytics ----------------------------------------------------------


def _analytics_body(ctx: _Ctx) -> str:
    from app.api.routes.agent_platform import shift_left_metrics

    m = shift_left_metrics(ctx.db, ctx.project_id)
    by = m.get("conflicts_by_stage", {}) or {}
    counts = ", ".join(f"{k}={v}" for k, v in by.items()) or "(no data)"
    ratio = m.get("shift_left_ratio")
    ratio_txt = f"{round(ratio * 100)}%" if isinstance(ratio, (int, float)) else "—"
    return (
        "Open History → Analytics and look at \"conflicts by stage\". This tutorial project currently has "
        f"{counts}, shift-left ratio {ratio_txt}.\n\n"
        "Expected: L1=1 (newsletter popup), L2=2 (footer, header), L4=1 (your live session and Jimmy's on the same "
        "line of style.css), L5=1 (the hotfix git conflict). So 3 of 5 were caught before any code was written, and 4 of 5 "
        "before merge. L0 only hints and L3 (the live claim board) only warns, so neither stores a conflict case."
    )


# --- step table ---------------------------------------------------------------

STEPS: dict[str, Step] = {
    "welcome": Step(
        "welcome",
        "Welcome to the CrowdCode tutorial",
        lambda c: (
            "For the next 10 minutes you lead this landing page project (project admin + product owner). "
            "Jimmy, Bear and Olivia are simulated: they submit requests, vote and review PRs on their own, and react to what you do.\n\n"
            "You'll see CrowdCode stop conflicts at five stages: L0 while typing, L1 on submit, L2 when code footprints "
            "overlap, L4 while two agent sessions edit the same lines, and L5 at merge. This project always uses the offline local rules, so no LLM key is needed."
        ),
        kind="observe",
        goto=lambda c: ("/repository", "Browse the project code"),
    ),
    "l0_draft": Step(
        "l0_draft",
        "L0: a hint while you type",
        lambda c: (
            "Jimmy wants to load an image carousel library from a CDN. Press \"Fill the prompt box\" below to put his idea "
            "into the message box on Prompts and wait a second: a yellow \"L0 check\" hint appears above "
            "the box. Just look at it, don't send."
        ),
        stage="L0",
        prefill=PROMPTS["cdn"],

        goto=lambda c: ("/prompts", "Go to Prompts"),
        check=_l0_check,
        complete=_l0_complete,
        auto=_l0_auto,
    ),
    "submit_footer": Step(
        "submit_footer",
        "Submit your first request",
        lambda c: (
            "Send this request on Prompts: a contact form in the footer. Your first message in a session is "
            "registered as the request (and the offline agent shows where the footer code lives). Then open Prompts → All "
            "prompts and expand its Impact footprint (L2) to see which code CrowdCode predicts it will touch."
        ),
        prefill=PROMPTS["footer"],

        goto=lambda c: ("/prompts", "Go to Prompts"),
        enter=_footer_enter,
        check=_footer_check,
        complete=_footer_complete,
        auto=_footer_auto,
    ),
    "duplicate": Step(
        "duplicate",
        "L2: a duplicate touching the same code",
        lambda c: (
            "Bear just submitted an almost identical footer request. Open the conflict: look at both original prompts, the "
            "L2 detection stage, and \"caught before any code was written\" in the discussion room. Then press Continue."
        ),
        stage="L2",
        kind="observe",
        goto=_dup_goto,
        enter=_dup_enter,
    ),
    "l1_conflict": Step(
        "l1_conflict",
        "L1: a semantic conflict on submit",
        lambda c: (
            "Jimmy wants the newsletter popup to open as soon as the page loads. You think that annoys visitors: send the "
            "opposite request as a new agent session."
        ),
        stage="L1",
        prefill=PROMPTS["popup_not"],

        goto=lambda c: ("/prompts", "Go to Prompts"),
        enter=_l1_enter,
        check=_l1_check,
        complete=_l1_complete,
        auto=_l1_auto,
    ),
    "vote": Step(
        "vote",
        "Reach agreement in the discussion room",
        lambda c: (
            "Open the conflict. The AI facilitator lists a few options and recommends one (its recommendation is not a vote). "
            "Approve the option you think is right, and Jimmy will vote after you."
        ),
        stage="L1",
        goto=_vote_goto,
        check=_vote_check,
        complete=_vote_complete,
        auto=_vote_auto,
    ),
    "l2_header": Step(
        "l2_header",
        "L2: two people, one function",
        lambda c: (
            "Bear wants a search box in the header, and Olivia wants to suggest something too. Read their messages, then open "
            "the conflict and note the shared function setupHeader. Then press Continue."
        ),
        stage="L2",
        kind="observe",
        goto=_l2_goto,
        enter=_l2_enter,
    ),
    "l4_live": Step(
        "l4_live",
        "L4: a live conflict while coding",
        lambda c: (
            "Agent sessions let you chat with the coding agent while it edits real files. Jimmy is in one right now. Press "
            "\"Fill the prompt box\" and send it in Prompts: the first line is your request, the "
            "`replace` part is an exact instruction the offline agent can apply without an LLM key. Watch the Realtime "
            "conflicts panel when the edit lands."
        ),
        stage="L4",
        prefill=PROMPTS["live_edit"],
        goto=lambda c: ("/prompts?tab=sessions", "Go to Prompts"),
        enter=_l4_enter,
        check=_l4_check,
        complete=_l4_complete,
        auto=_l4_auto,
    ),
    "approve_footer": Step(
        "approve_footer",
        "Approve a request with no semantic conflict",
        lambda c: (
            "On Overview → Requests, press Approve on your footer contact form request. Compatible requests need no "
            "meeting: a product owner can turn them straight into a decision."
        ),
        goto=lambda c: ("/", "Go to Overview"),
        check=_approve_footer_check,
        complete=_approve_footer_complete,
        auto=lambda c: _approve_intent_as_me(c, c.intent("footer")),
    ),
    "execute_footer": Step(
        "execute_footer",
        "Hand it to the Central Coding Agent",
        lambda c: "In History → Decisions, press \"Execute via Central Coding Agent\" on the footer decision.",
        goto=lambda c: ("/history?tab=decisions", "Go to History → Decisions"),
        check=lambda c: _execute_check(c, "footer"),
        complete=_execute_footer_complete,
        auto=lambda c: _execute_as_me(c, "footer"),
    ),
    "merge_pr1": Step(
        "merge_pr1",
        "Review and merge PR #1",
        lambda c: (
            "Go to Execution → Pull requests & merge. Once the coding agent opens the PR and the tests pass, Bear reviews and "
            "approves it, then you press Execute Merge Gate."
        ),
        kind="wait",
        goto=lambda c: ("/execution?tab=prs", "Go to Pull requests"),
        check=_merge1_check,
        complete=_merge1_complete,
        auto=lambda c: _merge_as_me(c, "footer"),
        waiting=_merge1_waiting,
    ),
    "ship_header": Step(
        "ship_header",
        "Approve and dispatch Jimmy's header request",
        lambda c: (
            "On Overview → Requests, press Approve on Jimmy's header colour request, then send the new decision to the "
            "coding agent from History → Decisions."
        ),
        goto=lambda c: ("/", "Go to Overview"),
        check=_ship_header_check,
        complete=_ship_header_complete,
        auto=_ship_header_auto,
    ),
    "l5_merge": Step(
        "l5_merge",
        "L5: a git conflict at merge",
        lambda c: (
            "Wait for PR #2. This time Bear sneaks a change straight onto main before the merge. After Bear approves, press "
            "Execute Merge Gate as usual and see what the merge gate does."
        ),
        stage="L5",
        kind="wait",
        goto=lambda c: ("/execution?tab=prs", "Go to Pull requests"),
        check=_l5_check,
        complete=_l5_complete,
        auto=lambda c: _merge_as_me(c, "header"),
        waiting=_l5_waiting,
    ),
    "analytics": Step(
        "analytics",
        "Wrap-up: where each conflict was caught",
        _analytics_body,
        kind="observe",
        goto=lambda c: ("/history?tab=analytics", "Go to History → Analytics"),
    ),
    "done": Step(
        "done",
        "Done!",
        lambda c: (
            "You've been through a full team cycle: the L0 typing hint, an L1 semantic conflict and vote, L2 footprint "
            "overlaps, approval and dispatch, PR review and merge, and an L5 merge conflict. To use your own project, pick "
            "\"New project\" in the project switcher (top left) and connect your repo. To use Claude or another LLM, add a key on the LLM Provision page."
        ),
        kind="observe",
    ),
}


def _enter_step(ctx: _Ctx) -> None:
    step = STEPS[ctx.ts.step_key]
    entered = set(ctx.get("entered", []))
    if step.key in entered:
        return
    entered.add(step.key)
    ctx.set(entered=sorted(entered))
    if step.enter:
        step.enter(ctx)


def _advance(ctx: _Ctx) -> None:
    idx = STEP_ORDER.index(ctx.ts.step_key)
    if idx + 1 < len(STEP_ORDER):
        ctx.ts.step_key = STEP_ORDER[idx + 1]
        if ctx.ts.step_key == "done":
            ctx.ts.status = "completed"
            ctx.ts.completed_at = datetime.now(UTC)
        _enter_step(ctx)


def tick(db: Session, ts: TutorialSession) -> TutorialSession:
    """Evaluate the current step, let teammates react, and advance as far as the project state allows."""
    if ts.status != "active":
        return ts
    with _lock(ts.id):
        db.refresh(ts)
        ctx = _Ctx(db, ts)
        for _ in range(len(STEP_ORDER)):
            if ts.status != "active":
                break
            _enter_step(ctx)
            step = STEPS[ts.step_key]
            if step.kind == "observe" or not step.check:
                break
            if not step.check(ctx):
                break
            if step.complete:
                step.complete(ctx)
            _advance(ctx)
        db.commit()
    db.refresh(ts)
    return ts


def act(db: Session, ts: TutorialSession, action: str) -> TutorialSession:
    """`next` continues an observation step; `auto` does the learner's current step for them."""
    if ts.status != "active":
        raise TutorialError("This tutorial has already ended")
    with _lock(ts.id):
        db.refresh(ts)
        ctx = _Ctx(db, ts)
        step = STEPS[ts.step_key]
        if action == "next":
            if step.kind != "observe":
                raise TutorialError("Finish this step's action to continue, or press \"Do it for me\"")
            _advance(ctx)
        elif action == "auto":
            if step.kind == "observe":
                _advance(ctx)
            elif step.auto:
                ctx.say("system", f"Done for you: {step.title}")
                step.auto(ctx)
            db.flush()
        else:
            raise TutorialError(f"Unknown action: {action}")
        db.commit()
    return tick(db, ts)


def dismiss(db: Session, ts: TutorialSession) -> None:
    ts.status = "dismissed"
    db.commit()


def serialize(db: Session, ts: TutorialSession) -> dict[str, Any]:
    ctx = _Ctx(db, ts)
    step = STEPS[ts.step_key]
    goto = step.goto(ctx) if step.goto else None
    waiting = ""
    if step.waiting and ts.status == "active":
        waiting = step.waiting(ctx)
    body = step.body(ctx)
    return {
        "id": str(ts.id),
        "project_id": str(ts.project_id),
        "status": ts.status,
        "step": {
            "key": step.key,
            "index": STEP_ORDER.index(step.key),
            "total": len(STEP_ORDER) - 1,
            "title": step.title,
            "body": body,
            "stage": step.stage,
            "kind": step.kind,
            "prefill": step.prefill,
            "prefill_zh": step.prefill_zh,
            "goto": {"href": goto[0], "label": goto[1]} if goto else None,
            "waiting": waiting,
            "can_auto": bool(step.auto) or step.kind == "observe",
        },
        "steps": [{"key": k, "title": STEPS[k].title, "stage": STEPS[k].stage} for k in STEP_ORDER],
        "teammates": {
            k: {**v, "avatar_color": (ctx.mate(k).avatar_color if ctx.mate(k) else "#64748b")} for k, v in TEAMMATES.items()
        },
        "messages": ts.messages or [],
    }
