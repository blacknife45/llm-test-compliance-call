"""Turn checker results into an Excel workbook and a Word report for the compliance team."""
from __future__ import annotations

import io
from collections import Counter, defaultdict
from datetime import datetime

from .qa_actions import NONE, REVIEW, WARN_AGENT, call_action, live_action, sort_key
from .rules import load_rulebook

STATUS = {"COMPLIANT": "PASS", "WARN_FOR_REVIEW": "NEEDS REVIEW", "NON_COMPLIANT": "FAIL", "ERROR": "ERROR"}
STATUS_COLOR = {"PASS": "C6EFCE", "NEEDS REVIEW": "FFEB9C", "FAIL": "FFC7CE", "ERROR": "D9D9D9"}
VERDICT_COLOR = {"PASS": "C6EFCE", "WARN": "FFEB9C", "FAIL": "FFC7CE"}
QA_COLOR = {"Review Record": "F8CBAD", "Investigate": "BDD7EE", "Warn Agent": "FFE699", "None": "FFFFFF"}


def status_of(res: dict) -> str:
    return STATUS.get(res.get("overall"), res.get("overall", ""))


def _rule_name(rb, rid):
    r = rb.by_id(rid)
    return r.name if r else rid


def _findings(res: dict, rb, verdicts=("FAIL", "WARN")) -> list[dict]:
    """FAIL/WARN results, plus anything else QA must act on (e.g. the model and code disagreed)."""
    out = []
    for r in res.get("rule_results", []):
        rule = rb.by_id(r["rule_id"])
        action, note = live_action(r, rb)
        if r["verdict"] not in verdicts and not (action != NONE and "WARN" in verdicts):
            continue
        out.append({
            "rule_id": r["rule_id"], "rule": rule.name if rule else r["rule_id"],
            "layer": rule.layer if rule else "", "severity": rule.severity if rule else "",
            "verdict": r["verdict"], "checked_by": "code" if r.get("source") == "code" else "LLM",
            "time": r.get("timestamp") or "",
            "evidence": r.get("evidence_quote") or r.get("evidence_metadata") or "",
            "why": r.get("reasoning", ""), "qa_action": action, "qa_note": note,
        })
    return sorted(out, key=lambda f: sort_key(f["qa_action"]))


def call_qa(res: dict) -> tuple[str, str]:
    """One QA action for the whole call (escalation ladder)."""
    return call_action(res, load_rulebook(), res.get("has_metadata", True))


def agent_performance(results: list[dict]) -> list[dict]:
    rb = load_rulebook()
    by_agent = defaultdict(list)
    for res in results:
        by_agent[(res.get("agent_name", "Unknown"), res.get("agent_id", ""))].append(res)
    rows = []
    for (name, aid), calls in sorted(by_agent.items()):
        statuses = Counter(status_of(c) for c in calls)
        scores = [c["compliance_score"] for c in calls if "compliance_score" in c]
        fails = Counter(f["rule"] for c in calls for f in _findings(c, rb, ("FAIL",)))
        reviews = Counter(f["rule"] for c in calls for f in _findings(c, rb, ("WARN",)))
        rows.append({
            "agent": name, "agent_id": aid, "calls": len(calls),
            "pass": statuses["PASS"], "needs_review": statuses["NEEDS REVIEW"], "fail": statuses["FAIL"],
            "avg_score": round(sum(scores) / len(scores), 1) if scores else None,
            "violations": "; ".join(f"{k} (x{v})" if v > 1 else k for k, v in fails.items()) or "None",
            "for_review": "; ".join(reviews) or "None",
            "warnings": sum(call_qa(c)[0] == WARN_AGENT for c in calls),
            "manager_reports": sum(call_qa(c)[0] == REVIEW for c in calls),
        })
    return rows


