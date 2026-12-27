---
name: find-jobs
description: 找岗位。按用户给的岗位分类上网搜索并筛选还开放的岗位，把公司官网、投递链接和完整 JD 写进岗位总表。用户说“找岗位”“搜岗位”“更新岗位清单”“我想投这些方向/分类”，或给出一组岗位名称或分类时使用。只找，配简历和写建议用 match-jobs，投递用 apply-jobs。
---

# 找岗位

所有文件在 `~/job-agent/找岗位/`，命令在 `~/job-agent` 里运行。全程用中文和用户沟通。

## 规则

- 只找，不配简历、不写建议、不投，也不把岗位标成 `待投`。配简历是 match-jobs，投哪些是大总管（manager），投递是 apply-jobs。
- 不绕过登录、人机验证、403 或限流，也不伪装浏览器。读不到的只给链接。
- 投递链接只用公司官网或它的招聘系统（Greenhouse、Lever、Ashby、Workday 等）。LinkedIn、Indeed、Handshake 和学校就业网只能当线索，要再找到官方页面。
- 不凭印象说岗位开放。以脚本实际打开的结果为准：搜索结果里常有近一半已关闭。
- 搜索词里不放用户的姓名、学校、邮箱等个人信息。
- 不改 `EasonPilot/` 里的文件，只读它的数据库、投递记录和 `config/profile.yaml` 的教育部分。

## 什么时候跑

按库存，不按时间：总表里还没投、能自动投的岗位（弹药）少于 `岗位分类.yaml` 的“低于多少个就去找”（20）时才找，补到“补到多少个”（50）。命令是 `EasonPilot/.venv/bin/python 找岗位/manager.py refill`：先找，再叫配简历 agent 写建议；够的时候不找。
投递 agent 投完后会自动触发它（记录在 `找岗位.log`）；定时任务 `job-ammo-refill` 一天检查四次，现有列表用完时才上网搜。
用户直接说“找岗位”时不看弹药，照下面的步骤做。

## 步骤

1. **分类只是显示标签。** EasonPilot 清单里的岗位不管什么分类都进总表。用户想换标签，改 `岗位分类.yaml` 再运行 `find_jobs.py --sites`。用户想多要或不要某个方向的岗位，那是 `EasonPilot/config/settings.yaml` 的 `focus`，先看另一个会话在不在改。
2. **拉新岗位。** 在 `EasonPilot/` 里运行 `uv run jobagent run --limit 60`：拉取公开列表并筛选，不投递。报“限流”就跳过，不要反复重试。
   再运行 `EasonPilot/.venv/bin/python 找岗位/find_jobs.py --list`，看哪类偏少。EasonPilot 的列表只收美国实习；要全职、其他学期或其他国家时，主要靠第 3 步，并把 `只要美国` 改成合适的值。
3. **上网搜。** 每个分类至少搜两次 WebSearch：
   - 用 `allowed_domains` 限定招聘系统：greenhouse.io、lever.co、ashbyhq.com、smartrecruiters.com、myworkdayjobs.com、icims.com；
   - 再不限域名搜一次，找只在自己官网招人的公司（银行、资管、保险常见）。

   符合岗位要求的加进 `网上找到的.json`：`{"company", "title", "url"}`。保留已有的条目，网址去掉 `/apply` 和跟踪参数。
   **先从会担保的公司找**：运行 `EasonPilot/.venv/bin/python 找岗位/sponsor.py hunt --n 400`（约半分钟）。它读 Greenhouse、Ashby、Lever 的公开接口，找到的直接写进 `网上找到的.json`。它最后列出的“没有公开接口”的公司（多为 Workday 或自家官网），每次挑前面还没搜过的 10 家左右，用 WebSearch 搜 `<公司> Summer 2027 intern data / finance / business analyst`，只收官网或它招聘系统的链接。
   查单个公司：`sponsor.py company "公司名"`。名字对不上但确认是同一家的，写进 `雇主别名.json`；拿不准就不写。
4. **核对并写进总表。** 运行 `EasonPilot/.venv/bin/python 找岗位/find_jobs.py`。它逐个打开、去掉已关闭的、去重、读 JD，只加总表里没有的，并复查旧岗位关了没有。另一个会话正在用 EasonPilot 筛选时加 `--workday 0`，免得一起被 Workday 限流。
5. **读网上搜到的 JD。** 总表（`岗位总表.csv`）里来自网上、“要求未核对”的岗位，读 JD，对照 `EasonPilot/config/profile.yaml` 的学历和毕业时间，在 `网上找到的.json` 对应条目加上：
   - `stage`：`eligible` 可投 / `unsure` 需确认 / `skip` 不合适；
   - `note`：一句中文理由，写明 JD 里的要求。身份、签证类要求只照录，不替用户判断。
6. **补官网。** 脚本最后会列出还没有官网的公司。查到后写进 `公司官网.json`，打开确认标题是这家公司。拿不准就留空，不要猜。
7. 运行 `EasonPilot/.venv/bin/python 找岗位/find_jobs.py --sites`，把第 5、6 步写的更新到总表。然后运行 `EasonPilot/.venv/bin/python 找岗位/tag.py`，交给配简历 agent 写建议。用户在场就打开网页版总表（预览名“岗位总表”）。

## 汇报

说清楚：每类新加几个、去掉几个已关闭的、几个没读到 JD 以及原因、哪几个最值得先看和理由（截止日期近的排前面）。匹配分只供参考，不要用它替用户决定投不投。
