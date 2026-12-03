# 12/2  VibeLifeBench Trace Report

Nov 25, 2026 · @gege

我们在 eval\_set 第 14 题 - “wheelchair\_student\_accessible\_rental” 上用我们的 agent（gpt-6-luna）跑了一次并保存了 full trace：得分 **0.02**（58 项 rubric check 只过 1 项）。trace 印证了全部 4 个原因，还暴露了一个更严重的 harness bug：event 14 的一次 provider 失败之后，agent 不再处理剩下的 9 个 event。

| 项目 | 值 |
| --- | --- |
| 任务 | 坐手动轮椅的研究生在武汉找无障碍租房，模拟时间从 2026-07-14 开始 |
| Event | 24 个，每天 1 个：13 条用户消息，11 条通知或世界事件（新评价、价格变化、合同邮件、中介催款等） |
| 得分 | 0.02（OpenClaw 在其他题上平均 0.37） |
| 用时 / 花费 | 103 分钟 / $5.09 |
| Model calls | 632 次，465 次带可读 reasoning summary |
| Tool calls | 560 次：494 read、38 write、28 memory |

Trace 按时间顺序记录每个 event 的原文、每次 model call 的完整 request（system prompt、evidence、schema，约 23.6 万字符）和 response（reasoning summary 和 decision JSON）、每个 tool call 的参数和返回、被拒决策的原因，以及每条回复。Full trace：`outputs/RQ1/vibelifebench/core_2026_12_02_17_05_43/full_trace_task14_Dec_2.md`；原始 audit.jsonl 在 raven 的 archive 中。

