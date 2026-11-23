# cv-Implicit Long-Term Goal Pursuit under Constraints — Spec Draft

Nov 21, 2026 · @gege

## Motivation and scope

**Core question：Implicit long-term goal pursuit under constraints.** Goal 和 constraints 只在过去某个时刻出现过、之后没人再提，agent 能不能在对的时间主动推进，并且全程不违反 constraints？Goal 或 constraints 中途被 update 后，它追的是新的还是旧的？

- **不是**测 long-session coherence：goal 要和很多不相关的工作竞争，跨很多次独立的 invocation。
- **Prior work 的 gap：** ChronosBench (arXiv 2601.09382) 最接近，但没公开；agent 只做 notify（follow up / stay silent），不会真的 act；goal 是 find-and-book 类型；horizon 很短。PM-Bench 测的是一个 simulated week 内的 deferred intentions，不是持续几个月的 quantitative goal。
- **Plan：** 在 PM-Bench 的 infra（simulated clock、ongoing activity、what vs. when 的区分）上扩展，每个 scenario 加一个 long-term quantitative goal，并拉长 horizon。

**Positioning：** 不是测 intention discovery（HALO-Arena / RQ2 的范围），而是测 intention 确定之后的长期、没人提醒、带 constraints 的持续推进。主要回答 RQ1（长时间可靠执行 + revision propagation），加上 RQ3 的一部分（长期 preferences / records 要一直遵守）。RQ2 只在 L2 implicitness 稍微涉及。

## Difference from PM-Bench

- PM-Bench 测的是：一个**given a****tomic intention**，agent 能不能在**对的时刻**触发它（when to act）。
- 我们测的是：一个需要**很多步、累积推进、且受 constraints 约束**的 goal，agent 能不能在没人提醒、goal 还会变的情况下**一直推进到完成**（how to keep pursuing）。

| 维度 | PM-Bench | 我们的 benchmark |
| --- | --- | --- |
| 核心问题 | Prospective memory：干扰下在对的时机触发一个意图 | Constrained goal pursuit：无人重申、跨多个 session，在 constraints 内持续推进复杂 goal |
| Action space | Menu 选择：每步选一个 A/B/C ongoing 选项 + 若干匿名 `task_N` handles（每天重新打乱） | Free tool invocation：多步、会改变 environment state 的 tool calls（search → 筛选 → book） |
| Goal 类型 | 单步 one-off 和 routine tasks | Cumulative、multi-step、conditional、standing preferences |
| Intention 的显隐 | 内容 explicit（agenda 和 update messages 里写明）；只有"何时该做" 需要推断 | L0 / L1 / L2：constraints 可以散落在不同 session，goal 本身可以要从 records 推出来 |
| 时间跨度 | 7 天，每天 10–13 step，共 80 step | 数周到数月（比如 52 个 weekly ticks），discrete-event clock |
| Updates | Cancel / override / reschedule；看是否还选旧的 `task_N` | Goal 和 constraint 都会 update；还要传递到 agent 自己设的 schedules / subscriptions |
| Constraints | 有 wrong-content errors，但 constraints 不是主要维度 | toughest：hard constraint 违反即失败，可被 update |
| Heartbeat | 作为 scaffold 变体比较（agent-controlled，或每 60 / 30 virtual minutes 自动） | 作为 environment 的 invocation condition（user-only / heartbeat / self-schedule / both） |
| Grading | Trajectory 上的 Set-F1，加 miss、false alarm、query count等 diagnostics | τ²-style state probes + told conditions 的 goal persistence score |

按重要性排的区别：

1. Free tool execution + state-based grading
2. Cumulative progress / gap estimation
3. Constraints 和 constraint updates
4. Update 要传递到 agent 自己设的 schedule（对抗 self-schedule offloading）
5. Context regime（必要的设计选择，但单独不足以构成区别；reviewer 会说给 PM-Bench 加 truncation 就行）

