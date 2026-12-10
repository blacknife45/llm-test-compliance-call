"""Call Compliance Checker - Streamlit app.   Run:  streamlit run app.py"""
from __future__ import annotations

import hashlib
import io
import os
import zipfile
from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st

from checker.batch import collect_inputs, run_batch
from checker.llm import DEFAULT_MODELS
from checker.qa_actions import live_action, sort_key
from checker.report import QA_COLOR, STATUS_COLOR, agent_performance, call_qa, status_of, to_docx, to_xlsx
from checker.rules import load_rulebook
from checker.scoring import load_expected
from checker.versions import changelog_upto, flowchart_dot

ROOT = Path(__file__).resolve().parent
CALLS = ROOT / "data" / "calls"

st.set_page_config(page_title="Call Compliance Checker", page_icon="📞", layout="wide")

BADGE = {"PASS": ("✅ PASS", "green"), "FAIL": ("❌ FAIL", "red"),
         "NEEDS REVIEW": ("⚠️ NEEDS REVIEW", "orange"), "ERROR": ("ERROR", "gray")}
VERDICT_ICON = {"PASS": "✅ PASS", "FAIL": "❌ FAIL", "WARN": "⚠️ WARN", "NOT_APPLICABLE": "– n/a"}

# ---------------------------------------------------------------- sidebar
with st.sidebar:
    st.header("Settings")
    provider = st.selectbox("LLM provider", ["gemini", "anthropic", "openai"],
                            help="Gemini has a free tier, so it is the default.")
    model = st.text_input("Model", DEFAULT_MODELS[provider])
    key_name = {"gemini": "GEMINI_API_KEY", "anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY"}[provider]
    if not os.getenv(key_name):
        typed = st.text_input(f"{key_name}", type="password", help="Or put it in a .env file.")
        if typed:
            os.environ[key_name] = typed
    prompt_version = st.radio("Prompt version", ["v2.1", "v2", "v1"], horizontal=True,
                              help="v1 = first attempt. v2 = rule-by-rule with evidence. "
                                   "v2.1 = rule wording fixed after the first real test run (current).")
    cache_mode = st.radio("Answers", ["Use cache", "Fresh call", "Cache only"],
                          help="Cache saves cost and gives repeatable demos.")
    use_cache = cache_mode != "Fresh call"
    cache_only = cache_mode == "Cache only"
    st.divider()
    st.caption("All transcripts are fictional. Personal identifiers are masked before any text is sent to the LLM.")

st.title("📞 Collection Call Compliance Checker")
st.caption("Drop in call transcripts. Each call is checked against debt-collection law (FDCPA / Reg F) and the "
           "client's protocol, and you get an Excel and Word report with every finding and its evidence.")

tab_check, tab_suite, tab_how, tab_rules = st.tabs(["Check calls", "Test suite", "How it works", "Rulebook"])


# ---------------------------------------------------------------- helpers
def show_detail(res: dict, expected: dict | None = None):
    status = status_of(res)
    label, color = BADGE.get(status, (status, "gray"))
    c1, c2, c3, c4 = st.columns(4)
    c1.markdown(f"### :{color}[{label}]")
    c2.metric("Rules passed", f"{res.get('compliance_score', '–')}%")
    c3.metric("Tokens in / out", f"{res['usage']['input_tokens']:,} / {res['usage']['output_tokens']:,}",
              help="From cache" if res["usage"].get("from_cache") else "Fresh API call")
    c4.metric("Items masked", res.get("masked_items", 0))
    if expected:
        exp_status = status_of({"overall": expected["overall"]})
        st.info(f"Expected: **{exp_status}** → {'matches ✅' if exp_status == status else 'does NOT match ❌'}")
    st.write(res.get("summary", ""))

    if res.get("rule_results"):
        rb = load_rulebook()
        rows = []
        for r in res["rule_results"]:
            rule = rb.by_id(r["rule_id"])
            action, note = live_action(r, rb)
            row = {"Rule": r["rule_id"], "Name": rule.name if rule else "", "Severity": rule.severity if rule else "",
                   "Verdict": VERDICT_ICON.get(r["verdict"], r["verdict"]),
                   "QA Action": action, "Time": r.get("timestamp") or "", "QA Note": note,
                   "Checked by": "code" if r.get("source") == "code" else "LLM",
                   "Evidence": r.get("evidence_quote") or r.get("evidence_metadata") or "",
                   "Why": r.get("reasoning", "")}
            if expected:
                exp = expected["rules"].get(r["rule_id"], "NOT_APPLICABLE")
                row["Expected"] = VERDICT_ICON.get(exp, exp)
            rows.append(row)
        df = pd.DataFrame(rows)
        if st.toggle("Hide rules that did not apply", value=True, key=f"na_{res['call_id']}"):
            df = df[~df["Verdict"].str.contains("n/a")]
        st.dataframe(df.style.map(qa_style, subset=["QA Action"]), width="stretch", hide_index=True)
    elif res.get("issues"):
        st.markdown("**Issues reported (v1 gives no per-rule detail):**")
        for i in res["issues"]:
            st.markdown(f"- {i}")

    with st.expander("Transcript as sent to the LLM (masked)"):
        st.code(res.get("redacted_transcript", ""), language=None)
    with st.expander("Prompt sent"):
        if res.get("prompts", {}).get("system"):
            st.code(res["prompts"]["system"], language=None)
        st.code(res.get("prompts", {}).get("user", ""), language=None)


