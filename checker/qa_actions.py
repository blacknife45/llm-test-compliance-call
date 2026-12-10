"""QA Action: what the QA team does with a call, ranked by how serious it is.

Ladder (first match wins; thresholds live in rulebook.yaml -> qa_escalation):

    Review Record  the agent threatened, abused or misrepresented themselves (any FAIL on a threat rule),
                   or broke manager_threshold (default 3) or more rules
                   -> listen at the timestamps and report to the agent's immediate manager
    Investigate    the tool is unsure or its evidence did not check out: a WARN verdict, a quote that is not
                   in the transcript, the model and the code disagreeing, or no call-facts file
                   -> check the call facts / rulebook / prompt / code before anyone acts
    Warn Agent     1 to (threshold - 1) violations and no threats
                   -> send the agent a compliance warning naming the rule(s)
    None           no violations. Minor coaching tips and follow-ups the agent logged are noted only.

The same ladder runs on real calls and on the sample calls, so the test suite can check that the
expected QA Action comes out. Rule-level disagreements with the answer key in the test suite are
always Investigate (the tool, rulebook or prompt got it wrong).
"""
from __future__ import annotations

NONE, WARN_AGENT, REVIEW, INVESTIGATE = "None", "Warn Agent", "Review Record", "Investigate"
ACTIONS = [REVIEW, INVESTIGATE, WARN_AGENT, NONE]          # most to least urgent
_ORDER = {a: i for i, a in enumerate(ACTIONS)}

_FLAG_TEXT = {
    "quote_not_in_transcript": "the model's quoted evidence is not in the transcript (possible made-up quote or transcript problem)",
    "no_evidence": "the model gave no quote to support its verdict",
    "low_confidence": "the model said it had low confidence",
    "missing": "the model skipped this rule",
    "invalid_json": "the model's reply could not be read",
}


def _at(r: dict) -> str:
    return f" at {r['timestamp']}" if r.get("timestamp") else ""


def _flag_note(flags) -> str | None:
    for f in flags or []:
        if f.startswith("llm_said_"):
            return f"the LLM said {f.removeprefix('llm_said_')} but the account data says otherwise (check rule wording / prompt)"
        if f.startswith("bad_verdict"):
            return "the model returned an unknown verdict (check the prompt)"
        if f in _FLAG_TEXT:
            return _FLAG_TEXT[f]
    return None


def _rule(rb, rid):
    return rb.by_id(rid) if rb else None


# ---------------------------------------------------------------- one rule
def live_action(r: dict, rb=None) -> tuple[str, str]:
    """QA Action for a single rule result."""
    esc = rb.escalation if rb else {"threat_rules": ["LAW-04", "LAW-05", "LAW-06"], "follow_up_rules": ["LAW-08", "LAW-10"]}
    rule = _rule(rb, r["rule_id"])
    name = rule.name if rule else r["rule_id"]
    flag = _flag_note(r.get("flags"))
    if flag:
        return INVESTIGATE, f"Tool issue on '{name}': {flag}."
    v = r.get("verdict")
    if v == "WARN":
        why = r.get("reasoning", "").split(" [")[0]
        return INVESTIGATE, f"Tool could not decide on '{name}'{_at(r)}: {why}"
    if v == "FAIL":
        if r["rule_id"] in esc["threat_rules"]:
            return REVIEW, f"Report to immediate manager: '{name}'{_at(r)}."
        if rule and rule.severity == "minor":
            return NONE, f"Coaching tip: '{name}'{_at(r)}."
        if r.get("source") == "code":
            return WARN_AGENT, (f"Warn agent: '{name}' ({r.get('evidence_metadata') or r.get('reasoning', '')}). "
                                "Also check whether the dialer or the agent placed the call.")
        return WARN_AGENT, f"Warn agent: '{name}'{_at(r)}."
    if v == "PASS" and r["rule_id"] in esc["follow_up_rules"]:
        return NONE, f"Follow-up logged by agent ('{name}'){_at(r)}."
    return NONE, ""


