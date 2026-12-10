"""Check every transcript in a folder and write an Excel + Word report.

This is the piece a scheduler would call (Windows Task Scheduler, cron, or a
cloud function watching a shared folder / Google Drive / SharePoint):

    python process_folder.py --input inbox --out reports --archive

  --input    folder with .vtt / .docx / .txt transcripts (+ matching .json call facts) or .zip files
  --out      where the reports go
  --archive  move checked files to <input>/processed so the next run only sees new calls
"""
from __future__ import annotations

import argparse
import shutil
from datetime import datetime
from pathlib import Path

from checker.batch import collect_folder, run_batch
from checker.llm import DEFAULT_MODELS
from checker.report import status_of, to_docx, to_xlsx


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="inbox")
    ap.add_argument("--out", default="reports")
    ap.add_argument("--provider", default="gemini", choices=["gemini", "anthropic", "openai"])
    ap.add_argument("--model", default=None)
    ap.add_argument("--prompt", default="v2.1", choices=["v1", "v2", "v2.1"])
    ap.add_argument("--archive", action="store_true")
    a = ap.parse_args()

    inbox, out = Path(a.input), Path(a.out)
    inbox.mkdir(exist_ok=True)
    out.mkdir(exist_ok=True)
    inputs, warnings = collect_folder(inbox)
    for w in warnings:
        print("  note:", w)
    if not inputs:
        print(f"No transcripts in {inbox.resolve()} - nothing to do.")
        return

    print(f"Checking {len(inputs)} call(s) from {inbox} ...")
    results = run_batch(inputs, a.provider, a.prompt, a.model,
                        on_progress=lambda i, n, name: print(f"  [{i}/{n}] {name}"))
    meta = {"model": a.model or DEFAULT_MODELS[a.provider], "prompt_version": a.prompt}
    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    (out / f"compliance_report_{stamp}.xlsx").write_bytes(to_xlsx(results, meta))
    (out / f"compliance_report_{stamp}.docx").write_bytes(to_docx(results, meta))

    for r in results:
        print(f"  {status_of(r):13} {r['agent_name']:15} {r['call_id']}")
    print(f"Reports saved to {out.resolve()}")

    if a.archive:
        done = inbox / "processed"
        done.mkdir(exist_ok=True)
        for ci in inputs:
            for f in (inbox / ci.name, (inbox / ci.name).with_suffix(".json")):
                if f.exists():
                    shutil.move(str(f), done / f.name)
        for z in inbox.glob("*.zip"):
            shutil.move(str(z), done / z.name)
        print(f"Moved checked files to {done}")


if __name__ == "__main__":
    main()
