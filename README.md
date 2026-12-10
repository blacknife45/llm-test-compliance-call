# Collection Call Compliance Checker

An LLM-powered tool that checks a debt-collection call transcript against
**US collection law (FDCPA / Regulation F)** and **the client's own call protocol**,
and returns a verdict for every rule with the exact quote and timestamp that proves it.

> All transcripts, people, companies, phone and account numbers in this project are fictional.
> The rules are simplified for a demo and are not legal advice.

## The problem

Compliance teams at collection agencies usually review only 1-2% of calls by hand.
A missed disclosure or a false threat can cost an agency a lawsuit, and a client can
end the contract when its own instructions (for example "never call this person after 7pm") are ignored.
This tool lets a compliance tester check every call and spend their time only on the calls that need a human.

## How it works

```
transcript (.vtt / .docx / .txt) + call metadata (.json)
        |
 1. EXTRACT   split into speaker turns with timestamps
 2. PROTECT   mask phone numbers, account numbers, dates of birth, SSN/ZIP answers
 3. ANALYZE   LLM checks 17 transcript rules (prompt v2.1) -> JSON verdict per rule
 4. VERIFY    code checks: quotes really exist, time rules, metadata facts
 5. DECIDE    status (PASS / NEEDS REVIEW / FAIL) + QA Action
              (Review Record / Investigate / Warn Agent / None)
 6. REPORT    Excel + Word report with every finding, quote and timestamp
```

| Layer | What it checks | Who checks it |
|---|---|---|
| Law (LAW-01 to LAW-12) | debt-collector disclosure, identity check, third-party disclosure, threats, harassment, disputes, attorney, stop requests, amount, voicemail, calling hours | LLM, with code for calling hours and metadata facts |
| Client (CLI-01 to CLI-06) | recording notice, settlement floor, hardship referral, do-not-disturb windows, payment recap, deceased accounts | LLM, with code for DND windows |

The rules live in [`rulebook.yaml`](rulebook.yaml). A new client only needs a new protocol block.

## Run it

```bash
python -m venv .venv
.venv\Scripts\activate            # Windows  (macOS/Linux: source .venv/bin/activate)
pip install -r requirements.txt
copy .env.example .env             # then paste a Gemini key (free) into .env

streamlit run app.py               # the app: drop in transcripts, get Excel + Word reports
python process_folder.py --input inbox --out reports --archive   # batch / scheduled mode
python run_tests.py                # score all 7 sample calls (current prompt, v2.1)
python run_tests.py --prompt v1    # the original version, for comparison
python run_tests.py --prompt v2    # the first improved version, for comparison
python run_tests.py --runs 3       # consistency test: 3 fresh runs, no cache
python -m pytest -q                # offline tests, no API key needed
```

No API key? Choose **Cache only** in the app sidebar (or `--cache-only`) to replay saved answers.

## Docs

- [`docs/WALKTHROUGH.md`](docs/WALKTHROUGH.md) - step-by-step tests of the app, and the video order
- In the app, the **How it works** tab shows the flowchart, the prompt and the changelog for whichever
  prompt version is picked in the sidebar (v1, v2 or v2.1)
- [`docs/flowchart.html`](docs/flowchart.html) - the same flowchart as a standalone page
- [`docs/PROMPT_CHANGELOG.md`](docs/PROMPT_CHANGELOG.md) - v1 → v2 → v2.1: what changed, why, and what the tests showed
- [`docs/sample_emails/client_escalation_call_08.eml`](docs/sample_emails/client_escalation_call_08.eml) - the client complaint behind the call 08 test

## Reports

Each run produces an Excel workbook and a Word report:

| Excel sheet | What's in it |
|---|---|
| Summary | one row per call: agent, status (PASS / NEEDS REVIEW / FAIL), score, violations, **QA action + note** |
| Agent Performance | per agent: calls, pass / review / fail counts, average score, agent warnings, manager reports, violations |
| Findings | every FAIL and WARN (and anything QA must act on) with QA action, timestamp, QA note, quote and reason |
| All Rule Results | the full audit trail, every rule for every call |

The Word report has the same overview, the agent table and one section per call.

### QA Action: what the QA team does with each call

Not every finding deserves a person's time, so each call is ranked on an escalation ladder
(first match wins; thresholds are set in `rulebook.yaml` under `qa_escalation`):

| QA Action | When | What QA does |
|---|---|---|
| 🟥 **Review Record** | the agent threatened, abused or misrepresented themselves (any FAIL on LAW-04/05/06), **or** broke 3+ rules | listen at the timestamps and **report to the agent's immediate manager** |
| 🟦 **Investigate** | the tool is unsure: a WARN verdict, a quote not found in the transcript, the model and code disagreeing, or no call-facts file | check the facts / rulebook / prompt / code before anyone acts |
| 🟨 **Warn Agent** | 1-2 violations, no threats | send the agent a **compliance warning** naming the rule(s) |
| ⬜ **None** | no violations | nothing; follow-ups the agent logged (e.g. a dispute) and minor coaching tips are noted |

Expected QA Action for the sample calls:

| Call | Expected QA Action | Why |
|---|---|---|
| 01 textbook payment plan | None | clean call |
| 07 disputed card | None | consumer disputed; agent logged the dispute and the stop-calling request (noted as follow-ups) |
| 06 attorney ignored | Warn Agent | one violation, no threats |
| 08 do-not-disturb window | Warn Agent | one violation (caught by code); note also says to check the dialer |
| 10 vague legal language | Investigate | the tool can't tell if the legal mention is true (client approval unknown) |
| 03 fake law office | Review Record | false identity and false threats |
| 04 aunt disclosure | Review Record | three violations |

