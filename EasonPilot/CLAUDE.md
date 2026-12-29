@AGENTS.md

# Notes for Claude

`AGENTS.md` above has the hard rules, the setup playbook and the code map; follow it. This file adds how to run this version, what the user has to supply, and what doesn't work yet. This repo is a modified copy of Maxwell-LuoJY/AutoApply.

## Working with the user

- Reply in the user's language. Explain steps plainly; many users don't write code.
- **Dry runs only, until the user says in this conversation that you may submit.** Don't run `apply --submit`, `daily`, or `run --apply` with `mode: submit`, and don't install the schedule before then.
- For a first real batch, list the jobs, get a yes, and submit at most 3. If a result says 未确认 (unconfirmed), check the inbox. Don't submit it again.
- Let the user type keys and passwords into `.env` and `credentials.txt`. Don't ask for them in chat, and don't `cat` those files; `jobagent check` tells you whether they are filled in.
- If a form gets a wrong value, fix `profile.yaml` or `answers.yaml` first. If the code is wrong, explain the cause and the change before editing it.

## How to use it

```bash
uv sync --extra dev && uv run playwright install chromium
uv run jobagent init                                 # templates → the user's own config files
uv run jobagent check --llm                          # repeat until there is no ❌
uv run jobagent resume parse                         # then have the user confirm config/resumes/*.yaml
uv run jobagent resume parse --kind AIE              # also needed when there is only one resume
uv run jobagent run --limit 10                       # fetch, screen, write shortlists/<date>.md
uv run jobagent add <URL>                            # a job the user found: the employer's link, not LinkedIn / Handshake
uv run jobagent apply --dry-run --id <ID>            # fill one form, stop before Submit
uv run jobagent apply --dry-run --allow-accounts --id <ID>   # Workday; see the warning below
```

After each dry run, read `reviews/<date>.md` and the screenshots in `data/screenshots/<date>/` yourself. Then tell the user what was filled, what was left blank and what looks wrong. "Passed the audit" alone isn't enough.

**Before using `--allow-accounts`, ask the user.** It registers a real account on the employer's Workday site, accepts that site's account terms, uploads the resume and leaves a draft there.

## What the user has to supply

Ask for anything missing. Never fill a gap with a guess or with the example applicant's values.

| Item | Where |
|---|---|
| Resume PDF, with start and end months for every job and school | `materials/`, path in `profile.yaml` → `resumes` |
| Contact details, address with unit number, education, GPA, availability | `config/profile.yaml` |
| Work authorization, citizenship, sponsorship now and later, EEO answers | `config/profile.yaml`; ask about each one, and don't leave work authorization blank (a blank counts as No) |
| Phone type, driver's license, relatives at the company, relocation, previous employers | `config/answers.yaml` |
| Term, time zone, daily caps, companies already applied to | `config/settings.yaml` |
| LLM key, URL and model | `.env`, typed by the user |
| Workday email and password; the email must match `contact.email` | `credentials.txt`, typed by the user |
| Gmail app password (optional) | For application codes on Mac, the user runs `uv run jobagent setup-codes`. The inbox features use `.env`, or this same login once the user has agreed (`inbox.read_job_mail` in `settings.yaml`; older addresses go in `inbox.also_read`). |

Optional settings added in this version, described in `config/*.example.yaml`:

