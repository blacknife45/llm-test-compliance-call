"""Compare checker output with the hand-written expected results."""
from __future__ import annotations

import json
from pathlib import Path

from .qa_actions import call_action, sort_key, test_action
from .rules import load_rulebook

ROOT = Path(__file__).resolve().parent.parent
EXPECTED = ROOT / "data" / "expected_results.json"


def load_expected() -> dict:
    return json.loads(EXPECTED.read_text(encoding="utf-8"))["calls"]


def expected_verdict(exp_call: dict, rule_id: str) -> str:
    return exp_call["rules"].get(rule_id, "NOT_APPLICABLE")


def compare_call(result: dict, exp_call: dict) -> dict:
    """Per-call comparison. Works for v1 (overall only) and v2 (per rule)."""
    rb = load_rulebook()
    row = {
        "call_id": result["call_id"],
        "expected_overall": exp_call["overall"],
        "got_overall": result["overall"],
        "overall_match": result["overall"] == exp_call["overall"],
        "rules": [],
    }
    for r in result.get("rule_results", []):
        exp = expected_verdict(exp_call, r["rule_id"])
        got = r["verdict"]
        if got == exp:
            kind = "match"
        elif exp == "FAIL" and got in ("PASS", "NOT_APPLICABLE"):
            kind = "MISSED_VIOLATION"      # worst case: a real violation slipped through
        elif got == "FAIL" and exp in ("PASS", "NOT_APPLICABLE"):
            kind = "FALSE_ALARM"           # agent wrongly accused
        elif got == "WARN":
            kind = "sent_to_review"        # safe miss: a human will look
        else:
            kind = "mismatch"
        rule = rb.by_id(r["rule_id"])
        action, note = test_action(kind, exp, got, r, rule.name if rule else r["rule_id"])
        row["rules"].append({"rule_id": r["rule_id"], "rule": rule.name if rule else "", "expected": exp,
                             "got": got, "kind": kind, "qa_action": action, "time": r.get("timestamp") or "",
                             "qa_note": note, "source": r.get("source")})
    row["qa_action"], row["qa_note"] = call_action(result, rb, result.get("has_metadata", True))
    row["expected_qa_action"] = exp_call.get("qa_action", "")
    row["qa_match"] = row["qa_action"] == row["expected_qa_action"]
    row["rules"].sort(key=lambda x: sort_key(x["qa_action"]))
    return row


def summarize(rows: list[dict]) -> dict:
    n = len(rows)
    rule_rows = [x for row in rows for x in row["rules"]]
    out = {
        "calls": n,
        "overall_correct": sum(r["overall_match"] for r in rows),
        "overall_accuracy_pct": round(100 * sum(r["overall_match"] for r in rows) / n, 1) if n else 0,
        "qa_action_correct": sum(r.get("qa_match", False) for r in rows),
    }
    if rule_rows:
        count = lambda k: sum(x["kind"] == k for x in rule_rows)  # noqa: E731
        out.update({
            "rule_checks": len(rule_rows),
            "rule_matches": count("match"),
            "rule_accuracy_pct": round(100 * count("match") / len(rule_rows), 1),
            "missed_violations": count("MISSED_VIOLATION"),
            "false_alarms": count("FALSE_ALARM"),
            "sent_to_review": count("sent_to_review"),
            "other_mismatches": count("mismatch"),
            "tool_checks_to_investigate": sum(x["qa_action"] == "Investigate" for x in rule_rows),
        })
    return out
