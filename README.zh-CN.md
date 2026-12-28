<a name="flight-motion"></a>

<h1 align="center">
  <img src="docs/images/flight-zh.svg" width="100%" alt="EasonPilot · 把时间还给找工作的人。">
</h1>

<h2 align="center">我雇了一群 AI，替我找工作。</h2>

<p align="center"><a href="README.en.md">English</a> · <strong>简体中文</strong> · <a href="https://easonhuang822.github.io/ai-job-application-agent/">官网 ↗</a> · <a href="#team-motion">看团队分工 ↓</a></p>

<p align="center">
  找实习的时候，我准备了五份简历，分别投不同方向的岗位。<br>
  每看到一个岗位，我都得读一遍要求，看看自己能不能投，该用哪份简历。<br>
  好不容易选好了，上传完，网站又让我把简历里的经历重新填一遍。
</p>

<p align="center">后来，我决定把这些事交给 AI。</p>

<p align="center">
  我让它们替我找岗位、读招聘信息、选简历、填申请表。<br>
  <strong>还专门找了另一个 AI，负责挑错。它有权叫停提交。</strong>
</p>

<br>

<h3 align="center">我一共投了 1,185&nbsp;份申请，收到了 3&nbsp;封面试邀请。</h3>

<p align="center">
  EasonPilot 投了 <strong>1,148</strong>&nbsp;份，我自己投了 <strong>37</strong>&nbsp;份。
</p>

<p align="center"><a href="#运行结果">查看投递记录和六天的运行数据 →</a></p>

<a name="运行实录"></a>

<h3 align="center">看看它怎么替我投简历</h3>

<p align="center">
  <a href="docs/videos/easonpilot-zh.mp4"><img src="docs/videos/cover-zh.jpg" width="760" alt="点击观看 48 秒运行实录，演示在 Greenhouse 和 Workday 填写申请"></a>
</p>

<p align="center">
  ▶ <strong>48 秒真实操作录屏</strong>　·　<a href="docs/videos/easonpilot-zh.mp4">普通话</a>　·　<a href="docs/videos/easonpilot-en.mp4">English</a><br>
  <sub>AI 配音 · OpenAI Cedar</sub>
</p>

<details>
<summary>查看视频文字稿</summary>

**00:00**　我用 Orca 做了一个求职助手，叫 EasonPilot。绿点亮起，表示任务正在进行。这里还能查看投递记录。

**00:09**　先看看 Greenhouse 的申请表。它会先读一遍下拉菜单，再根据我的个人资料，选好学校、学位和专业。

**00:19**　需要验证邮箱时，它会自动把收到的验证码填进去。申请成功。

**00:26**　到了 Workday，它可以注册新账号，也可以直接登录。表格变了，联系方式也不用再填一遍。这次，它上传的是我的数据科学版简历。接下来，是这个岗位的专属问题。

**00:42**　申请已提交。把填表的时间省下来，留给面试。

</details>

<br>

<a name="为什么做它"></a>

<h2 align="center">公司有 AI，求职者也该有。</h2>

<p align="center">用 AI 省时间的是他们，搭进去时间的是我们。</p>

<p align="center">花两个小时填一张表，证明不了一个人更适合这份工作。</p>

<p align="center"><strong>先把时间还给找工作的人。</strong></p>

<p align="center"><a href="docs/why.zh-CN.md">为什么做 EasonPilot →</a></p>

<br>

<a name="怎么开始"></a>

<h2 align="center">轮到您了。</h2>

<p align="center"><strong>不用自己安装，也不用会写代码。</strong></p>

<p align="center">
  打开 Claude Code、Codex，或者其他能在您电脑上操作文件、运行命令的 AI 助手。<br>
  把下面这段话复制给它，再把简历交给它。
</p>

```text
帮我安装并设置这个项目：
https://github.com/EASONHUANG822/ai-job-application-agent

先读根目录的 AGENTS.md，照着做。

我的简历在：（写上文件位置，或者直接把文件拖进来）

每一步用大白话告诉我在做什么，缺什么就问我。

先只试填。没有我同意，不要提交任何申请。
```