- `education[].field_alternatives`: substitute majors, in order. Ask for these if the user's major is unusual.
- `defaults.how_did_you_hear_options`: the only sources that may be picked. If a form offers none of them, the job stops for the user.
- `requires_sponsorship_now`, `requires_sponsorship_undated`, `ask_future_sponsorship`: for users whose answers differ for now and later. If the user is unsure, suggest asking their school's international student office. Don't decide for them.
- `requires_sponsorship_if_offered`, `notes_if_offered`, `cpt_counts_when_named`, `f1_counts_when_named` (work_authorization): sponsorship is needed later only at employers whose posting offers it (`answers.sponsorship_offer`, stored as `sponsorship_offer` in `screen_json` by `找岗位/tag.py`); a question that itself lists CPT gets Yes; `f1_counts_when_named` does the same for one that names F-1, `work_permit_counts_when_named` for one that asks about "work authorization / sponsorship" together.
- `focus.required`: only jobs whose title matches the keywords are kept. The fit score is for reference and ordering; it never drops a job.
- `focus`, the `coawp` and `notify` sources, `include_unlabelled`: which jobs are found and screened first. Without them the search is almost only software and data roles.
- `resumes` with `titles` / `for` in `profile.yaml`: several resumes, matched to each job by title, else by the LLM from the description (`resume_by: jd`: description first). `jobagent resume match` applies a change; `mark <ID> apply --resume KEY` overrides one job. `reviewed: false` blocks real submission until the user has confirmed that resume; only the user may turn it on.
- `knowledge_base` in `profile.yaml`: the user's own notes, sent to the LLM with the resume. Put grades under `skip`.
- `config/resumes/details.yaml`: detailed role descriptions and skills laid over the parsed resume (needs `applying.structured_resume: true`). Write them only from the user's notes and have the user confirm them. The uploaded file is still the resume PDF, so the two must agree.
- `applying.workday_skills`: fills Workday's skills box; slower.

`answers.yaml` rules have to agree with these settings, so change both together.

## Known issues