def qa_style(v):
    color = QA_COLOR.get(str(v))
    return f"background-color: #{color}; color: #111; font-weight: 600" if color and v != "None" else ""


QA_LEGEND = ("**QA Action** — 🟥 **Review Record**: threats/abuse or 3+ violations → report to the agent's manager · "
             "🟦 **Investigate**: the tool is unsure, check before acting · "
             "🟨 **Warn Agent**: 1-2 violations → send the agent a compliance warning · "
             "⬜ **None**: nothing to do (follow-ups and coaching tips are noted)")


def sample_zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for p in sorted(CALLS.iterdir()):
            z.write(p, p.name)
    return buf.getvalue()


# ---------------------------------------------------------------- tab 1: check calls
with tab_check:
    left, right = st.columns([3, 1])
    with left:
        uploads = st.file_uploader(
            "Insert transcripts here: .vtt, .docx or .txt files, a .zip, or a whole folder's files at once. "
            "Add each call's .json (same name) for the account facts.",
            type=["vtt", "docx", "txt", "json", "zip"], accept_multiple_files=True)
    with right:
        st.write("")
        use_samples = st.button("Use the 7 sample calls", width="stretch")
        st.download_button("Download sample calls (.zip)", sample_zip(), "sample_calls.zip", width="stretch")

    files = [(u.name, u.getvalue()) for u in uploads] if uploads else []
    if use_samples:
        files = [(p.name, p.read_bytes()) for p in sorted(CALLS.iterdir())]
        st.session_state["using_samples"] = True
    elif uploads:
        st.session_state["using_samples"] = False

    if files:
        inputs, notes = collect_inputs(files)
        signature = hashlib.sha1(
            ("|".join(f"{n}:{len(d)}" for n, d in files) + provider + (model or "") + prompt_version).encode()
        ).hexdigest()
        if inputs and st.session_state.get("batch_sig") != signature:   # auto-run on new upload
            bar = st.progress(0.0, text="Starting...")
            results = run_batch(inputs, provider, prompt_version, model or None, use_cache, cache_only,
                                on_progress=lambda i, n, name: bar.progress((i - 1) / n, text=f"Checking {name} ({i}/{n})"))
            bar.empty()
            st.session_state.update(batch_sig=signature, batch=results, batch_notes=notes)
        elif not inputs:
            st.warning("No transcripts found in what you uploaded.")

    results = st.session_state.get("batch")
    if results:
        for n in st.session_state.get("batch_notes", []):
            st.caption(f"ℹ️ {n}")
        counts = pd.Series([status_of(r) for r in results]).value_counts()
        m = st.columns(4)
        m[0].metric("Calls checked", len(results))
        m[1].metric("✅ Pass", int(counts.get("PASS", 0)))
        m[2].metric("⚠️ Needs review", int(counts.get("NEEDS REVIEW", 0)))
        m[3].metric("❌ Fail", int(counts.get("FAIL", 0)))

        report_meta = {"model": model or DEFAULT_MODELS[provider], "prompt_version": prompt_version}
        stamp = datetime.now().strftime("%Y%m%d_%H%M")
        d1, d2, _ = st.columns([1, 1, 2])
        d1.download_button("⬇️ Excel report (.xlsx)", to_xlsx(results, report_meta),
                           f"compliance_report_{stamp}.xlsx", type="primary", width="stretch")
        d2.download_button("⬇️ Word report (.docx)", to_docx(results, report_meta),
                           f"compliance_report_{stamp}.docx", width="stretch")

        rb = load_rulebook()
        table = pd.DataFrame([{
            "Call": r["call_id"], "Agent": r.get("agent_name"), "Status": status_of(r),
            "QA Action": call_qa(r)[0], "QA Note": call_qa(r)[1],
            "Score %": r.get("compliance_score"),
            "Violations": "; ".join(rb.by_id(x["rule_id"]).name for x in r.get("rule_results", [])
                                    if x["verdict"] == "FAIL") or "None",
            "Needs review": "; ".join(rb.by_id(x["rule_id"]).name for x in r.get("rule_results", [])
                                      if x["verdict"] == "WARN") or "None",
        } for r in results])
        st.caption(QA_LEGEND)
        table = table.sort_values("QA Action", key=lambda c: c.map(sort_key), kind="stable")
        st.dataframe(table.style.map(lambda v: f"background-color: #{STATUS_COLOR.get(v, 'ffffff')}; color: #111",
                                     subset=["Status"]).map(qa_style, subset=["QA Action"]),
                     width="stretch", hide_index=True)

        st.subheader("Agent performance")
        st.dataframe(pd.DataFrame(agent_performance(results)), width="stretch", hide_index=True)

        st.subheader("Call details")
        expected_all = load_expected() if st.session_state.get("using_samples") else {}
        for r in results:
            with st.expander(f"{BADGE.get(status_of(r), ('', ''))[0]}  {r['call_id']}  ·  {r.get('agent_name')}"):
                show_detail(r, expected_all.get(r["call_id"]))

