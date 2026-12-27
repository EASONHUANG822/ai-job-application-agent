# EasonPilot · AI 求职与网申助手

**AI 填申请，另一个 AI 有权否决，规则由我定。**

[English](README.md) · [试用提示词](#五份简历怎么选) · [我的角色](#谁做了什么) · [系统架构](#怎么运作) · [结果](#结果) · [运行演示](#运行演示)

每次网申，上传完简历，我还得把同一段经历再填一遍。五个方向同时求职时，我更担心一个问题。**最后以我的名义发出去的，究竟是不是我选的简历、我审过的答案？**

我在 [AutoApply](https://github.com/Maxwell-LuoJY/AutoApply) 的基础上搭建了 EasonPilot。我定筛选标准，把填表和复核分开，再决定什么情况必须停下来等我判断。[我和 AI 编程助手如何分工](#谁做了什么)

## 运行实录

**48 秒** · [普通话](docs/videos/easonpilot-zh.mp4) · [English](docs/videos/easonpilot-en.mp4) · AI 配音 · OpenAI Cedar

[![点击播放 48 秒演示](docs/videos/cover-zh.jpg)](docs/videos/easonpilot-zh.mp4)

<details>
<summary>查看中文文字稿</summary>

**00:00**  我用 Orca 做了一个求职助手，叫 EasonPilot。绿点亮起，表示任务正在进行。这里还能查看投递记录。

**00:09**  先看看 Greenhouse 的申请表。它会先读一遍下拉菜单，再根据我的个人资料，选好学校、学位和专业。

**00:19**  需要验证邮箱时，它会自动把收到的验证码填进去。申请成功。

**00:26**  到了 Workday，它可以注册新账号，也可以直接登录。表格变了，联系方式也不用再填一遍。这次，它上传的是我的数据科学版简历。接下来，是这个岗位的专属问题。

**00:42**  申请已提交。把填表的时间省下来，留给面试。

</details>

## 五份简历怎么选

我的五份简历分别面向商业分析与咨询、数据科学、数据工程、量化金融、投资银行与研究。

拿一个虚构的 **Data Analyst Intern** 岗位举例。只看标题，规则会推荐商业分析版简历。读完职责就能发现，这份工作要搭建 SQL 数据管道、安排每日数据加载、排查缺失记录，和**数据工程**更匹配。

![岗位名称指向商业分析，职责指向数据工程。附件误选数据科学版时拦截，专业要求有歧义时交回本人。](docs/images/workflow-zh.png)

| 要做的判断 | 离线演示中的结果 |
| --- | --- |
| 五份简历里哪份最合适？ | 根据岗位职责，建议从商业分析版换成数据工程版。我可以改选。 |
| 表单里实际附了什么？ | 附上 `DS.pdf` 触发 `BLOCK`。换成 `DE.pdf` 只表示文件名匹配。简历标记了 `reviewed: false`，仍会触发 `HOLD FOR OWNER`。 |
| “计算机科学或相关专业”包括商业分析吗？ | 原文没有说清楚。系统标记 `NEEDS REVIEW`，留给我判断。 |

视频展示了真实浏览器操作。你可以先在聊天中体验决策过程，或[运行演示](#运行演示)，用虚构岗位和预设的模型回复验证项目代码。

<details>
<summary><strong>复制提示词，自己试一次</strong> · 无需安装，也无需仓库权限</summary>

在关闭工具的普通聊天中粘贴下面的内容。全程使用虚构资料。这一步体验决策过程，想验证真实代码可以直接[运行演示](#运行演示)。

```text
请复核下面这份虚构的实习申请。只使用本段文字。
不要调用工具、打开链接、索取个人信息或提交任何内容。

岗位名称：Data Analyst Intern
岗位职责：搭建 SQL 数据管道，安排每日数据加载，排查缺失记录。
专业要求：计算机科学或相关专业。
申请人：商业分析专业学生。
五份简历：BA 商业分析与咨询、DS 数据科学、DE 数据工程、
QF 量化金融、IR 投资银行与研究。
草稿附件为 DS.pdf，申请人尚未确认任何一份 PDF。

1. 先说明只看职位名可能选哪份，再按职责推荐一份，引用两处原文说明原因。
2. 核对推荐方向和附件文件名。若不匹配，输出 BLOCK 和预期文件名。
   不要根据文件名推断 PDF 里的内容。
3. 假设已换对文件名，说明还需本人确认什么。
4. 引用有歧义的专业要求，提出一个需要申请人核实的问题。
   用 NEEDS REVIEW 结束，不要替申请人断定是否合格。
```

**对照思路。** 只看 Analyst 容易选 BA，每日加载和缺失记录排查更支持 DE。把 `DS.pdf` 换成 `DE.pdf` 只解决了文件名问题。本人还要核对文件内容，并确认“相关专业”的范围。

</details>

## 谁做了什么

| 分工 | 具体内容 |
| --- | --- |
| **我做的决策** | 定义哪些条件足以排除岗位，将注册、填表和质检分给不同角色，设定卡住五分钟就暂停的规则，决定哪些问题必须交回给我。 |
| **我和 AI 编程助手一起扩展的功能** | 岗位看板与状态管理、原文核对、独立复核及否决记录、已审答案复用、签署条款检查、跨任务共用的暂停机制、分步计时，以及另外 15 种招聘系统的支持。 |
| **AI 编程助手** | 以 Claude Code 为主的 AI 编程助手编写了大部分代码和测试。原文核对和已审答案复用等做法由 AI 提出，我评估后决定采用。 |
| **开源基础** | Maxwell Luo 的 [AutoApply](https://github.com/Maxwell-LuoJY/AutoApply)（MIT）提供公开实习列表、岗位筛选、Greenhouse / Lever / Ashby / Workday 的基础填表能力、逐项核对、提交前标记和并行处理。 |

## 三条规矩

**一、模型排除岗位要给原文。** 模型认为我不符合硬性条件时，[筛选程序](找岗位/gate.py)会在标题或正文里查找它引用的句子。找不到，这条理由就不能作为模型排除岗位的依据。找得到，也还要看模型有没有理解错。

**二、复核即将发出去的内容。** 在我的[岗位看板流程](找岗位/apply_jobs.py)里，[独立复核模型](找岗位/final_check.py)可以拦截提交，普通提醒则允许继续。复核期间表单发生变化，[引擎](EasonPilot/src/jobagent/apply/runner.py)就重新核对更新后的内容。单独运行引擎时，第二个复核器可选。

**三、个人事实由我提供。** 身份、签证和法律声明由我确认。如果表单问到我没有提供的个人信息，我要求系统停下来问我。[答案选择逻辑](EasonPilot/src/jobagent/apply/answers.py)

## 怎么运作

Python 和 Playwright 操作浏览器。岗位看板和填表引擎分别维护自己的 SQLite 数据库。

![岗位总表负责收集岗位、核对条件、排队领取。填表引擎负责准备表单、复核草稿、记录结果。两边各有自己的 SQLite 数据库。](docs/images/architecture-zh.png)

| 环节 | 如何检查 |
| --- | --- |
| 找岗位与初筛 | 保留原始链接和招聘全文，回到原文核对筛选依据。 |
| 选简历 | 依据[岗位职责或标题规则](EasonPilot/src/jobagent/resume_match.py)选择，允许人工指定。 |
| 填表与复核 | 记录每个答案的来源。在看板流程中，规则检查和独立模型可以同时核对同一份表单。 |
| 提交与跟进 | 试填在提交前停止。正式投递在点击前留标记，点击后查找确认页，再用邮件与投递记录交叉核对。 |

### 分工

![本人做最终决定。CEO 把活分给情报、注册、填表、提速、质检、投递和秘书。督办和书记员追踪卡点，导师和研究员复盘问题。](docs/images/team-zh.png)

图里画的是分工。有的角色是 AI 智能体，有的是程序，最终决定由我做。

| 角色 | 工作方式 |
| --- | --- |
| CEO、导师、研究员 | 我在 Claude Code 对话中协调任务。导师分析卡住的案例，研究员查阅开源代码，后两者都设有步数上限。 |
| 注册、填表、提速、质检 | 编程助手按任务修改程序。质检独立检查，不直接改代码。 |
| 情报、投递、秘书、督办 | 程序遇到具体问题时调用模型。督办于 12 月 24 日暂停。 |
| 书记员 | 通过程序计时，无需调用模型。 |

## 结果

**最终检查拦下了 166 份申请。** 截至统计期末，其中 56 份在修正后投出，另外 110 份尚未提交。

| 本机运行记录 | 2026 年 12 月 22 日至 27 日 · 一个人，一台 Mac |
| --- | ---: |
| 核对过硬性条件的岗位 | 5,084 |
| 被排除的岗位中，引用的句子能在招聘信息里找到 | 2,053 / 2,053 |
| 拿不准、留给我复核的岗位 | 351 |

**如何理解这些数字。** 引用覆盖率衡量的是能否找到对应原文。筛选判断是否正确、简历选得是否合适、复核误拦了多少，以及面试转化率，都还需要单独评估。

<details>
<summary>初步耗时与确认页数据</summary>

按本机汇总，96% 的提交显示了确认页，单份申请用时中位数为 93 秒。具体提交总数、重试的计数方式和计时起止点尚未注明。确认页仅反映浏览器中显示的提交结果。

</details>

## 三次失败怎么改变了设计

**重跑让否决失效。** 一份申请连续被拦下两次，第三次检查漏掉了资格问题，申请就发出去了。如今[否决记录](找岗位/board.py)会暂停自动重试，直到有人记下修复方式，或由我明确将岗位重新加入队列。[测试](找岗位/test_together.py)

**审过的答案又被改写。** 从试填切换到正式投递时，模型重新生成了开放题的答案，复核时新文本被拦下。现在，[引擎会沿用同一岗位已审过的答案](EasonPilot/src/jobagent/apply/reuse.py)，输入变化时只重做受影响的题目。[测试](EasonPilot/tests/test_reuse.py)

**姓名栏也可能是签名。** 有一版条款识别逻辑在 55 个已知样本上全部通过，换成 49 个新样本却漏掉了 34 个。我决定不采用这次改动。[现有检查](找岗位/final_check.py)会在整页查找有约束力的条款，必要时停下来等我确认。[测试](EasonPilot/tests/test_binding_text.py)

## 运行演示

**想运行真实代码，从这里开始。** [演示程序](examples/review.py)用虚构岗位和固定的模型回复调用项目中的简历选择和复核函数。无需 API 密钥、真实简历、浏览器、邮箱或 Orca，也不会提交申请。

### 第一步　下载一份干净的副本

在 macOS 或 Linux 终端使用 Git、[uv](https://docs.astral.sh/uv/) 和 Python 3.11 以上版本。Windows 用户可尝试 WSL。请用 Bash 或 Zsh，从空目录开始。首次安装可能需要联网下载 Python 和依赖，克隆仓库需要读取权限。

```bash
git clone --depth 1 --sparse https://github.com/EASONHUANG822/ai-job-application-agent.git easonpilot-demo &&
cd easonpilot-demo &&
git sparse-checkout set EasonPilot/src examples 找岗位 &&
uv sync --project EasonPilot --locked &&
uv run --project EasonPilot --locked --offline examples/review.py
```

这组命令只取演示需要的目录，跳过作者自用的顶层自动化技能。后面的命令都从仓库根目录运行。`--offline` 让 uv 使用已缓存的依赖。演示程序本身不会调用在线模型或访问招聘网站。

### 第二步　对照运行结果

| 输出 | 说明 |
| --- | --- |
| `BA` → `DE` | 标题规则指向商业分析，按岗位职责预设的模型回复推荐数据工程。 |
| `BLOCK` → `FILENAME MATCH` | 两个独立的附件样例。程序只核对去掉扩展名的文件名，不读取 PDF 正文。 |
| `HOLD FOR OWNER` | 简历明确标记为 `reviewed: false` 时，流程暂停并等待本人确认。 |
| `NEEDS REVIEW` | 另一个资格核对样例中，专业要求有歧义，留给申请人判断。 |

最后一行应为 **“Replay complete. No application created or submitted.”**，表示没有创建或提交申请。在同一目录还可以运行[七项演示测试](examples/test_review.py)。

```bash
uv run --project EasonPilot --locked --offline python -m unittest discover -s examples -p test_review.py
```

<details>
<summary><strong>想用 Codex 或其他编程助手？</strong> 首次安装完成后复制这段提示词</summary>

```text
只在刚刚下载的 easonpilot-demo 副本中工作。确认 examples/review.py、
EasonPilot/uv.lock 和已安装的虚拟环境都存在。缺少任何一项就停下。
仅从仓库根目录依次执行以下两条命令。
uv run --project EasonPilot --locked --offline examples/review.py
uv run --project EasonPilot --locked --offline python -m unittest discover -s examples -p test_review.py

报告实际运行的测试数、两次简历选择、附件核对结果和留给本人判断的问题。
说明固定模型回复无法证明什么。不要加载自动投递技能、修改文件、读取
私人配置、启动浏览器、访问邮箱、运行 jobagent 或提交申请。失败即停止。
```

</details>

<details>
<summary><strong>可选进阶</strong> · 配置你自己的填表引擎</summary>

跑通演示后，仅在自己的新副本中操作。下面两条命令会补充示例配置，复制模板到当前引擎目录，无需启动投递流程。

```bash
git sparse-checkout add EasonPilot/config &&
JOBAGENT_HOME="$PWD/EasonPilot" uv run --project EasonPilot --locked --offline jobagent init
```

1. 编辑 `EasonPilot/config/profile.yaml`，把示例资料换成自己的资料。文件放在 `EasonPilot/materials/`。逐份简历设为 `reviewed: false`，核对完再放行。省略这个字段不会触发暂停。
2. 在引擎目录下检查 `config/answers.yaml`，身份、资格和授权问题由本人确认。在 `config/settings.yaml` 的 `applying` 下保留 `mode: dry_run` 和 `accounts_in_dry_run: false`。密钥只放在本机 `.env`。不要把凭据和配置原文发到聊天或公开问题区。
3. 回到仓库根目录，用 `JOBAGENT_HOME="$PWD/EasonPilot" uv run --project EasonPilot --locked --offline jobagent check` 检查缺项。尚未替换模板时检查会提示缺项并以失败状态退出。检查结果可能含个人信息，请留在本机。只想验证配置时，到这里就停。

**接入真实网站前请注意**　浏览器试填也可能向雇主发送资料并留下草稿。`daily` 命令默认会真实提交。作者给自己的注册、邮箱和投递授权对你无效。完整看板还需要自行准备私有队列计划。视频里的环境已单独配置。

</details>

**常见问题**　GitHub 显示 404 时，请确认登录账号有仓库权限。若 uv 提示缺少包，联网重跑 `uv sync --project EasonPilot --locked`。若出现 `No module named fcntl`，请改用 macOS、Linux 或 WSL。

## 支持的招聘系统

| 状态 | 系统 |
| --- | --- |
| 已看到提交确认页 | Ashby、Avature、Breezy、Greenhouse、Oracle Recruiting、Paycor、SuccessFactors、Workday，以及通过通用填表流程完成的 BambooHR、JazzHR、Paylocity |
| 已实现，尚未确认提交成功 | ADP、ApplicantPro、ClearCompany、Dayforce、Lever、Pinpoint、Teamtailor、TikTok、Workable |
| 只到登录 | Taleo、UKG |

## 局限和负责任使用

- 正式模式可以提交真实申请。建议先看离线演示，再试填并逐项核对。单独使用引擎时，第二个复核器可选。
- 人机验证留给本人处理。网站拒绝访问时，各个任务都会暂停访问该网站。请遵守各网站的条款，仅用于本人求职。
- 同一岗位出现在不同网址时可能被当成多个岗位。已有 4 个岗位重复投递。更严格的匹配规则只在数据副本上试过。
- 目前在一台 Mac 上运行，尚未在 Windows 上测试。模型和检查程序都可能漏掉问题。

**数据流向。** 招聘信息、表单问题、个人资料、简历文字和相关求职邮件可能发给配置的模型服务商。雇主会收到填入或上传到其网站的内容。投递数据库保留在本机。

## 文件夹

| 目录 | 内容 |
| --- | --- |
| [`EasonPilot/`](EasonPilot/) | 填表引擎和[配置示例](EasonPilot/config/)。[引擎说明](EasonPilot/README.zh-CN.md)里的数据来自 12 月 21 日的早期试填，时间早于上方的运行结果。 |
| [`找岗位/`](找岗位/) | 岗位看板、筛选、队列、复核、收件箱及跟进。界面使用中文。 |
| [`examples/`](examples/) · [`docs/images/`](docs/images/) | 离线演示、测试和图示。 |

**仓库和本地环境的区别。** [单向同步程序](tools/sync.py)只复制选定的代码。本机引擎目录叫 `AutoApply/`，仓库里改名为 `EasonPilot/`。个人配置、凭据、简历、数据库和投递记录不在同步范围。完整运行还需自行配置本机路径、个人资料和队列计划（`找岗位/总管计划.yaml`）。仓库里的启动配置含本机专用路径，建议先运行上面的离线演示。

## 测试

完整副本中的填表引擎包含 1,471 项测试。按上面的步骤只下载了部分目录时，先用 `git sparse-checkout add EasonPilot/tests EasonPilot/config` 补齐测试和示例配置。岗位看板的测试另需本机的私有配置。以下命令分别运行引擎测试和离线演示测试。

```bash
uv run --project EasonPilot --locked --extra dev pytest EasonPilot/tests
uv run --project EasonPilot --locked python -m unittest discover -s examples
```

## 接下来

- 准备使用虚构数据、在提交前停止的公开版。
- 识别挂在不同网址上的同一个岗位。
- 人工标注 100 个岗位来评估简历选择，再复查 50 次否决来估计误拦率。

## 许可证

MIT。[LICENSE](LICENSE) 里保留了 [AutoApply](https://github.com/Maxwell-LuoJY/AutoApply) 原作者的声明。公司名单来自 [ats-scrapers](https://github.com/kalil0321/ats-scrapers)（MIT）。岗位来自 Simplify、SpeedyApply、CoAwp、Notify 的公开列表，以及各公司自己的招聘页。

<details>
<summary>本机维护（给自己看）</summary>

- 改代码只在 `~/job-agent` 改。[同步程序](tools/sync.py)每两分钟检查一次，把选中的文件单向抄到 `~/EasonPilot`，再推到这里。`EasonPilot/`、`找岗位/`、`.claude/`、`voice/` 里的文件不要直接在 GitHub 上改，会被盖掉或删掉。
- 改这一页、图和演示，在 `~/EasonPilot` 改，提交后推送。不要在 GitHub 网页上点合并，否则下一次自动同步推不上来。
- 文件里出现本人的邮箱、电话、街道、全名、领英、密码或密钥时，那个文件不上传，电脑会弹通知。它不拦公司名和说过的原话。

```bash
tail ~/EasonPilot/.git/sync.log                                                       # 最近推了什么
launchctl bootout gui/$(id -u)/com.easonpilot.sync                                    # 停
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.easonpilot.sync.plist     # 接着
```

</details>
