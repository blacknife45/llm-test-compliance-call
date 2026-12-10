"""The whole check, start to finish.

    EXTRACT   transcript file -> speaker turns
    PROTECT   mask personal identifiers before anything leaves the machine
    ANALYZE   LLM judges the transcript rules (prompt v1 or v2)
    VERIFY    code checks time rules, metadata facts and every quoted piece of evidence
    REPORT    one verdict per rule + overall result

prompt_version="v1" reproduces the first version of the tool (naive prompt,
transcript only, no code checks) so the before/after can be compared.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from . import deterministic, llm
from .redact import redact_turns
from .rules import load_rulebook, Rulebook
from .transcript import Turn, load_transcript, render

ROOT = Path(__file__).resolve().parent.parent
PROMPTS = ROOT / "prompts"
VERDICTS = {"PASS", "FAIL", "WARN", "NOT_APPLICABLE"}

# Each prompt version = a system prompt + the rulebook wording it was tested with.
# v2 keeps its original rule wording so its results can be reproduced for the before/after.
PROMPT_VERSIONS = {
    "v1": {"system": None, "rulebook": ROOT / "rulebook.yaml"},
    "v2": {"system": "v2_system.txt", "rulebook": ROOT / "prompts" / "history" / "rulebook_v2.yaml"},
    "v2.1": {"system": "v2_1_system.txt", "rulebook": ROOT / "rulebook.yaml"},
}
LATEST = "v2.1"

FACT_FIELDS = [
    ("call_direction", "Call direction"),
    ("contact_type", "Who the agent reached"),
    ("is_first_contact", "First conversation about this debt"),
    ("validation_notice_sent", "Validation notice sent"),
    ("validation_notice_date", "Validation notice date"),
    ("dispute_on_file", "Dispute already on file"),
    ("cease_request_on_file", "Stop-contact request already on file"),
    ("attorney_on_record", "Attorney already on record"),
    ("debt_amount_claimed", "Correct balance owed"),
    ("litigation_approved_by_client", "Client has approved legal action"),
    ("account_notes", "Client account notes"),
]


# ---------------------------------------------------------------- helpers
def _read(name: str) -> str:
    return (PROMPTS / name).read_text(encoding="utf-8")


def _facts_block(meta: dict, rb: Rulebook) -> str:
    lines = [f"- Client: {rb.client_name}"]
    for key, label in FACT_FIELDS:
        val = meta.get(key)
        if key == "litigation_approved_by_client" and val is None:
            val = "UNKNOWN - not provided by the client"
        elif key == "account_notes":
            val = "; ".join(val) if val else "none"
        elif isinstance(val, float):
            val = f"${val:,.2f}"
        lines.append(f"- {label}: {val}")
    return "\n".join(lines)


def _parse_json(text: str) -> dict:
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1:
        raise ValueError("no JSON object in reply")
    return json.loads(text[start:end + 1])


_SPEAKER_TAG = re.compile(r"\[\d{2}:\d{2}\]\s*[A-Z ]+:\s*")
_NO_QUOTE = {"not found", "n/a", "na", "none", "null", "-", ""}


def _norm(s: str) -> str:
    s = s.replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"')
    return re.sub(r"\s+", " ", s).strip().lower()


def clean_quote(quote) -> str | None:
    """Models sometimes write 'not found' instead of null. Treat that as no quote."""
    if quote is None:
        return None
    q = str(quote).strip()
    return None if _norm(q).strip(" .\"'") in _NO_QUOTE else q


def locate_quote(quote: str, turns: list[Turn]) -> Turn | None:
    """Return the first turn the quote comes from, or None if it is not in the transcript.

    A quote may join several lines with '...', '/' or '[mm:ss] SPEAKER:' tags.
    Every piece must appear in the transcript, in order. Pieces may span turns."""
    q = _SPEAKER_TAG.sub(" ... ", quote or "")
    pieces = [_norm(p).strip(" .,\"'") for p in re.split(r"\.\.\.|\u2026|\s/\s", q)]
    pieces = [p for p in pieces if len(p) >= 3]
    if not pieces:
        return None
    bodies = [_norm(t.text) for t in turns]
    first, pos = None, 0
    for piece in pieces:
        hit = next((i for i in range(pos, len(bodies)) if piece in bodies[i]), None)
        if hit is None:
            return None
        first = first if first is not None else hit
        pos = hit
    return turns[first]


# ---------------------------------------------------------------- v1
def _run_v1(turns, meta, rb, provider, model, use_cache, cache_only) -> dict:
    names = "\n".join(f"- {r.name}" for r in rb.rules)
    prompt = _read("v1_naive.txt").replace("{{RULE_NAMES}}", names).replace("{{TRANSCRIPT}}", render(turns))
    resp = llm.complete(provider, "", prompt, model, use_cache=use_cache, cache_only=cache_only)
    try:
        data = _parse_json(resp.text)
        overall = "COMPLIANT" if data.get("compliant") else "NON_COMPLIANT"
        issues = data.get("issues", [])
    except (ValueError, json.JSONDecodeError):
        overall, issues = "ERROR", [f"Unreadable model reply: {resp.text[:200]}"]
    return {
        "overall": overall, "rule_results": [], "issues": issues,
        "summary": "; ".join(issues) if issues else "No issues reported.",
        "usage": _usage([resp]), "prompts": {"user": prompt},
    }


# ---------------------------------------------------------------- v2
def _ask_v2(turns, meta, rb, provider, model, use_cache, cache_only, version="v2.1"):
    rules = rb.llm_rules
    system = _read(PROMPT_VERSIONS[version]["system"])
    user = (_read("v2_user.txt")
            .replace("{{CALL_FACTS}}", _facts_block(meta, rb))
            .replace("{{RULE_COUNT}}", str(len(rules)))
            .replace("{{RULES}}", "\n\n".join(r.prompt_block() for r in rules))
            .replace("{{TRANSCRIPT}}", render(turns)))
    responses = [llm.complete(provider, system, user, model, use_cache=use_cache, cache_only=cache_only)]
    try:
        return _parse_json(responses[0].text), responses, system, user
    except (ValueError, json.JSONDecodeError):
        retry = user + "\n\nYour previous reply was not valid JSON. Return ONLY the JSON object."
        responses.append(llm.complete(provider, system, retry, model, use_cache=use_cache, cache_only=cache_only))
        try:
            return _parse_json(responses[-1].text), responses, system, user
        except (ValueError, json.JSONDecodeError):
            return None, responses, system, user


def _post_check(raw: dict | None, turns, rb: Rulebook) -> dict[str, dict]:
    """Guardrails on the LLM's answer. Anything unproven becomes WARN."""
    got = {}
    for item in (raw or {}).get("rule_results", []):
        if isinstance(item, dict) and item.get("rule_id"):
            got[item["rule_id"]] = item

    results = {}
    for rule in rb.llm_rules:
        item = dict(got.get(rule.id) or {})
        verdict = str(item.get("verdict", "")).upper().strip()
        r = {
            "rule_id": rule.id, "verdict": verdict,
            "evidence_quote": clean_quote(item.get("evidence_quote")),
            "reasoning": item.get("reasoning", ""), "confidence": str(item.get("confidence", "")).lower(),
            "source": "llm", "timestamp": None, "flags": [],
        }
        if raw is None:
            r.update(verdict="WARN", reasoning="Model reply could not be read.", flags=["invalid_json"])
        elif not item:
            r.update(verdict="WARN", reasoning="Model skipped this rule.", flags=["missing"])
        elif verdict not in VERDICTS:
            r.update(verdict="WARN", flags=[f"bad_verdict:{verdict}"])

        if r["evidence_quote"]:
            turn = locate_quote(r["evidence_quote"], turns)
            if turn:
                r["timestamp"] = turn.start
            elif r["verdict"] in ("PASS", "FAIL", "WARN"):
                r["flags"].append("quote_not_in_transcript")
                r["verdict"] = "WARN"
        # "Must say X" rules prove a PASS with a quote; their FAIL is an absence, so no quote is possible.
        # Every other FAIL is something the agent said, so it must be quoted.
        if rule.id in rb.quote_required_on_pass:
            needs_quote = r["verdict"] == "PASS"
        else:
            needs_quote = r["verdict"] == "FAIL"
        if needs_quote and not r["evidence_quote"]:
            r["flags"].append("no_evidence")
            r["verdict"] = "WARN"
        if r["confidence"] == "low" and r["verdict"] in ("PASS", "FAIL"):
            r["flags"].append("low_confidence")
            r["verdict"] = "WARN"
        if r["flags"] and r["verdict"] == "WARN":
            r["reasoning"] = (r["reasoning"] + " [Downgraded to WARN by code: " + ", ".join(r["flags"]) + "]").strip()
        results[rule.id] = r
    return results


