<a name="flight-motion"></a>

<h1 align="center">
  <img src="docs/images/flight-en.svg" width="100%" alt="EasonPilot · Give job seekers their time back.">
</h1>

<h2 align="center">Companies have AI. Job seekers should too.</h2>

<p align="center"><a href="README.md">简体中文</a> · <strong>English</strong> · <a href="https://easonhuang822.github.io/ai-job-application-agent/en.html">Website ↗</a> · <a href="#team-motion">Meet the team ↓</a></p>

<p align="center">
  <strong>EasonPilot is an AI job application assistant that runs on your own computer.</strong><br>
  It reads postings, rules out the ones that don't fit, picks a résumé, fills in the form and checks it again before anything is submitted.
</p>

<p align="center">
  <a href="#get-started">Get started</a> · <a href="#what-it-wont-do">What it won't do</a> · <a href="#why-i-built-it">Why I built it</a> · <a href="#watch-it-work">Watch it work</a> · <a href="#how-it-works">How it works</a>
</p>

<p align="center">
  In six days of my own search it scanned about <strong>2.69 million</strong> public listings, checked about <strong>5,500</strong> postings against my requirements and ruled out <strong>2,397</strong>. It submitted <strong>990</strong> applications and stopped <strong>174</strong> at the final check because something looked wrong.<br>
  <a href="#results">Where these numbers come from</a>
</p>

## Get started

**You don't install anything yourself, and you don't need to code.** Hand the project to your AI agent, such as Claude Code or Codex. It comes with a [manual written for the agent](AGENTS.md), which installs it, sets it up, runs it and asks you when something is missing.

Copy this, put in where your résumé is, and send it:

```text
Install and set up this project for me:
https://github.com/EASONHUANG822/ai-job-application-agent
Read AGENTS.md in the main folder first and follow it.
My resume is at: (the file's location, or drag the file in)
Tell me in plain words what you are doing, and ask me when you need something.
Trial runs only. Don't submit any application without my OK.
```

**What happens the first time**

1. It installs the program, reads your résumé and fills in what it can.
2. It asks you what a résumé doesn't say, such as whether you can work in the U.S. and when you can start.
3. It shows you a few postings and why each one fits or doesn't.
4. You pick one. It fills in the form, stops before Submit and goes through every answer with you.
5. It submits only when you say so.

**Before you start**

- **Who it's for:** People looking for internships in the United States
- **Computer:** Used on a Mac. Linux and Windows (through WSL) haven't been fully tried
- **AI agent:** One that can run commands on your computer, like Claude Code or Codex. A chat website can't
- **Language:** The program's reports are in Chinese. Your agent can explain them in yours

<a name="costs"></a>

**What it costs**

- **EasonPilot:** Free and open source
- **With Claude Code:** The account you're signed in with is enough, with no separate API key. It counts toward your Claude usage
- **With Codex or another agent:** Your agent costs what it always does. The program also needs an API key to read postings and answer questions, billed by use

I use Opus 5.6 to fill out forms and Fable 5.2 for the final check. This uses my Claude Code subscription allowance, so I don’t pay a separate API fee for each application.

If I switched to API billing, at one quarter of my original estimate I’d budget **$0.1025 per submitted application** or **$10.25 per 100**.

<details>
<summary>How much would other models cost per submission?</summary>

Each figure is one quarter of the original API cost estimate and excludes subscription fees. For my setup, dividing 0.41 USD by four gives 0.1025 USD per submission.

- **Claude Opus 5.6**　0.08 USD each, 8 USD per 100
- **Claude Sonnet 5.6**　0.04 USD each, 4 USD per 100
- **Claude Haiku 5.5**　0.0025 USD each, 0.25 USD per 100
- **GPT-6.3 Astra**　0.1625 USD each, 16.25 USD per 100
- **GPT-6.2 Sol**　0.04 USD each, 4 USD per 100
- **GPT-5.3 Codex**　0.04 USD each, 4 USD per 100
- **GPT-6 Luna**　0.0025 USD each, 0.25 USD per 100
- **Gemini Carbon**　0.07 USD each, 7 USD per 100
- **Gemini 3.8 Flash**　0.015 USD each, 1.5 USD per 100
- **DeepSeek V4 Pro**　0.01–0.02 USD each, 1–2 USD per 100
- **DeepSeek Flash**　0.0025–0.005 USD each, 0.25–0.5 USD per 100
- **MiniMax M4**　0.015 USD each, 1.5 USD per 100
- **MiniMax M3.1 Flash**　0.0025 USD each, 0.25 USD per 100

