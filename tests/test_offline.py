"""Offline tests - no API key needed. A fake LLM stands in for the real one.

Run:  python -m pytest -q
"""
import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from checker import deterministic, llm, pipeline  # noqa: E402
from checker.redact import redact_text  # noqa: E402
from checker.scoring import compare_call, load_expected  # noqa: E402
from checker.transcript import parse_vtt  # noqa: E402

CALLS = ROOT / "data" / "calls"


def _load(name):
    vtt = CALLS / f"{name}.vtt"
    return vtt.name, vtt.read_bytes(), json.loads(vtt.with_suffix(".json").read_text())


def _fake_llm(expected_rules, hallucinate=None):
    """Returns the expected verdicts, quoting a real agent line as evidence."""
    def fake(provider, system, user, model=None, **kw):
        lines = [l for l in user.splitlines() if re.match(r"^\[\d\d:\d\d\] AGENT:", l)]
        real_quote = re.sub(r"^\[\d\d:\d\d\] AGENT:\s*", "", lines[0]).split(".")[0] if lines else None
        rule_ids = re.findall(r"^### ([A-Z]+-\d+b?) ", user, re.M)
        out = []
        for rid in rule_ids:
            v = expected_rules.get(rid, "NOT_APPLICABLE")
            q = None if v == "NOT_APPLICABLE" else real_quote
            if rid == hallucinate:
                q = "I will have you arrested tonight"
            out.append({"rule_id": rid, "verdict": v, "evidence_quote": q,
                        "reasoning": "fake", "confidence": "high"})
        return llm.LLMResponse(json.dumps({"rule_results": out, "summary": "fake"}), 100, 50, "fake")
    return fake


@pytest.mark.parametrize("version", ["v2", "v2.1"])
@pytest.mark.parametrize("name", [p.stem for p in sorted(CALLS.glob("*.vtt"))])
def test_pipeline_matches_expected_with_perfect_llm(monkeypatch, name, version):
    exp = load_expected()[name]
    llm_view = dict(exp["rules"])
    if name == "call_08_dnd_window":
        llm_view.pop("CLI-04")  # the LLM cannot see the DND window; code must catch it
    monkeypatch.setattr(llm, "complete", _fake_llm(llm_view))
    fn, data, meta = _load(name)
    res = pipeline.run_check(fn, data, meta, "gemini", version)
    row = compare_call(res, exp)
    assert res["overall"] == exp["overall"], row
    assert row["qa_action"] == exp["qa_action"], row["qa_note"]
    assert all(x["kind"] == "match" for x in row["rules"]), [x for x in row["rules"] if x["kind"] != "match"]


def test_made_up_quote_is_downgraded_to_warn(monkeypatch):
    exp = load_expected()["call_03_fake_law_office"]
    monkeypatch.setattr(llm, "complete", _fake_llm(exp["rules"], hallucinate="LAW-06"))
    res = pipeline.run_check(*_load("call_03_fake_law_office"), "gemini", "v2")
    law06 = next(r for r in res["rule_results"] if r["rule_id"] == "LAW-06")
    assert law06["verdict"] == "WARN" and "quote_not_in_transcript" in law06["flags"]


def test_unreadable_reply_becomes_warn_not_crash(monkeypatch):
    monkeypatch.setattr(llm, "complete", lambda *a, **k: llm.LLMResponse("sorry, I can't", 10, 5, "fake"))
    res = pipeline.run_check(*_load("call_01_textbook_payment_plan"), "gemini", "v2")
    assert res["overall"] == "WARN_FOR_REVIEW"
    assert res["usage"]["llm_calls"] == 2  # one retry


def test_dnd_window_crossing_midnight():
    meta = {"call_direction": "outbound", "client_dnd_windows": [{"start": "19:00", "end": "08:00"}]}
    for t, want in [("19:35", "FAIL"), ("23:59", "FAIL"), ("07:59", "FAIL"), ("08:00", "PASS"), ("18:59", "PASS")]:
        meta["call_timestamp_local"] = f"2026-11-21T{t}:00"
        assert deterministic.check_client_dnd(meta)["verdict"] == want, t


def test_calling_hours():
    m = {"call_direction": "outbound"}
    for t, want in [("07:59", "FAIL"), ("08:00", "PASS"), ("20:59", "PASS"), ("21:00", "FAIL")]:
        m["call_timestamp_local"] = f"2026-11-21T{t}:00"
        assert deterministic.check_calling_hours(m)["verdict"] == want, t


def test_redaction_keeps_amounts_masks_identifiers():
    s = redact_text("Call 800-555-0142, account 55012938, card ending in 2231, DOB 11/22/1990, balance $1,850.00")
    assert "[PHONE]" in s and "[ACCOUNT_NO]" in s and "[LAST4]" in s and "[DATE]" in s
    assert "$1,850.00" in s


def test_vtt_parser_reads_speakers():
    turns = parse_vtt((CALLS / "call_04_aunt_disclosure.vtt").read_text())
    assert turns[0].speaker == "Agent" and turns[1].speaker == "Third Party"


def test_batch_zip_and_reports(monkeypatch):
    import io
    import zipfile
    from checker.batch import collect_inputs, run_batch
    from checker.report import to_docx, to_xlsx

    exp = load_expected()["call_08_dnd_window"]["rules"]
    monkeypatch.setattr(llm, "complete", _fake_llm({k: v for k, v in exp.items() if k != "CLI-04"}))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for ext in (".vtt", ".json"):
            z.write(CALLS / f"call_08_dnd_window{ext}", f"inbox/call_08_dnd_window{ext}")
    inputs, notes = collect_inputs([("calls.zip", buf.getvalue()), ("readme.pdf", b"x")])
    assert len(inputs) == 1 and inputs[0].has_metadata and any("unsupported" in n for n in notes)
    results = run_batch(inputs, "gemini")
    assert results[0]["overall"] == "NON_COMPLIANT" and results[0]["agent_name"] == "Grace Liu"
    assert to_xlsx(results)[:2] == b"PK" and to_docx(results)[:2] == b"PK"


def test_v2_keeps_its_original_rule_wording(monkeypatch):
    """v2 must send the same rule text as the first real run, so saved answers still match."""
    seen = {}
    def fake(provider, system, user, model=None, **kw):
        seen[system[:20] + str(len(seen))] = user
        return llm.LLMResponse('{"rule_results": [], "summary": ""}', 1, 1, "fake")
    monkeypatch.setattr(llm, "complete", fake)
    pipeline.run_check(*_load("call_01_textbook_payment_plan"), "gemini", "v2")
    pipeline.run_check(*_load("call_01_textbook_payment_plan"), "gemini", "v2.1")
    v2_user, v21_user = list(seen.values())
    assert "Must happen early in the call, before debt details." in v2_user
    assert "SAME agent turn" in v21_user and "SAME agent turn" not in v2_user