# ---------------------------------------------------------------- Excel
def to_xlsx(results: list[dict], meta: dict | None = None) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    rb = load_rulebook()
    meta = meta or {}
    wb = Workbook()
    head_fill = PatternFill("solid", fgColor="1F3864")
    head_font = Font(bold=True, color="FFFFFF")
    wrap = Alignment(wrap_text=True, vertical="top")

    def table(ws, start_row, headers, rows, widths, color_col=None, palette=None):
        for c, h in enumerate(headers, 1):
            cell = ws.cell(start_row, c, h)
            cell.fill, cell.font = head_fill, head_font
        for r, row in enumerate(rows, start_row + 1):
            for c, val in enumerate(row, 1):
                cell = ws.cell(r, c, val)
                cell.alignment = wrap
                if color_col and c == color_col and palette and val in palette:
                    cell.fill = PatternFill("solid", fgColor=palette[val])
                    cell.font = Font(bold=True)
        for c, w in enumerate(widths, 1):
            ws.column_dimensions[get_column_letter(c)].width = w
        ws.freeze_panes = ws.cell(start_row + 1, 1)
        ws.auto_filter.ref = f"A{start_row}:{get_column_letter(len(headers))}{start_row + max(len(rows), 1)}"

    # Summary
    ws = wb.active
    ws.title = "Summary"
    counts = Counter(status_of(r) for r in results)
    ws["A1"] = "Call Compliance Report"
    ws["A1"].font = Font(bold=True, size=16)
    ws["A2"] = (f"Generated {datetime.now():%Y-%m-%d %H:%M}  |  Model: {meta.get('model', '')}  |  "
                f"Prompt: {meta.get('prompt_version', '')}  |  Calls: {len(results)}  |  "
                f"Pass: {counts['PASS']}  |  Needs review: {counts['NEEDS REVIEW']}  |  Fail: {counts['FAIL']}"
                + (f"  |  Errors: {counts['ERROR']}" if counts["ERROR"] else ""))
    ws["A3"] = "All names and accounts are fictional."
    ws["A3"].font = Font(italic=True, color="808080")
    rows = []
    for res in results:
        fails = _findings(res, rb, ("FAIL",))
        warns = _findings(res, rb, ("WARN",))
        rows.append([
            res.get("call_id"), res.get("call_time", ""), res.get("agent_name"), res.get("agent_id", ""),
            res.get("consumer_name", ""), status_of(res), res.get("compliance_score"),
            "; ".join(f["rule"] for f in fails if f["severity"] == "critical") or "None",
            "; ".join(f["rule"] for f in fails) or "None",
            "; ".join(f["rule"] for f in warns) or "None",
            *call_qa(res),
            res.get("summary", ""),
        ])
    table(ws, 5, ["Call", "Call time", "Agent", "Agent ID", "Consumer", "Status", "Score %",
                  "Critical violations", "All violations", "Needs review", "QA action", "QA note", "Summary"],
          rows, [30, 18, 16, 10, 16, 14, 9, 32, 40, 32, 24, 34, 70], color_col=6, palette=STATUS_COLOR)
    for row in ws.iter_rows(min_row=6, min_col=11, max_col=11):
        for cell in row:
            if cell.value and cell.value != NONE:
                cell.fill = PatternFill("solid", fgColor=QA_COLOR.get(cell.value, "FFFFFF"))
                cell.font = Font(bold=True)

    # Agent performance
    ws = wb.create_sheet("Agent Performance")
    perf = agent_performance(results)
    table(ws, 1, ["Agent", "Agent ID", "Calls", "Pass", "Needs review", "Fail", "Avg score %",
                  "Agent warnings", "Manager reports", "Violations", "Sent to review"],
          [[p["agent"], p["agent_id"], p["calls"], p["pass"], p["needs_review"], p["fail"], p["avg_score"],
            p["warnings"], p["manager_reports"], p["violations"], p["for_review"]] for p in perf],
          [18, 10, 7, 7, 13, 7, 12, 14, 15, 55, 40])

    # Findings
    ws = wb.create_sheet("Findings")
    frows = []
    for res in results:
        for f in _findings(res, rb):
            frows.append([res.get("call_id"), res.get("agent_name"), f["rule_id"], f["rule"], f["layer"],
                          f["severity"], f["verdict"], f["qa_action"], f["time"], f["qa_note"], f["checked_by"],
                          f["evidence"], f["why"]])
    table(ws, 1, ["Call", "Agent", "Rule ID", "Rule", "Layer", "Severity", "Verdict", "QA action", "Time",
                  "QA note", "Checked by", "Evidence", "Why"], frows,
          [30, 16, 9, 34, 8, 10, 9, 15, 7, 50, 11, 55, 55], color_col=8, palette=QA_COLOR)

    # All rule results (full audit trail)
    ws = wb.create_sheet("All Rule Results")
    arows = []
    for res in results:
        for r in res.get("rule_results", []):
            action, note = live_action(r, rb)
            arows.append([res.get("call_id"), res.get("agent_name"), r["rule_id"], _rule_name(rb, r["rule_id"]),
                          r["verdict"], action, "code" if r.get("source") == "code" else "LLM", r.get("timestamp") or "",
                          r.get("evidence_quote") or r.get("evidence_metadata") or "", r.get("reasoning", ""), note])
    table(ws, 1, ["Call", "Agent", "Rule ID", "Rule", "Verdict", "QA action", "Checked by", "Time", "Evidence", "Why",
                  "QA note"], arows, [30, 16, 9, 34, 15, 15, 11, 7, 55, 55, 50], color_col=5, palette=VERDICT_COLOR)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ---------------------------------------------------------------- Word