- **What was tested**: about 1,390 real submissions on macOS only: Workday 551, Greenhouse 315, SuccessFactors 149, Ashby 143, Paylocity 68, Paycor 34, Breezy 21, Avature 20, ApplicantPro 16, Cornerstone 16, Dayforce 16, Oracle 14, Teamtailor 9, ClearCompany 5, Taleo 4, Crelate 4, Pinpoint 3, ApplicantStack 3. Lever hasn't completed a form. eightfold: one sent (Plexus) and its page never said whether it was taken. Linux and `daily` are untested in this version. Tell the user this before a first real submission.
- **Ashby required questions** are recognised from the class on the question's title (`ashbyRequired` in `extract.js`), so if Ashby renames it they would look optional again. Compare the form with the review before submitting. Required consents (privacy, arbitration, "I certify") are ticked by the planner: read them out to the user first. A required attachment other than the resume or transcript stops the job for the user.
- **One resume:** `resume parse` writes only `SDE.yaml`, but data and analyst jobs read `AIE.yaml`. Without it, extra work entries created by Workday stay in the form. Run the `--kind AIE` command above.
- **Resume without dates:** the parse fails and saves nothing. Ask the user for the dates; don't invent them.
- **LLM endpoint:** it must accept `response_format: json_object` and `max_completion_tokens`. Anthropic's OpenAI-compatible endpoint didn't accept `json_object` when tried. Some models return one 400 for `temperature` at the start of a run; the program retries by itself.
- **Workday 429 or unreadable job descriptions:** Workday pages are read one at a time (`screening.workday_interval`), and reading stops for the run after a 429; those jobs stay pending for a later run. With `screening.workday_direct: false` they are read only from the copy on freehire.me: one refused read keeps the program, applications included, away from all of Workday for two hours. Don't retry in a loop or work around it. Give the user the link to apply by hand.
- **`--id` skips `hold_companies`**, so check for an earlier application first. `hold_companies` matches the start of a name and can catch similarly named companies.
- **The audit ignores "How did you hear about us?"** Check that answer yourself.
- **Workday drafts and the resume file:** a draft keeps the resume of the last run; `prepare` removes it when this job uses another one, and the upload box is recognised from the heading above it (`extract.js`). `check_before_submit` stops when the Review page shows no file.
- **Workday's security check**: `wd1`, `wd3`, `wd5` and `wd503` always asked and `wd12` never did. every data centre lets the program in most of the time (519 submissions), and the check comes up now and then anywhere: then all of Workday rests (`site_pace.rest_after_check`). With `--headed` the person ticks the box and the program goes on from the job page (`Workday._go_in`); not yet seen in a real run.
- **Workday and the second password:** the registration page lists what a password needs. One that is too short is refused without an account being made, and the page's own "Already have an account? Sign In" used to be read as "there is one". `password2:` is then used there, and written down once it got the applicant in (`Workday._password_refused`, `accounts.settled`). Only the length is checked.
- **Workday steps:** the next step's heading appears before the old step's fields are gone, so the runner waits for them to leave. After Next it waits for the new heading, an error, or a silent server (`forms.wait_until_moved`): an employer saves for longer than 3 s, and the same step used to be filled twice. A step that is drawn anew while it is being filled is read again (`_fill_step` returns True), never left with Next. Filled in trial runs up to Application Questions; the sponsorship, EEO and Review pages haven't been seen with this version, so watch the first real one. An account is never registered under an address other than `contact.email`.
- **Avature** (`ats_avature*.py`): submitted for real at several employers; each employer's form differs, so the first one at a new employer is a trial run that is checked by hand. When a site refuses the password for a new account, `password2:` in `credentials.txt` is used there, and remembered once the account exists (`data/second_password.json`). A site that wants its emailed link opened first gets that link, only on its own address. `is_success` believes `/Success`, or a clear "received / thank you for applying" with no form left. Koch: its questions stand in a `<body>` whose class says "survey", which is no survey laid over the page (`OVERLAY` in `extract.js`), and an accessibility widget writes words of its own into empty labels, which are left out (`WIDGET`). Its last page waives a jury trial and class actions, so it stops there until the user agrees.
- **Cornerstone** (`ats_cornerstone.py`, `*.csod.com`): no account. The site reads the resume itself and lists projects, courses and dozens of "skills" as rows with required boxes; `prepare` deletes them once and adds as many rows as the resume has jobs and schools (never in a part for references, certificates, volunteer or military work). A date box tells its format only after a wrong entry, so it gets a "0" first. File names over 50 characters are refused: the same file goes up again under a shorter name and counts once it is listed or the complaint is gone (`forms._upload`), while the record keeps its own. The posting is read at `/home/requisition/N`.
- **Small systems** (`ats_tidy.TidyAdapter`: Breezy, Paylocity, Pinpoint, Teamtailor, ApplicantPro, ClearCompany, eightfold): each adapter only gives the page's boxes their names. Every employer's form differs, so read the first one at a new employer, the references above all: a draft of ApplicantPro's had the applicant down as his own reference.
  - Teamtailor can hold an application until the link it emails is opened (`finish_by_mail`: only this employer's site and this posting), and shows a voluntary survey once it is in.
  - ApplicantPro keeps the last resume in its draft: that one is removed before this job's goes up.
  - ClearCompany has no password: it signs in by an emailed link, then reopens the application on its last page, and the adapter goes back to the first.
  - eightfold asks to accept a privacy notice when the resume goes up; employers that want an account first (Qualcomm, SLB, Microsoft) stop. Why an application wasn't taken stands on the page for five seconds only, so the server's own answer is read (`Eightfold.turned_away`). Several visits in a row bring up a whole-page check (Teva). Links on an employer's own address carry `?ats=eightfold` or `?ats=teamtailor`.
- **Knorr-Bremse** (`ats_knorr.py`, `careers.knorr-bremse.com`): its own window of four steps, drawn inside `<kb-apply-dialog>`, which `extract.js` reads as if it were the page. Submitted once. Only the address `/application-success` means it was taken. The first application makes a profile, and the site's own program asks for a sign-in after that: such a job is left to the person.
- **Clicks for the person (`--headed`):** several programs can fill at the same time (`找岗位/together.py go`, six lanes). A window comes forward only when nothing is left but the click, one at a time (`person.py`), and hides again after it. Nobody clicks for five minutes: the others don't come forward either. Not yet used with the person there.
- **JazzHR** (`applytojob.com`): two layouts, and in both each check box has a name of its own, so they are read as one question (`groupOf` in `extract.js`). A button with no label takes the text right after it (`optionTexts`), and none when the first button has text before it. The form's "I'm not a robot" box is the person's.
- **A notice over a button:** an employer's cookie bar lay over Submit and two finished applications were never sent. `adapters.press_through` presses again only when the browser says the click never reached the button, after closing the notice. One that mentions terms, arbitration or marketing may be refused or closed, never accepted.
- **A school that isn't in a plain list** gets the list's own "not listed" (Turner: "0-Not Available"), never one with a similar name. When the list has no such entry either and every row needs a school, SuccessFactors' last education row is taken off (`leave_out_school`; Fluor) and the last check is told; the resume file still lists it. A degree option that names somebody else's major ("Master of Science Bioethics") is never picked over a plain "MS" (`forms.names_a_field`). An address is picked from suggestions only when number, street, direction and town agree (`forms.same_address`).
- **Cover letters:** a required box always gets one. When the posting itself asks every applicant for a letter (`cover_letter.asked_for`), an optional box gets one too, and on Workday's My Experience page it goes beside the resume in the box for all files (`runner._letter_beside_resume`). If it can't be written there, the application goes on without it and the last check decides. "I have uploaded both" is answered Yes only after the letter really went up.
- **An entry lost on Workday:** when the Review page numbers fewer schools or jobs than the resume, nothing is sent and the application is filled once more by itself (`ctx.filled_again`; 8 of 8 went through on the next try).
- **Boxes a page calls empty although they show text**: `runner._type_again` makes the page read them again.
- **Pages that hang:** a page whose script computes for 45 s and doesn't answer for 10 s is ended (`BrowserSession._end_stuck_pages`); before Submit the job is tried again, after Submit it is unconfirmed.
- **A click whose page is slow to come** counts as made when the browser says "click action done" (`adapters.went_through`; Koch registers the applicant behind Continue). After Submit the usual wait for the confirmation follows, and nothing is pressed twice.
- **Answers that hang on another one:** when the last check corrects a country and the site empties the state, the state is filled again with what was meant for it and the form is read once more (`runner._put_back`; Fluor). "Lat. America Other" is not the United States (`forms._only_the_us`).
- **Oracle forms in several pages**: the parts of a later page are in the page's source but hidden; work and school entries are filled when their page comes up, also on a page that has only "Add" buttons. Entries left from an earlier visit that nobody has compared with the resume stop the job before Submit (`ats_oracle._not_looked_at`). Tradeweb's went out before this was fixed, with both lists empty on the site and only in the resume file.
- **A step for work at this employer only** (Snohomish PUD, SuccessFactors): its title starts with the employer's name and another step takes the other jobs, so it stays empty (`_only_this_employer`).
- **When the browser breaks off** (a click that times out), `data/debug/broken-<job>-*.txt` says at which line it stopped, without anything that was filled in.
- **Dayforce** prints "Thank you for your application!" under every page of some forms (Oil-Dri), so it counts only when the form's Submit, Next and Previous are gone. IBM's careers site needs an IBMid, and its server refuses to mail the program a code: the person makes that account.
  12 went in, then the check for a person came up three times in a row at 60 s apart. At one every four minutes the fifth brought it up again, so it seems to count applications over some hours. Now one form every fifteen minutes, and one check rests the whole system for three hours (`site_pace.LIMITS`). at 14:11 the first Submit after such a rest brought it up again, so it was left alone until the next morning. Some employers want a Dayforce account first (`Dayforce.handle_auth`, `credentials.txt`). Its terms of use make the applicant answer for claims others bring against Dayforce, so the program makes one only with `applying.dayforce_account: true`, which only the user may set; its sign-up has only been tried on an imitation of the page.
- **Taleo**: registers with `credentials.txt`. A draft opens at the step it was left at, so every visit goes back to the first one, and a step that wasn't opened this time stops the job. The site keeps every resume it was ever sent, with two boxes each: the program ticks this job's by its file name. Employers that demand a referee (D.R. Horton), security questions or a social security number (Kaiser) are left to the person. Only one school and one job are filled in where the form asks for them in rows. Taleo Business Edition (`*.tbe.taleo.net`) is another system and isn't supported.
- **A list that opens in part**: when the box already shows the very answer, it stays (`answers.plan`).
- **Crelate** (`ats_crelate.py`; Clayco, Jarrett: four sent) and **ApplicantStack** (`ats_applicantstack.py`; Graycor, EnerNex: three sent): one page, no account.
- **Oracle's emailed code** can come from a shared address and be signed by a daughter company. Such a letter counts only when it came within 25 s of asking and no other code did (`ats_oracle.identity_code`).
- **Oracle can hold an application back after Submit** (Tradeweb, SCOR): "You're almost done" asks for the emailed code, which is given there (`Oracle.finish_by_mail`). One that was left waiting shows REMOVE / CONFIRM on the next visit: the program confirms it only when it filled that application in itself, the last check passed it and the day agrees (`runner._confirm_earlier`); any other is the person's.
- **Oracle's first page can ask for a phone number** (Greenwood Village South): the program switches it to email (`_BY_EMAIL`), so the code comes to the mailbox. An Apply button that `get_by_role` leaves out (Blue Cross of Michigan's own design) is found by its class. Pills in the small form for a school show the choice a moment after the press, so the program waits for it (`ats_oracle._lit`): two Yanfeng applications went out with the schools only in the resume file, the three after the fix with both on the form. Greenwood asks to pick pictures after its first page, so it is the person's.
- **A file the site kept from an earlier visit** (Breezy) shows as a name beside an empty file box; `extract.js` reads that name as the box's value.
- **Where the job is** is told to the planner (`answers.place_here`, from `run_apply(places=…)` or the job list). Before that "Location Preference 1" and "Do you live within 50 miles?" were guesses.
- **Consent to being recorded, photographed or identified by face or voice** (interviews, "screenshots to verify your identity") stops the job until `answers.yaml` has the user's own answer (`answers._records_them`). Three went out agreed to before that.
- **A site without an adapter of its own** can look finished when it isn't: Graycor's five required yes/no questions were unnamed and stayed empty. Now a box whose question can't be read stops the job (`adapters._unread_questions`); still read the screenshots of the first form on every new system.
- **Closed to the program:** Goldman Sachs (403), Amazon (registering ends in "Something went wrong (106)"), SmartRecruiters (403). Paycom asks for an hCaptcha before the form opens. Lockheed Martin's eightfold answered HTTP 400 "Please try again later" three times out of three. NEOGOV (governmentjobs.com) has a Cloudflare check at sign-in, and CareerPlug a check for a person at Submit.
- **Waiting for lists:** hits count when they have stayed the same for 0.3 s; "nothing found" is believed after 1.8 s (schools 4 s). Skills that two employers' lists didn't have are skipped (`data/workday_skills.json`). An answer that claims a work permit is stopped unless `work_authorization.holds_work_permit` is true.
- **Inbox:** `inbox.is_job_mail` decides on this computer, from subject and body, which emails the LLM may see. A new kind of recruiting email that it drops needs a rule and a test; don't widen it to private mail.
- **Workday's Certifications** stay blank. Websites and Languages are filled; Chinese and Mandarin can both appear, from the site's own reading of the resume.
- **An entry of `answers.yaml` for one employer** needs `company:`. The list the LLM reads says "only at X" in front of it (`answers.rules_text`), and every other lookup leaves it out elsewhere (`rules_for(label, company)`). An entry for an employer's consent box left the box of the same name open at HTS and Colonial, and the last check stopped both. Agreements quoted under `terms:` are shown to the two checks before Submit, not to the planner.
- **Sponsorship wording is matched with English regexes** (`_SPONSOR_*` in `apply/answers.py`). Check this answer on every form; a new wording needs a rule and a test.
- **Some fallbacks assume a computer science applicant**, such as AI → Computer Science for majors. `field_alternatives` overrides them.
- **Emailed codes (Greenhouse)** are filled automatically after Submit from the applicant's Gmail mailbox, including the "confirm you're a human" security-code prompt. Worked in five real submissions (5–12 s each, four with a company name written differently). The code is matched by the exact company name (ours, or the one on the Greenhouse board), then by time (the only code sent within 15 s of the click), then by a close name; it waits one minute at most. If the mailbox is unavailable, the code is ambiguous, or the page shows a CAPTCHA, the program stops; with `--headed` the user has 10 minutes to complete it and submit. Gmail search opens in their default browser unless `applying.open_code_search` is false.
- **Workday activation links** are read and opened by the program only with `inbox.open_activation_links` (ask the user first) and a readable mailbox; only an `/activate/` link on the employer's own Workday host counts. Not yet seen in a real run. Otherwise the user opens the link.

When you fix one of these, add a test in `tests/`, and update this list and "Known issues" in both READMEs.