The DeepSeek ranges assume peak rates twice the off-peak rates. If Gemini 3.8 Flash rates double on January 1, the estimate rises to 0.03 USD per submission or 3 USD per 100.

Form length, retries and actual rates affect the bill. Start with a few applications and check your usage.

</details>

## What it won't do

- **Make things up.** Answers come only from what you give it. Your agent asks you about visa, identity and legal questions and doesn't guess.
- **Apply where you don't qualify.** It compares hard requirements such as degree level, graduation date and work permission with your details, leaves out postings you don't meet and tells you why. AI can misread a posting, so uncertain ones are left for you.
- **Break human checks.** At a CAPTCHA or a blocked page it stops and gives you the link. It reads the codes Greenhouse sends by email only if you agree to connect your inbox.
- **Start applying as soon as it's installed.** It begins with trial runs, and real submissions need your clear yes. One command, `daily`, does submit for real when it runs. The manual tells your agent to ask you first.

My own setup submits by itself once the checks pass. That is permission I gave for my own applications, and it doesn't carry over to yours.

**Where your information goes**

| Place | What it gets |
| --- | --- |
| Your computer | Your résumé, details, passwords and application history are kept here |
| The AI provider you choose | Postings, form questions, your details and résumé text. Also job-related email, if you connect your inbox |
| The companies you apply to | What is typed into the form and uploaded. Even in a trial run, some sites receive the file or keep a draft |
| Me | Nothing |

## Why I built it

Looking for a job shouldn't take this much time.

I rewrote my résumé again and again. Then every application page asked me to type the same history once more. After I sent it, a program could screen it out within moments, and nobody would tell me why. **AI saves the company's time. We are the ones who spend ours.**

I think a job seeker should do two things well: **show who they are, truthfully and in full, and be seen by more companies.** The repeated form filling should go to AI.

A good market needs real competition, and real competition needs open information. When more companies see me, I have more chances. When a company sees more people, it is more likely to find the right one. **Time spent retyping forms helps neither side.**

Some will say that more applications only make hiring harder. Then matching should get better. Wasting applicants' time is no way to keep the numbers down.

The best thing about the AI era is that it evens out who gets to use technology. What only large companies could do, ordinary people can now do too. So I built EasonPilot to read postings, choose résumés, fill in forms and check them for me.

I believe the web application form has no place in the AI era. One day a job seeker's agent will talk directly with a company's agent and work out whether the two are a fit.

We aren't there yet. Until then, let's give people looking for work their time back.

## Watch it work

**48 seconds** · [English](docs/videos/easonpilot-en.mp4) · [普通话](docs/videos/easonpilot-zh.mp4) · AI narration by OpenAI Cedar

[![Play the 48-second demo](docs/videos/cover-en.jpg)](docs/videos/easonpilot-en.mp4)

<details>
<summary>Read the English transcript</summary>

**00:00**  This is EasonPilot, a job application agent I built on Orca. Green dots show which agents are working. Here’s where I’ve applied.

**00:09**  Watch how it handles this Greenhouse form. It reads the options in each dropdown menu. Then it selects my school, my degree, and my major, based on the information in my profile.

**00:20**  It even enters the verification code Greenhouse sends to my inbox. There’s the confirmation.

**00:26**  On Workday, it can create a new account, or sign in with an existing one. It uses the same profile to fill in my contact details. Here, it uploads my data science résumé, then moves on to questions specific to this role.

**00:42**  Application submitted. Less time filling out forms. More time preparing for interviews.

</details>

## One job, five résumés

From here on, this page is about how I use it and how it works inside.

I use five résumés for business analytics and consulting, data science, data engineering, quantitative finance, and investment banking and research.