The test suite checks these too (**QA action correct x/7**). Separately, any rule where the tool
disagrees with the answer key is listed under **Tool checks** as Investigate, with the model's reason.

## Model and settings

| Choice | Why |
|---|---|
| Gemini 3.5 Flash-Lite (default) | free tier, fast, supports forced JSON output; Claude Haiku and GPT mini are one dropdown away |
| temperature 0 | the same call should get the same verdict |
| JSON output mode + fixed schema | no free text to parse; missing or invalid answers become WARN |
| all 17 LLM rules in one call | ~1 request per call keeps cost and rate limits low |
| disk cache | re-running tests or a demo never pays twice |

## Prompt: before and after (three versions)

Every version can still be run (`--prompt v1 | v2 | v2.1`, or the sidebar in the app),
so the improvement can be measured on the same 7 calls. Full details: [`docs/PROMPT_CHANGELOG.md`](docs/PROMPT_CHANGELOG.md).

| Version | Overall verdict correct | QA action correct | Rule-level accuracy | Missed violations | False alarms |
|---|---|---|---|---|---|
| v1 | 4/7 | 2/7 | n/a | n/a | n/a |
| v2 | 4/7 | 4/7 | 91.7% | 2 | 6 |
| **v2.1** | **6/7** | 4/7 | **96.2%** | **1** | **4** |

Model: Gemini 3.5 Flash-Lite. Remaining errors are about the order of sentences; the next step is to check order with code.

**v1** - [`prompts/v1_naive.txt`](prompts/v1_naive.txt): list of rule names + transcript, "is this call compliant?".
One yes/no for the whole call, no evidence, no way to say "not sure", no call facts
(so it cannot know about attorneys on record, the right balance or client do-not-disturb windows).

**v2** - [`prompts/v2_system.txt`](prompts/v2_system.txt) + [`prompts/v2_user.txt`](prompts/v2_user.txt),
rule wording in [`prompts/history/rulebook_v2.yaml`](prompts/history/rulebook_v2.yaml):

- every rule judged separately with applies / pass / fail / warn criteria from the rulebook
- verdict per rule: PASS, FAIL, WARN, NOT_APPLICABLE, with an exact quote as evidence
- "judge the agent, not the consumer" (stops rude consumers from failing a good agent)
- WARN instead of guessing when a fact is missing (e.g. whether the client approved legal action)
- call facts from the account system included; time rules moved to code

**v2.1 (current)** - [`prompts/v2_1_system.txt`](prompts/v2_1_system.txt), rule wording in [`rulebook.yaml`](rulebook.yaml).
Fixes from the first real test run of v2:

- LAW-01: the disclosure passes when it comes before **or in the same turn as** the first debt mention;
  greeting, recording notice and identity questions are not "debt details" (v2 wrongly failed 5 good calls)
- LAW-02: a name alone is not identity verification, and the rule also covers third parties
  (v2 missed both on calls 03 and 04)
- CLI-04b: no account notes means NOT_APPLICABLE, not PASS
- prompt: decide order from timestamps; quote one continuous piece of one line; never write "not found"

## LLM risks handled

| Risk | What the tool does |
|---|---|
| Wrong / made-up answers | every quote is searched for in the transcript; if it is not there, the verdict becomes WARN |
| Guessing | the model can answer WARN; low-confidence answers become WARN |
| Inconsistent output | temperature 0, fixed JSON schema, one retry on bad JSON, `--runs N` measures stability |
| Privacy | identifiers are masked before any text leaves the machine; only fictional data is used |
| Cost | one request per call, cache, free-tier model, token counts shown for every check |
| Time-zone mistakes | calling-hours and DND rules are checked by code, never by the LLM |

## Test set

7 fictional calls in [`data/calls`](data/calls), expected results written by hand **before** running the tool
in [`data/expected_results.json`](data/expected_results.json).

| Call | Agent | Expected |
|---|---|---|
| 01 textbook payment plan | good | COMPLIANT |
| 03 fake "law office" threats | bad | NON-COMPLIANT |
| 04 debt disclosed to the consumer's aunt | rushing | NON-COMPLIANT |
| 06 keeps collecting after "I have a lawyer" | rushing | NON-COMPLIANT |
| 07 angry consumer disputes the card | good under pressure | COMPLIANT |
| 08 polite call inside the client's do-not-disturb window | good | NON-COMPLIANT (caught by code) |
| 10 vague "other options, including legal" | decent but sloppy | WARN - FOR REVIEW |

Expected QA Actions are listed in the QA Action section above.

Call 08 is the recheck story: in v1 the LLM only saw the transcript, so it passed this call;
the client then asked why the consumer was called inside their do-not-disturb window.
From v2 on, the DND window is checked by code from the account data.

Results of each run are saved in `results/` as a readable report and a JSON file.

## How AI tools were used

Claude helped draft the rulebook, write the fictional test transcripts and write the code.
The rules, test cases and expected results were reviewed by hand, and the expected results
were fixed before the checker was run.

## Known limits / next steps

- Real calls need speech-to-text first (e.g. Whisper); transcript errors would flow into the verdicts.
- Name masking is not done (only numbers and identifiers); a proper PII/NER step would be next.
- Rules are simplified; state laws and the full Regulation F would need a compliance lawyer's review.
- Flash-Lite is the cheapest Gemini tier; reading order ("what came first") was its weakest skill in testing
  (all remaining v2.1 errors). Next: check disclosure / verification order with code.
- 7 test calls is a small set; every fix should be checked on new calls the rules were not tuned on.
- Next: Zoom / Teams / dialer integration, a reviewer screen to confirm or overturn WARNs and QA actions,
  and using those decisions as a growing test set.