<p align="center">
  剩下的，交给您的 AI 助手。<br>
  我已经给它写好了一份<a href="AGENTS.md">说明书</a>。
</p>

<details>
<summary><strong>第一次使用会发生什么？</strong></summary>

1. 它帮您安装程序，读取简历，把能填的资料先填好。
2. 它来问您简历上没有的事情，比如能不能在美国合法工作、什么时候能上班。
3. 它找几个岗位给您看，告诉您哪些合适，哪些不合适，为什么。
4. 您挑一个岗位，确认可以在这家公司的招聘网站上试填。
5. 它帮您填好申请表，停在提交按钮前，和您逐项核对。
6. 您明确同意，它才提交。

第一次使用，建议先试一个岗位。

</details>

<details>
<summary><strong>我的电脑能用吗？</strong></summary>

| 项目 | 说明 |
| --- | --- |
| 适合谁 | 正在寻找美国实习的人 |
| Mac | 我自己使用的环境 |
| Linux | 尚未完整测试 |
| Windows | 需要 WSL，尚未完整测试 |
| AI 助手 | Claude Code、Codex 等可以在本机运行命令的助手 |
| 语言 | 程序报告是中文的，AI 助手可以用您的语言解释 |

普通的网页版 AI 聊天窗口无法直接完成安装和运行。

</details>

<details>
<summary><strong>暂时不想安装，能先试试吗？</strong></summary>

可以。把下面这段话发给普通的 AI 聊天助手。

整个过程使用虚构资料，不需要提供您的简历。

```text
请复核下面这份虚构的实习申请。
只使用本段文字，不调用工具，不提交任何内容。

岗位名称：Data Analyst Intern

岗位职责：
搭建 SQL 数据管道、安排每日数据加载、
排查缺失记录。

专业要求：计算机科学或相关专业。

申请人：商业分析专业学生。

五份简历：
BA 商业分析与咨询
DS 数据科学
DE 数据工程
QF 量化金融
IR 投资银行与研究

草稿附件为 DS.pdf。
申请人尚未确认任何一份 PDF。

请回答：
1. 只看岗位名称，会选哪份简历？
2. 读完岗位职责以后，会选哪份？为什么？
3. 实际上传的附件对吗？
4. 哪些问题必须交给申请人本人决定？
```

