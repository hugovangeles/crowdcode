"""Run the labelled conflict set and report precision / recall per detection mode.

    python -m app.evaluation.conflict_eval              # table
    python -m app.evaluation.conflict_eval --json       # machine-readable

Modes:
* ``baseline`` the L1 semantic detector alone (what CrowdCode did before footprints): prompt text only.
* ``footprint:<sensitivity>`` baseline + L2 footprint overlap on the fixture repo (funnel layer 1).

Everything runs offline with the deterministic local agents, so the numbers are a reproducible floor;
an LLM provider can only be compared against it, never silently mixed in.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from app.ai.orchestrator import _local_conflict_detector, _local_intent_analyst
from app.evaluation.conflict_cases import CASES, FIXTURE_FILES
from app.services.footprint import compare, explore, extract_keywords, is_candidate, sensitivity_profile

POSITIVE = {"conflict", "dependency"}


def make_fixture_repo(root: Path) -> SimpleNamespace:
    root.mkdir(parents=True, exist_ok=True)
    for rel, text in FIXTURE_FILES.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, "utf-8")
    env = {"GIT_AUTHOR_NAME": "eval", "GIT_AUTHOR_EMAIL": "eval@example.com", "GIT_COMMITTER_NAME": "eval",
           "GIT_COMMITTER_EMAIL": "eval@example.com", "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin", "HOME": str(root)}
    for args in (["init", "-q", "-b", "main"], ["add", "-A"], ["commit", "-q", "-m", "fixture"]):
        subprocess.run(["git", *args], cwd=root, check=True, env=env, capture_output=True)
    return SimpleNamespace(local_path=str(root), default_branch="main")


def _analyse(text: str, idx: str) -> dict[str, Any]:
    res = _local_intent_analyst(text)
    d = res.data
    return {
        "id": idx,
        "title": text[:80],
        "original_prompt": text,
        "affected_modules": d.get("affected_modules") or [],
        "affected_entities": d.get("affected_entities") or [],
        "affected_apis": d.get("affected_apis") or [],
        "intent_category": d.get("intent_category") or "",
        "confidence_score": float(d.get("confidence_score", 0.85)),
    }


def _footprint(repo: SimpleNamespace, intent: dict[str, Any]) -> Any:
    obj = SimpleNamespace(**{k: intent[k] for k in ("title", "original_prompt", "affected_modules", "affected_entities", "affected_apis")})
    fp, _ = explore(repo, extract_keywords(obj))  # type: ignore[arg-type]
    return fp


def predict(case: dict[str, str], repo: SimpleNamespace | None, sensitivity: str | None) -> tuple[str, dict[str, Any]]:
    a, b = _analyse(case["a"], "a"), _analyse(case["b"], "b")
    sem = _local_conflict_detector(b, [a], {}).data
    rel = sem.get("relationship", "compatible")
    info: dict[str, Any] = {"semantic": rel}
    if rel == "conflict" and sem.get("conflicting_intent_ids"):
        return "conflict", info
    if rel == "duplicate" and sem.get("duplicate_of_intent_ids"):
        return "duplicate", info
    if repo is None or sensitivity is None:
        return "none", info
    fa, fb = _footprint(repo, a), _footprint(repo, b)
    overlap = compare(fa, fb)
    info["overlap"] = overlap
    ok, _ = is_candidate(overlap, sensitivity_profile(sensitivity))
    if not ok:
        return "none", info
    if overlap["tables"] and ("Data Model Change" in (a["intent_category"], b["intent_category"])) and a["intent_category"] != b["intent_category"]:
        return "dependency", info
    return "conflict", info


def evaluate(mode: str, repo: SimpleNamespace | None) -> dict[str, Any]:
    sensitivity = mode.split(":", 1)[1] if mode.startswith("footprint:") else None
    rows = []
    for case in CASES:
        label, info = predict(case, repo, sensitivity)
        rows.append({"id": case["id"], "kind": case["kind"], "expected": case["expected"], "predicted": label, "info": info})
    tp = sum(1 for r in rows if r["expected"] in POSITIVE and r["predicted"] in POSITIVE)
    fp = sum(1 for r in rows if r["expected"] not in POSITIVE and r["predicted"] in POSITIVE)
    fn = sum(1 for r in rows if r["expected"] in POSITIVE and r["predicted"] not in POSITIVE)
    kinds: dict[str, dict[str, int]] = {}
    for r in rows:
        k = kinds.setdefault(r["kind"], {"cases": 0, "exact": 0})
        k["cases"] += 1
        k["exact"] += int(r["expected"] == r["predicted"])
    return {
        "mode": mode,
        "cases": len(rows),
        "precision": round(tp / (tp + fp), 3) if tp + fp else None,
        "recall": round(tp / (tp + fn), 3) if tp + fn else None,
        "exact_accuracy": round(sum(r["expected"] == r["predicted"] for r in rows) / len(rows), 3),
        "by_kind": kinds,
        "rows": rows,
    }


def run_all() -> list[dict[str, Any]]:
    with tempfile.TemporaryDirectory(prefix="crowdcode_eval_") as tmp:
        repo = make_fixture_repo(Path(tmp) / "repo")
        return [evaluate(m, repo) for m in ("baseline", "footprint:quiet", "footprint:balanced", "footprint:strict")]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--rows", action="store_true", help="print every case")
    args = ap.parse_args()
    results = run_all()
    if args.json:
        print(json.dumps(results, indent=2, default=str))
        return
    print(f"{'mode':22} {'precision':>9} {'recall':>7} {'exact':>6}   per kind (exact/cases)")
    for r in results:
        kinds = "  ".join(f"{k}:{v['exact']}/{v['cases']}" for k, v in r["by_kind"].items())
        print(f"{r['mode']:22} {r['precision']!s:>9} {r['recall']!s:>7} {r['exact_accuracy']:>6}   {kinds}")
    if args.rows:
        for r in results:
            print(f"\n## {r['mode']}")
            for row in r["rows"]:
                mark = "ok " if row["expected"] == row["predicted"] else "XX "
                print(f"{mark}{row['id']:3} {row['kind']:11} expected={row['expected']:10} got={row['predicted']}")


if __name__ == "__main__":
    main()
