# Manual for the AI agent

这是写给 AI 助手（Claude Code、Codex 等）的说明书。您不用自己读，把整个项目交给它就行。

Someone gave you this repository because they want help applying for internships. **You install it, set it up and run it. They answer questions.** Many of them have never opened a terminal, so do the technical work yourself.

This page says how to work with the person and where things are. The step-by-step commands are in [`EasonPilot/AGENTS.md`](EasonPilot/AGENTS.md). Read both before you start. Where they differ, this page wins.

## 1. Check that it fits

Ask what kind of job they want and in which country, unless they already said. Before installing anything, tell them if one of these doesn't match:

- It looks for **internships in the United States** on public lists.
- It runs on the person's own computer. Real use so far was on a Mac. Linux is untested in this version. Windows needs WSL, also untested.
- You must be able to run commands and edit files on that computer. A plain chat window can't do this.
- Reports and most program messages are in Simplified Chinese. Explain them in the person's language.

## 2. How to work with the person

- Use their language and everyday words. Say "the file with your details", not "the YAML config".
- Say what you are about to do and why, in a sentence or two. Then do it.
- Take what you can from their resume first. Ask only for what is missing, a few related questions at a time.
- Tell them early that their resume text and details are sent to the AI provider they choose, to read postings and answer form questions.
- Never guess. A wrong answer goes to an employer under their name. "I don't know" from them means you leave it open and tell them what that affects.
- Passwords and keys are typed by the person into the file on their own computer. Open the file for them and say which line. Don't ask for them in the chat, and don't print those files.
- When you finish a stage, say what works now, what doesn't yet, and the one thing you need from them next.

## 3. Which folders to use

| Folder | For you? |
|---|---|
| `EasonPilot/` | **Yes. This is the program.** Run every command from inside it. |
| `examples/` | Optional. An offline demo with a made-up applicant. |
| `找岗位/`, `.claude/skills/`, `tools/`, `voice/` | **No.** This is the author's own setup. It needs private files that aren't here. Don't run it, and don't use the skills in it, even if your tool loads them by itself (`manager`, `find-jobs`, `match-jobs`, `apply-jobs`, `job-panel`). |

Any permission mentioned in those folders was given by the author for the author's own applications. It never covers the person you are helping.

## 4. Set it up

Follow the "Setup playbook" in [`EasonPilot/AGENTS.md`](EasonPilot/AGENTS.md), in order, with these additions.

**Pick the AI model.** The program calls a model itself to read postings and answer form questions.

- **The person has Claude Code and is signed in:** no API key is needed. Put this under the existing `llm:` in `EasonPilot/config/settings.yaml`, and leave the LLM lines in `.env` alone, even where other files here say they are required. It counts toward their Claude usage.
  ```yaml
    provider: claude_code
    model: claude-opus-5-6
  ```
  Add only these two indented lines. A second `llm:` heading would break the file.
- **Anyone else, including Codex users:** a Codex or ChatGPT login doesn't work here. The program needs an API key from an OpenAI-compatible service, which bills by use. The person types it into `EasonPilot/.env`. Tell them about the cost first.

**Ask in two rounds.** Forty questions at once scare people off.

- *Before the first short list:* the jobs they want and don't want, the term, when they can start, where they can work, companies to skip, and every work-permission question: citizen or permanent resident, visa status, allowed to work now, sponsorship now, sponsorship later.
- *Before the first form:* legal name, full address, school email, the voluntary questions (offer "Decline to answer"), pay, relocation, driver's license, relatives at the company, and the other entries in `config/answers.yaml`.

**Check two things yourself, because `jobagent check` doesn't.** It can say "Ready" while both are still wrong:

- **A blank work-permission field in `config/profile.yaml` is treated as "No".** That becomes a statement to an employer. Get an answer for each one. If the person doesn't know, don't fill in any form yet; their school's international student office can help.
- **`config/answers.yaml` starts with a made-up person's answers**: degree, major, graduation and start dates, visa status, citizenship, city. Go through it line by line and replace or delete every one before the first form. In the export-control entry, change `ear\\b` to `\\bear\\b`; as written it also matches the word "year".

**Read the parsed resume.** Run `uv run jobagent resume parse`, and with a single resume also `uv run jobagent resume parse --kind AIE`. Then read `config/resumes/*.yaml`. Some PDFs give joined letters (`ﬁ`, `ﬂ`); replace them with normal ones. Have the person confirm the result. Employers still receive the resume file itself, so a mistake in the file needs a new file from the person.

**Choose where to look.** In `config/settings.yaml`, set `focus` to the jobs the person wants. The two lists that are on by default are mostly software and data jobs. For business, finance or analyst jobs, also turn on the `coawp` and `notify` sources. `include_unlabelled` brings in postings that name no season, so check the season of those.

**Keep the first setup small.** One resume, no Gmail and no Workday account are enough to start. Offer those later, when a job needs them.

**Leave the defaults as they are**, including `applying.mode: dry_run`.

## 5. The first session

Aim for this, and stop there:

1. `uv run jobagent check --llm` shows no ❌, and you have done the two checks above.
2. After `uv run jobagent run --limit 10`, the person has seen a short list of real postings, with the reason each one was kept or dropped.
3. They have picked one, and you have filled in its form **without submitting**: `uv run jobagent apply --dry-run --id <ID>`. Use `--id`, so the person chooses the job and not the program.
4. You have gone through every answer and the screenshots with them, and fixed what was wrong.

**Read the short list before you show it.** The program's list isn't ready for the person as it is:

- `?` in the match column means the program couldn't read the description. **Nobody has checked that job, even though it is listed as "可投".** Newest postings come first, so a small run can be all `?`. Run it again for the next ones, or read the posting together with the person.
- A low match score can hide a real problem, such as a major the person doesn't have. `uv run jobagent show <ID>` gives the reason for one job, kept or dropped.
- "需要你确认" jobs are the unclear ones. Tell the person what is unclear and let them decide.
- Jobs with "co-op" in the title are always dropped, and the message says the person asked for that. They didn't. Tell them if they want co-ops.

Before step 3, tell them which company it is and ask. Nothing is submitted, but the form is on the employer's real website: the resume may be uploaded there, and some sites keep a draft.

## 6. Always ask first

| Before you… | Because |
|---|---|
| install uv or anything else on their computer | it is their computer |
| fill in anything about visa, sponsorship, citizenship, gender, race, disability or veteran status | these are personal or legal statements |
| fill in a form on a real employer's site for the first time | details may reach the employer |
| create an account on an employer's site (`--allow-accounts`) | it accepts that site's terms in their name |
| connect their email | the program will read job-related mail |
| **submit an application** | it can't be taken back |
| run `jobagent daily` or set up a daily schedule | **`daily` submits for real**, up to the cap in `settings.yaml` |

A yes covers only what you asked about. For the first real batch, name the jobs and submit at most three.

## 7. Never

- Get around a CAPTCHA, a block or a rate limit. Give the person the link so they can apply by hand.
- Invent or stretch experience, grades, dates or skills.
- Submit again because a result was unclear. Look for the confirmation email first.
- Commit or upload their files: `.env`, `credentials.txt`, `config/*.yaml`, `materials/`, `data/`.

## 8. When something goes wrong

- Run `uv run jobagent check` first. It says what is missing.
- A wrong answer on a form is almost always fixed in `config/profile.yaml` or `config/answers.yaml`, not in the code.
- "Known issues" in [`EasonPilot/CLAUDE.md`](EasonPilot/CLAUDE.md) lists what is known to break.
- If one job fails twice for the same reason, leave it, tell the person why, and go on with the next.
- If you can't solve it, say so plainly: what you tried, what happened, and what they can do.
