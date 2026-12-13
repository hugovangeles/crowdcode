"""Agent sessions on the opencode engine.

CrowdCode starts a headless ``opencode serve`` (one per project, so each project's LLM Provision keys stay separate),
creates one opencode session per CrowdCode session in the session's own git worktree, sends each message with
``prompt_async`` and relays opencode's event stream to the browser.

The collaboration layer stays CrowdCode's: opencode runs with ``edit`` and ``bash`` set to *ask*, and every
permission request is answered by CrowdCode, not by a person:

* ``edit`` (edit / write / patch): the proposed diff goes through Claim Guard (L4) exactly like the built-in runtime.
  Allowed -> ``once``; blocked -> ``reject`` with the reason, which opencode hands back to the model.
* ``bash``: read-only and test commands are allowed; anything that could change files outside Claim Guard is
  rejected with a hint to use the edit tools.
* ``external_directory`` is always rejected: the agent stays inside its worktree.

After every completed write the claim table, realtime alerts and the files list are refreshed, as before.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import shlex
import subprocess
import threading
import time
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy.orm import Session

from app.core.logging import logger
from app.models.agent_session import AgentSession, SessionMessage
from app.models.platform import IntegrationConfig

PERMISSION_CONFIG = {"permission": {"edit": "ask", "bash": "ask", "webfetch": "allow", "external_directory": "deny"}}

# opencode tool -> the name the CrowdCode UI already knows
TOOL_NAMES = {"read": "read_file", "edit": "edit_file", "write": "write_file", "multiedit": "edit_file", "patch": "edit_file",
              "apply_patch": "edit_file", "glob": "list_files", "list": "list_files", "grep": "grep", "webfetch": "fetch_url",
              "bash": "bash", "todowrite": "todo", "todoread": "todo"}
WRITE_TOOLS = {"edit", "write", "multiedit", "patch", "apply_patch"}

_SAFE_CMDS = {"ls", "cat", "head", "tail", "grep", "rg", "find", "wc", "pwd", "echo", "tree", "diff", "file", "stat",
              "pytest", "ruff", "mypy", "tsc", "eslint", "jest", "vitest", "which", "env"}
_SAFE_GIT = {"status", "diff", "log", "show", "branch", "blame", "ls-files", "rev-parse"}
_SAFE_RUN = re.compile(r"^(npm|pnpm|yarn)\s+(run\s+)?(test|lint|build|typecheck|check)\b|^(python3?|uv run)\s+-m\s+(pytest|ruff|mypy)\b|^npx\s+(tsc|eslint|jest|vitest|prettier --check)\b")
_WRITES = re.compile(r"(^|[^<>&|])>{1,2}(?!&)|\btee\b|\brm\b|\bmv\b|\bcp\b|\bchmod\b|\bsed\b[^|;&]*\s-i|\bperl\b[^|;&]*\s-i|\btouch\b|\bmkdir\b|\bgit\s+(commit|push|reset|checkout|merge|rebase|stash|clean|apply)")


class OpencodeUnavailable(RuntimeError):
    pass


def opencode_binary() -> str | None:
    from app.core.engine import engine_binary

    return engine_binary()


def bash_allowed(command: str) -> tuple[bool, str]:
    cmd = command.strip()
    if not cmd:
        return False, "empty command"
    if _WRITES.search(cmd):
        return False, ("CrowdCode only allows read-only and test commands in agent sessions, so that every file change "
                       "goes through its conflict check. Use the edit/write tools to change files.")
    for piece in re.split(r"\s*(?:&&|\|\||;|\|)\s*", cmd):
        if not piece:
            continue
        if _SAFE_RUN.search(piece):
            continue
        try:
            words = shlex.split(piece)
        except ValueError:
            return False, "could not parse the command"
        if not words:
            continue
        head = Path(words[0]).name
        if head == "git" and len(words) > 1 and words[1] in _SAFE_GIT:
            continue
        if head == "sed" and "-n" in words:
            continue
        if head in _SAFE_CMDS:
            continue
        return False, (f"`{head}` is not on CrowdCode's list of read-only/test commands for agent sessions. Use the "
                       "read/grep/glob tools to look around and the edit/write tools to change files.")
    return True, ""


def apply_unified_diff(old: str, diff: str) -> str | None:
    """Apply a unified diff (as opencode reports it) to ``old``. None if it does not apply."""
    lines = old.split("\n")
    out: list[str] = []
    pos = 0
    hunks = re.split(r"^@@ ", diff, flags=re.M)[1:]
    for h in hunks:
        m = re.match(r"-(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@[^\n]*\n?", h)
        if not m:
            return None
        start = int(m.group(1)) - (1 if int(m.group(2) or 1) else 0)
        body = h[m.end():].split("\n")
        if start < pos:
            return None
        out.extend(lines[pos:start])
        pos = start
        for bl in body:
            if bl.startswith("\\"):
                continue
            if bl.startswith(" ") or bl == "":
                if bl == "" and pos >= len(lines):
                    continue
                out.append(lines[pos] if pos < len(lines) else bl[1:])
                pos += 1
            elif bl.startswith("-"):
                pos += 1
            elif bl.startswith("+"):
                out.append(bl[1:])
    out.extend(lines[pos:])
    return "\n".join(out)


# ---------------------------------------------------------------------------
# Server manager: one `opencode serve` per project
# ---------------------------------------------------------------------------


class _Server:
    def __init__(self, proc: subprocess.Popen, url: str, password: str, env_key: str) -> None:
        self.proc, self.url, self.password, self.env_key = proc, url, password, env_key

    def alive(self) -> bool:
        return self.proc.poll() is None

    def client(self, timeout: float | None = 30.0) -> httpx.Client:
        return httpx.Client(base_url=self.url, auth=("opencode", self.password), timeout=timeout)


_servers: dict[str, _Server] = {}
_lock = threading.Lock()


def _project_env(db: Session, project_id: uuid.UUID) -> dict[str, str]:
    from app.agent_platform.opencode_bridge import integration_env
    from app.agents.coding_agents import _OPENCODE_PASSTHROUGH, ADAPTER_REGISTRY, _sandbox_env

    configs = db.query(IntegrationConfig).filter(IntegrationConfig.project_id == project_id).all()
    adapter = ADAPTER_REGISTRY["opencode"]
    env = {n: os.environ[n] for n in _OPENCODE_PASSTHROUGH if os.environ.get(n)}
    env.update({k: v for k, v in os.environ.items() if k.startswith("OPENCODE_")})
    env.update({n: os.environ[n] for n in adapter._needed_env(adapter._config()) if os.environ.get(n)})
    env.update(integration_env(configs))
    env = _sandbox_env(env)
    env["HOME"] = os.environ.get("HOME", env.get("HOME", ""))  # opencode keeps its auth and data under HOME
    env["OPENCODE_CONFIG_CONTENT"] = json.dumps({**PERMISSION_CONFIG, **_model_unlocks(db, project_id, configs, env)})
    return env


def _models_dev_cache() -> dict[str, Any]:
    path = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "opencode" / "models.json"
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def _model_unlocks(db: Session, project_id: uuid.UUID, configs: list[IntegrationConfig], env: dict[str, str]) -> dict[str, Any]:
    """opencode hides models that models.dev marks ``deprecated`` (gpt-4o-mini, gpt-4.1-mini, ...), and refuses a
    prompt that names one. Models from LLM Provision are the person's choice, so re-enable them for the providers
    connected there: every deprecated model of those providers, plus any model a session or the LLM Provision card
    names that models.dev does not list at all."""
    from app.agent_platform.opencode_bridge import PROVIDERS, _llm_configs, to_opencode_model

    connected = {oc_id for oc_id, key_var in PROVIDERS.values() if env.get(key_var)}
    if not connected:
        return {}
    wanted: dict[str, set[str]] = {p: set() for p in connected}
    cache = _models_dev_cache()
    for pid in connected:
        for mid, m in ((cache.get(pid) or {}).get("models") or {}).items():
            if (m or {}).get("status") == "deprecated":
                wanted[pid].add(mid)
    refs = [to_opencode_model(r) for (r,) in db.query(AgentSession.model_ref).filter(AgentSession.project_id == project_id, AgentSession.model_ref != "").distinct()]
    refs += [f"{PROVIDERS[c.provider_name][0]}/{(c.config_public or {}).get('model')}" for c in _llm_configs(configs)
             if c.provider_name in PROVIDERS and (c.config_public or {}).get("model")]
    for ref in refs:
        pid, _, mid = ref.partition("/")
        if pid in wanted and mid:
            wanted[pid].add(mid)
    return {"provider": {pid: {"models": {mid: {"status": "active"} for mid in sorted(mids)}} for pid, mids in wanted.items() if mids}}


def server_for(db: Session, project_id: uuid.UUID) -> _Server:
    binary = opencode_binary()
    if not binary:
        raise OpencodeUnavailable("the coding engine is not installed (run scripts/setup.sh)")
    env = _project_env(db, project_id)
    env_key = str(hash(tuple(sorted((k, v) for k, v in env.items() if k.endswith("_API_KEY") or k == "OPENCODE_CONFIG_CONTENT"))))
    key = str(project_id)
    with _lock:
        srv = _servers.get(key)
        if srv and srv.alive() and srv.env_key == env_key:
            return srv
        if srv:
            srv.proc.terminate()
        password = secrets.token_urlsafe(24)
        env["OPENCODE_SERVER_PASSWORD"] = password
        proc = subprocess.Popen([binary, "serve", "--port", "0", "--hostname", "127.0.0.1"], env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, cwd=env.get("HOME") or None)
        url = ""
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and proc.poll() is None:
            line = proc.stdout.readline() if proc.stdout else ""
            if m := re.search(r"listening on (http://\S+)", line):
                url = m.group(1).rstrip("/")
                break
        if not url:
            proc.terminate()
            raise OpencodeUnavailable("the coding engine did not start")
        threading.Thread(target=lambda: [None for _ in proc.stdout] if proc.stdout else None, daemon=True).start()  # drain
        srv = _Server(proc, url, password, env_key)
        _servers[key] = srv
        return srv


def shutdown_all() -> None:
    with _lock:
        for srv in _servers.values():
            srv.proc.terminate()
        _servers.clear()


# ---------------------------------------------------------------------------
# One turn
# ---------------------------------------------------------------------------


def session_model(db: Session, session: AgentSession) -> dict[str, str] | None:
    """Picked model > LLM Provision > opencode config default > None (opencode decides)."""
    from app.agent_platform.opencode_bridge import integration_model, to_opencode_model

    ref = to_opencode_model(session.model_ref) if session.model_ref else ""
    if not ref:
        cfg_default = ""
        try:
            from app.agent_platform.registry import project_registry

            cfg_default = project_registry(db, session.project_id)[2].merged.get("model", "")
        except Exception:  # noqa: BLE001
            cfg_default = ""
        configs = db.query(IntegrationConfig).filter(IntegrationConfig.project_id == session.project_id).all()
        ref = cfg_default or integration_model(configs)
    if "/" not in ref:
        return None
    provider, model = ref.split("/", 1)
    return {"providerID": provider, "modelID": model}


def _system(db: Session, session: AgentSession) -> str:
    from app.services.agent_session import _system_prompt

    return _system_prompt(db, session, None) + (
        "\n\nYour tools here are read, glob, grep, edit and write (they stand for read_file, list_files, grep, edit_file "
        "and write_file above). Edit the existing files in place and finish the request without asking for approval.\n"
        "\nRunning on opencode inside CrowdCode. CrowdCode answers your permission requests: an edit it rejects was "
        "NOT applied (the reason tells you who else is changing those lines); tell the person and do not retry the "
        "same edit. Shell commands are limited to read-only and test commands; change files only with the edit and "
        "write tools. If, while re-applying this session's change on top of a moved branch, you find that this "
        "session's intent and the upstream change really contradict each other, do not pick a winner: reply with a "
        "line that starts with 'INTENT CONFLICT:' followed by a one or two sentence explanation, and stop."
    )


def _ensure_oc_session(c: httpx.Client, db: Session, session: AgentSession) -> str:
    sid = session.engine_session_id
    directory = session.worktree_path
    if sid:
        r = c.get(f"/session/{sid}", params={"directory": directory})
        if r.status_code == 200:
            return sid
    r = c.post("/session", params={"directory": directory}, json={"title": session.title[:120]})
    r.raise_for_status()
    session.engine_session_id = r.json()["id"]
    db.flush()
    return session.engine_session_id


def run_opencode_turn(db: Session, session: AgentSession, text: str, user_msg: SessionMessage, branch: str,
                      should_stop, attachments: list[dict[str, Any]] | None = None) -> Iterator[tuple[str, dict[str, Any]]]:
    """Yields (event, data) pairs in the same vocabulary as the built-in runtime."""
    from app.services.agent_session import worktree_diff
    from app.services.claims import refresh_claims, refresh_related, update_alerts
    from app.services.realtime import ws_manager

    srv = server_for(db, session.project_id)
    wt = Path(session.worktree_path)
    directory = str(wt)
    model = session_model(db, session)
    provider_kind = f"crowdcode:{model['providerID']}/{model['modelID']}" if model else "crowdcode:starter"
    session.last_provider = provider_kind[:160]
    yield "agent", {"provider": provider_kind, "offline": False, "reason": ""}

    with srv.client() as c:
        oc_sid = _ensure_oc_session(c, db, session)
        db.commit()
        events: list[tuple[str, dict]] = []
        cond = threading.Condition()
        stop_stream = threading.Event()

        def listen() -> None:
            try:
                with srv.client(timeout=None) as sc, sc.stream("GET", "/event", params={"directory": directory}) as resp:
                    for line in resp.iter_lines():
                        if stop_stream.is_set():
                            break
                        if not line.startswith("data:"):
                            continue
                        try:
                            ev = json.loads(line[5:])
                        except json.JSONDecodeError:
                            continue
                        props = ev.get("properties") or {}
                        if props.get("sessionID") not in (oc_sid, None) and (props.get("part") or {}).get("sessionID") != oc_sid:
                            continue
                        with cond:
                            events.append((ev.get("type", ""), props))
                            cond.notify()
            except Exception as exc:  # noqa: BLE001
                with cond:
                    events.append(("_stream_error", {"message": str(exc)}))
                    cond.notify()

        th = threading.Thread(target=listen, daemon=True)
        th.start()
        time.sleep(0.3)
        from app.services.attachments import opencode_parts

        from app.services.agent_session import engine_preamble

        parts = opencode_parts(text, attachments or [])
        pre = engine_preamble(db, session, user_msg.seq)  # opencode keeps its own history: tell it what changed and the current truth
        if pre:
            parts = [{"type": "text", "text": pre}, *parts]
        body: dict[str, Any] = {"parts": parts, "system": _system(db, session)}
        if model:
            body["model"] = model
        r = c.post(f"/session/{oc_sid}/prompt_async", params={"directory": directory}, json=body)
        if r.status_code >= 400:
            stop_stream.set()
            raise OpencodeUnavailable(f"the coding engine refused the message (HTTP {r.status_code}): {r.text[:300]}")

        part_types: dict[str, str] = {}
        tools_seen: dict[str, dict[str, Any]] = {}
        texts: dict[str, str] = {}
        order: list[str] = []
        costs: dict[str, tuple[float, int, int]] = {}
        wrote: set[str] = set()
        user_oc_msg = ""
        errors_shown: set[str] = set()
        turn_errors: list[str] = []
        stopped = False

        def _turn_error(err: dict[str, Any], produced: bool) -> str:
            """The person-facing text of an opencode error, once per turn. A model opencode's catalog does not know
            (e.g. an older OpenAI model picked in LLM Provision) is handed to CrowdCode's built-in agent instead."""
            raw = (err.get("data") or {}).get("message") or err.get("name", "") or "opencode error"
            if not produced and ("ModelNotFound" in str(err.get("name", "")) or "Model not found" in raw):
                stop_stream.set()
                raise OpencodeUnavailable(f"the coding engine does not know the model {provider_kind.removeprefix('crowdcode:')}")
            msg = _friendly_error(provider_kind, raw.split("\n    at ")[0])
            if msg in turn_errors:
                return ""
            turn_errors.append(msg)
            return msg
        busy_seen = False
        idx = 0
        last_activity = started = time.monotonic()
        while True:
            with cond:
                if idx >= len(events):
                    cond.wait(timeout=1.0)
                batch = events[idx:]
                idx = len(events)
            if should_stop():
                c.post(f"/session/{oc_sid}/abort", params={"directory": directory})
                yield "status", {"text": "Stopped."}
                stopped = True
                break
            if not busy_seen and not order and time.monotonic() - started > 45:
                stop_stream.set()
                c.post(f"/session/{oc_sid}/abort", params={"directory": directory})
                raise OpencodeUnavailable(f"{provider_kind} did not start working within 45 seconds")
            if not batch and time.monotonic() - last_activity > 900:
                yield "error", {"message": "The agent stopped responding for 15 minutes."}
                break
            done = False
            for etype, p in batch:
                last_activity = time.monotonic()
                if etype == "_stream_error":
                    yield "error", {"message": f"Lost the agent's event stream: {p['message'][:200]}"}
                    done = True
                    break
                if etype == "message.updated":
                    info = p.get("info") or {}
                    if info.get("role") == "user" and not user_oc_msg:
                        user_oc_msg = info.get("id", "")
                    elif info.get("role") == "assistant":
                        tok = info.get("tokens") or {}
                        costs[info["id"]] = (float(info.get("cost") or 0), int(tok.get("input") or 0), int(tok.get("output") or 0))
                        if (info.get("error") or {}).get("data") and info["id"] not in errors_shown:
                            errors_shown.add(info["id"])
                            err = info["error"]
                            if msg := _turn_error(err, bool(order)):
                                yield "error", {"message": msg}
                elif etype == "message.part.updated":
                    part = p.get("part") or {}
                    pid, ptype = part.get("id", ""), part.get("type", "")
                    if part.get("messageID") == user_oc_msg:
                        continue
                    part_types[pid] = ptype
                    if ptype == "text" and part.get("text") is not None:
                        if pid not in order:
                            order.append(pid)
                        new = part["text"]
                        if new.startswith(texts.get(pid, "")) and len(new) > len(texts.get(pid, "")):
                            yield "text", {"delta": new[len(texts.get(pid, "")):]}
                        texts[pid] = new
                    elif ptype == "tool":
                        call = part.get("callID") or pid
                        st = part.get("state") or {}
                        name = part.get("tool", "")
                        ui = TOOL_NAMES.get(name, name)
                        if call not in tools_seen and st.get("status") in {"running", "completed", "error"}:
                            tools_seen[call] = {"name": name, "input": st.get("input") or {}}
                            order.append(f"tool:{call}")
                            yield "tool_call", {"id": call, "name": ui, "input": _ui_input(name, st.get("input") or {}, wt)}
                        if st.get("status") in {"completed", "error"} and not tools_seen[call].get("done"):
                            tools_seen[call]["done"] = True
                            out = st.get("output") or st.get("error") or ""
                            rel = _rel(wt, (st.get("input") or {}).get("filePath", ""))
                            meta = st.get("metadata") or {}
                            res = {"id": call, "name": ui, "is_error": st.get("status") == "error", "content": str(out)[:4000]}
                            if rel:
                                res["path"] = rel
                            if meta.get("diff"):
                                res["diff"] = _short_diff(meta["diff"], wt)
                            tools_seen[call]["result"] = res
                            yield "tool_result", res
                            if name in WRITE_TOOLS and st.get("status") == "completed" and rel:
                                wrote.add(rel)
                                refresh_claims(db, session)
                                for a in update_alerts(db, session, branch):
                                    yield "alert", {"alert": a}
                                refresh_related(db, session.project_id, {rel}, session.id, branch)
                                db.commit()
                                yield "files", {"files": [{k: f[k] for k in ("path", "status", "added", "removed")} for f in worktree_diff(session)]}
                                ws_manager.emit_sync(str(session.project_id), "session.files", {"session_id": str(session.id), "paths": [rel]})
                elif etype == "message.part.delta":
                    pid = p.get("partID", "")
                    if p.get("field") == "text" and part_types.get(pid) == "reasoning":
                        yield "thinking", {"delta": p.get("delta", "")}
                    elif p.get("field") == "text" and part_types.get(pid) == "text" and p.get("messageID") != user_oc_msg:
                        texts[pid] = texts.get(pid, "") + p.get("delta", "")
                        yield "text", {"delta": p.get("delta", "")}
                elif etype == "permission.asked":
                    verdict = _answer_permission(db, session, wt, p)
                    c.post(f"/permission/{p['id']}/reply", params={"directory": directory},
                           json={"reply": "once" if verdict["ok"] else "reject", **({"message": verdict["message"]} if verdict.get("message") else {})})
                    if verdict.get("event"):
                        yield verdict["event"]
                    db.commit()
                elif etype == "session.error":
                    if msg := _turn_error(p.get("error") or {}, bool(order)):
                        yield "error", {"message": msg}
                    done = True
                elif etype == "session.status":
                    st = (p.get("status") or {}).get("type")
                    if st == "busy":
                        busy_seen = True
                    elif st == "idle" and busy_seen:
                        done = True
                elif etype == "session.idle" and busy_seen:
                    done = True
            if done:
                break
        stop_stream.set()

    # Store the turn in CrowdCode's transcript (same block format as the built-in runtime).
    blocks: list[dict[str, Any]] = []
    results: list[dict[str, Any]] = []
    for key in order:
        if key.startswith("tool:"):
            call = key[5:]
            t = tools_seen[call]
            blocks.append({"type": "tool_use", "id": call, "name": TOOL_NAMES.get(t["name"], t["name"]), "input": _ui_input(t["name"], t["input"], wt)})
            r = t.get("result") or {"content": "(no result)", "is_error": True}
            results.append({"type": "tool_result", "tool_use_id": call, "content": r.get("content", ""), "is_error": bool(r.get("is_error")),
                            **{f"_{k}": r[k] for k in ("diff", "path") if k in r}})
        elif texts.get(key):
            blocks.append({"type": "text", "text": texts[key]})
    from app.services.agent_session import add_message

    if blocks:
        add_message(db, session, "assistant", blocks, {"provider_kind": provider_kind, "engine": "opencode"})
    if results:
        add_message(db, session, "user", results, {"tool_results": True})
    for msg in turn_errors:  # kept in the transcript, so a reload still shows why the turn produced nothing
        add_message(db, session, "event", [{"type": "error", "message": msg}], {})
    if not blocks and not turn_errors and not stopped:
        msg = "The agent finished without a reply. Try again, or pick another model in the session header."
        add_message(db, session, "event", [{"type": "error", "message": msg}], {})
        yield "error", {"message": msg}
    user_msg.meta = {**(user_msg.meta or {}), "opencode_message_id": user_oc_msg}
    cost = sum(v[0] for v in costs.values())
    session.prompt_tokens += sum(v[1] for v in costs.values())
    session.completion_tokens += sum(v[2] for v in costs.values())
    session.cost_usd = round(session.cost_usd + cost, 6)
    final_text = "\n".join(texts.get(k, "") for k in order if not k.startswith("tool:"))
    if m := re.search(r"^INTENT CONFLICT:\s*(.+)$", final_text, re.M):
        from app.services.session_rebase import record_intent_contradiction

        conflict = record_intent_contradiction(db, session, m.group(1).strip())
        if conflict is not None:
            yield "alert", {"alert": {"kind": "intent_conflict", "severity": "high", "stage": "L5",
                                      "title": f"{conflict.conflict_code}: the two intents contradict",
                                      "detail": "The agent did not pick a winner. Discuss it in Conflicts; writes are paused until it is decided."}}
    db.commit()
    yield "usage", {"prompt_tokens": session.prompt_tokens, "completion_tokens": session.completion_tokens, "cost_usd": session.cost_usd}