# ---------------------------------------------------------------- whole call
def call_action(result: dict, rb, has_metadata: bool = True) -> tuple[str, str]:
    """Escalation ladder for one call. Returns (action, note)."""
    if result.get("overall") == "ERROR":
        return INVESTIGATE, f"The call could not be checked: {result.get('summary', '')}"
    rules = result.get("rule_results", [])
    if not rules:   # v1 output has no per-rule detail
        return (WARN_AGENT, "v1 reported issues but no per-rule detail.") if result.get("overall") == "NON_COMPLIANT" \
            else (NONE, "")

    esc = rb.escalation
    per_rule = [(r, *live_action(r, rb)) for r in rules]
    threats = [(r, n) for r, a, n in per_rule if a == REVIEW]
    violations = [(r, n) for r, a, n in per_rule
                  if r["verdict"] == "FAIL" and a in (REVIEW, WARN_AGENT)]
    unsure = [(r, n) for r, a, n in per_rule if a == INVESTIGATE]
    notes_only = [n for r, a, n in per_rule if a == NONE and n]

    def names(items):
        return "; ".join(f"{_rule(rb, r['rule_id']).name}{_at(r)}" for r, _ in items)

    extra = []
    if unsure:
        extra.append(f"also {len(unsure)} item(s) the tool was unsure about")
    if not has_metadata:
        extra.append("no call-facts file, so time and account rules were not checked")

    if threats or len(violations) >= esc["manager_threshold"]:
        reason = (f"agent used threats / abuse / misrepresentation ({names(threats)})" if threats
                  else f"{len(violations)} violations ({names(violations)})")
        if threats and len(violations) > len(threats):
            reason += f"; {len(violations)} violations in total"
        return REVIEW, "Report to immediate manager: " + reason + "." + (f" ({'; '.join(extra)})" if extra else "")
    if unsure or not has_metadata:
        parts = [n for _, n in unsure]
        if not has_metadata:
            parts.append("No call-facts file: time and account rules were not checked.")
        if violations:
            parts.append(f"Pending: {len(violations)} violation(s) ({names(violations)}) - warn the agent once confirmed.")
        return INVESTIGATE, " ".join(parts)
    if violations:
        note = f"Send compliance warning to agent for: {names(violations)}."
        if any(r.get("source") == "code" for r, _ in violations):
            note += " Time rule broken: check whether the dialer or the agent placed the call."
        return WARN_AGENT, note
    return NONE, " ".join(notes_only)


# ---------------------------------------------------------------- test suite, one rule
def test_action(kind: str, expected: str, got: str, r: dict, rule_name: str = "") -> tuple[str, str]:
    """Rule-level check against the answer key. Any disagreement means the tool needs a look."""
    if kind == "match":
        flag = _flag_note(r.get("flags"))
        return (INVESTIGATE, f"Right answer, but {flag}.") if flag else (NONE, "")
    reason = r.get("reasoning", "").split(" [")[0]
    if kind == "MISSED_VIOLATION":
        return INVESTIGATE, (f"High priority: a real violation was passed as {got}. Check the '{rule_name}' wording "
                             f"and the prompt. Model's reason: {reason}")
    if kind == "FALSE_ALARM":
        return INVESTIGATE, (f"The agent did this correctly but the tool said FAIL. Check whether '{rule_name}' is "
                             f"worded too strictly. Model's reason: {reason}")
    if kind == "sent_to_review":
        flag = _flag_note(r.get("flags"))
        return INVESTIGATE, f"Expected {expected}, tool said WARN: " + (flag or reason)
    return INVESTIGATE, (f"Expected {expected}, got {got}: the tool and the answer key disagree on whether "
                         f"'{rule_name}' applies. Check its 'applies when' wording.")


def sort_key(action: str) -> int:
    return min(_ORDER.get(a.strip(), len(ACTIONS)) for a in str(action).split("+"))