def to_docx(results: list[dict], meta: dict | None = None) -> bytes:
    from docx import Document
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Inches, Pt, RGBColor

    rb = load_rulebook()
    meta = meta or {}
    doc = Document()
    doc.styles["Normal"].font.name = "Calibri"
    doc.styles["Normal"].font.size = Pt(11)

    def shade(cell, hex_color):
        tc = cell._tc.get_or_add_tcPr()
        shd = OxmlElement("w:shd")
        shd.set(qn("w:val"), "clear")
        shd.set(qn("w:color"), "auto")
        shd.set(qn("w:fill"), hex_color)
        tc.append(shd)

    def add_table(headers, rows, color_col=None, palette=None, widths=None):
        t = doc.add_table(rows=1, cols=len(headers))
        t.autofit = False
        t.style = "Light Grid Accent 1"
        t.alignment = WD_TABLE_ALIGNMENT.CENTER
        for i, h in enumerate(headers):
            t.rows[0].cells[i].text = h
        for row in rows:
            cells = t.add_row().cells
            for i, v in enumerate(row):
                cells[i].text = "" if v is None else str(v)
                if color_col is not None and i == color_col and palette and v in palette:
                    shade(cells[i], palette[v])
        if widths:
            for row in t.rows:
                for i, w in enumerate(widths):
                    row.cells[i].width = Inches(w)
        for row in t.rows[1:]:
            for cell in row.cells:
                for para in cell.paragraphs:
                    for run in para.runs:
                        run.font.size = Pt(9.5)
        return t

    counts = Counter(status_of(r) for r in results)
    doc.add_heading("Call Compliance Report", 0)
    p = doc.add_paragraph(f"Generated {datetime.now():%B %d, %Y %H:%M}  ·  Model: {meta.get('model', '')}  ·  "
                          f"Prompt {meta.get('prompt_version', '')}")
    p.runs[0].font.color.rgb = RGBColor(0x60, 0x60, 0x60)
    doc.add_paragraph().add_run("All names, companies and accounts in this report are fictional.").italic = True

    doc.add_heading("Overview", 1)
    add_table(["Calls checked", "Pass", "Needs review", "Fail"],
              [[len(results), counts["PASS"], counts["NEEDS REVIEW"], counts["FAIL"]]], widths=[1.75] * 4)
    doc.add_paragraph()
    add_table(["Call", "Agent", "Status", "QA action", "Violations"],
              [[r.get("call_id"), r.get("agent_name"), status_of(r), call_qa(r)[0],
                "; ".join(f["rule"] for f in _findings(r, rb, ("FAIL",)) if f["verdict"] == "FAIL") or "None"]
               for r in results],
              color_col=3, palette=QA_COLOR, widths=[1.9, 1.0, 0.95, 1.05, 1.6])

    doc.add_heading("Agent performance", 1)
    add_table(["Agent", "Calls", "Pass", "Fail", "Agent warnings", "Manager reports", "Violations"],
              [[p["agent"], p["calls"], p["pass"], p["fail"], p["warnings"], p["manager_reports"],
                p["violations"]] for p in agent_performance(results)],
              widths=[1.2, 0.5, 0.5, 0.5, 0.75, 0.8, 2.75])

    doc.add_heading("Call details", 1)
    for res in results:
        status = status_of(res)
        doc.add_heading(f"{res.get('call_id')}  —  {status}", 2)
        doc.add_paragraph(f"Agent: {res.get('agent_name')} ({res.get('agent_id', '')})   ·   "
                          f"Consumer: {res.get('consumer_name', '')}   ·   Call time: {res.get('call_time', '')}   ·   "
                          f"Score: {res.get('compliance_score', '–')}%")
        qa, qa_note = call_qa(res)
        para = doc.add_paragraph()
        para.add_run("QA action: ").bold = True
        para.add_run(qa + (f" ({qa_note})" if qa_note else ""))
        doc.add_paragraph(res.get("summary", ""))
        findings = _findings(res, rb)
        if findings:
            add_table(["Rule", "Result", "QA action", "Time", "Evidence", "QA note"],
                      [[f"{f['rule_id']} {f['rule']}", f["verdict"], f["qa_action"], f["time"], f["evidence"],
                        f["qa_note"]] for f in findings],
                      color_col=1, palette=VERDICT_COLOR, widths=[1.3, 0.55, 0.85, 0.45, 1.7, 1.65])
        else:
            doc.add_paragraph("No violations and nothing sent to review.")

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()
