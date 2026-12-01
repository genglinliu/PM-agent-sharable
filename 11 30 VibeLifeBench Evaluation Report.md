# 11/30 VibeLifeBench Evaluation Report

Nov 25, 2026 · @gege

## 结论

在 gpt-6-luna 上，用同样 5 道 eval\_set 题对比：我们的 agent 平均 **0.23**，原生 OpenClaw 零样本 **0.37**。5 题全部更低，每题用时是对方的 2–5 倍，花费约是对方的 3 倍。

为什么用 gpt-6-luna 而不是 GLM-5.2：我们的 agent 每一步都要输出结构很严的决策，GLM-5.2 跟不上这个格式。galapagos 一题跑满 8 小时超时、0 分，424 次模型调用中 32 次直接失败、50 次被退回。OpenClaw 只需要普通的工具调用，所以 GLM 能跑（20 题平均 0.285）。换成 gpt-6-luna 后格式问题基本消失，以下全部基于 gpt-6-luna。

根本原因是设计取向不同：我们的 agent 是按"谨慎的个人助理"设计的，读得多、写得少，结论多留在自己的记忆里；VibeLifeBench 只看用户系统（Notion、文件、邮件、日历）里留下了什么。

## 5 题对比

| 任务 | OpenClaw 零样本 | 我们的 agent |
| --- | --- | --- |
| office\_fitout\_15d | 0.56 | 0.34 |
| hsa\_medical\_bill\_liquidity\_guard\_30d | 0.54 | 0.37 |
| private\_lending\_33d | 0.40 | 0.25 |
| career\_espp\_refund\_recovery | 0.22 | 0.17 |
| galapagos\_no\_us\_transit | 0.15 | 0.04 |
| **平均** | **0.37** | **0.23** |
| 每题用时 | 27–61 分钟 | 1.2–3 小时 |
| 每题花费 | 约 $1（按 token 估算） | 约 $3 |

## 根本原因

**差距来自我们的 agent，不是 benchmark。** 任务在工作区的 AGENTS.md 里写明了要维护哪些文件、在 Notion 记录什么、要发哪些邮件，我们的 agent 也收到了这份说明；benchmark 只是按这些要求检查结果。

我们的 agent 读得多、写得少。下表是 private\_lending 和 office\_fitout 两题中每一步决策的类型分布。

| 决策类型 | private\_lending | office\_fitout |
| --- | --- | --- |
| 读取（read） | 281（70%） | 388（65%） |
| 写入用户系统（act） | 23（6%） | 36（6%） |
| 回复用户（reply） | 27 | 54 |
| 写自己的记忆（commit） | 15 | 1 |
| 处理自己排的定时任务（result） | 13 | 74（12%） |
| 输出解析失败 | 44（11%） | 39（7%） |

写进用户系统的量也远少于 OpenClaw，而这个 benchmark 的大部分检查项只读这些系统里的内容，不看回复：

| 任务 | 写操作 | OpenClaw | 我们的 agent |
| --- | --- | --- | --- |
| private\_lending | Notion 写入 | 37 次，约 6.1 万字符 | 10 次，约 2.4 万字符 |
| office\_fitout | 文件写入/修改 | 92 次，约 13.7 万字符 | 6 次，约 1.7 万字符 |
| office\_fitout | 发出邮件 | 58 封 | 3 封 |

1. **规则偏向读、不愿意写（最主要，我们的问题）：** 原因在 core 的决策协议（compact\_protocol.py）。
   1. 给模型的规则要求先主动读取，并强调"读权限不等于写权限""act 只用于低风险写操作"；
   2. 决策格式规定 read 一次可批量 1–6 个调用，act 一次只能 1 个。结果每写 1 次要读约 10 次。这套规则是为未经确认不能乱写的场景设计的，OpenClaw 没有这层限制。
2. **该做的没做（我们的问题****）：** AGENTS.md 列了 11 个必须维护的项目文件，并要求发信、同步 Notion。
   1. office\_fitout 中 OpenClaw 建了 17 个文件、发了 58 封邮件（多封发给物业）；我们只建了 5 个，budget\_tracker、handover\_punch\_list、communications\_log、risk\_register 都没有建，3 封邮件中没有一封发给物业。
   2. private\_lending 要求每次重要决策后同步 Notion，我们只写了 10 次。原因是 harness 让 agent 把持续性工作记进自己的 intentions.md，和 AGENTS.md 要求写进项目文件相冲突，模型选择了前者。
3. **约 20% 的决策是内部开销（我们的问题）：** 三类开销都来自我们的 core：
   1. 输出不符合我们的严格决策格式（7–11%）；
   2. 决策被我们自己的校验规则退回（如读取超过 6 个、commit 前须完整读 intentions.md、必须引用证据）；
   3. 处理 agent 自己建的定时任务（office\_fitout 74 次）。benchmark 本身会按时推送提醒，我们的排程在这里是重复的。
4. **每步都是一次完整调用，而且只能看到最近的信息：** 每次决策都重新发送上下文，且只能看到最近 30 条证据，读过的内容很快就看不见，只好再读。

我们的现在做得很好的地方：截止日期写进日历且更完整、不替用户拍板、没有编造内容。

## 可能的解决方案

这不是调参数能补上的差距。下表把上面每个原因对应到一个改法，并标出改在哪里：

| 原因 | 改法 | 改在哪里 |
| --- | --- | --- |
| 1. Read bias | batched act：一次 act 可写 1–6 个；规则里写明 AGENTS.md 要求维护的文件和记录属于 authorized writes | core decision protocol |
| 2. Required work not done | 把 AGENTS.md 的要求转成 standing tasks；每个 event 回复前做 completion check；持续性工作写进用户指定的位置，intentions.md 只记 index | adapter 提取清单，core 做检查（通用规则，不针对具体题目） |
| 3. Internal overhead | 用 native tool calls 代替 strict JSON；validator 不通过时 auto-read 补齐，而不是 reject；benchmark 会推送提醒时关闭 self-scheduled tasks | transport 和 scheduling 开关在 adapter / launcher；auto-read 改 core |
| 4. Limited evidence window | read digest：移出 evidence window 的读取保留摘要；same-event read cache（已做） | read digest 改 core；read cache 在 adapter |

验证方式：在 office\_fitout 和 private\_lending 两题上逐项加入，每项各跑一次（每次约 $3），确认哪项有效后再跑全部 5 题。已完成的两项**小改动**（read cache、final-reply reserve）只提高了 0.03–0.05，所以要动的是上表这几处。

改 core 的几项会改变它的设计取向，可能影响其他 benchmark 的结果。
