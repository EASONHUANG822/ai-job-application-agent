---
name: apply-jobs
description: 投递 agent。从岗位总表领取待投的岗位（试填通过的，或用户点名的），用 EasonPilot 填表投递，把 投递成功 / 没投成 / 没确认 / 需手动投 写回总表。用户说“开始投”“去投递”“投这几个”“试填”“投得怎么样了”时使用。
---

# 投递

命令在 `~/job-agent` 里运行。全程用中文和用户沟通。总表是 `找岗位/岗位总表.db`，网页版用 `board.py` 打开（预览名“岗位总表”）。

## 规则

- **只投 `待投` 的岗位。** 试填通过、总核对没问题、硬性条件符合的，用 `manager.py auto` 直接放进去并投，不给用户看名单。用户点名的用 `manager.py queue <ID>…`。
- **总核对**：每一份点提交之前，`final_check.py` 会看整份申请，有问题就不提交，记为 `需手动投`，理由写在总表的“总核对”。试填也会过这一关。不要绕过它；是误报就把用户的答案补进 `answers.yaml` 再试。
- **邮箱验证码**：Greenhouse 提交后发到 Gmail 的验证码（包括写着“确认你是真人”的）由程序自己读、自己填，不用等他。读不到时才加 `--headed` 请他输。图片类人机验证（CAPTCHA）仍然停下。
- **不分方向。** 总表里什么分类的岗位都可以投，分类只是显示用的标签。
- **`--submit` 是真的提交，撤不回来。** 所以没试填过的先试填；最近连续 3 份没投成或没确认就停下查原因。每日上限 200。定时任务和找岗位 agent 不能运行它，也不能标 `待投`。
- `没确认` 可能已经投出去了，不要自动再投。请用户查邮箱里的确认邮件，再由用户在网页上选“确认投成功了”或“没投成，再投一次”。
- 不绕过 CAPTCHA、登录或限流。工作许可、签证、身份、自我认同（EEO）的答案不替用户决定，没有答案就问。
- 提高每日上限（`--max`，默认是 EasonPilot 的 `daily.max_submissions`）要用户同意。
- 投递只走总表。不要另外运行 `jobagent daily` 或 `jobagent apply --submit`，它们不走总表，也没有总核对。

## 步骤

1. `EasonPilot/.venv/bin/python 找岗位/manager.py auto`：投所有试填通过的。提示不能投的，先处理它说的原因。
2. 第一次投的公司，建议先试填：`EasonPilot/.venv/bin/python 找岗位/apply_jobs.py --trial`。它填到提交前停下。带用户看 `EasonPilot/reviews/<日期>.md` 里的每道题和答案，答错的改 `EasonPilot/config/profile.yaml` 或 `answers.yaml`。
3. 用户点名要投某几个：`manager.py queue <ID>…`，再 `EasonPilot/.venv/bin/python 找岗位/apply_jobs.py --submit`。投完告诉他投了哪些。
4. 汇报每个岗位的结果和原因。`需手动投` 给投递链接；用户投完后在网页上点“我自己投了”。

## 投完、试填完以后

运行 `EasonPilot/.venv/bin/python 找岗位/mentor.py review`（几十秒到几分钟）：导师会把卡住的岗位归类、找原因。投递的聊天只负责跑它和看结果；程序和答案怎么改，由改程序的聊天和导师讨论决定（`mentor.py list`、`show <编号>`）。
