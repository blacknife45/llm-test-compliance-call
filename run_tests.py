"""Run every sample call through the checker and score it against expected results.

Examples
  python run_tests.py                         # latest prompt (v2.1), Gemini
  python run_tests.py --prompt v1             # the original (before) version
  python run_tests.py --prompt v2             # the first improved version
  python run_tests.py --provider anthropic
  python run_tests.py --runs 3                # consistency test: 3 fresh runs, no cache
  python run_tests.py --cache-only            # replay saved answers, no API calls
"""
from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from checker.pipeline import run_check
from checker.scoring import compare_call, load_expected, summarize

ROOT = Path(__file__).resolve().parent
CALLS = ROOT / "data" / "calls"
RESULTS = ROOT / "results"


def run_suite(provider, prompt_version, model=None, use_cache=True, cache_only=False, log=print):
    expected = load_expected()
    results, rows = [], []
    for vtt in sorted(CALLS.glob("*.vtt")):
        meta = json.loads(vtt.with_suffix(".json").read_text(encoding="utf-8"))
        log(f"  checking {vtt.name} ...")
        res = run_check(vtt.name, vtt.read_bytes(), meta, provider, prompt_version, model,
                        use_cache=use_cache, cache_only=cache_only)
        results.append(res)
        rows.append(compare_call(res, expected[res["call_id"]]))
    return results, rows, summarize(rows)


def report_md(rows, summary, prompt_version, provider, results) -> str:
    tokens_in = sum(r["usage"]["input_tokens"] for r in results)
    tokens_out = sum(r["usage"]["output_tokens"] for r in results)
    lines = [f"# Test report - prompt {prompt_version} - {provider}",
             f"_Run at {datetime.now():%Y-%m-%d %H:%M}_  ",
             f"Model: {results[0]['usage']['model']}  |  Tokens in/out: {tokens_in:,} / {tokens_out:,}", "",
             "## Summary", ""]
    lines += [f"- **{k.replace('_', ' ')}**: {v}" for k, v in summary.items()]
    lines += ["", "## Calls", "",
              "| Call | Expected | Got | OK | Expected QA action | Got QA action | OK | QA note |",
              "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        lines.append(f"| {r['call_id']} | {r['expected_overall']} | {r['got_overall']} | "
                     f"{'yes' if r['overall_match'] else '**no**'} | {r['expected_qa_action']} | {r['qa_action']} | "
                     f"{'yes' if r['qa_match'] else '**no**'} | {r['qa_note']} |")
    problems = [(r["call_id"], x) for r in rows for x in r["rules"] if x["qa_action"] != "None"]
    if problems:
        lines += ["", "## Tool checks (where the tool disagreed with the answer key)", "",
                  "| Call | Rule | Expected | Got | Type | QA action | Time | QA note |",
                  "|---|---|---|---|---|---|---|---|"]
        lines += [f"| {c} | {x['rule_id']} {x['rule']} | {x['expected']} | {x['got']} | {x['kind']} | "
                  f"**{x['qa_action']}** | {x['time']} | {x['qa_note']} |" for c, x in problems]
    return "\n".join(lines) + "\n"


def consistency(all_runs: list[list[dict]]) -> dict:
    """Share of rule verdicts that were identical across repeated runs."""
    seen = defaultdict(list)
    for results in all_runs:
        for res in results:
            for r in res.get("rule_results", []):
                seen[(res["call_id"], r["rule_id"])].append(r["verdict"])
            seen[(res["call_id"], "OVERALL")].append(res["overall"])
    stable = sum(len(set(v)) == 1 for v in seen.values())
    unstable = {f"{k[0]} {k[1]}": dict(Counter(v)) for k, v in seen.items() if len(set(v)) > 1}
    return {"checks": len(seen), "identical_every_run": stable,
            "consistency_pct": round(100 * stable / len(seen), 1), "unstable": unstable}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--prompt", default="v2.1", choices=["v1", "v2", "v2.1"])
    ap.add_argument("--provider", default="gemini", choices=["gemini", "anthropic", "openai"])
    ap.add_argument("--model", default=None)
    ap.add_argument("--runs", type=int, default=1, help=">1 runs a consistency test without cache")
    ap.add_argument("--cache-only", action="store_true")
    ap.add_argument("--no-cache", action="store_true")
    a = ap.parse_args()

    RESULTS.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    all_runs = []
    for i in range(a.runs):
        print(f"Run {i + 1}/{a.runs}  prompt={a.prompt}  provider={a.provider}")
        use_cache = not a.no_cache and a.runs == 1
        results, rows, summary = run_suite(a.provider, a.prompt, a.model, use_cache, a.cache_only)
        all_runs.append(results)

    base = RESULTS / f"{stamp}_{a.prompt}_{a.provider}"
    md = report_md(rows, summary, a.prompt, a.provider, results)
    if a.runs > 1:
        c = consistency(all_runs)
        md += f"\n## Consistency over {a.runs} runs\n\n- {c['identical_every_run']}/{c['checks']} verdicts identical " \
              f"every run ({c['consistency_pct']}%)\n" + "".join(f"- unstable: {k} -> {v}\n" for k, v in c["unstable"].items())
    Path(f"{base}_report.md").write_text(md, encoding="utf-8")
    Path(f"{base}_results.json").write_text(json.dumps({"summary": summary, "rows": rows, "results": results},
                                                       indent=2, default=str), encoding="utf-8")
    print("\n" + md)
    print(f"Saved: {base}_report.md")


if __name__ == "__main__":
    main()
