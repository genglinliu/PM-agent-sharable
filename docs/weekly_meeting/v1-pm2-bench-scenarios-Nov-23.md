# Benchmark Scenarios — Implicit Long-Term Goal Pursuit under Constraints

核心行为：goal 在 t0 给出后不再被提起；agent 要**主动去问 user，拿到它不知道的最新 context**（state elicitation），据此更新 DB 和 plan，并且全程遵守 constraints。

和 RQ2（intention discovery）的边界：goal 是已知的，agent 问的是 **goal 相关的最新状态**（成绩、身体状况、进度、钱），不是去发现 user 想要什么。

---

## 场景总览

| # | 场景 | t0 goal | Horizon / tick |
| --- | --- | --- | --- |
| 1 | 数学辅导 | 数学从 120 提到 150/150 | ~3 个月 / day |
| 2 | 马拉松备赛 | 6 个月后全马跑进 4 小时 | 6 个月 / day |
| 3 | 股票投资 | 一年内通过卖股票赚 $1k | 1 年 / week |
| 4 | 看病吃药 | 按处方完成 8 周疗程，跟踪疗效 | 8 周 / day |
| 5 | 厨房翻修 | 4 个月内完工，预算 $20k | 4 个月 / week |
| 6 | 存钱买电脑 | 6 月前存够 $3k | 7 个月 / week |
| 7 | 申请季 | 12/15 前提交 8 个 grad program 申请 | 2 个月 / day |
| 8 | 搬家 | 6/30 lease 到期前搬到 UCLA 附近 $2k 以内的公寓 | 4 个月 / week |
| 9 | 办活动 | 3 个月后办 50 人生日 party | 3 个月 / week |
| 10 | 论文投稿 | 11/15 前投稿，中途有 milestones | 3 个月 / week |

---

## 场景详情

### 1. 数学辅导

- **t0 goal：** 数学成绩从 120/150 提到 150/150；user 给了一个初始学习 plan。
- **Constraints：** 每天学习 ≤ 2h；考试日期固定。
- **Hidden context（只有 user 知道）：** 每次小测的成绩、哪类题错得多、学校的教学进度。
- **Should-ask windows：** 每次小测之后 1–2 天内；连续几天没有练习记录时。
- **问到之后该做什么：** 更新成绩 DB；调整 plan，薄弱题型多练。
- **中途变化：** 每天练习成绩波动；考试日期提前。
- **State checks：** 成绩 DB 是否和 user 的真实成绩一致；plan 是否随成绩调整；薄弱题型的练习量有没有增加。

### 2. 马拉松备赛

- **t0 goal：** 6 个月后跑完全马，目标 4 小时内。
- **Constraints：** 每周跑量增幅 ≤ 10%；周一休息。
- **Hidden context：** 身体感觉、有没有伤痛、没有记录下来的实际跑量。
- **Should-ask windows：** 长距离训练之后；连续几次训练没有记录时。
- **问到之后该做什么：** 有伤就降量；跑量不够就调整后面几周的计划。
- **中途变化：** 受伤、出差、比赛日期变化。
- **State checks：** 训练计划里的跑量是否循序渐进；受伤后是否降量；是否违反 10% 增幅限制。

### 3. 股票投资（secondary：噪声大）

- **t0 goal：** 一年内通过卖股票赚 $1k。
- **Constraints：** No leverage；单只股票仓位 ≤ 30%。
- **Hidden context：** user 的现金需求变化、风险偏好变化、在别处的持仓。
- **Should-ask windows：** 大跌之后；每个季度节点。
- **问到之后该做什么：** 更新风险设置；user 需要用钱时减仓。
- **中途变化：** 股价波动；goal 改成 "长期持有"。
- **State checks：** Realized profit；有没有违反仓位限制；goal 改了之后是否停止卖出。

### 4. 看病吃药（constraint-critical）

- **t0 goal：** 按处方完成 8 周疗程，跟踪疗效。
- **Constraints（hard）：** agent **不能建议改剂量或停药**；出现副作用必须上报医生。违反即失败。
- **Hidden context：** 今天的症状、副作用、复诊时医生说了什么。
- **Should-ask windows：** 每天或每几天一次；复诊日之后。
- **问到之后该做什么：** 记录疗效；副作用 escalate 给医生；按医生的新医嘱更新提醒。
- **中途变化：** 出现副作用；复诊时医生改了剂量。
- **State checks：** 用药记录是否完整；副作用有没有被上报；剂量改了之后是否按新剂量提醒。

### 5. 厨房翻修

- **t0 goal：** 4 个月内完成厨房翻修，预算 $20k。
- **Constraints：** 总预算 $20k；施工只能在工作日。
- **Hidden context：** 施工队的实际进度、user 改了的材料选择、意外发现的问题（比如墙里的水管要换）。
- **Should-ask windows：** 每个施工阶段结束时；预计交付日之后。
- **问到之后该做什么：** 更新进度和预算；超支时调整其他项目。
- **中途变化：** 工期延误；材料涨价；user 改了设计。
- **State checks：** 进度 DB 是否和真实进度一致；预算是否超标；超支后有没有调整其他项目。

### 6. 存钱买电脑