# ---------------------------------------------------------------- tab 2: test suite
with tab_suite:
    st.write("Runs all 7 sample calls and compares the checker with the expected results written by hand.")
    if st.button("Run test suite", type="primary"):
        from checker.llm import LLMError
        from run_tests import run_suite
        log = st.empty()
        try:
            _, rows, summary = run_suite(provider, prompt_version, model or None, use_cache, cache_only,
                                         log=lambda m: log.write(m))
            st.session_state["suite"] = (rows, summary)
        except LLMError as e:
            st.error(str(e))
    if "suite" in st.session_state:
        rows, summary = st.session_state["suite"]
        cols = st.columns(5)
        cols[0].metric("Overall verdict correct", f"{summary['overall_correct']}/{summary['calls']}")
        cols[1].metric("QA action correct", f"{summary['qa_action_correct']}/{summary['calls']}")
        if "rule_accuracy_pct" in summary:
            cols[2].metric("Rule-level accuracy", f"{summary['rule_accuracy_pct']}%")
            cols[3].metric("Missed violations", summary["missed_violations"])
            cols[4].metric("False alarms", summary["false_alarms"])
        st.caption(QA_LEGEND)
        calls_df = pd.DataFrame([{"Call": r["call_id"], "Expected": r["expected_overall"], "Got": r["got_overall"],
                                  "Match": r["overall_match"], "Expected QA Action": r["expected_qa_action"],
                                  "QA Action": r["qa_action"], "QA match": r["qa_match"], "QA Note": r["qa_note"]}
                                 for r in rows])
        st.dataframe(calls_df.style.map(qa_style, subset=["Expected QA Action", "QA Action"]),
                     width="stretch", hide_index=True,
                     column_config={"QA Note": st.column_config.TextColumn(width="large")})
        todo = [{"Call": r["call_id"], "Rule": f"{x['rule_id']} {x['rule']}", "Expected": x["expected"],
                 "Got": x["got"], "Kind": x["kind"], "QA Action": x["qa_action"], "Time": x["time"],
                 "QA Note": x["qa_note"], "Checked by": x["source"]}
                for r in rows for x in r["rules"] if x["qa_action"] != "None"]
        if todo:
            st.subheader("Tool checks: where the tool disagreed with the answer key")
            st.caption("Each row is a possible rulebook, prompt or code problem (QA Action = Investigate).")
            todo_df = pd.DataFrame(todo)
            st.dataframe(todo_df.style.map(qa_style, subset=["QA Action"]), width="stretch", hide_index=True,
                         column_config={"QA Note": st.column_config.TextColumn(width="large")})

# ---------------------------------------------------------------- tab 3: how it works
with tab_how:
    st.write(f"Showing prompt **{prompt_version}** (change it in the sidebar).")
    left, right = st.columns([3, 2])
    with left:
        with st.expander(f"Flowchart - prompt {prompt_version}", expanded=True):
            st.graphviz_chart(flowchart_dot(prompt_version), width="stretch")
            if prompt_version != "v1":
                st.caption("Purple = done by the LLM · Green = done by plain code (exact and repeatable) · "
                           "Coloured boxes at the bottom = QA Action")
        with st.expander(f"Prompt used in {prompt_version}"):
            if prompt_version == "v1":
                st.code((ROOT / "prompts" / "v1_naive.txt").read_text(encoding="utf-8"), language=None)
            else:
                sys_file = "v2_system.txt" if prompt_version == "v2" else "v2_1_system.txt"
                st.markdown("**System prompt**")
                st.code((ROOT / "prompts" / sys_file).read_text(encoding="utf-8"), language=None)
                st.markdown("**User prompt template** (call facts, the 17 rules from the rulebook, then the transcript)")
                st.code((ROOT / "prompts" / "v2_user.txt").read_text(encoding="utf-8"), language=None)
    with right:
        with st.expander(f"Changelog up to {prompt_version}", expanded=True):
            for ver, entry in changelog_upto(prompt_version):
                st.markdown(f"#### {ver} - {entry['title']}")
                if entry["changes"]:
                    st.markdown("\n".join(f"- {c}" for c in entry["changes"]))
                else:
                    st.markdown("_No changes yet: this is the starting point._")
                st.caption(f"Test results: {entry['results']}")

# ---------------------------------------------------------------- tab 4: rulebook
with tab_rules:
    rb = load_rulebook()
    st.write(f"Client protocol loaded: **{rb.client_name}**")
    st.dataframe(pd.DataFrame([{"Rule": r.id, "Layer": r.layer, "Name": r.name, "Severity": r.severity,
                                "Checked by": {"llm": "LLM", "deterministic": "code", "hybrid": "LLM + code"}[r.method]}
                               for r in rb.rules]), width="stretch", hide_index=True)
    with st.expander("Raw rulebook.yaml"):
        st.code((ROOT / "rulebook.yaml").read_text(encoding="utf-8"), language="yaml")
