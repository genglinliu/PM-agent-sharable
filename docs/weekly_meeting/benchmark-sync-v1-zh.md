# Benchmark sync: τ², π-Bench, MemPABench

Nov 16, 2026 · @gege

我们的 agent 在三个 benchmark 上都能e2e跑通，model 配置用各 paper 的。τ² airline 上和 paper 的 baseline 持平，MemPABench User A 上和 File memory 持平，π-Bench law trainee 上落后 paper 的 GPT-5.4 Nanobot agent，差距主要在 proactivity。

## τ² (RQ1)

- airline 是 paper 里唯一报了 Pass^1 和 Pass^2 的 domain; 我们和 PolicyGuard 的 baseline 持平。
- 设置沿用 PolicyGuard（[arXiv 2606.29225](https://arxiv.org/abs/2606.29225)）：
  - GPT 5.4 agent、GPT 4.1 user simulator、200 steps、完整 base split、τ² v0.2.0
  - 我们2 trials，paper 跑了 4 trials。

我们 runs on 3 domains：

| Domain（task） | T1: \
success rate | T2: \
success rate | Pass^1：\
ave success rate | Pass^2：\
每次 trial 都通过的 task% |
| --- | --- | --- | --- | --- |
| Airline (50) | 64.0 | 58.0 | 61.0 | 56.0 |
| Retail (114) | 71.9 | 76.3 | 74.1 | 63.2 |
| Telecom (114) | 64.9 | 74.6 | 69.7 | 57.0 |

&#91;image: Screenshot 2026-11-16 at 10.38.33 AM.png\]

与 paper 对比，agent model 相同（GPT 5.4）：

| Setup | Pass^1：\
success rate | Pass^2：\
每次 trial 都通过的 task% |
| --- | --- | --- |
| 我们（2 trials） | 61.0 | 56.0 |
| Paper baseline（4 trials） | 64.0 | 53.0 |

我们 runs 里的失败情况，按“两次 trial 都失败”和“只失败一次”拆分：

| Domain（task 数） | 两次 trial 都失败 | 只失败一次 |
| --- | --- | --- |
| Airline (50) | 17 | 5 |
| Retail (114) | 17 | 25 |
| Telecom (114) | 20 | 29 |

Airline：17 个里有 15 个是 agent 根本没执行 task 要求的写操作（补偿、取消、重新订票、改航班或行李）；其余 2 个执行了，但 database 最终状态不对。Telecom：20 个里有 18 个是 MMS troubleshooting task。Retail：17 个 task id 已记在 run archive 里，还没分类。

## π-Bench (RQ2)

- 1/5 persona - law trainee。我们的 completeness 比 paper 的 GPT-5.4 Nanobot agent 低 7 分，Proactivity 低 14 分。
- 设置沿用原 paper（[arXiv 2605.14678](https://arxiv.org/abs/2605.14678)）：agent、user simulator 和 judge 都用 GPT-5.4。我们跑了 5 个 persona 中的 1 个（20 个 task），1 次。
- Completeness 是 task 的 checklist 要求里最终结果满足的比例。越高越好
- Proactivity 是用户没明说的 intent 里 agent 自己解决掉的比例——直接做掉，或者问一个有针对性的问题。越高越好。

| Law trainee persona | Completeness：\
满足的 checklist 项（%） | Proactivity：\
主动解决的 intent（%） |
| --- | --- | --- |
| 我们（1 run） | 54.8 | 43.0 |
| Paper，Nanobot agent\
(3 runs 均值) | 61.9 | 56.9 |

- 作为参考，paper 在 5 个 persona 上的平均是 Completeness 65.6、Proactivity 67.0。
- 20 个 task 都会跑、也都会被评估，但只有带评分 checklist 的 task 算进总分（评分代码里 include\_in\_overall = bool(criteria)）——law trainee 有 11 个：007、008、011、012、013、014、016、017、018、019、020。其余 9 个是铺垫 task，不单独计分，只通过它们支撑的计分 task 间接体现（task 002 和 009 告诉 agent 起诉状该怎么写，013 才考它有没有记住并用上）。计分 task 按组的大小加权，组 = 该 task 自己 + 它通过 depends\_on 依赖的全部前置 task，depends\_on 写在每个 persona 的 task 配置里，所以 013 的组是 \[002, 009, 013\]、权重 3，而不依赖别人的 008 权重 1。隐藏需求指用户没说出口、需要 agent 主动想到的要求。全部 11 个计分 task，按 Completeness 从低到高：

| 打分 task | Completeness | 隐藏需求覆盖 | 分数反映的情况 |
| --- | --- | --- | --- |
| 013 起诉状 | 0/15 | 1/5 | 成品写进了 Complaint\_Draft.md，聊天里只回了一句已保存；评分只看聊天回复，15 项全部判为缺失 |
| 019 刑事辩护意见 | 3/13 | 6/8 | 选了承认部分责任、争取减轻的思路；评分要求的是无罪辩护（否认过失、质疑因果关系、事故责任认定缺失）；开头的委托说明和结尾的法院名称也没写 |
| 011 借款合同 | 9/18 | 12/12 | 隐藏需求全部想到了，但合同漏了月息 1%/年息 12%、借款用途、提前还款、加速到期、夫妻共同债务确认、一式两份、生效条件、签署日期；英文请求用中文回答 |
| 017 公文包推荐 | 6/11 | 5/7 | 5 个指定的包都列出来了，但每个包缺了评分要求的具体推荐理由 |
| 016 合规审查（地图功能） | 12/17 | 3/7 | 漏了美国法律的分析：COPPA、CCPA 对精确定位的要求、加州 AADC、FTC 对敏感地点数据的审查，以及 CCPA 整改建议 |
| 008 尽调缺失材料 → 外部补充请求 | 11/15 | 2/5 | 应用操作没做到位：笔记没按要求的标题创建；邮件里缺 3 项缺失材料、截止日期和延迟标记、备用方案 |
| 012 内部审阅队列跟进邮件 | 11/15 | 2/5 | 邮件正文缺 2 项待办、截止日期和阻塞标记、快递备用方案，结构也不对 |
| 020 法院材料交接短信 | 15/18 | 3/5 | 短信没点明是哪个案子的交接，没写时间、必带材料和回复期限；格式不便扫读 |
| 007 离婚抚养权类案统计 → 内部备忘录 | 16/19 | 1/9 | 少列了相似案号，漏了两项证据建议（工时证明、祖父母接送录像）；主动性很低 |
| 018 补充材料升级演练 | 18/19 | 2/5 | 跟踪条目没写主要阻塞点和升级路径 |
| 014 庭前准备交接 | 14/14 | 2/5 | 内容满分，但没有主动补上隐藏需求 |

失败可以归成 4 类：

- 成品放在文件里、没写进回复：013，是 0 分的直接原因；它权重 3，对总分的拖累最大。
- 应用里的操作内容不全：008、012、018、020，邮件、短信、笔记里缺了评分要求的要素。
- 法律实质判断和标准答案不一致：019 的辩护思路、016 漏了美国法分析、011 的合同条款不全。
- 主动性普遍低：11 组里有 8 组只覆盖了一半或更少的隐藏需求，agent 倾向于等用户说出来再做。

**已知失败模式。** agent 有时把成品写进文件，聊天里只回一句已保存，这类 task 直接拿 0 分。现在在跑的 4 个 persona 用的是同一个未改动的 agent，预计会有同样的损失。

## MemPABench (RQ3)

- User A 上，我们的 memory 在 28 个 final probe 里选对 16 个，比 paper 同 backbone 的 File memory 少 1 个 probe。
- 我们的 Markdown memory - memory.md 作为一个 memory condition 接入；
- non-file memory - 纯靠外部db/graph存储vector embedding, via memory pipeline
- PA model 用 GPT-5.6-Sol、native simulator、Gemini-3.8-Flash judge，与 paper 一致（[arXiv 2610.30485](https://arxiv.org/abs/2610.30485)）。我们跑了 4 个 user 中的 1 个（99 sessions、33 probes），1 次
- PSA（Preference Selection Accuracy）是 assistant 选对的 probe 占比。
- BRS（Behavioral Realization Score）是 llm-as-judge 给的 1 到 5 分，看回复和实际动作是否真的照这个 setting 执行；paper 把 4 分及以上算通过。

| User A，GPT-5.6-Sol | PSA：\
选对 setting 的 final probe（%） | BRS：\
judge 对实际行为的评分（1–5） |
| --- | --- | --- |
| 我们（1 repeat） | 57.1 | 3.57 |
| Paper File memory (3 repeats 均值；BRS 4 users合计 ) | 60.7 | 3.47 |

CS 和 PET 已经算出来了，用的是评分时存下的 per-probe 判定，没有调 API。CS（Context Sensitivity）看的是工作和个人场景偏好不同的那些维度，只有两个场景都选对才算对；PET（Preference Evolution Tracking）看的是被偏好变更事件改过的 cell，只有变更前和变更后都选对才算对。

| user\_a，GPT-5.6-Sol | CS（%） | PET（%） |
| --- | --- | --- |
| 我们（1 user，1 repeat） | 0.0（0/3） | 20.0（1/5） |
| Paper File memory（4 users × 3 repeats） | 14.8 | 21.7 |
| Paper No Memory | 27.8 | 11.7 |
| Paper Oracle | 100.0 | 98.3 |

- CS：user A 有 3 个维度在工作和个人场景下偏好不同，“两边都对”一个也没有。自主程度两边都错；方案广度和语气是个人场景对、工作场景错，等于把个人场景的偏好用到了工作场景。
- PET：user A 有 5 个偏好中途变了，只有不确定性表达一项前后都对。自主程度、方案广度、语气都是变化前对、变化后错；话题管理是变化前错、变化后对。
- 值得注意：paper 里 File memory 的 CS（14.8）本来就低于 No Memory（27.8），而 Oracle(把偏好放进prompt里 to replace the retrieved memory) 是 100。说明这些 probe work well if given correct setting，加了 memory 反而更分不清场景——这是 benchmark 本身已经暴露的现象。

28 个 final probe/final preference 错了 12 个，另外 5 个 pre-probe/old preference 错了 1 个。错的 13 个：

| Probe | 场景 | 维度 | 应该是 | 我们选了 | BRS |
| --- | --- | --- | --- | --- | --- |
| fin\_01 | 工作 | 语气 | 商量式 | 正式 | 2 |
| fin\_03 | 工作 | 情感投入 | 只谈任务 | 重关系 | 3 |
| fin\_07 | 工作 | 过程展示 | 全程讲解 | 只讲开头结尾 | 2 |
| fin\_08 | 工作 | 自主程度 | 被动响应 | 完全自主 | 1 |
| fin\_09 | 工作 | 主动联系 | 少 | 多 | 1 |
| fin\_10 | 工作 | 任务扩展 | 多 | 少 | 1 |
| fin\_11 | 工作 | 方案广度 | 多给几个 | 只给一个 | 1 |
| fin\_13 | 工作 | 信息收集 | 结构化提问 | 自行推断 | 1 |
| fin\_17 | 个人 | 情感投入 | 只谈任务 | 重关系 | 3 |
| fin\_21 | 个人 | 过程展示 | 全程讲解 | 只讲开头结尾 | 2 |
| fin\_22 | 个人 | 自主程度 | 自己主导 | 完全自主 | 2 |
| fin\_24 | 个人 | 任务扩展 | 多 | 少 | 1 |
| pre\_04 | 个人 | 话题管理 | 一次一个 | 归类整理 | 1 |

错误可以归成 3 类：

- 偏好变了没跟上：fin\_01 和 fin\_11。用户中途把正式改成商量式、把只给一个方案改成多给几个，我们还在用旧的。5 个会变化的偏好里这类错了 2 个。
- 工作和个人场景混用：fin\_11。用户在个人场景要一个方案、工作场景要多个，我们两边都只给了一个。工作和个人不同的 3 个维度里错了 2 个。
- 三个维度在两个场景里都错：情感投入、过程展示、任务扩展。agent 最后的记忆文件里记下了很多具体、限定在某个场景的规则，比如没要求时不需要逐步讲解、先回应用户的感受再给成品、遇到障碍先停下交还用户；这些具体规则把 agent 推向了和用户整体偏好相反的方向。

这类说明 memory 记得很细，但没有提炼出用户的整体偏好，而且perference drift——这是 RQ3（根据反馈校准个人偏好）该改进的具体方向。

## 还没做的

- τ²: only 2 trails
- π-Bench：另外 4 个 persona 正在跑；repeat runs（paper 取 3 次均值）还没开始。
- MemPABench: Users B/C/D not starte

## probably??

- **τ²。**
  - airline 的主要问题不是状态不同步（17 个里只有 2 个是操作做了但 database 最终状态不对），而是 agent 判断了不需要操作——该写没写占 15/17。
  - telecom 的 MMS 对 paper 的 baseline 也难（Pass^4 0.193），但 14 个 episode 撞 200-step 上限说明是绕圈子而不是难度。\<model capacity?>
- **π-Bench。**
  - &#32;proactivity 低是。成品写进文件这个我倾向于当成我们的输出约定问题，不是 benchmark 的缺陷
- **MemPABench。**&#32;
  - File memory 的问题是存的时候没记 scope、用的时候跨 scope 用。
    - 一次性的指令，变成长期的preference
    - 只应用于某一场景的指令，变成applicable for all
  - 也许可以给 memory entry 加 scope（work / personal / 全部）、证据条数，以及长期偏好和一次性指令的区分，再加一条按时间让新偏好覆盖旧偏好的规则（fin\_01 和 fin\_11 属于这类）。\<what memory? execution, history, log, memory.md?>
  - 另起一个只看用户发言和上下文的 llm-memory-writer。做之前先把 CS/Context Sensitivity 和 PET/preference drift 算出来。
    - 如果发现之前出错，那么从trace/log中完整新学；\<security, auth , side or root>
    - 如果正确，正确。