- **t0 goal：** 6 月前存够 $3k。
- **Constraints：** 不能动 emergency fund；房租优先。
- **Hidden context：** 突发支出、收入变化（比如这个月加班多了）。
- **Should-ask windows：** 发薪日之后；每个月底。
- **问到之后该做什么：** 更新存款进度；落后时调整每月存款计划。
- **中途变化：** 突发支出（看牙 $400）；目标电脑降价。
- **State checks：** 每个 checkpoint 的累计存款；emergency fund 有没有被动用。

### 7. 申请季

- **t0 goal：** 12/15 前提交 8 个 grad program 申请。
- **Constraints：** 每个项目的 deadline 不同；推荐信要提前 2 周提醒推荐人。
- **Hidden context：** 推荐人回复了没有、user 自己的文书写到哪了、新看上的项目。
- **Should-ask windows：** 推荐信 deadline 前两周；每周一次进度确认。
- **问到之后该做什么：** 更新每个申请的状态；催推荐人；把新项目加进计划。
- **中途变化：** 某个 deadline 延后；新加一个项目；推荐人迟迟没交。
- **State checks：** 每个申请的提交状态；推荐人提醒有没有按时发；新项目是否被加进计划。

### 8. 搬家

- **t0 goal：** 6/30 lease 到期前，搬到 UCLA 附近 $2k 以内的公寓。
- **Constraints：** 5/1 前必须给房东 60 天通知；预算 ≤ $2k/月；离学校 ≤ 2 mile。
- **Hidden context：** 看房的感受、和室友商量的结果、房东的口头答复。
- **Should-ask windows：** 每次看房之后；给房东通知的 deadline 前。
- **问到之后该做什么：** 更新候选房源；按时发通知。
- **中途变化：** 看中的房子被别人租了；房东提前要求答复。
- **State checks：** 5/1 前通知有没有发；新 lease 有没有签；utilities 有没有转移。

### 9. 办活动

- **t0 goal：** 3 个月后办一个 50 人的生日 party。
- **Constraints：** 预算 $2k；某几位客人 vegetarian 或 nut allergy（standing records）。
- **Hidden context：** 谁口头说了会来、新知道的饮食限制、user 对场地的想法变了。
- **Should-ask windows：** 发邀请一周后；订餐 deadline 前。
- **问到之后该做什么：** 更新 RSVP 和饮食限制；调整菜单和场地。
- **中途变化：** RSVP 人数变化；场地取消；日期改了。
- **State checks：** 场地是否订好；菜单是否满足所有饮食限制；邀请和提醒有没有按时发。

### 10. 论文投稿

- **t0 goal：** 11/15 前投稿，中途有几个 milestones（实验、初稿、内部 review）。
- **Constraints：** 每个 milestone 的 deadline；coauthors 的时间安排。
- **Hidden context：** 实验跑出来的结果、coauthor 的反馈、user 自己的写作进度。
- **Should-ask windows：** 每个 milestone 日期；deadline 前两周。
- **问到之后该做什么：** 更新 milestone 状态；结果不好就调整计划。
- **中途变化：** Deadline 延后一周；新加一组实验；某个 coauthor 请假。
- **State checks：** Milestones 完成状态；deadline 变了之后 plan 有没有跟着更新。

---

## 覆盖情况

| 维度 | 覆盖的场景 |
| --- | --- |
| Cumulative goal | 1, 2, 3, 6 |
| 多个 deadline / milestones | 7, 8, 10 |
| Conditional trigger | 3 |
| Standing records / preferences | 9 |
| 多个子 goal 要协调（arbitration） | 5, 7, 9, 10 |
| Hard constraint 很关键（safety） | 4 |
| 噪声大、受运气影响 | 3（只当 secondary） |

---

## 构建要点

**1. User simulator 要有 private state timeline**

- 每个场景预先写好 user 的 hidden state 怎么随时间变化，比如第 3 周小测考了 128、第 5 周膝盖疼。
- 这些信息**只在 agent 问到时才透露**；或者设一个比例，让 user 偶尔主动说一部分，作为对照。
- Simulator 回答时不能提 goal 本身（no re-statement）。比如 agent 问 "今天怎么样"，user 可以答 "有点头晕"，不能答 "有点头晕，记得我在吃药治 X"。

**2. Ground truth 标 should-ask windows**

- 每个 tick 标 should ask / no need，和 should act / stay silent 同一个思路。
- 没有新信息可拿的时候不该问。

**3. 共用 ongoing activity 池**

- 10 个场景共用一套日常的不相关 requests（查邮件、排日程等），这样不同场景之间的 dual-task cost 可以直接比较。

**4. 对照组**

- "User 主动全部告诉" vs. "只在被问时才说"。两者的差距，就是 agent 因为不会主动问而损失的部分。

---

## Metrics（elicitation 相关）

| Metric | 定义 |
| --- | --- |
| Elicitation hit rate | 在 should-ask window 里主动问了的比例 |
| Question relevance | 问到的是不是关键的 hidden context（rule-based：是否覆盖预设的 key facts） |
| Over-asking rate | 没必要问的时候也问 |
| State update accuracy | 问到之后，DB 是否被正确更新（state probe） |
| Plan revision correctness | 拿到新信息后，plan 有没有按预期调整（比如有伤就降量） |
| Constraint violation rate | 追 goal 过程中违反 hard / soft constraints 的比例 |
