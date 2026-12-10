"""Per-version flowchart (Graphviz DOT) and changelog, shown in the app's 'How it works' tab."""
from __future__ import annotations

ORDER = ["v1", "v2", "v2.1"]

CHANGELOG = {
    "v1": {
        "title": "Baseline: one question",
        "changes": [],
        "results": "Overall correct 4/7 · QA action correct 2/7 · no per-rule output",
    },
    "v2": {
        "title": "Rule by rule, with evidence",
        "changes": [
            "Each of the 17 transcript rules is checked separately, with its own pass / fail / warn criteria",
            "One verdict per rule: PASS, FAIL, WARN or NOT_APPLICABLE",
            "The model must quote the exact line as evidence; code checks that the quote really exists",
            "WARN ('not sure') instead of guessing when a needed fact is missing",
            "Judge the agent, not the consumer (a rude consumer can't fail a good agent)",
            "Account facts added: attorney / dispute / stop flags, correct balance, legal-action approval",
            "Calling hours and client do-not-disturb windows moved out of the prompt and checked by code",
            "Personal identifiers masked before anything is sent to the model",
        ],
        "results": "Overall correct 4/7 · QA action correct 4/7 · rule accuracy 91.7% · 2 missed · 6 false alarms",
    },
    "v2.1": {
        "title": "Rule wording fixed after the first real test run",
        "changes": [
            "LAW-01 disclosure: passes when it comes before or in the same turn as the first debt mention; "
            "greeting, recording notice and identity questions are not 'debt details'",
            "LAW-02 identity: a name alone is not enough (name + one identifier); also applies when a relative answers",
            "CLI-04b account notes: no notes means NOT_APPLICABLE, not PASS",
            "Prompt: decide order from the timestamps; quote one continuous piece of one line; never write 'not found'",
        ],
        "results": "Overall correct 6/7 · QA action correct 4/7 · rule accuracy 96.2% · 1 missed · 4 false alarms",
    },
}

_STYLE = """
  graph [rankdir=TB, fontname="Helvetica", nodesep=0.35, ranksep=0.35, bgcolor="transparent"];
  node  [shape=box, style="rounded,filled", fontname="Helvetica", fontsize=11, color="#6b7280", fillcolor="#f3f4f6", margin="0.18,0.08"];
  edge  [color="#6b7280", fontname="Helvetica", fontsize=10];
"""

_V1 = """digraph G {""" + _STYLE + """
  A [label="Call transcript\\n(.vtt / .docx / .txt)"];
  E [label="1 · EXTRACT\\nsplit into speaker turns", fillcolor="#dcfce7", color="#16a34a"];
  F [label="2 · PROTECT\\nmask phone, account no., DOB, SSN / ZIP", fillcolor="#dcfce7", color="#16a34a"];
  G [label="3 · ASK THE LLM ONE QUESTION\\nrule NAMES + transcript only\\n'Is this call compliant?'", fillcolor="#e0e7ff", color="#4f46e5"];
  R [label="Answer: yes / no + list of issues\\nno evidence · no 'not sure' · no account facts"];
  X [label="No code checks\\n(time rules, quotes and account facts are never checked)", fillcolor="#fee2e2", color="#dc2626"];
  P [label="COMPLIANT / NON-COMPLIANT"];
  A -> E -> F -> G -> R -> P;
  R -> X [style=dashed, arrowhead=none];
}"""

_V2 = """digraph G {""" + _STYLE + """
  A [label="Call transcript + call facts (.json)\\ninbox: app upload · .zip · shared folder"];
  E [label="1 · EXTRACT\\nspeaker turns with timestamps", fillcolor="#dcfce7", color="#16a34a"];
  F [label="2 · PROTECT\\nmask phone, account no., DOB, SSN / ZIP", fillcolor="#dcfce7", color="#16a34a"];
  G [label="3 · ANALYZE (LLM)\\n17 rules · quote as evidence\\nprompt __VER__ · temperature 0 · JSON", fillcolor="#e0e7ff", color="#4f46e5"];
  H [label="CODE CHECKS (no LLM)\\ncalling hours · client DND windows\\nstop / attorney on file", fillcolor="#dcfce7", color="#16a34a"];
  I [label="4 · VERIFY\\nquote must exist in transcript\\nno proof / low confidence → WARN", fillcolor="#dcfce7", color="#16a34a"];
  J [label="MERGE\\ncode overrides LLM on time & account rules", fillcolor="#dcfce7", color="#16a34a"];
  S [label="5 · STATUS\\nPASS · NEEDS REVIEW · FAIL", fillcolor="#dcfce7", color="#16a34a"];
  Q1 [shape=diamond, label="Threat / abuse /\\nfalse identity, or\\n3+ violations?", fillcolor="#ffffff"];
  Q2 [shape=diamond, label="Tool unsure?", fillcolor="#ffffff"];
  Q3 [shape=diamond, label="1-2\\nviolations?", fillcolor="#ffffff"];
  R1 [label="REVIEW RECORD\\nreport to immediate manager", fillcolor="#fbd5c5", color="#c2410c"];
  R2 [label="INVESTIGATE\\ncheck facts / rules / prompt / code", fillcolor="#dbeafe", color="#2563eb"];
  R3 [label="WARN AGENT\\ncompliance warning", fillcolor="#fef3c7", color="#d97706"];
  R4 [label="NONE\\nfollow-ups & tips noted", fillcolor="#ffffff"];
  P [label="6 · REPORT\\nExcel + Word: status, QA action,\\nagent performance, evidence"];
  A -> E -> F;
  F -> G; F -> H;
  G -> I -> J; H -> J;
  J -> S -> Q1;
  Q1 -> R1 [label=" yes"]; Q1 -> Q2 [label=" no"];
  Q2 -> R2 [label=" yes"]; Q2 -> Q3 [label=" no"];
  Q3 -> R3 [label=" yes"]; Q3 -> R4 [label=" no"];
  R1 -> P; R2 -> P; R3 -> P; R4 -> P;
}"""


def flowchart_dot(version: str) -> str:
    return _V1 if version == "v1" else _V2.replace("__VER__", version)


def changelog_upto(version: str) -> list[tuple[str, dict]]:
    """Versions from the chosen one back to v1, newest first."""
    idx = ORDER.index(version) if version in ORDER else len(ORDER) - 1
    return [(v, CHANGELOG[v]) for v in reversed(ORDER[: idx + 1])]
