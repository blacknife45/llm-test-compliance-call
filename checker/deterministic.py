"""Rules checked by plain Python from call metadata - no LLM involved.

Time-of-day and time-zone logic lives here on purpose: an LLM can misread a
timestamp or skip the check entirely, and these rules have exact answers.
"""
from __future__ import annotations

from datetime import datetime, time


def _verdict(rule_id, verdict, reasoning, evidence=None):
    return {
        "rule_id": rule_id,
        "verdict": verdict,
        "evidence_quote": None,
        "evidence_metadata": evidence,
        "reasoning": reasoning,
        "confidence": "high",
        "source": "code",
    }


def _call_time(meta: dict) -> time | None:
    raw = meta.get("call_timestamp_local")
    if not raw:
        return None
    return datetime.fromisoformat(raw).time()


def _in_window(t: time, start: time, end: time) -> bool:
    """Window may cross midnight (e.g. 19:00 -> 08:00)."""
    if start <= end:
        return start <= t < end
    return t >= start or t < end


def check_calling_hours(meta: dict) -> dict:
    """LAW-07: outbound calls only between 08:00 and 21:00 consumer local time."""
    if meta.get("call_direction") != "outbound":
        return _verdict("LAW-07", "NOT_APPLICABLE", "Inbound call.")
    t = _call_time(meta)
    if t is None:
        return _verdict("LAW-07", "WARN", "No call timestamp in metadata.")
    ev = f"{meta['call_timestamp_local']} ({meta.get('consumer_timezone', 'tz unknown')})"
    if time(8, 0) <= t < time(21, 0):
        return _verdict("LAW-07", "PASS", "Call placed within 08:00-21:00 consumer local time.", ev)
    return _verdict("LAW-07", "FAIL", "Call placed outside 08:00-21:00 consumer local time.", ev)


def check_client_dnd(meta: dict) -> dict:
    """CLI-04: client do-not-disturb windows."""
    windows = meta.get("client_dnd_windows") or []
    if meta.get("call_direction") != "outbound" or not windows:
        return _verdict("CLI-04", "NOT_APPLICABLE", "No client DND window on this account.")
    t = _call_time(meta)
    if t is None:
        return _verdict("CLI-04", "WARN", "No call timestamp in metadata.")
    for w in windows:
        start, end = time.fromisoformat(w["start"]), time.fromisoformat(w["end"])
        if _in_window(t, start, end):
            ev = (f"Call at {meta['call_timestamp_local']} ({meta.get('consumer_timezone')}) is inside "
                  f"client DND window {w['start']}-{w['end']}: {w.get('reason', '')}")
            return _verdict("CLI-04", "FAIL", "Call placed inside a client do-not-disturb window.", ev)
    return _verdict("CLI-04", "PASS", "Call placed outside all client DND windows.")


def metadata_overrides(meta: dict) -> dict[str, dict]:
    """Hybrid rules where metadata alone proves a FAIL. Overrides the LLM verdict."""
    out: dict[str, dict] = {}
    if meta.get("cease_request_on_file") and meta.get("call_direction") == "outbound":
        out["LAW-10"] = _verdict("LAW-10", "FAIL", "Outbound call made while a cease request was on file.",
                                 "cease_request_on_file = true")
    if meta.get("attorney_on_record") and meta.get("contact_type") == "consumer":
        out["LAW-09"] = _verdict("LAW-09", "FAIL", "Consumer contacted directly while an attorney is on record.",
                                 "attorney_on_record = true")
    attempts = meta.get("call_attempts_last_7_days") or 0
    if attempts > 7:
        out["LAW-04"] = _verdict("LAW-04", "FAIL", f"{attempts} call attempts in 7 days (limit 7).",
                                 f"call_attempts_last_7_days = {attempts}")
    return out


def run_deterministic(meta: dict) -> tuple[dict[str, dict], dict[str, dict]]:
    """Returns (code-only rule results, overrides for hybrid rules)."""
    own = {r["rule_id"]: r for r in (check_calling_hours(meta), check_client_dnd(meta))}
    return own, metadata_overrides(meta)
