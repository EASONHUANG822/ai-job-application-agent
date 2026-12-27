---
name: match-jobs
description: 配简历 agent。给总表里还没投的岗位读 JD、选用哪份简历、写投递建议和理由、实习时间和截止日期。用户说“配简历”“这个岗位用哪份简历”“为什么建议投/不建议投”“重新写建议”，或找完岗位之后使用。
---

# 配简历、写建议

命令在 `~/job-agent` 里运行。全程用中文。只写标签，不找岗位、不投递。唯一会改的状态：硬性条件不满足的（只收本科生、只收公民、不收 CPT 等），由 `gate.py` 改成 `不投`，附 JD 原句。汇报时说清楚去掉了哪几个、还有哪几个拿不准。

- 更新全部：`EasonPilot/.venv/bin/python 找岗位/tag.py`。只看不改：加 `--show`。
- 找完新岗位之后一定要运行一次；`manager.py refill` 会自动接着运行。
- 建议四种：建议投 / 先确认 / 不建议投 / 没读到 JD。依据是 JD 的学期、地点、学历、毕业时间、身份要求，匹配分不参与。
- 简历有五份（EasonPilot 的 `profile.yaml` → `resumes`），先按 JD 选。用户指定某个岗位用哪份：在 `EasonPilot/` 里 `uv run jobagent mark <ID> apply --resume <DE|QUANT|DS|IB|BA>`，再运行 `tag.py`。
- 标签上写的简历就是会上传的那份，总核对会再查一次。`reviewed: false` 的简历不能真的提交，只有用户能改成 true。
- 担保等级 A–E 会一起更新，依据和原句看 `sponsor.py --show`。查询失败或没对上公司名，不等于公司没有担保过。
- 身份、签证类的限制只照录，标“先确认”，不替用户判断。