def _aggregate(results: dict[str, dict], rb: Rulebook) -> tuple[str, list[str], float]:
    critical_fails = [rid for rid, r in results.items()
                      if r["verdict"] == "FAIL" and rb.by_id(rid).severity == "critical"]
    if critical_fails:
        overall = "NON_COMPLIANT"
    elif any(r["verdict"] in ("FAIL", "WARN") for r in results.values()):
        overall = "WARN_FOR_REVIEW"
    else:
        overall = "COMPLIANT"
    applicable = [r for r in results.values() if r["verdict"] != "NOT_APPLICABLE"]
    passed = sum(r["verdict"] == "PASS" for r in applicable)
    score = round(100 * passed / len(applicable), 1) if applicable else 100.0
    return overall, critical_fails, score


def _usage(responses) -> dict:
    return {
        "llm_calls": len(responses),
        "input_tokens": sum(r.input_tokens for r in responses),
        "output_tokens": sum(r.output_tokens for r in responses),
        "from_cache": all(r.cached for r in responses),
        "model": responses[-1].model if responses else None,
    }


def _run_v2(turns, meta, rb, provider, model, use_cache, cache_only, version="v2.1") -> dict:
    raw, responses, system, user = _ask_v2(turns, meta, rb, provider, model, use_cache, cache_only, version)
    results = _post_check(raw, turns, rb)
    code_rules, overrides = deterministic.run_deterministic(meta)
    for rid, r in {**code_rules, **overrides}.items():
        flags = []
        if rid in results and results[rid]["verdict"] != r["verdict"]:
            r["reasoning"] += f" (LLM said {results[rid]['verdict']}; code decides.)"
            if rid in ("LAW-09", "LAW-10"):  # the LLM was given this fact, so disagreeing is a tool problem
                flags.append(f"llm_said_{results[rid]['verdict']}")
        results[rid] = {"timestamp": None, **r, "flags": flags}
    ordered = {r.id: results[r.id] for r in rb.rules if r.id in results}
    overall, critical, score = _aggregate(ordered, rb)
    return {
        "overall": overall, "critical_failures": critical, "compliance_score": score,
        "rule_results": list(ordered.values()),
        "summary": (raw or {}).get("summary", "Model reply could not be read."),
        "usage": _usage(responses), "prompts": {"system": system, "user": user},
    }


# ---------------------------------------------------------------- entry point
def run_check(filename: str, data: bytes, meta: dict, provider: str = "gemini",
              prompt_version: str = LATEST, model: str | None = None,
              use_cache: bool = True, cache_only: bool = False) -> dict:
    if prompt_version not in PROMPT_VERSIONS:
        raise ValueError(f"Unknown prompt version '{prompt_version}'. Use one of {list(PROMPT_VERSIONS)}.")
    rb = load_rulebook(meta.get("client_id", "HARBORVIEW"), PROMPT_VERSIONS[prompt_version]["rulebook"])
    turns = load_transcript(filename, data)
    if not turns:
        raise ValueError("No speaker turns found in the transcript.")
    safe_turns, masked = redact_turns(turns)
    if prompt_version == "v1":
        result = _run_v1(safe_turns, meta, rb, provider, model, use_cache, cache_only)
    else:
        result = _run_v2(safe_turns, meta, rb, provider, model, use_cache, cache_only, prompt_version)
    result.update({
        "call_id": meta.get("call_id", Path(filename).stem),
        "prompt_version": prompt_version, "provider": provider,
        "turns": len(turns), "masked_items": masked,
        "redacted_transcript": render(safe_turns),
    })
    return result