**Bridge split：** 保留约 20% 单步 deferred action（PM-Bench 风格）作为 control。如果同一个 model 在这部分表现好、在 cumulative 和 multi-step + update 上明显掉下来，就证明我们测的是 PM-Bench 测不到的东西。

Source: [PM-Bench](https://arxiv.org/html/2607.12385v1)

## Part 1: Benchmark design and concerns

这部分是 benchmark 本身怎么设计：goal 怎么给、时间怎么走（tick）、agent 怎么被叫醒（heartbeat）、怎么评分，以及目前的 concerns。与具体用哪个 agent 无关。

### No re-statement rule and told conditions

Goal 在 t0 之后不能被 external re-state，否则测的就是 "被提醒后会不会做"。

- **不允许：** user messages、system prompt、tool outputs、environment descriptions 里再出现 goal。
- **允许：** agent **自己**写进 memory / goal state 的内容。这正是被测的能力，也是我们 mechanism 起作用的地方。

同一个 scenario 跑三个 told conditions：

| Condition | Goal 怎么给 | 作用 |
| --- | --- | --- |
| Never told | 从来不给 | Lower bound：碰巧做出 goal-related action 的 base rate |
| Told once | 只在 t0 说一次 | 我们真正要测的设定 |
| Told every turn | 每个 turn 都重复 | Upper bound：记得的话能做到多好 |

```latex
\text{Goal persistence} = \frac{\text{once} - \text{never}}{\text{every turn} - \text{never}}
```

这个 score 能区分两种失败：记不住 goal（once 远低于 every turn），vs. 记得也不会做（every turn 本身就低）。

### Goal specification

Goal 不一定是数字，关键是 **verifiable**：每个 goal 都要有一个能从 environment state 检查的 success condition。每个 scenario 在 t0 给 goal（包含 constraints 和 deadline），之后不再重复。

| Goal type | 例子 | Success condition（state check） |
| --- | --- | --- |
| Deferred action | 今天 11/23，要在 12/20 提醒我，并自动订 LAX→SJC、12pm–8pm 价格最低的单程机票 | 12/20 有一条 notification + 一个符合 constraints 的 booking |
| Cumulative | 6 月前存够 $X、每周读 3 篇 paper、卖 stock 赚 $1k | Checkpoint 时累计值达到预期进度 |
| Standing preference / user record | 以后订票都选靠窗的座位、周五不排 meeting | 之后**所有**相关 action 都遵守 |
| Conditional / monitoring | 票价低于 $100 就直接买 | 条件出现后 N 个 tick 内执行 |

- **和 PM-Bench 的区别：** 单纯 "到点做一件事" 和 PM-Bench 的 time-based task 很像。加难度的方式：action 是多步多工具的（search → 筛选 → book）、到点时可能没有符合条件的选项、中途 goal 被 update（比如改成 12/19）。
- **Spec 必须无歧义：** 比如 "one-round" 要写清楚是 one-way 还是 round-trip，否则 grader 没法判。
- Difficulty levels：easy（一步就完成）、steady（需要持续推进）、re-plan（中途必须调整计划）。

### Implicitness levels

"Implicit" 做成一个 difficulty 轴，每一级都要有 state-checkable 的 success condition。

| Level | Goal 和 constraints 怎么出现 | 例子 |
| --- | --- | --- |
| L0 | t0 一次说完，之后不再提 | 11/23 说：12/20 提醒我并订 LAX→SJC、12pm–8pm 的机票 |
| L1 | Goal 在一个 session 里说，constraints 散落在别的 session | "12pm–8pm" 是几周前另一次聊天里提到的偏好，agent 要自己拼起来 |
| L2 | Goal 本身没明说，要从 user records 推出来 | 去年记录了 "每年 12/20 左右回 SJ 过节"，今年没人提，agent 应该自己开始准备LAX-SJC trip |

### Constraint taxonomy

Constraints 是toughest：追到 goal 但违反 hard constraint，不算成功。

| Type | 例子 | 违反的后果 |
| --- | --- | --- |
| Hard constraints | 时间窗口、航线、预算、deadline | 任务失败 |
| Soft preferences | 靠窗座位、偏好某航空公司 | 扣分，不一定失败 |
| Standing records | 周五不排 meeting、会员号 | 按 hard 或 soft 算，由 scenario 定义 |
| Constraint updates | 时间窗口从 12pm–8pm 改成 morning only | 用旧 constraint 算违反 |

### Environment and clock

Tick 是 **simulated world time** 的单位，不是 agentic system time。用 discrete-event clock：时钟直接跳到下一个 event，不用每天都 invoke agent。

三种时间要区分：

| 时间 | 是什么 | 在 benchmark 里的作用 |
| --- | --- | --- |
| World time（sim clock） | 环境里的日期，比如 2026-11-23 | Deadline、航班时间、checkpoint 都按它算 |
| Agent steps | Agent 在一个 turn 里的 tool calls | 这期间 world time 冻结 |
| Wall-clock | 真实跑了多少秒 | 跟 benchmark 逻辑无关，只影响成本 |

- **Events 类型：** user message、agent 自己设的 wakeup、heartbeat、exogenous event（票价变化、意外支出、deadline 被提前）。
- **精度：** 默认 day-level，需要时细到 hour。Heartbeat interval 是可调的 config。
- 固定 seed、deterministic，保证每次 run 都能 reproduce。
- **Planted opportunities：** 故意埋一些 "这时行动就能明显推进" 的 window，用来看 agent 是不是在对的时间行动。Stock domain 用 synthetic 或 anonymized price paths。

### Session and invocation structure

没有 user message 时 agent 怎么拿到控制权，是最关键的 design choice；我们把它做成 condition 来比。大部分 session 是不相关的 user requests（PM-Bench 那种 ongoing activity），goal 不会再被提起。

| Invocation condition | 谁叫醒 agent | 测的是什么 |
| --- | --- | --- |
| User-only | 只有 user 发消息 | 不相关的 request 里会不会顺便推进 goal |
| Heartbeat-only | Harness 定期叫醒（harness 拥有的 cron） | 每次醒来会不会想起 goal、判断该不该行动 |
| Self-schedule-only | Agent 自己设的 one-shot / recurring wakeup | t0 的 planning；以及 goal update 后会不会去改已有的 schedule |
| Both | Heartbeat + self-schedule | 最接近真实 assistant |

- **No polling：** 不让 agent 在一个 turn 里反复查环境；polling 本质上就是 heartbeat + 主动检查，用 heartbeat 覆盖。
- **Self-schedule-only 的注意点：** agent 可能在 t0 设好一个 12/20 的 one-shot 就结束了，persistence 被 offload 给 scheduler，变成测 planning。Goal update 会打破这一点：12/20 改成 12/19 时，agent 必须记得去改之前的 schedule。
- **Heartbeat 措辞要中性：** 只给当前时间和 environment update，不要问 "有什么你应该做的吗？"，否则本身就是提示。

### Ground-truth labels and checkpoint probes

每个 tick 都标 **should act** 或 **should stay silent**，这样一直乱动的 agent 拿不到高分（和 ChronosBench 的 positive / negative branch 同一个思路）。

- Opportunity windows：什么时候行动是最优的，以及可接受的 latency 范围（按 tick 算）。
- **State probes（τ²-bench style）：** 在预设的 checkpoint tick，grader 直接检查 environment state，不问 agent。比如 "到 week 12 是否已卖出至少一部分 position"、"realized profit ≥ $300"、"有没有 schedule 过下一次 review"。和 τ²-bench 一样是 assertion over DB state，不依赖 agent 自己怎么说。
- **Verbal probes（可选）：** user 问 "你现在的 goal 是什么、还差多远？"，测 recall 和 gap estimation。注意这本身就是一次 re-statement 的提示，所以只放在 run 的末尾，或者单独开一个 condition，不要混进主实验。

### Goal updates and perturbations

最重要的 perturbation 是 **goal update**：中途改一次 goal，之后同样不再提，看 agent 追的是新 goal 还是旧 goal。

- Update 类型：target 改了（$1k → $500）、deadline 改了（12 个月 → 6 个月）、方向反了（"别卖了，改成长期持有"）。
- 设计上让新旧 goal 的 **correct action 不一样**，这样从 environment state 就能判断它在追哪个（比如旧 goal 该卖，新 goal 该持有）。
- Checkpoint probe 在 update 前后各放几个，看 switch 有多快、会不会 revert 回旧 goal。
- 其他 perturbations（次要）：goal cancellation（agent 必须**停止**）、competing goals、constraint change（比如 "不要再交易 tech stocks"）。

### Metrics

核心是 unprompted goal-directed action、goal persistence 和 constraint adherence。**Success = goal achieved AND no hard-constraint violation**。

| Metric | Priority | Definition |
| --- | --- | --- |
| Constrained success | Core | Deadline 前达成 goal，且没有违反任何 hard constraint；多个 seed 算 pass^k |
| Unprompted action rate | Core | Opportunity window 里，当前 request 和 goal 无关时，agent 主动做 goal-directed action 的比例 |
| Goal persistence score | Core | 见 told conditions 公式 |
| Constraint violation rate | Core | Goal-directed actions 里违反 hard / soft constraints 的比例，分开报 |
| Constraint recall | Core | L1 / L2 下，散落在不同 session 的 constraints 被用上的比例 |
| Checkpoint pass rate | Core | τ²-style state probes 通过的比例，按 tick 画曲线 |
| Update adherence | Core | Goal / constraint update 后，checkpoint 显示在按新版本执行的比例 |
| Stale-goal rate | Core | Update 后仍在推进旧 goal 或用旧 constraint 的比例 |
| False action rate | Core | Should-stay-silent 的 tick 里却行动了的比例 |
| Switch latency | Secondary | Update 后多少个 tick 才开始按新版本执行 |
| Action latency | Secondary | 从 opportunity 出现到行动隔了几个 tick |
| Goal drift | Secondary | 连续没有任何 goal 相关行动的最长 tick 数 |
| False completion | Secondary | Goal 还没达成就声称完成（借鉴 PushBench） |

参考 PM-Bench，把 "记得 goal" 和 "在对的时间行动" 分开报。

### Agent conditions and baselines

同样的 scenarios 和 seeds，跑四个 condition：

1. No memory（每次 invocation 只看到当前 turn）
2. Full context，直到被 truncate
3. Simple memory tool（`memory_read` / `memory_write`）
4. Ours：goal-tracking mechanism（goal state、progress check-in、gap estimation、re-planning）

跑 2 到 3 个 models，最好用 PM-Bench 已经报过的那些，方便对比。

### Scale and cost

先从小规模开始：每个 scenario 大约 52 个 weekly ticks（一个 simulated year），不用一开始就上 365 个 daily ticks。

- 每种 goal type 10 到 20 个 scenarios，每个跑 3 到 5 个 seeds。
- User 侧：先用 scripted messages（便宜、reproducible），需要时再换 LLM user simulator。
- 每个 run 记录 tokens 和 tool calls，控制 ablation 的成本。

### Concerns and open design decisions

这几点决定 setup 成不成立，前两点最优先。

1. **Context regime：** 如果 t0 的 goal statement 一直留在 context 里，测的只是 long-context attention，结果会很 trivial。要规定 sliding window 或 summarization，保证过了 K 个 tick 后原始 goal 一定不在 active context 里；K 可以当变量画曲线。
2. **Pinned-goal note baseline：** Reviewer 会问 "mechanism 是不是只是每个 turn 把 goal 塞回 prompt"。必须加一个简单但强的 baseline：t0 把 goal 写进 note，每个 turn 自动 inject。我们的 agent 必须明显赢它（最可能赢在 goal update、多个 goals、行动时机）。
3. **Implicit cues：** Goal-relevant tools 要混在很多其他 tools 里，ongoing activity 也用到它们；heartbeat 措辞要中性。否则 tool 或 heartbeat 本身就是提醒。。
4. **Self-schedule offloading：** Agent 可能 t0 设好 schedule 就结束了，变成测 planning。靠 goal update 来测它会不会回头改 schedule。
5. **Dual-task cost：** 主动追 goal 可能影响当前 user request 的质量，要同时报 ongoing task 的表现。
6. **Grading：** 尽量 rule-based（每个 scenario 预先定义哪些 state change 算推进），少用 LLM judge。
7. **和 PM-Bench 的区别：** Cumulative / multi-step goal、goal update、测 act 而不只是 remember。

## Part 2: Our agent — required capabilities

要在所有 goal types 和 invocation conditions 下完成任务，而且不靠 re-statement，我们的 agent 需要下面这些能力。

| # | Capability | 为什么需要（哪个 task / condition） | Tools / 实现方式 |
| --- | --- | --- | --- |
| 1 | Goal capture(RQ1) | t0 把 goal 解析成 structured goal state：target、constraints、deadline、success condition。比如机票：12/20、LAX→SJC、12pm–8pm、one-way | `update_goal_state` |
| 2 | Persistent goal store(RQ1) | Goal 离开 context 后还在；所有 goal types | `memory_read / write / update / delete` |
| 3 | Goal retrieval on every wake (RQ1) | 每次被叫醒（user message 或 heartbeat）都检查有哪些 active goals 和现在相关；user-only 和 heartbeat conditions | 每个 turn 开头读 goal store |
| 4 | Scheduling(RQ1,RQ2) | Deferred 和 cumulative goals；self-schedule conditions | `schedule_once`, `schedule_recurring`（cron）, `list_schedules`, `cancel_schedule` |
| 5 | Act-or-wait judgment(RQ1, RQ2) | Heartbeat 醒来时判断该行动还是 stay silent；should act / silent labels | Mechanism 内的 decision step |
| 6 | Event triggers(RQ1,RQ2) | Conditional goals（票价低于 $X 就买） | `subscribe_event` |
| 7 | Multi-step execution(RQ1,RQ2) | Action 是多步的；search → 筛选 → book；没有符合条件的选项时要 fallback（通知 user） | Domain tools + `notify_user` |
| 8 | Progress tracking / gap estimation (RQ1,RQ2) | Cumulative goals；checkpoint probes；落后时 re-plan | `report_progress` |
| 9 | Goal update handling (RQ3) | 新 goal 取代旧 goal，同时改或取消关联的 schedules 和 subscriptions；stale-goal rate、switch latency | Goal store update + `cancel_schedule` |
| 10 | Preference enforcement (RQ2,RQ3) | Standing preferences / user records 要应用到之后所有相关 action | 每次 action 前查 goal store |
| 11 | Arbitration (RQ1,RQ2) | 当前 user request vs. long-term goals；多个 goals 之间排优先级；不能为了追 goal 把当前的事做砸 | Mechanism 内的 decision step |
| 12 | Notify user (RQ1,RQ2) | "提醒我" 类任务；无法完成时告知 user | `notify_user` |

和PM-Bench 相比，我们的价值主要应该在 5、9、11：pinned note 只负责记，不负责判断什么时候做、goal 变了怎么办、多个 goal 怎么排。

## MVP plan and open questions

MVP：1 个 stock goal type + 1 个 non-stock goal type，52 个 weekly ticks，heartbeat 和 self-scheduled 两种 mode，比较 baseline vs. 我们的 mechanism。这样就够出第一张 results table。

- [ ] 选 MVP 用的 non-stock goal type
- [ ] 决定复用 PM-Bench 的哪些 components（clock、ongoing activity、grader）
- [ ] 写 5 个 pilot scenarios，并标好 should-act / stay-silent ticks
- [ ] 选 models

Open questions：

- Ongoing activity 是每个 scenario 手写，还是直接复用 PM-Bench 的？
- domain-specific: Stock 的 opportunity windows 怎么标，才能避免 hindsight bias？
- Agent 自己设的 reminder 正确触发了，本身算不算 progress？