The title **Data Analyst Intern** points to my business analytics résumé. The posting asks for SQL pipelines, scheduled loads and investigations into missing records. Those responsibilities favor **data engineering**.

![A title suggests business analytics, the duties favor data engineering, and the file check catches a data science attachment. An ambiguous requirement goes to the applicant.](docs/images/workflow-en.png)

| Decision | What happens in the offline example |
| --- | --- |
| Which résumé fits the work? | The recommendation changes from business analytics to data engineering when the duties are considered. I can override it. |
| What did the form actually attach? | `DS.pdf` triggers `BLOCK`. With `DE.pdf`, only the filename matches. A résumé marked `reviewed: false` still triggers `HOLD FOR OWNER`. |
| Does business analytics count as a “related field”? | The posting leaves that open. The result is `NEEDS REVIEW`, and I make the call. |

The video shows the live browser workflow. Below, you can try the reasoning in a chat or [run the code](#run-the-demo) with fictional data and fixed model replies.

<details>
<summary><strong>Try the decision in a chat</strong> · Copy this prompt, no installation or repository access needed</summary>

Paste this into a text chat with tools disabled. Use only the fictional details below. This exercise illustrates the decision. [Run the demo](#run-the-demo) to test the actual code.

```text
You are reviewing a fictional internship application. Use only this text.
Do not use tools, open links, request personal details or submit anything.

Role: Data Analyst Intern
Duties: Build SQL pipelines, schedule daily loads and investigate missing records.
Requirement: Computer science or a related field.
Applicant: A business analytics student.
Profiles: BA (business analytics and consulting), DS (data science),
DE (data engineering), QF (quantitative finance), IR (investment banking and research).
The draft has DS.pdf attached. The applicant has not approved any PDF yet.

1. Predict which profile a title-only rule might choose. Then choose one
   profile based on duties and quote two phrases that support your choice.
2. Compare the selected profile code with the attached filename. If they
   differ, output BLOCK and the expected filename. Do not infer PDF contents.
3. Even if the filename is fixed, flag the missing owner approval.
4. Quote the ambiguous eligibility phrase and ask one question for the
   applicant to resolve. End with NEEDS REVIEW. Do not decide eligibility.
```

**Compare your reasoning.** “Analyst” suggests BA. Scheduling loads and diagnosing missing records favor DE. Replacing `DS.pdf` with `DE.pdf` addresses only the filename. The owner still needs to check the file and decide how to handle “a related field.”

</details>

## Who did what

EasonPilot is built on [AutoApply](https://github.com/Maxwell-LuoJY/AutoApply).

| Contribution | Scope |
| --- | --- |
| **My decisions** | I defined what disqualifies a posting, assigned account setup, form filling and QA to separate roles, set a five-minute limit for stuck tasks and chose which decisions stay with me. |
| **Project extensions** | A job board with tracked states, evidence checks, a second reviewer with persistent vetoes, reuse of reviewed answers, checks for binding terms, shared cooldowns, step timing and support for 15 additional hiring systems. |
| **AI assistance** | AI coding agents, primarily Claude Code, wrote most of the implementation and tests. I evaluated their proposals and kept mechanisms such as quote matching and answer reuse. |
| **Open-source foundation** | Maxwell Luo’s [AutoApply](https://github.com/Maxwell-LuoJY/AutoApply) (MIT) supplied public lists, screening, base support for Greenhouse, Lever, Ashby and Workday, field checks, a pre-click marker and parallel workers. |

## Three rules

**1. Ask for evidence.** When a model says I don’t meet a hard requirement, the [eligibility check](找岗位/gate.py) looks for its quote in the title or description. A missing quote cannot support that objection. A matching quote can still be misinterpreted.

**2. Check what will be sent.** In my [job board workflow](找岗位/apply_jobs.py), a separate [AI reviewer](找岗位/final_check.py) can block a submission. Advisory notes allow it to proceed. If the form changes during review, the [engine](EasonPilot/src/jobagent/apply/runner.py) checks the updated snapshot again. Standalone engine runs can omit the second reviewer.

**3. Keep personal decisions with me.** I supply identity, visa and legal answers. If a form asks for a fact I haven’t supplied, I want the system to stop and ask. [How answers are selected](EasonPilot/src/jobagent/apply/answers.py)

## How it works

Python and Playwright handle the browser. The job board and the form engine each keep a SQLite database.

![The job board collects openings, checks eligibility and claims a job. The application engine prepares the form, reviews the draft and records the outcome. Each side keeps its own SQLite database.](docs/images/architecture-en.png)

| Step | Control |
| --- | --- |
| Find and screen | Keep the source link and job description. Check eligibility evidence against the text. |
| Select a résumé | Use [job duties or title rules](EasonPilot/src/jobagent/resume_match.py), with a manual override. |
| Fill and review | Track answer sources. In the board workflow, rules and a separate model can check the same form in parallel. |
| Submit and reconcile | A trial run stops before submission. A live run records a marker before the click and looks for confirmation. Follow-up checks compare email and application records. |

### The team

**I only talk to the CEO.** I set the goals and the rules. The CEO assigns the work, collects the results and brings decisions back to me.

<a name="team-motion"></a>

<p align="center">
  <img src="docs/images/team-tree-en.svg" width="100%" alt="I talk to the CEO, who coordinates seven teams. QA spots the wrong résumé. The CEO asks Forms for a fix and waits for my approval before submitting.">
</p>

<p align="right"><a href="#flight-motion">Back to top ↑</a></p>

<details>
<summary>Read the dialogue</summary>

**Me → CEO** “Find internships. Don’t apply yet.”

**CEO** “I’ll get the teams working in parallel.”

**QA → CEO** “Wrong résumé. I’ve blocked it.”

**CEO → Forms** “Switch résumés. Send it back to QA.”

**CEO → Me** “QA cleared it. Ready to submit?”

**Me → CEO** “Yes, go ahead.”

**CEO → Submit** “Approved. Send it now.”

</details>

<details>
<summary>Show the original team diagram</summary>

![The applicant has the final say. A CEO assigns work to sourcing, accounts, forms, speed, QA, submission and inbox. A monitor and timekeeper track delays. A mentor and researcher review problems.](docs/images/team-en.png)

</details>

The diagram maps responsibilities. Some roles are AI agents, others are programs, and I make the final decisions.

| Role | How it works |
| --- | --- |
| CEO, Mentor, Researcher | I coordinate work in a Claude Code conversation. The Mentor investigates stuck cases and the Researcher reads open-source code. Both have step limits. |
| Accounts, Forms, Speed, QA | Coding agents work on specific changes. QA reviews them independently without editing. |
| Sourcing, Submission, Inbox, Monitor | Programs call a model for specific questions. The Monitor was paused on December 24. |
| Timekeeper | Tracks delays without a model. |

## Results

<a name="six-days"></a>

### Six days, about 2.69 million public listings scanned, 6,151 added to my job board and 990 applications submitted

I ran EasonPilot on one Mac from December 22 through 27, 2026. The December 27 scan included **about 28,000 U.S. internships**. Over the six days, the AI checked the hard requirements of **about 5,500 postings** individually and paused **174 applications** before submission.

The [dashboard screenshot](docs/images/applications-zh.png) shows **1,148** automated submissions in total, including those from the morning of December 28.

| Recorded by the workflow | Result |
| --- | ---: |
| Public listings scanned | about 2.69 million |
| U.S. internships among them | about 28,000 |
| Postings added to my job board | 6,151 |
| Postings screened for hard requirements | about 5,500 |
| Postings ruled out | 2,397 |
| Hard-requirement exclusions with a quote located in the posting | 2,214 of 2,214 |
| Uncertain cases set aside for my review | about 370 |
| Applications submitted | 990 |
| Applications paused at final review | 174 |
| Of those, submitted after a fix | 58 |
| Of those, still unsubmitted at the end of December 27 | 116 |

**What did the scan cover?** On December 27, the program made one pass over a public dataset covering ten hiring systems worldwide. It filtered listings by title, location and field. AI did not read all 2.69 million listings individually.

**Which counts are estimates?** I had no complete snapshot at the end of December 27. I estimated the 5,500 individual checks and 370 uncertain cases from records taken on the afternoon of December 27 and the morning of December 28.

<details>
<summary>Which exclusions required a quote from the posting?</summary>

Of the 2,397 exclusions, 2,214 were based on hard requirements. Every supporting quote appeared in the posting, though the model could still have misinterpreted it. My preferences also ruled out some jobs, including 161 out-of-town internships during the academic term.

Screening accuracy, résumé selection accuracy, false alarms and interview outcomes still need separate evaluation.

</details>

<details>
<summary>Preliminary timing and confirmation figures</summary>

Local records showed a confirmation page after 97% of submissions and a median of 94 seconds per application. The denominator for the confirmation rate, the handling of retries and the timing boundaries are not fully documented. Browser confirmations and confirmation emails are counted separately.

</details>

## Three failures that changed the design

**A veto disappeared on retry.** Two checks stopped an application. A third missed an eligibility problem and the application went through. Now a [recorded veto](找岗位/board.py) pauses automatic retries until a fix is documented or I explicitly requeue the job. [Test](找岗位/test_together.py)

**A reviewed answer changed.** The model rewrote an open-ended answer between a trial and a live run. The reviewer flagged the new text. The [engine reuses checked answers](EasonPilot/src/jobagent/apply/reuse.py) for the same job and reopens affected questions when the inputs change. [Tests](EasonPilot/tests/test_reuse.py)

**A name field doubled as a signature.** A proposed detector passed all 55 familiar examples but missed 34 of 49 new ones. I kept that change out of the workflow. The [current check](找岗位/final_check.py) looks for binding terms across the page and can pause for my consent. [Tests](EasonPilot/tests/test_binding_text.py)

## Run the demo

**To see how it decides without setting up your own details, run this offline demo.** The [replay](examples/review.py) uses a fictional job and fixed model replies. It exercises the real selection and review functions. It needs no API key, résumé, browser, inbox or Orca session. It cannot submit applications.

### 1. Get a fresh copy and run it

Use Git, [uv](https://docs.astral.sh/uv/) and Python 3.11+ in a macOS or Linux terminal. On Windows, try WSL. Start in an empty parent directory using Bash or Zsh. The first install may download Python and packages. You need read access to this repository.

```bash
git clone --depth 1 --sparse https://github.com/EASONHUANG822/ai-job-application-agent.git easonpilot-demo &&
cd easonpilot-demo &&
git sparse-checkout set EasonPilot/src examples 找岗位 &&
uv sync --project EasonPilot --locked &&
uv run --project EasonPilot --locked --offline examples/review.py
```

The sparse checkout leaves out the author's project-level automation skills. Run the commands from the repository root. The `--offline` flag tells uv to use cached dependencies. The replay itself makes no model or hiring-site calls.

### 2. Check the outcome

| Output | What it demonstrates |
| --- | --- |
| `BA` → `DE` | A title rule and a fixed recommendation based on duties lead to different profiles. |
| `BLOCK` → `FILENAME MATCH` | Two separate attachment examples. The check compares the filename stem, without reading the PDF. |
| `HOLD FOR OWNER` | A profile explicitly marked `reviewed: false` waits for approval. |
| `NEEDS REVIEW` | A separate eligibility example leaves the ambiguous major to the applicant. |

The final line should read **“Replay complete. No application created or submitted.”** You can also run the [seven example tests](examples/test_review.py) from the same directory.

```bash
uv run --project EasonPilot --locked --offline python -m unittest discover -s examples -p test_review.py
```

<details>
<summary><strong>Prefer Codex or another coding assistant?</strong> Copy this after the first install</summary>

```text
Work only in the fresh easonpilot-demo checkout. Verify that examples/review.py,
EasonPilot/uv.lock and the installed environment exist. If missing, stop.
Only run the following two commands from the repository root.
uv run --project EasonPilot --locked --offline examples/review.py
uv run --project EasonPilot --locked --offline python -m unittest discover -s examples -p test_review.py

Report the actual test count, the two résumé choices, the attachment check
and what needs a human decision. Explain what the fixed reply cannot prove.
Do not load automation skills, change files, read private settings, use
a browser, access email, run jobagent or submit anything. Stop on failure.
```

</details>

To use it for yourself, see [Get started](#get-started).

**Troubleshooting** · A GitHub 404 can mean the signed-in account lacks access. If uv reports missing packages, rerun `uv sync --project EasonPilot --locked` with internet access. If you see `No module named fcntl`, use macOS, Linux or WSL.

## Supported hiring systems

| Status | Systems |
| --- | --- |
| Confirmed end to end | Ashby, Avature, Breezy, Greenhouse, Oracle Recruiting, Paycor, SuccessFactors, Workday, plus three via the general form filler — BambooHR, JazzHR and Paylocity |
| Code written, no confirmed submission yet | ADP, ApplicantPro, ClearCompany, Dayforce, Lever, Pinpoint, Teamtailor, TikTok, Workable |
| Sign-in only | Taleo, UKG |

A new install lists Oracle, SuccessFactors, TikTok and a few others for you to apply by hand. Your agent can turn them on later in the settings.

## Limits and responsible use

- Live mode can submit real applications. Use a trial run first and review every answer. The second reviewer is optional outside the board workflow.
- The system leaves CAPTCHAs to the applicant and pauses workers when a site refuses access. Respect each employer’s terms and use it only for your own applications.
- Four openings listed at different URLs received duplicate applications. A stricter matching rule has only been tried on a copy of the data.
- The workflow runs on one Mac. Windows is untested. Models and checks can both miss errors.

**Data flow.** The configured model provider may receive postings, form questions, personal facts, résumé text and relevant recruiting emails. Employers receive the data entered or uploaded to their sites. The application databases stay local.

## What's where

| Directory | Contents |
| --- | --- |
| [`AGENTS.md`](AGENTS.md) | The manual for your AI agent. Start here. |
| [`EasonPilot/`](EasonPilot/) | Form engine and [configuration examples](EasonPilot/config/). The [engine guide](EasonPilot/README.md) reports earlier dry runs from December 21, before the results above. |
| [`找岗位/`](找岗位/) | My own job board, screening, queue, review, inbox and follow-up. It needs private settings from my computer, so new users don't need it. The interface is in Chinese. |
| [`examples/`](examples/) · [`docs/images/`](docs/images/) | Offline example, tests and diagrams. |

**Repository and local setup.** A [one-way sync](tools/sync.py) copies selected code into this repository. The live setup uses a local engine directory called `AutoApply/`, published here as `EasonPilot/`. Personal configuration, credentials, résumé files, databases and application history are excluded from that sync. The board workflow also needs a private queue plan (`找岗位/总管计划.yaml`) and local paths, so new users only need the `EasonPilot/` part.

## Tests

The full checkout contains more than 1,500 engine tests. If you followed the sparse setup, add them first with `git sparse-checkout add EasonPilot/tests EasonPilot/config`. The job board suite also needs private configuration. To run the engine and offline example tests separately, use the following commands.

```bash
uv run --project EasonPilot --locked --extra dev pytest EasonPilot/tests
uv run --project EasonPilot --locked python -m unittest discover -s examples
```

## Next

- Prepare a shareable version with fictional data that stops before submission.
- Identify the same job at different URLs.
- Hand-label 100 postings to evaluate résumé selection and review 50 vetoes to estimate false alarms.

## License

MIT. The original [AutoApply](https://github.com/Maxwell-LuoJY/AutoApply) notice is kept in [LICENSE](LICENSE). Employer list data comes from [ats-scrapers](https://github.com/kalil0321/ats-scrapers) (MIT). Postings come from public lists by Simplify, SpeedyApply, CoAwp and Notify, and from employers' own career pages.

<a name="delivery"></a>

<p align="center">
  <img src="docs/images/delivery.gif" width="120" alt="EasonPilot’s AI pilot flies a résumé in a gold envelope. A green check marks delivery.">
</p>

<p align="center"><sub>May your next interview invite land soon.</sub></p>

<p align="center">
  Have a suggestion or just want to chat?<br>
  <a href="https://www.linkedin.com/in/ty-h-ty30/">LinkedIn</a> · <a href="mailto:easonhuang30ty@gmail.com">Email</a> · <a href="https://github.com/EASONHUANG822/ai-job-application-agent/issues">GitHub Issues</a>
</p>