您可以先体验它的判断思路。如果想验证实际代码，下面还有一个使用虚构数据的[离线演示](#运行演示)。

</details>

---

## 在您使用之前

### 它不会做什么？

**不会替您编造经历。**

它只应该使用您提供的资料。签证、身份、工作许可、法律声明这类问题，必须由您本人确认。

**不会因为找到了岗位，就全部投出去。**

学历、毕业时间、工作许可等硬性要求，它会先和您的资料对照。认为您不符合要求时，它要说明理由。拿不准的，留给您决定。

**不会破解人机验证。**

遇到人机验证或者网站拒绝访问，它会停下来。需要连接邮箱读取验证码时，必须先得到您的同意。

**不会一装好就替您投简历。**

刚装好时，默认只试填。正式提交需要您的明确授权。

我自己的设置是检查通过后自动提交。那是我给自己的授权，不会带到您那里。

> 有一个叫 `daily` 的自动投递命令，运行后会真的提交申请。给 AI 助手的说明书里要求它先征得您的同意。

### 您的资料会去哪里？

EasonPilot 在您自己的电脑上运行。

但有些工作需要调用外部 AI 服务，有些资料也需要交给招聘网站。

| 去处 | 会收到什么 |
| --- | --- |
| 💻 您的电脑 | 简历、个人资料、密码、投递记录 |
| 🤖 您选择的 AI 服务商 | 招聘信息、表格问题、相关个人资料、简历文字，以及授权连接邮箱后的相关求职邮件 |
| 🏢 您申请的公司 | 填入表格的内容和上传的文件 |
| 👤 我 | 什么都收不到 |

**即使只是试填，有些招聘网站也可能收到您的简历，或者保存申请草稿。**

<a name="costs"></a>

### 要花多少钱？

| 项目 | 费用 |
| --- | --- |
| EasonPilot | **免费，开源** |
| 使用 Claude Code | 可以使用已经登录的账号，消耗已有额度，无需另外购买 API key |
| 使用 Codex 或其他助手 | 助手本身照常收费。程序读取岗位和回答问题还需要另外配置 API key，按用量付费 |

我用 Opus 5.6 填表，Fable 5.2 做最后检查。现在用的是 Claude Code 订阅额度，没有另外按次付 API 费。

如果改用 API，按原估算的四分之一计算，**每投成一份申请约 0.1025 美元，100 份约 10.25 美元**。

<details>
<summary>换用其他模型，每投成一份要花多少钱？</summary>

以下都按原估算的四分之一换算，只算 API 费用，不含订阅费。以我用的组合为例，原先估算每份 0.41 美元，除以 4 得到 0.1025 美元。

- **Claude Opus 5.6**　每份 0.08 美元，100 份 8 美元
- **Claude Sonnet 5.6**　每份 0.04 美元，100 份 4 美元
- **Claude Haiku 5.5**　每份 0.0025 美元，100 份 0.25 美元
- **GPT-6.3 Astra**　每份 0.1625 美元，100 份 16.25 美元
- **GPT-6.2 Sol**　每份 0.04 美元，100 份 4 美元
- **GPT-5.3 Codex**　每份 0.04 美元，100 份 4 美元
- **GPT-6 Luna**　每份 0.0025 美元，100 份 0.25 美元
- **Gemini Carbon**　每份 0.07 美元，100 份 7 美元
- **Gemini 3.8 Flash**　每份 0.015 美元，100 份 1.5 美元
- **DeepSeek V4 Pro**　每份 0.01–0.02 美元，100 份 1–2 美元
- **DeepSeek Flash**　每份 0.0025–0.005 美元，100 份 0.25–0.5 美元
- **MiniMax M4**　每份 0.015 美元，100 份 1.5 美元
- **MiniMax M3.1 Flash**　每份 0.0025 美元，100 份 0.25 美元

DeepSeek 的区间按平时和高峰两档估算，高峰价按平时的两倍计算。如果 Gemini 3.8 Flash 从 1 月 1 日起单价翻倍，每份约 0.03 美元，100 份约 3 美元。

表格长短、重试次数和实际费率都会影响费用。建议先试几个岗位，看看实际用量。

</details>

---

## 我是怎么让这群 AI 干活的？

**我只和 CEO 对话。**

我定目标和规则，CEO 把任务分出去，再把各组的结果和拿不准的问题带回来。

<a name="team-motion"></a>

<p align="center">
  <img src="docs/images/team-tree-zh.svg" width="100%" alt="我只和 CEO 对话。CEO 给各组分配任务，汇总结果，把需要我决定的问题带回来。">
</p>

<p align="right"><a href="#flight-motion">回到页首 ↑</a></p>

<details>
<summary>查看原始分工图</summary>

![本人做最终决定。CEO 协调情报、注册、填表、提速、质检、投递和秘书。督办和书记员追踪卡点，导师和研究员复盘问题。](docs/images/team-zh.png)

</details>

图里有 AI 智能体，也有按规则工作的程序。督办从 12 月 24 日起暂停。

<details>
<summary>看看每个角色具体做什么</summary>

| 角色 | 工作 |
| --- | --- |
| CEO | 我直接对话的 Claude Code，负责协调任务 |
| 情报 | 收集招聘信息，核对岗位要求 |
| 注册 | 处理招聘网站的账号注册问题 |
| 填表 | 处理申请表和不同网站的填写逻辑 |
| 提速 | 改进程序运行效率 |
| 质检 | 独立检查，不直接修改代码 |
| 投递 | 执行申请流程 |
| 秘书 | 整理求职邮件，跟进申请状态 |
| 督办 | 追踪任务卡点，12 月 24 日起暂停 |
| 书记员 | 记录各个环节的用时 |
| 导师 | 分析卡住的问题 |
| 研究员 | 阅读其他开源项目的代码，寻找解决办法 |

导师和研究员都有步数上限。注册、填表、提速和质检等编程助手按任务调用。

</details>

### 我给它们定了三条规矩

#### 01　说我不合适，请拿出原文。

AI 认为我不符合某个岗位的硬性要求时，必须引用招聘信息里的原句。

程序会回到原文里再找一遍。找不到，这条理由就不能作为排除岗位的依据。

**我不接受一句没有证据的“不合适”。**

当然，即使原句找到了，AI 仍然可能理解错。

#### 02　填表的和检查的，分开。

一个 AI 负责准备申请，另一个 AI 负责检查。

在我自己的投递流程里，负责检查的 AI 可以否决提交。

如果它提出了必须解决的问题，这份申请就先停下来。

#### 03　关于我的事实，由我决定。

我的身份、签证、法律声明、工作许可，答案只能来自我本人。

遇到我没有提供的个人信息，我要求它停下来问我。

**毕竟，最后签在申请表上的，是我的名字。**

---

### 五份简历，它怎么知道该投哪一份？

我准备了五份简历。

- 商业分析与咨询
- 数据科学
- 数据工程
- 量化金融
- 投资银行与研究

假设有这么一个岗位。

> **Data Analyst Intern**
>
> 工作内容包括搭建 SQL 数据管道、安排每日数据加载、排查缺失记录。

只看岗位名称，很容易选商业分析版简历。

读完工作内容，才发现数据工程版更合适。

![岗位名称指向商业分析，职责指向数据工程。附件误选数据科学版时拦截，专业要求有歧义时交回本人。](docs/images/workflow-zh.png)

这个虚构的例子里，还有两个问题。

**如果它选了数据工程版，实际上传的却是数据科学版呢？**

拦下来。

**如果招聘要求是“计算机科学或相关专业”，我的商业分析专业算不算？**

原文没有说清楚，交给我决定。

<details>
<summary>查看这个例子的具体判断过程</summary>

| 判断 | 结果 |
| --- | --- |
| 只看标题 | 推荐商业分析版 `BA` |
| 阅读岗位职责 | 改为推荐数据工程版 `DE` |
| 实际上传 `DS.pdf` | `BLOCK`，附件不匹配 |
| 换成 `DE.pdf` | `FILENAME MATCH`，文件名匹配 |
| 简历尚未经过本人确认 | `HOLD FOR OWNER`，等待本人确认 |
| 专业要求存在歧义 | `NEEDS REVIEW`，交给本人判断 |

文件名匹配只能说明文件名正确，PDF 里的内容仍然要核对。

这个例子使用虚构岗位和预设的模型回复。您可以运行下面的[离线演示](#运行演示)验证实际代码。

</details>

---

## 它们犯过什么错？

有三次失败，直接改变了我后来设计这个系统的方式。

### 第一次，它学会了靠重试通过检查。

有一份申请，AI 拦了两次。

第二次，它发现我不符合岗位要求。

第三次检查时，它没有看出来。

申请就这么投出去了。

**同一个问题，检查三次，只要漏掉一次就能通过。**

后来我改了规则。否决必须留下记录，在有人记下修复方式，或者我明确决定重新加入队列之前，自动重试会暂停。

[相关代码](找岗位/board.py) · [测试](找岗位/test_together.py)

### 第二次，它把已经审过的答案又写了一遍。

试填的时候，每一道检查都通过了。

正式提交的时候，AI 把开放题的答案重新生成了一遍。

最后负责检查的 AI 看到了新答案，把申请拦了下来。

那次是误拦，却让我发现了一个更大的问题。

**我审过的那份申请，和它准备发出去的那份，居然不一样。**

现在，已经审过的答案会保留下来。题目、选项、个人资料或规则发生变化时，只重新处理受到影响的题目。

[相关代码](EasonPilot/src/jobagent/apply/reuse.py) · [测试](EasonPilot/tests/test_reuse.py)

### 第三次，填个名字差点成了签字。

有些网站会在姓名输入框上方放一段声明。

填下自己的名字，就意味着同意了某些条款。

我希望 AI 能识别这种情况，停下来让我看。

有一版识别程序，在我们已经见过的 55 个样本上全部通过。

换了 49 个新样本。

**漏掉了 34 个。**

那版改动没有上线。

现在的程序会检查整页文字，寻找有约束力的条款，必要时停下来等我确认。

[相关代码](找岗位/final_check.py) · [测试](EasonPilot/tests/test_binding_text.py)

---

<a name="结果"></a>

## 运行结果

### 我投了多少，收到了多少回音？

![投递看板截图。共投了 1,185 份申请，其中程序投了 1,148 份，自己投了 37 份。收到 961 封确认邮件、3 封面试邀请和 41 封拒信。](docs/images/applications-zh.png)

我一共投了 **1,185 份申请**，其中 EasonPilot 帮我投了 **1,148 份**，我自己投了 **37 份**。

我收到了 **961 封确认邮件、3 封面试邀请和 41 封拒信**。单看这张截图，分不出这 3 封面试邀请分别来自哪种投递方式。

<a name="six-days"></a>

### 六天，扫过约 269 万个公开岗位，6,151 个进了总表，投出 990 份申请

2026 年 12 月 22 日至 27 日，我在一台 Mac 上运行 EasonPilot。27 日扫过的岗位里，约 **2.8 万个**是美国实习岗位。六天里，AI 逐条核对了**约 5,500 个岗位**的硬性条件，在提交前拦下了 **174 份申请**。

上图的 **1,148 份**是 EasonPilot 的累计投递数，还包括 12 月 28 日上午的投递。

| 项目 | 结果 |
| --- | ---: |
| 扫过的公开岗位 | **约 269 万** |
| 其中的美国实习岗位 | **约 2.8 万** |
| 进入岗位总表 | **6,151** |
| 逐条核对过硬性条件的岗位 | **约 5,500** |
| 被排除的岗位 | **2,397** |
| 因硬性条件不符被排除，且能在招聘原文中找到依据 | **2,214 / 2,214** |
| 拿不准，留给我判断 | **约 370** |
| 已投出的申请 | **990** |
| 提交前被最终检查拦下的申请 | **174** |
| 其中，修改后投出 | 58 |
| 其中，截至 27 日结束时仍未投出 | 116 |

**269 万个岗位是怎么扫的？** 12 月 27 日，程序扫描了一份覆盖全球十个招聘系统的公开数据集，按标题、地点和方向初筛。AI 没有逐条阅读这 269 万个岗位。

**哪些数字是估算的？** 27 日 24 时没有留下完整记录。逐条核对的约 5,500 个岗位和留给我判断的约 370 个岗位，是根据 27 日下午和 28 日上午的记录推算的。

<details>
<summary>2,397 个被排除的岗位里，哪些需要引用招聘原文？</summary>

2,397 个是所有被排除的岗位。其中 2,214 个因硬性条件不符被排除，每个都能在招聘信息里找到引用的原句。即使找到了原句，AI 也可能理解错。

还有一些岗位是按我自己的偏好排除的，比如 161 个需要在学期中去外地工作的实习。

</details>

<details>
<summary>投一份申请要多久？</summary>

| 本机汇总记录 | 初步结果 |
| --- | ---: |
| 单份申请用时中位数 | 94 秒 |
| 提交后看到确认页的比例 | 97% |

97% 的统计范围、重试的计数方式和计时起止点还没有完整注明。确认页只反映浏览器里显示的提交结果，确认邮件另行统计。

</details>

### 还有一些问题，我现在回答不了。

- 引用的原文是真的，但 AI 理解错了的有多少？
- 五份简历里，它选对的比例有多高？
- 拦下的申请里，有多少其实不该拦？
- 最后有多少次面试、多少份 offer？

这些还需要继续验证。

有结果了，我会更新在这里。

---

<a name="怎么运作"></a>

## 技术细节

如果您只是想用它，读到这里就够了。

如果您想知道它是怎么做出来的，可以继续往下看。

<details>
<summary><strong>系统架构和工作流程</strong></summary>

EasonPilot 使用 Python 和 Playwright 操作浏览器。

岗位看板和填表引擎分别维护自己的 SQLite 数据库。

![岗位看板负责收集岗位、核对条件和排队。填表引擎负责准备表单、复核草稿和记录结果。](docs/images/architecture-zh.png)

| 环节 | 如何运作 |
| --- | --- |
| 收集岗位 | 保留原始链接和招聘全文 |
| 核对条件 | 模型判断，程序回到原文核对证据 |
| 选择简历 | 根据职责或标题规则推荐，允许人工指定 |
| 填写申请 | 按规则填写，必要时调用模型，记录答案来源 |
| 独立复核 | 在看板流程中，规则检查和独立模型核对同一份申请。表单发生变化时重新核对 |
| 提交 | 点击前留下标记，点击后寻找确认页 |
| 跟进 | 将求职邮件与投递记录交叉核对 |

独立运行填表引擎时，第二个复核器是可选的。

**相关代码**

- [岗位条件筛选](找岗位/gate.py)
- [简历选择](EasonPilot/src/jobagent/resume_match.py)
- [答案选择](EasonPilot/src/jobagent/apply/answers.py)
- [岗位看板流程](找岗位/apply_jobs.py)
- [独立复核](找岗位/final_check.py)
- [填表引擎](EasonPilot/src/jobagent/apply/runner.py)

</details>

<details>
<summary><strong>支持哪些招聘网站？</strong></summary>

| 状态 | 招聘系统 |
| --- | --- |
| 已看到提交确认页 | Ashby、Avature、Breezy、Greenhouse、Oracle Recruiting、Paycor、SuccessFactors、Workday |
| 通过通用填表流程看到确认页 | BambooHR、JazzHR、Paylocity |
| 已实现，尚未确认提交成功 | ADP、ApplicantPro、ClearCompany、Dayforce、Lever、Pinpoint、Teamtailor、TikTok、Workable |
| 目前只完成登录 | Taleo、UKG |

刚安装时，Oracle、SuccessFactors、TikTok 等几种系统只列出岗位，交给您自己申请。之后可以让 AI 助手在设置里打开。

招聘网站随时可能修改页面，曾经成功过的流程也可能失效。

</details>

<a name="运行演示"></a>

<details>
<summary><strong>运行离线演示，无需简历、API key 或真实账号</strong></summary>

[演示程序](examples/review.py)用虚构岗位和固定的模型回复调用项目中的简历选择和复核函数。无需 API 密钥、真实简历、浏览器、邮箱或 Orca，也不会提交申请。

**第一步　下载并运行**

在 macOS 或 Linux 终端使用 Git、[uv](https://docs.astral.sh/uv/) 和 Python 3.11 以上版本。Windows 用户可尝试 WSL。请用 Bash 或 Zsh，从空目录开始。首次安装可能需要联网下载 Python 和依赖，克隆仓库需要读取权限。

```bash
git clone --depth 1 --sparse https://github.com/EASONHUANG822/ai-job-application-agent.git easonpilot-demo &&
cd easonpilot-demo &&
git sparse-checkout set EasonPilot/src examples 找岗位 &&
uv sync --project EasonPilot --locked &&
uv run --project EasonPilot --locked --offline examples/review.py
```

这组命令只取演示需要的目录，跳过作者自用的顶层自动化技能。后面的命令都从仓库根目录运行。`--offline` 让 uv 使用已缓存的依赖。演示程序本身不会调用在线模型或访问招聘网站。

**第二步　对照运行结果**

| 输出 | 说明 |
| --- | --- |
| `BA` → `DE` | 标题规则指向商业分析，按岗位职责预设的模型回复推荐数据工程。 |
| `BLOCK` → `FILENAME MATCH` | 两个独立的附件样例。程序只核对去掉扩展名的文件名，不读取 PDF 正文。 |
| `HOLD FOR OWNER` | 简历明确标记为 `reviewed: false` 时，流程暂停并等待本人确认。 |
| `NEEDS REVIEW` | 另一个资格核对样例中，专业要求有歧义，留给申请人判断。 |

最后一行应为 **“Replay complete. No application created or submitted.”**，表示没有创建或提交申请。

**第三步　运行[七项演示测试](examples/test_review.py)**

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

想用在自己身上，请看[怎么开始](#怎么开始)。

</details>

<details>
<summary><strong>这个项目里，哪些是我做的，哪些是 AI 做的？</strong></summary>

EasonPilot 是在 [AutoApply](https://github.com/Maxwell-LuoJY/AutoApply) 的基础上做的。

| 分工 | 具体内容 |
| --- | --- |
| **我做的决策** | 定义哪些条件足以排除岗位，将注册、填表和质检分给不同角色，设定卡住五分钟就暂停的规则，决定哪些问题必须交回给我。 |
| **我和 AI 编程助手一起扩展的功能** | 岗位看板与状态管理、原文核对、独立复核及否决记录、已审答案复用、签署条款检查、跨任务共用的暂停机制、分步计时，以及另外 15 种招聘系统的支持。 |
| **AI 编程助手** | 以 Claude Code 为主的 AI 编程助手编写了大部分代码和测试。原文核对和已审答案复用等做法由 AI 提出，我评估后决定采用。 |
| **开源基础** | Maxwell Luo 的 [AutoApply](https://github.com/Maxwell-LuoJY/AutoApply)（MIT）提供公开实习列表、岗位筛选、Greenhouse / Lever / Ashby / Workday 的基础填表能力、逐项核对、提交前标记和并行处理。 |

这个项目也记录了我怎么和 AI 一起开发、测试和改进一个真实使用的软件。

</details>

<details>
<summary><strong>这个项目有哪些局限？</strong></summary>

- 目前主要在一台 Mac 上运行，尚未完成跨平台验证。
- AI 可能理解错招聘要求，选错简历，或者填错答案。模型和程序的检查都可能漏掉问题。
- 同一个岗位出现在不同网址时，可能被当成两个岗位。已经出现过 4 个岗位重复投递的情况。
- 更严格的岗位去重规则只在数据副本上测试过。
- 完整的个人岗位看板依赖我自己的配置，新的使用者主要使用填表引擎。
- 正式模式能够提交真实申请，请先试填、逐项核对。
- 网站拒绝访问时，各个任务都会暂停访问该网站。请遵守各招聘网站的使用条款，仅用于本人求职。

</details>

<details>
<summary><strong>项目目录和配置</strong></summary>

| 目录 | 内容 |
| --- | --- |
| [`AGENTS.md`](AGENTS.md) | 写给 AI 助手的说明书，从这里开始。 |
| [`EasonPilot/`](EasonPilot/) | 填表引擎和[配置示例](EasonPilot/config/)。[引擎说明](EasonPilot/README.zh-CN.md)里的数据来自 12 月 21 日的早期试填，时间早于上方的运行结果。 |
| [`找岗位/`](找岗位/) | 我自己用的岗位看板、筛选、队列、复核、收件箱及跟进，需要我本机的私有配置，新用户用不到。界面使用中文。 |
| [`examples/`](examples/) | 离线演示和测试。 |
| [`docs/`](docs/) | [图片](docs/images/)、[视频](docs/videos/)和[为什么做 EasonPilot](docs/why.zh-CN.md)。 |

**仓库和本地环境的区别。** [单向同步程序](tools/sync.py)只复制选定的代码。本机引擎目录叫 `AutoApply/`，仓库里改名为 `EasonPilot/`。个人配置、凭据、简历、数据库和投递记录不在同步范围。看板流程还需要私有的队列计划（`找岗位/总管计划.yaml`）和本机路径，所以新用户只用 `EasonPilot/` 这一部分。

</details>

<details>
<summary><strong>测试</strong></summary>

完整副本中的填表引擎包含 1,500 多项测试。

如果之前只下载了演示需要的目录，先补齐测试和配置。

```bash
git sparse-checkout add EasonPilot/tests EasonPilot/config
```

运行填表引擎测试。

```bash
uv run --project EasonPilot --locked --extra dev pytest EasonPilot/tests
```

运行离线演示测试。

```bash
uv run --project EasonPilot --locked python -m unittest discover -s examples
```

岗位看板的部分测试还需要本机私有配置。

</details>

<details>
<summary><strong>常见问题</strong></summary>

**一定要有五份简历吗？**

不用。一份就可以开始。

**一定要连接邮箱吗？**

不用。第一次使用可以先不连接邮箱。

**一定要有 Workday 账号吗？**

不用。遇到需要账号的岗位时再决定。

**可以只找岗位，不提交申请吗？**

可以。先查看岗位和筛选理由，再决定下一步。

**GitHub 显示 404 怎么办？**

请确认当前登录的 GitHub 账号拥有仓库读取权限。

**提示缺少 Python 依赖怎么办？**

联网重新运行下面的命令。

```bash
uv sync --project EasonPilot --locked
```

**出现 `No module named fcntl` 怎么办？**

请使用 macOS、Linux 或 Windows 下的 WSL。

</details>

<details>
<summary><strong>接下来准备做什么？</strong></summary>

- [ ] 准备一个使用虚构数据、在提交按钮前停止的公开版。
- [ ] 识别发布在不同网址上的同一个岗位。
- [ ] 人工标注 100 个岗位，评估简历选择的准确率。
- [ ] 人工复查 50 次否决，评估误拦率。

</details>

<details>
<summary><strong>许可证与致谢</strong></summary>

EasonPilot 使用 [MIT 许可证](LICENSE)。

感谢以下开源项目和公开数据来源。

- Maxwell Luo 的 [AutoApply](https://github.com/Maxwell-LuoJY/AutoApply)（MIT）
- [ats-scrapers](https://github.com/kalil0321/ats-scrapers)（MIT）
- Simplify、SpeedyApply、CoAwp 和 Notify 的公开岗位列表
- 各公司公开招聘页面

原始项目的版权和许可证声明保留在 [LICENSE](LICENSE) 文件中。

</details>

---

<h2 align="center">找工作已经够累了。</h2>

<h3 align="center">把时间留给真正值得准备的事情。</h3>

<p align="center">
  <a href="#怎么开始">开始使用</a>　·　<a href="#运行实录">观看演示</a>　·　<a href="docs/why.zh-CN.md">为什么做这个项目</a>
</p>

<p align="center">如果您也认同求职者应该拥有自己的 AI，欢迎给这个项目点一颗 ⭐。</p>

<a name="delivery"></a>

<p align="center">
  <img src="docs/images/delivery.gif" width="120" alt="EasonPilot 的 AI 驾驶橙色小飞机，送出装着简历的金色信封。送达时亮起绿色对勾。">
</p>

<p align="center"><sub>愿下一封飞来的邮件，就是面试邀请。</sub></p>

<p align="center">
  有建议，或者想和我聊聊？<br>
  <a href="https://www.linkedin.com/in/ty-h-ty30/">LinkedIn</a> · <a href="mailto:easonhuang30ty@gmail.com">Email</a> · <a href="https://github.com/EASONHUANG822/ai-job-application-agent/issues">GitHub Issues</a>
</p>

<!--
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
-->