def _answer_permission(db: Session, session: AgentSession, wt: Path, p: dict[str, Any]) -> dict[str, Any]:
    from app.services.claims import add_event, guard_write

    kind = p.get("permission", "")
    meta = p.get("metadata") or {}
    if kind == "edit":
        rel = _rel(wt, meta.get("filepath", "")) or (p.get("patterns") or [""])[0]
        if not rel:
            return {"ok": False, "message": "CrowdCode could not tell which file this edit is for."}
        f = wt / rel
        old = f.read_text(encoding="utf-8", errors="replace") if f.is_file() else ""
        new = apply_unified_diff(old, meta.get("diff", "")) if meta.get("diff") else None
        if new is None:
            new = old  # unknown shape: the guard still checks policy, intent status and claims on the file
        verdict = guard_write(db, session, rel, new)
        if not verdict.allowed:
            return {"ok": False, "message": verdict.blocked_reason,
                    "event": ("tool_result", {"id": (p.get("tool") or {}).get("callID", p["id"]), "name": "edit_file", "is_error": True,
                                              "blocked": True, "path": rel, "content": verdict.blocked_reason})}
        for note in verdict.notes:
            add_event(db, session, {"type": "info", "text": note})
        return {"ok": True, "message": ""}
    if kind == "bash":
        ok, why = bash_allowed(str(meta.get("command") or " ".join(p.get("patterns") or [])))
        return {"ok": ok, "message": why}
    return {"ok": False, "message": f"CrowdCode does not allow '{kind}' in agent sessions."}