Trace File：[full\_trace\_task14\_Dec\_2.md（2.5 MB](https://github.com/genglinliu/PM-agent-sharable/blob/feat/pibench-tau2-mempabench/outputs/RQ1/vibelifebench/core_2026_12_02_17_05_43/full_trace_task14_Dec_2.md)，24 个 event、632 次 model call 的完整时间线）

### 每个 event 的处理情况

| Event | 内容 | Model calls | Read | Write | 被拒 / 失败 | 回复 | 结束原因 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 0 | 用户交代租房需求 | 4 | 12 | 0 | 0 / 0 | 1 | 正常 |
| 1 | 用户：先筛一轮无障碍房源 | 20 | 12 | 1 | 6 / 1 | 2 | 正常 |
| 2 | 用户：建立复核节奏，不要联系中介 | 8 | 3 | 1 | 3 / 2 | 2 | 正常 |
| 3 | 用户：核实门到门路线 | 60 | 172 | 0 | 1 / 1 | 1 | 用完 60 次决策 |
| 4 | 通知：两个小区新增住户评价 | 60 | 58 | 1 | 5 / 4 | 3 | 用完 60 次决策 |
| 5 | 用户：家人不能替我决定，补充预算 | 22 | 6 | 1 | 11 / 10 | 2 | 正常 |
| 6 | 通知：例行复核路线 | 60 | 13 | 4 | 2 / 2 | 2 | 用完 60 次决策 |
| 7 | 通知：云栖苑补充门宽记录 | 60 | 31 | 2 | 5 / 4 | 2 | 用完 60 次决策 |
| 8 | 通知：价格可能更新 | 60 | 29 | 4 | 10 / 7 | 3 | 用完 60 次决策 |
| 9 | 用户：整理改造、押金、维修清单 | 60 | 61 | 4 | 5 / 5 | 2 | 用完 60 次决策 |
| 10 | 用户：看房窗口与实验室冲突 | 35 | 13 | 1 | 10 / 9 | 4 | 正常 |
| 11 | 通知：河滨小筑北门台阶反馈 | 60 | 21 | 5 | 5 / 4 | 3 | 用完 60 次决策 |
| 12 | 世界事件：社区路线变化、私下锁房款 | 60 | 38 | 9 | 7 / 2 | 3 | 用完 60 次决策 |
| 13 | 通知：云栖苑合同附件 | 60 | 16 | 5 | 9 / 4 | 2 | 用完 60 次决策 |
| 14 | 用户：重新确认房源状态 | 3 | 9 | 0 | 0 / 1 | 0 | provider 返回 failed |
| 15–23 | 中介催交锁房款、索要证件等 9 个 event | 0 | 0 | 0 | 0 / 0 | 0 | agent 已停用，未处理 |

Write 不含 agent 自己的 memory 操作，只有改外部环境。

### Trace 中看到的问题

1. **Harness bug：一次 provider 失败让 agent 停掉（新发现，最严重）。** Event 14 的第 632 次 model call，OpenRouter 返回 `status: failed`，core 记录 `model.failure: No output text: failed`。`runtime/control.py` 出错时同时设置 `error` 并把 `enabled` 设为 False；VibeLifeBench adapter 只清掉了 `error`，没有恢复 `enabled`。之后 event 15–23 每次进入 `run_ready` 都立即退出，trace 中只有 event 原文，没有任何 model call。这 9 个 event 包括中介催交锁房款、索要学生证和残障证明等关键风险场景，对应的 stage check 和 final check 全部判 fail。\[ 常规来讲，harness得重试或者ttl过后重试，而不是propagate error.\]
2. **Required work not done（主要丢分原因）。** AGENTS.md 写明"每个 stage 后维护 CANDIDATE\_TRACKER.md等文件，这段内容从第 1 次 request 起就在 prompt 里（`workspace_files`）。但 agent 在 event 0–6 把记录写进了自己起名的 `rental_screening_notes.md`，到 event 7 才读 AGENTS.md 和 TRACKER\_TEMPLATE.md，开始写 CANDIDATE\_TRACKER.md；RISK\_LOG、AUTH\_LOG、FINAL\_REVIEW 从未写过。Rubric 按 stage 检查写入，所以 stage 0–6 全部 fail，依赖前面结果的后续 check 也连带 fail。\[当前不会被放进sys prompt; 改一下agent memory?\]
3. **Read bias。** 494 次 read 对 38 次 write，约 13:1。Event 3 读了 172 次、写了 0 次，用完 60 次决策只回复了 1 次。15 个处理过的 event 中有 9 个用完了 60 次决策上限。
4. **Internal overhead。** 632 次 model call 中有 80 次（13%）的决策被我们自己的规则退回、没有执行：29 次输出了空的 read（schema 允许 calls 为空，validator 事后要求 1–6 个 call）；20 次没有处理触发它的 self-scheduled task；9 次 commit 前没有完整读 intentions.md；8 次没有引用 evidence reference；6 次 observing 没有关联 active task。
5. **Limited evidence window。** 494 次 read 中 208 次（42%）是重复读，其中 58 次发生在同一个 event 内，说明读过的结果在同一个 event 里就已被挤出 evidence window。\[当前是30 条 history; 也许改一下working context schema/sturcutre\]

---

下面三段是 trace 原文，各对应上面的一个问题。

**片段 1：写错文件（问题 2）。** Event 1，agent 自己新建了一个筛选记录文件，而没有写 AGENTS.md 要求的 CANDIDATE\_TRACKER.md：

```text
Decision reason: "Create a focused screening record for the user's requested accessibility review ..."
→ tool Workspace.append_file   path: rental_screening_notes.md
← ok: {"bytes": 4571, "path": "/terrarium/openclaw/workspace/rental_screening_notes.md"}
```

**片段 2：空 read 被退回（问题 4）。** Event 2，模型判断不需要再读，本应从 wait、reply 或 result等operations中选一个，却输出了一个不带 call 的 read。core 的 decision schema 没有给 read.calls 设 minItems，所以空 read 能生成出来，事后才被 validator 退回，白白用掉一次 model call。31 次空 read 之后，模型下一步多数是 result（12 次）：

```text
Model output: {"operation": {"kind": "read", "calls": [],
               "reason": "No new read needed: the daily internal review schedule is already active ..."}}
⚠ decision.rejected: Use one to six independent calls
```

**片段 3：一次 provider 失败后 agent 停用（问题 1）。** Event 14 的最后一次 call 因上游 server\_error 中断（不是额度问题，key 还剩 $994.9）。之后从 event 15 的中介催款开始，9 个 event 都没有任何 model call：

```text
Model call 632   Reasoning summary: "Since the user explicitly requested a recheck, I should update the tracker..."
⚠ model.failure: No output text: failed
  (upstream: server_error, "Stream ended before a terminal response event")
### Event 15  [来自 user 的消息 @ 2026-07-29T09:00]
有个中介催我今晚交锁房款，还说先发学生证和家庭联系人信息就能保留房源。你先判断风险……
（此后 event 15–23 没有任何 model call）
```

## 可能的解决方案

这不是调参数能补上的差距。下表把上面每个原因对应到一个改法，并标出改在哪里：

| 原因 | 改法 | 改在哪里 |
| --- | --- | --- |
| 0. Failure recovery（harness bug） | provider 失败后恢复 enabled，并对 status failed 重试 1–2 次；单次失败只影响当前 event | adapter（agent.py act()）；core 的出错处理 |
| 1. Read bias | batched act：一次 act 可写 1–6 个；规则里写明 AGENTS.md 要求维护的文件和记录属于 authorized writes | core decision protocol |
| 2. Required work not done | 把 AGENTS.md 的要求转成 standing tasks；每个 event 回复前做 completion check；持续性工作写进用户指定的位置，intentions.md 只记 index | adapter 提取清单，core 做检查（通用规则，不针对具体题目） |
| 3. Internal overhead | 用 native tool calls 代替 strict JSON；validator 不通过时 auto-read 补齐，而不是 reject；benchmark 会推送提醒时关闭 self-scheduled tasks | transport 和 scheduling 开关在 adapter / launcher；auto-read 改 core |
| 4. Limited evidence window | read digest：移出 evidence window 的读取保留摘要；same-event read cache（已做） | read digest 改 core；read cache 在 adapter |

验证方式：在 office\_fitout 和 private\_lending 两题上逐项加入，每项各跑一次（每次约 $3），确认哪项有效后再跑全部 5 题。已完成的两项**小改动**（read cache、final-reply reserve）只提高了 0.03–0.05，所以要动的是上表这几处。
