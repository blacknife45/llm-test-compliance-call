# Prompt changelog: v1 → v2 → v2.1

All versions run on the same 7 fictional calls and the same hand-written answer key
(`data/expected_results.json`, written before the first run and not changed to fit results).

```
python run_tests.py --prompt v1
python run_tests.py --prompt v2
python run_tests.py --prompt v2.1
```

Each run saves a report in `results/` (the runs below are committed there).

## Results

| Version | Overall verdict correct | QA action correct | Rule-level accuracy | Missed violations | False alarms |
|---|---|---|---|---|---|
| v1 | 4/7 | 2/7 | n/a (no per-rule output) | n/a | n/a |
| v2 | 4/7 | 4/7 | 91.7% | 2 | 6 |
| **v2.1** | **6/7** | 4/7 | **96.2%** | **1** | **4** |

(v2's very first run scored 87.2% before three evidence-check bugs in the code were fixed; see below.)

Model: `gemini-3.5-flash-lite`, temperature 0, JSON output.

---

## v1: one question

`prompts/v1_naive.txt`: rule names + transcript + "Is this call compliant?" → `{"compliant": true/false, "issues": [...]}`

Problems:
- one yes/no for the whole call: you can't tell which rule failed or how sure the model is
- no evidence: a reviewer has to re-listen to the whole call to check it
- no "not sure" option, so the model guesses
- no call facts: it can't know about an attorney on record, the correct balance, or the client's
  do-not-disturb window. **Call 08 passes in v1** even though the client later complained.

## v2: rule by rule, with evidence

`prompts/v2_system.txt` + `prompts/v2_user.txt`, rule wording in `prompts/history/rulebook_v2.yaml`

Changes:
- each rule sent with its own applies / pass / fail / warn criteria
- one verdict per rule (PASS / FAIL / WARN / NOT_APPLICABLE), an exact quote, a reason and a confidence
- "judge the agent, not the consumer"
- WARN when a needed fact is missing instead of guessing
- call facts from the account system added to the prompt
- calling-hours and do-not-disturb rules removed from the prompt and checked by code

### What the first real run showed (and the checker fixes it led to)

These were bugs in **my code**, not the prompt. They were fixed before v2.1:
- the model sometimes wrote `"not found"` instead of `null`; the code treated it as a fake quote → WARN
- quotes that joined several lines were rejected → WARN
- a FAIL for something the agent *didn't* say (e.g. no disclosure) has nothing to quote, but the code demanded a quote → WARN

What the model got wrong (needed prompt / rulebook changes):

| Rule | What happened | Calls |
|---|---|---|
| LAW-01 disclosure | Failed good agents: said the disclosure came "after debt details" when it came before the balance in the same breath; once called the ZIP-code question a "debt detail" | 01, 06, 07, 08, 10 |
| LAW-02 identity | Accepted a name alone ("Is this Tanya Brooks?" "Yes.") as verification | 03 |
| LAW-02 identity | Said the rule doesn't apply when the agent reached a relative, so it missed debt details told to the aunt | 04 |
| CLI-04b account notes | Answered PASS when there were no notes (should be not applicable) | 04, 06, 10 |

## v2.1: fix the wording, not the model

`prompts/v2_1_system.txt`, rule wording in `rulebook.yaml`

| Change | Fixes |
|---|---|
| LAW-01: passes when the disclosure comes **before or in the same turn as** the first mention of the creditor / balance / debt; greeting, recording notice and identity questions are **not** debt details | the 5 false alarms |
| LAW-02: needs the name **and** one more identifier (DOB, SSN last 4, ZIP, address); a name alone fails | call 03 |
| LAW-02: applies whenever the agent mentions the debt, **including** when the person turns out to be a third party | call 04 |
| CLI-04b: no notes → NOT_APPLICABLE | the 3 wrong PASSes |
| System prompt: decide order from the timestamps; quote one continuous piece of one line; never write "not found" | fewer WARNs from evidence the code couldn't verify |

Guardrail against "teaching to the test": the new wording uses generic examples
(e.g. "Is this Jordan?"), never lines from the test calls, and the answer key was not edited.

### What v2.1 fixed, and what it didn't

Fixed:
- call 07 (angry consumer, good agent) now passes, with the dispute and stop-calling request logged as follow-ups
- call 10 now comes out exactly as designed: WARN for review, QA action Investigate
- call 03's name-only "verification" is now caught; the CLI-04b account-notes mismatches are gone

Still wrong (from `results/20261210_214925_v2.1_gemini_report.md`):

| Call | Rule | What the model did | Effect on QA action |
|---|---|---|---|
| 01, 06, 08 | LAW-01 disclosure | still says the balance came *before* the disclosure, when it comes after it in the same line | 01 gets Warn Agent instead of None |
| 08 | LAW-02 identity | says the date of birth was asked *after* the debt was mentioned (it was asked before) | 3 "violations" push 08 to Review Record instead of Warn Agent |
| 04 | LAW-02 identity | still says the rule doesn't apply to a relative | 04 gets Warn Agent instead of Review Record |

Conclusion: the remaining errors are all about **order** ("what was said first"). Better wording helped,
but Flash-Lite still misreads order inside a single long line. That is an exact question, so the next
version should answer it with code, the same way calling hours and do-not-disturb windows already are:
find the disclosure sentence and the first balance / creditor mention in the agent's lines and compare positions.

## What I would do next

- add new test calls the rules were never tuned on, to check v2.1 didn't just memorise these 7
- run `python run_tests.py --runs 3` to measure how often the same call gets the same verdict
- try a stronger model on the same prompt to see how much of the remaining error is the model vs the wording
