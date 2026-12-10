# Walkthrough: testing the app (and the demo order for the video)

QA Action quick reference: 🟥 **Review Record** = threats/abuse or 3+ violations → report to the agent's manager ·
🟦 **Investigate** = the tool is unsure, check before acting · 🟨 **Warn Agent** = 1-2 violations → compliance
warning to the agent · ⬜ **None** = nothing to do (follow-ups and coaching tips noted).

Everything here uses the fictional sample calls in `data/calls`.
Open a Command Prompt in the project folder and activate the environment first:

```
.venv\Scripts\activate
```

---

## Test 1 - Check all 7 sample calls in the app

1. Start the app: `streamlit run app.py`. It opens in your browser.
2. Sidebar: provider **gemini**, prompt **v2.1**, answers **Use cache**.
3. On **Check calls**, click **Use the 7 sample calls**.
   The checker starts by itself and shows a progress bar (about 5-10 seconds per call the first time;
   instant after that, because answers are cached).
4. Look at the result:
   - counters at the top: calls checked / Pass / Needs review / Fail
   - the status table: one row per call with agent, status, score, violations
   - **Agent performance**: one row per agent
   - **Call details**: open any call to see every rule, the verdict, who checked it (LLM or code),
     the quoted evidence with its timestamp, and the expected result
5. Click **Excel report (.xlsx)** and **Word report (.docx)** and open both.

What to check: each call's status matches the table in the README, and the **QA Action** column
ranks what QA does next: 🟥 Review Record (report to manager), 🟦 Investigate (tool unsure),
🟨 Warn Agent, ⬜ None. The table is sorted most urgent first.
If a status is wrong, open the call and read the QA Note. That is your "where it struggles"
material for the video.

## Test 2 - Upload transcripts the way a user would

1. Click **Download sample calls (.zip)** on the right.
2. Drag that .zip into **Insert transcripts here**. It runs on its own.
3. Try it with single files too: drag `call_06_attorney_ignored.vtt` **without** its .json.
   The app still checks it and shows a note that default call facts were used.
   (Time-based checks come back as not applicable, because there is no call time.)

## Test 3 - Before vs after (prompt v1 → v2 → v2.1)

1. Set the sidebar prompt to **v1** and open the **How it works** tab: the flowchart, the prompt and the
   changelog all switch to that version. Then go to **Test suite** and click **Run test suite**.
2. Switch to **v2** and run it again (free: those answers are saved from your first run).
3. Switch to **v2.1** and run it again (new API calls, because the rule wording changed).
4. Compare: overall verdicts correct, **QA action correct (x/7)**, missed violations, false alarms,
   and the **Tool checks** table: every rule where the tool disagreed with the answer key, with the
   model's reason (a rulebook, prompt or code problem to investigate).
   Or from the command line: `python run_tests.py --prompt v1`, `--prompt v2`, then `python run_tests.py`.
5. Copy the numbers into the table at the top of `docs/PROMPT_CHANGELOG.md`.

## Test 4 - Folder mode (what a scheduler would run)

1. Create a folder `inbox` in the project and copy some .vtt + .json files (or a .zip) into it.
2. Run: `python process_folder.py --input inbox --out reports --archive`
3. Reports appear in `reports/`, and the checked files move to `inbox/processed/`
   so the next run only picks up new calls.

How this becomes automatic (say this in the video, no need to build it):
- **Scheduled:** Windows Task Scheduler (or cron on a server) runs the command above every hour or every night.
- **Triggered:** a cloud folder (Google Drive, SharePoint, S3) receives new transcripts from the dialer or
  from Zoom / Teams recordings, and a flow (Power Automate, Zapier, a cloud function) runs the same
  command when a file lands, then emails the report to the compliance team.

## Test 5 - The client escalation story (call 08)

1. Open `docs/sample_emails/client_escalation_call_08.eml` (double-click opens it in Outlook / Mail).
   The client says their cardholder was called at 7:35 PM, inside a do-not-disturb window they set.
2. In the app, open **call_08_dnd_window** in Call details.
   - Every transcript rule passes: the agent was polite, did the disclosure, recapped the plan.
   - **CLI-04 Honor client do-not-disturb windows** = FAIL, **checked by code**, with the evidence
     "Call at 19:35 ... inside client DND window 19:00-08:00".
3. The QA Action is **Warn Agent**, and the note also says to check whether the dialer or the agent placed the call.
4. The point: the transcript alone can't show this violation. In v1 the LLM only saw the transcript and
   passed the call. From v2 on, rules about time come from the account data and are checked by code.

---

## Suggested video order (8-12 min)

| Time | Show | Covers question |
|---|---|---|
| 0:00-1:00 | The problem: compliance teams review 1-2% of calls by hand; one missed disclosure = lawsuit risk | a |
| 1:00-3:30 | Test 1 live: drop in calls → status, agent performance, download the Excel/Word reports | c |
| 3:30-5:00 | `docs/flowchart.html`: walk the steps; LLM vs code; the QA Action ladder | c |
| 5:00-6:00 | Model and settings: Gemini Flash-Lite (free, fast, JSON), temperature 0, one call per transcript, cache | b |
| 6:00-7:30 | `prompts/v1_naive.txt` vs `prompts/v2_system.txt`, then the v2.1 wording fix; the results table in `docs/PROMPT_CHANGELOG.md` | d |
| 7:30-9:00 | Test 5: the client email and how code caught what the LLM couldn't see | e |
| 9:00-10:30 | Where it struggles (from your real test report), what you'd add next, how AI tools helped you build it | e |