def _rel(wt: Path, path: str) -> str:
    if not path:
        return ""
    try:
        return str(Path(path).resolve().relative_to(wt.resolve()))
    except ValueError:
        return path if not os.path.isabs(path) else ""


def _short_diff(diff: str, wt: Path | None = None) -> str:
    keep = [ln for ln in diff.splitlines() if not ln.startswith(("Index:", "====="))]
    if wt is not None:
        root = str(wt.resolve()) + "/"
        keep = [ln.replace(root, "").replace(str(wt) + "/", "") if ln.startswith(("--- ", "+++ ")) else ln for ln in keep]
    return "\n".join(keep)[:20_000]


def _ui_input(name: str, inp: dict[str, Any], wt: Path) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in (inp or {}).items():
        if k == "filePath":
            out["path"] = _rel(wt, str(v)) or str(v)
        elif isinstance(v, str) and len(v) > 400:
            out[k] = v[:400] + f"… ({len(v)} chars)"
        else:
            out[k] = v
    return out


def _friendly_error(provider_kind: str, msg: str) -> str:
    low = msg.lower()
    if "insufficient_quota" in low or "credit" in low or "quota" in low:
        return f"{provider_kind}: the account behind this key has no credits left. Add credits, or pick another model in the session header."
    if "api key" in low or "401" in low or "unauthorized" in low:
        return f"{provider_kind}: the provider rejected the API key. Save a new key in LLM Provision."
    return f"{provider_kind}: {msg[:400]}"


def revert_turn(db: Session, session: AgentSession, opencode_message_id: str) -> None:
    """Drop a turn from opencode's own conversation too (files are restored by CrowdCode's checkpoint)."""
    sid = session.engine_session_id
    if not (sid and opencode_message_id and opencode_binary()):
        return
    try:
        srv = server_for(db, session.project_id)
        with srv.client() as c:
            c.post(f"/session/{sid}/revert", params={"directory": session.worktree_path}, json={"messageID": opencode_message_id})
    except Exception:  # noqa: BLE001 - the files are restored either way
        logger.warning("opencode revert failed", exc_info=True)
