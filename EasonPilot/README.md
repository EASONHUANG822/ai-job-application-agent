# EasonPilot

**English** | [简体中文](README.zh-CN.md)

A job-application agent that runs on your own computer. It pulls new North American internship postings from public GitHub lists. An LLM reads each job description against your profile. Then it fills in and submits applications in a real browser and checks your inbox for the results.

It answers only from facts you give it, it stops before Submit until you allow real submissions, and it never solves a CAPTCHA. Greenhouse's emailed security-code prompt is read from your own Gmail when mailbox access is configured.

> The CLI messages, reports and logs are currently in **Simplified Chinese**. The setup commands (`init`, `check`) print both languages.

> **This is a modified version of [Maxwell-LuoJY/AutoApply](https://github.com/Maxwell-LuoJY/AutoApply) (MIT License)**, based on commit `e041072`. See [Changes in this version](#changes-in-this-version).

---

## Results so far

**From opening the application to a finished, checked form took 46–91 seconds each time, always under 2 minutes.** Three real Summer 2027 internship applications have been filled in completely and passed the pre-submit audit. Only the Submit click is left.

| Form | Answers in the latest run | Time of the 3 runs that passed | Stopped at |
|---|---|---|---|
| Greenhouse form A | 23 | 46, 52, 74 s | before Submit |
| Greenhouse form B | 28 | 78, 81, 91 s | before Submit |
| Workday, multi-step | 25 | 73, 75, 77 s | Review page, before Submit |

<table>
<tr><th>Greenhouse: filled in, stopped before Submit</th><th>Workday: on the Review page, stopped before Submit</th></tr>
<tr>
<td valign="top"><img src="docs/images/greenhouse-dry-run.png" width="420" alt="A filled-in Greenhouse application with personal details covered; the Submit application button has not been clicked"></td>
<td valign="top"><img src="docs/images/workday-dry-run.png" width="420" alt="The Workday Review page with the first four steps complete and personal details covered; the Submit button has not been clicked"></td>
</tr>
</table>

The screenshots are from real dry runs and are shortened. Personal details and company names are covered.

<sub>How this was measured: December 21, 2026, on one Mac, with `gpt-6-luna` and one browser at a time. Times come from the run log, from opening the job to passing the audit. The table shows the 9 runs that passed; runs that failed while the setup was being debugged are left out. The 3 Workday runs used an existing account and a saved draft, so a first sign-up takes longer. Nothing has been submitted for real yet.</sub>

## How it compares

| | This version | [AIHawk](https://github.com/feder-cr/Jobs_Applier_AI_Agent) | [ApplyPilot](https://github.com/Pickle-Pixel/ApplyPilot) | [claude-apply](https://github.com/LeoLaborie/claude-apply) | [Simplify Copilot](https://simplify.jobs/copilot) |
|---|---|---|---|---|---|
| Type | Local CLI, open source | Local app, open source | Local CLI, open source | Claude Code commands, open source | Browser extension, free |
| Time per application | **46–91 seconds** (3 forms, dry runs only) | [3–27 minutes](https://github.com/feder-cr/Jobs_Applier_AI_Agent/blob/main/docs/sites.md) (many sites) | Not published | Not published | Not published |
| Fills Workday | ✅ Up to the Review page | ✅ | ✅ | ⚠️ README says not yet; the repo has a playbook for it | ✅ |
| Fills forms on a Mac | ✅ | ❌ Finds and scores jobs only | Not stated | ✅ | ✅ In the browser |
| Who submits | Stops before Submit by default; submits if you allow it | Submits the jobs you picked; has a dry run | Submits; has a dry run | Submits | You do |
| Checks the filled form before Submit | ✅ Reads the page back, checks by rule, then with a separate LLM call | Not stated | ✅ [The AI that filled it reviews it](https://github.com/Pickle-Pixel/ApplyPilot/blob/main/src/applypilot/apply/prompt.py) | Checks each field as it is filled | You check |
| Required question your facts don't answer | Stops and lists it for you | [No longer stops for it](https://github.com/feder-cr/Jobs_Applier_AI_Agent/blob/main/docs/sites.md) | [Legal facts from your profile only; says Yes to skills in your field](https://github.com/Pickle-Pixel/ApplyPilot/blob/main/src/applypilot/apply/prompt.py) | Stops and asks you | You fill it in |
| CAPTCHA | Never solved; emailed Greenhouse codes are read from Gmail | Clicks checkboxes, doesn't solve puzzles | Optional third-party solver | Stops and asks you | Not stated |

<sub>Details of the other tools come from their public pages and source code on December 21, 2026. We haven't tested them; "not stated" means we didn't find it there. Everyone measured different forms, so compare times only loosely. Some of these tools cover more sites and have confirmed real submissions.</sub>

## Contents

- [Results so far](#results-so-far)
- [How it compares](#how-it-compares)
- [Quick start](#quick-start)
- [What it does](#what-it-does)
- [Supported application systems](#supported-application-systems)
- [Requirements](#requirements)
- [What you need to add](#what-you-need-to-add)
- [Setup, option A: let an agent set it up](#setup-option-a-let-an-agent-set-it-up)
- [Setup, option B: manual install](#setup-option-b-manual-install)
- [Configuration files](#configuration-files)
- [Daily use](#daily-use)
- [Running it every day](#running-it-every-day)
- [Output](#output)
- [How it works](#how-it-works)
- [Limits](#limits)
- [Known issues](#known-issues)
- [Responsible use](#responsible-use)
- [Development](#development)
- [Changes in this version](#changes-in-this-version)
- [License](#license)

## Quick start

```bash
git clone https://github.com/EASONHUANG822/ai-job-application-agent.git EasonPilot
cd EasonPilot/EasonPilot
uv sync --extra dev && uv run playwright install chromium
uv run jobagent init                          # creates your own config files
# Add your resume, profile, answers and LLM key (see "What you need to add"), then:
uv run jobagent check --llm                   # fix every ❌
uv run jobagent run --limit 10                # fetch postings and screen 10
uv run jobagent apply --dry-run --target 2    # fill 2 applications, stop before Submit
```

Check every value in `reviews/<date>.md` before you decide to submit anything. With Claude Code, open it in this folder and say "Set up EasonPilot for me, dry runs only."

## What it does

| Step | What happens |
|---|---|
| **Fetch** | Pulls the [SimplifyJobs](https://github.com/SimplifyJobs/Summer2027-Internships) and [SpeedyApply](https://github.com/speedyapply/2027-SWE-College-Jobs) internship lists, plus two optional lists that also cover finance and business: [CoAwp](https://github.com/coawp-com/US-Internships-2027) (CC BY 4.0) and [Notify](https://github.com/notify-careers). Postings on several lists are merged. `focus` in `settings.yaml` sets your field; those jobs are screened first, or with `required: true` they are the only ones kept. The fit score never decides that. |
| **Rule filter** | Drops postings that are closed, outside the U.S., for another term, too old, or already applied to. Also drops postings that require citizenship (unless you are a citizen), are closed to your degree level, or come from companies on your blocklist. |
| **LLM screen** | Reads every job description against your profile: term, location, citizenship or clearance, degree level, graduation date and sponsorship. It returns *apply*, *skip* or *unsure*, plus a 0–100 fit score. |
| **Apply** | Opens the application in Playwright and reads every field. Name, contact details, links and files come straight from your profile. The LLM answers the remaining questions, using only your profile, `answers.yaml` and your resume. |
| **Pre-submit audit** | Before Submit, it reads back what the page shows (on Workday, the whole Review page). It checks identity fields and work-authorization answers by rule, then has an LLM judge compare everything with your facts. If something can't be fixed, it doesn't submit. |
| **Inbox** | Optional: reads Gmail over IMAP. It picks up verification codes and activation links, counts confirmation emails, and lists assessments, interviews and to-dos. It never opens those links. |
| **Report** | Writes a daily report: what was submitted, what needs you (links and reasons), questions it couldn't answer, and essays to write. |

## Supported application systems

| System | Status |
|---|---|
| Greenhouse | Can fill emailed verification codes from Gmail, including the "confirm you're a human" prompt. |
| Ashby | ✅ Submits end to end. |
| Workday | ✅ Submits end to end. Signs in or registers with `credentials.txt`, opens the activation email, and goes through the multi-step forms, including date pickers and the self-identification pages. |
| Lever | ⚠️ Shows an hCaptcha on every submit, which the program never solves. Unattended runs list these jobs for manual applying. With `--headed`, you solve the hCaptcha in the browser window and the program waits for you. |
| Other company sites | Tries a generic form fill. Sites that need a login are listed for manual applying. |
| SuccessFactors, Avature, Paylocity, Paycor, Breezy, Cornerstone, Pinpoint, Teamtailor, ApplicantPro, ClearCompany, Dayforce, Taleo, Crelate, ApplicantStack | ✅ Submits end to end. Registers with `credentials.txt` where an account is needed. |
| eightfold | ⚠️ Fills the whole form. One was sent and the site never said whether it took it. |
| BambooHR, JazzHR | ⚠️ Filled up to the "I'm not a robot" box, which you tick yourself (`--headed`). |
| Oracle | ⚠️ Can submit, but the sites refuse automated access most of the time. Those jobs are listed for manual applying. |
| iCIMS, SmartRecruiters, Amazon, Google, TikTok | Listed for manual applying, because they need an account or emailed code, or refuse automation. |

## Requirements

- macOS or Linux. The built-in scheduler (`ops/`) uses macOS launchd; on Linux, use cron.
- [uv](https://docs.astral.sh/uv/), which also installs Python 3.11+.
- An **OpenAI-compatible LLM endpoint**: OpenAI, DeepSeek, OpenRouter, a local vLLM or Ollama server, and so on. The job reads many long job descriptions, so a fast, cheap model works well.
- Your resume as a PDF, or a `.docx` until you have a PDF.
- Optional: a **Gmail** address with an [app password](https://support.google.com/accounts/answer/185833), for verification codes and confirmation emails.
- Optional: an email and password to use for **Workday** accounts.

## What you need to add

The repo holds only code and templates. You add the items below yourself. They are all git-ignored.

| What | Where | Required? | Notes |
|---|---|---|---|
| Resume (PDF) | `materials/`, with its path under `resumes` in `profile.yaml` | yes | Every job and school needs start and end months, or the structured parse fails. |
| Your facts | `config/profile.yaml` | yes | Remove everything from the example applicant, Alex Rivera. Don't leave work authorization blank: a blank counts as No. |
| Fixed answers | `config/answers.yaml` | yes | Rewrite work authorization, sponsorship, driver's license and so on for your own case. |
| Settings | `config/settings.yaml` | yes | Term, time zone, daily caps, companies you already applied to. Keep `mode: dry_run` at first. |
| LLM key, URL and model | `.env` | yes | Your provider bills you by usage. |
| Workday email and password | `credentials.txt` | for Workday | Use the same email as `contact.email` in `profile.yaml`, and a password you use nowhere else. |
| Gmail app password | macOS Keychain or `.env` | no | Keychain setup enables application codes only. Workday activation and inbox reports use the separate `.env` settings. |

This version adds a few optional settings. They do nothing until you set them:

| Setting | File | When to use it |
|---|---|---|
| `education[].field_alternatives` | `profile.yaml` | Which majors to pick, in order, when a list doesn't have yours. |
| `defaults.how_did_you_hear_options` | `profile.yaml` | The only answers allowed for "How did you hear about us?" |
| `requires_sponsorship_now`, `requires_sponsorship_undated`, `ask_future_sponsorship` | `work_authorization` in `profile.yaml` | Your sponsorship answers differ for now and later, or you want to answer the future ones yourself. |
| `applying.workday_skills` | `settings.yaml` | You want your resume skills added to Workday's skills box. |

## Setup, option A: let an agent set it up

The repo includes [`AGENTS.md`](AGENTS.md), a step-by-step setup guide written for coding agents. Claude Code reads it through [`CLAUDE.md`](CLAUDE.md), which also covers this version's usage and known issues. Codex, Cursor and other agents that follow the `AGENTS.md` convention read it directly. For any other agent, point it at the file.

```bash
git clone https://github.com/EASONHUANG822/ai-job-application-agent.git EasonPilot
cd EasonPilot/EasonPilot
claude        # or: codex, cursor, gemini, ...
```

Then tell the agent something like:

> Set up EasonPilot for me by following AGENTS.md. My resume is at ~/Documents/Resume.pdf.

The agent will:

1. Install the dependencies and the Playwright browser, and create your config files with `jobagent init`.
2. Copy your resume into `materials/` and pre-fill `config/profile.yaml` from it.
3. Ask you for everything a resume doesn't say: your address, work authorization and sponsorship, self-identification answers, salary expectation, and companies you've already applied to.
4. Go through `answers.yaml` and `settings.yaml` with you.
5. Have you put your LLM key (and, optionally, Gmail and Workday credentials) into `.env` and `credentials.txt`. You can type secrets into those files yourself instead of pasting them into the chat.
6. Run `jobagent check --llm` until nothing is missing, then parse your resume.
7. Do a first fetch, screen and **dry run** on one or two jobs, and walk you through what it filled and the screenshots.

The agent keeps `applying.mode: dry_run`. Real submissions and the daily schedule start only when you explicitly ask for them.

## Setup, option B: manual install

```bash
git clone https://github.com/EASONHUANG822/ai-job-application-agent.git EasonPilot
cd EasonPilot/EasonPilot
uv sync --extra dev                  # dependencies
uv run playwright install chromium   # browser used for applying
uv run jobagent init                 # creates config/*.yaml, .env, credentials.txt from the examples
```

Then:

1. **Resume.** Put your resume in `materials/`. Set the paths under `resumes:` in `config/profile.yaml`.
   - `SDE` is used for software roles.
   - `AIE` is used for AI, ML, data, analyst and consulting roles.
   - If you have only one resume, delete the `AIE` entry; both kinds of role will use it.
2. **Profile.** Fill in `config/profile.yaml`: name, contact details, education (most recent first, with `level`), availability, work authorization, self-identification answers and defaults. Every comment explains how the field is used.
3. **Answers.** Go through `config/answers.yaml`. It holds regex → answer pairs for common extra questions. Its work-authorization part is an example for one particular case, so change it to match your own status.
4. **Settings.** Check `config/settings.yaml`:
   - `term`, and the source URLs for the year you are applying in;
   - the daily caps;
   - `blocked_companies`, and `hold_companies` (companies you already applied to by hand);
   - `timezone`.
5. **LLM.** In `.env`, set `LLM_API_KEY`, `LLM_BASE_URL` and `LLM_MODEL`. You can add more keys for the same endpoint as `LLM_API_KEY_2` … `LLM_API_KEY_9`; rate limits are counted per key.
6. **Optional.**
   - **Application codes on macOS.** Double-click `设置邮箱验证码.command` or run `uv run jobagent setup-codes`. Enable 2-Step Verification for the Google account matching `contact.email`, then [create an app password](https://myaccount.google.com/apppasswords). Enter it at the hidden prompt in your local terminal. Keep it out of chat. After verifying read-only IMAP access, setup saves it in Keychain under `jobagent.gmail.application-codes`. Run `uv run jobagent check --mail` to test the connection without fetching messages.
   - An [app password](https://support.google.com/accounts/answer/185833) can grant access to the entire mailbox. The code reader uses a read-only inbox and waits up to one minute after a Greenhouse application requests an emailed verification or security code (including the "confirm you're a human" prompt). It checks sender domain, recipient, company and time, accepting only one matching six-digit or eight-character alphanumeric code. It keeps codes out of model requests, application records and screenshots. To disconnect, revoke the app password at Google and remove the Keychain entry.
   - To use inbox reports, confirmation counts and Workday activations, set `GMAIL_ADDRESS` and `GMAIL_APP_PASSWORD` in `.env`. These credentials also work for codes when the address matches the application. Keychain takes precedence.
   - Workday: put the email and password to use for Workday accounts in `credentials.txt`.
7. **Check:**
   ```bash
   uv run jobagent check --llm --mail   # ✅ / ⚠️ / ❌ for every part of the setup
   uv run jobagent resume parse         # optional: resume → config/resumes/*.yaml (review it)
   uv run jobagent resume parse --kind AIE   # run this too if you have only one resume
   ```
8. **Dry run.** Fill a couple of applications without submitting:
   ```bash
   uv run jobagent run --limit 10            # fetch + screen 10 JDs + shortlist
   uv run jobagent apply --dry-run --target 2
   ```
   Open `reviews/<date>.md` to see every field it filled and why. Screenshots are in `data/screenshots/<date>/`.

## Configuration files

| File | In git? | What it holds |
|---|---|---|
| `config/profile.yaml` | no | Your facts. Every answer comes from here, `answers.yaml` and your resume. |
| `config/answers.yaml` | no | Fixed answers to common extra questions (regex → answer). |
| `config/settings.yaml` | no | Term, sources, caps, workers, blocklist, mode (`dry_run` / `submit`). |
| `config/resumes/*.yaml` | no | Your resume parsed into a structured form (`jobagent resume parse`), used when `structured_resume: true`. |
| `resumes` in `config/profile.yaml` | yes | One resume, the SDE / AIE pair, or one per field with title keywords. Each job gets the best match (`jobagent resume match`). |
| `config/resumes/details.yaml` | no | Optional. Longer role descriptions and skills, used instead of the resume's short bullets. Parsing a new resume doesn't overwrite it. |
| `materials/*.md` | no | Optional knowledge base (`knowledge_base` in `profile.yaml`): your own notes, read with the resume when answering questions. Sections under `skip` are not sent to the LLM. |
| `.env` | no | LLM endpoint and keys; Gmail app password. |
| `credentials.txt` | no | Account email and password for employer career sites (Workday). |
| `materials/` | no | Resume and transcript files. |
| `config/*.example.yaml`, `.env.example`, `credentials.example.txt` | yes | Templates copied by `jobagent init`. |

Everything personal is git-ignored. Keep it that way if you fork the repo.

## Daily use

```bash
uv run jobagent run                     # fetch + screen + shortlist (no browser)
uv run jobagent run --apply             # ... then apply (mode from settings.yaml)
uv run jobagent add <URL>               # add and screen a job you found yourself (the employer's link, not LinkedIn / Handshake)
uv run jobagent apply --dry-run         # fill forms, screenshot, stop before Submit
uv run jobagent apply --submit          # really submit, up to applying.batch_size
uv run jobagent apply --id <ID> --headed   # one job, with the browser window visible
uv run jobagent daily                   # the full daily job; it SUBMITS (add --dry-run to test it)

uv run jobagent stats                   # jobs per stage
uv run jobagent show <ID>               # everything stored about one job
uv run jobagent mark <ID> apply|next|skip|applied   # decide by hand (next = first in the next run)
uv run jobagent brief                   # scan Gmail; today's confirmations and open to-dos
uv run jobagent inbox list | done <ID>  # assessments, interviews and tasks from your inbox
```

- **Batches.** `apply --submit` keeps going until it has submitted `applying.batch_size` applications. It runs `applying.workers` browsers in parallel and never applies to two jobs at the same company at the same time. A failed job is skipped and the next one is tried. When the queue runs dry, it screens more postings. Adjust a single run with `--target N` and `--workers N`.
- **Questions it can't answer.** Required questions it can't answer are listed in the report and in `manual_apply.md`. Add the pattern and your answer to `answers.yaml`, then run `jobagent mark <ID> apply` to queue the job again.
- **Applying by hand.** After you apply to a job yourself, run `jobagent mark <ID> applied`.
- **Companies you applied to outside the agent.** Put them in `hold_companies`. Their new postings are listed for you to decide on, not applied to.

## Running it every day

`uv run jobagent daily` runs these steps in order:

1. Scans your inbox.
2. Fetches new postings.
3. Screens the last 24 hours first.
4. Applies (at most `daily.max_submissions`) while older postings are screened in the background.
5. Scans the inbox again.
6. Writes `daily_reports/YYYY-MM-DD.md`.

The report puts the inbox briefing first. It also lists jobs that are recorded as failed but for which a confirmation email arrived, so you can check before re-queuing them.

There are two ways to run it on a schedule:

- **macOS launchd.** `ops/install_schedule.sh` runs it at 9:00 every day; `ops/uninstall_schedule.sh` removes the schedule. The log is written to `data/launchd.log`.
- **A scheduled task in your agent harness.** For example, a daily task in the Claude Code desktop app runs `uv run jobagent daily` and posts the report's manual-apply links in a new chat.

Two apply runs never overlap (`data/apply.lock`).

## Output

| Path | Content |
|---|---|
| `shortlists/YYYY-MM-DD.md` | Jobs ready to apply to, jobs that need your decision, and jobs whose JD couldn't be read. |
| `reviews/YYYY-MM-DD.md` | Every application or dry run: each field, the value filled, where it came from, and the audit result. |
| `run_logs/YYYY-MM-DD.md` | Run summary and what needs you. |
| `daily_reports/` | Daily report and inbox briefing. |
| `manual_apply.md` | Every job the agent could not finish, with a link and the reason. |
| `applications.csv` | Append-only record of submissions, failures and skips. |
| `data/` | SQLite database, screenshots, browser profiles (your career-site sign-ins), logs. |

## How it works

```
sources/ (public job lists) ─▶ rules.py (hard filters) ─▶ screen.py (LLM: eligibility + fit)
        ─▶ apply/runner.py ─▶ adapters.py (Greenhouse / Ashby / Workday / Lever / generic)
                            ├─ forms.py + extract.js   read and fill every field
                            ├─ answers.py              profile facts → rules → LLM, with safety checks
                            ├─ audit.py                read back the page, rules + LLM judge, before Submit
                            └─ mail.py                 Gmail codes, activation links, confirmations
        ─▶ report.py / daily.py (shortlists, reviews, manual list, daily report)   inbox.py (recruiting emails)
```

- **Applications stop without submitting when:**
  - a required cover letter can't be written from your resume, or an essay must be written without AI;
  - a required question can't be answered from your facts;
  - a work-authorization answer contradicts your profile;
  - the page shows a CAPTCHA or an access-denied page;
  - the site needs a login that isn't supported.
- **Only confirmed submissions count.** A job is recorded as submitted only after a success page. Anything less is "unconfirmed" and is never retried automatically, so nothing is submitted twice.
- **The LLM endpoint is the bottleneck.** Every (key, model) pair is paced separately. A key that gets a 429 cools down while the next key, then the next fallback model, takes over.

## Limits

- It is tuned for **U.S. internships** (Summer 2027 lists by default). For another season or year, change `term` and the two source URLs in `settings.yaml`.
- It assumes a U.S. address and phone number. Its degree rules cover Bachelor's, Master's and PhD students.
- It handles up to two resume tracks (`SDE` and `AIE`), chosen by job title.
- Lever (hCaptcha) and account-only systems still need you.
- The LLM can be wrong. The audit catches most mistakes, but read `reviews/` in your first runs.
- CLI output and reports are in Chinese for now.

## Known issues

**What was tested.** On macOS, this version had made about 1,745 real submissions by 2026-12-30: Workday 702, Greenhouse 372, SuccessFactors 168, Ashby 158, Paylocity 82, Paycor 61, Breezy 25, Oracle 25, Cornerstone 25, ApplicantPro 24, Avature 21, Dayforce 19, ClearCompany 12, Teamtailor 10, Pinpoint 7, Taleo 6, ApplicantStack 5, Crelate 3, Trakstar 3, and one each on Phenom, JazzHR, BambooHR and Recruiterflow. It hasn't completed a Lever form, and Linux and the daily schedule haven't been tested. On Ashby, a required choice left blank, or a required attachment you haven't provided, now stops the application.

| Issue | What to do |
|---|---|
| With one resume, `resume parse` writes only `SDE.yaml`. Data and analyst jobs use `AIE.yaml`; without it, extra entries from Workday's own resume parsing aren't removed. | Also run `uv run jobagent resume parse --kind AIE`. |
| The parse fails and saves nothing if a job or school on the resume has no dates. | Add the months to the resume and parse again. |
| The LLM endpoint must support `response_format: json_object` and `max_completion_tokens`. When we tried Anthropic's OpenAI-compatible endpoint, it didn't accept `json_object`. | Use another endpoint. If only `max_completion_tokens` is the problem, change `src/jobagent/llm.py`. |
| With some models, the first request of each run gets a 400 because they reject `temperature: 0`. | Ignore it. The program changes the setting and retries. |
| Some Workday sites don't return the job description, or answer 429 (too many requests). | Don't keep retrying. Open the link and apply yourself. |
| A Workday dry run needs `--allow-accounts`. It **really registers an account** and leaves a draft and your resume on that employer's site; it just doesn't submit. | Add the flag only if you accept that. |
| `apply --id` skips the `hold_companies` check, and `hold_companies` matches the start of a name, so it can catch similarly named companies. | Before using `--id`, check that you haven't applied already. Write full company names. |
| The pre-submit audit doesn't check "How did you hear about us?" | Set `how_did_you_hear_options` and look at the answer in `reviews/`. |
| Workday's Certifications section stays blank. Languages can contain duplicates (Chinese and Mandarin) from the site's own resume parsing. | Fill them in yourself if you need them. |
| Sponsorship questions are recognized by English keywords, so unusual wording can be misread. | Check this answer in every dry run. |
| Automatic Greenhouse email verification (including the "confirm you're a human" prompt) filled the right code in five real submissions on 2026-12-23. Missing or ambiguous codes, unavailable mailboxes and CAPTCHAs need your input. | With `--headed`, the window waits ten minutes for you to enter the code and submit. For Gmail addresses it opens a search in your default browser. Set `applying.open_code_search: false` to disable this. |
| Each employer's form differs on the smaller systems (Cornerstone, Pinpoint, Teamtailor, ApplicantPro, ClearCompany, eightfold, Avature). | Read the first application at each new employer, above all the references. |
| Knorr-Bremse (`careers.knorr-bremse.com`) takes one application by itself. It then has a profile for your address and asks you to sign in. | Apply to further jobs there yourself. |
| A cookie notice that covers a button is closed. One that also asks for consent to terms, arbitration or marketing is never accepted, and the job may stop there. | Open the link and apply yourself. |
| Some sites only complete an application once you open a link they email you (Teamtailor). The program opens it if it can read your mailbox. | Without mailbox access, open the link yourself. |
| Some Oracle sites hold an application back until an emailed code is typed in after Submit. | The program types it in, and confirms an application of its own that was left waiting. If it stops there, sign in and press Confirm yourself. |
| Oracle forms that come in several pages (Tradeweb, Dell) keep the later pages hidden. Work and school entries are filled once their page opens; entries left from an earlier visit stop the job. | Check the work history in the first screenshots of each new Oracle employer. |
| Taleo keeps every resume you ever sent an employer. Some employers there demand a referee or make you set security questions. | The program attaches this job's resume by its file name. Do the other two yourself. |
| Dayforce asks for a person's check when applications come quickly one after another. | The program sends one every four minutes and leaves Dayforce alone for three hours after a check. Submit the stopped one yourself. |
| Consent to recording, photos or screenshots during interviews stops the job. | Add your own answer to `answers.yaml` if you agree. |
| On a site the program has no adapter for, a question it can't read stops the job. | Open the link and apply yourself. |
| IBM's careers site needs an IBMid, and its server refuses to send the program a verification email. | Create the IBMid yourself and apply there. |
| A few defaults still assume a computer science applicant. For example, an AI major falls back to Computer Science. | Set `field_alternatives`. |

## Responsible use

Every application this tool submits is sent in your name, and you are responsible for it. Before switching to `submit`:

- Check your profile and answers carefully.
- Read the dry-run reviews.
- Keep the daily caps reasonable.
- Respect each site's terms.

The program deliberately never solves CAPTCHAs or bypasses access restrictions. Greenhouse's emailed security code is filled from the applicant's own mailbox. Please don't add anything beyond that.

## Development

```bash
uv run pytest -q
```

Tests run against a fictional applicant in a temporary `JOBAGENT_HOME` (`tests/conftest.py`), so they never touch your config or data. Code lives in `src/jobagent/`; see the module map in [`AGENTS.md`](AGENTS.md).

## Changes in this version

- **Newer OpenAI models**: requests send `max_completion_tokens`, since those models reject `max_tokens`. An endpoint that doesn't know the parameter needs the old one back.
- **"How did you hear about us"**: `defaults.how_did_you_hear_options` lists the only picks allowed. Workday sub-lists are opened and read to the end; if none is offered, the program stops instead of taking the first option.
- **Major**: `education[].field_alternatives` gives your own order of substitutes instead of an LLM's "closest" guess.
- **Bachelor's degree**: picked by the degree in your profile (a B.S. never becomes a Bachelor of Engineering).
- **Sponsorship**: questions about now or this internship, about the future, and with no time given are told apart, with a setting for each; the program can also stop at the future ones.
- **Address**: the apartment goes in line 1 when there is no box for it; an independent city's county no longer gets an extra "County".
- **Skills**: `applying.workday_skills: true` adds each resume skill to Workday's skills box.
- **Finding jobs**: optional CoAwp and Notify lists and jobs listed without a term; `focus` screens your field first; `jobagent add <URL>` takes a job you found yourself; Workday descriptions are read slowly, stopping at the first 429; `mark <ID> apply` now really brings back a skipped job.

Apart from the OpenAI parameter and the bachelor's degree, behaviour stays essentially the same until you set these options. They are described in `config/*.example.yaml`.

## License

[MIT](LICENSE) © 2026 Maxwell Luo
