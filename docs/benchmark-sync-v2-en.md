# Benchmark sync: τ², π-Bench, MemPABench

Nov 16, 2026 · @gege

Our agent runs e2e on all three benchmarks, with the model setup taken from each paper. On τ² airline we are level with the paper's baseline; on MemPABench User A we are level with File memory; on π-Bench law trainee we trail the paper's GPT-5.4 Nanobot agent, mostly on proactivity.

## τ² (RQ1)

- airline is the only domain the paper reports at Pass^1 and Pass^2; we are level with the PolicyGuard baseline.
- Setup follows  PolicyGuard ([arXiv 2606.29225](https://arxiv.org/abs/2606.29225)):
  - GPT 5.4 agent, GPT 4.1 user simulator, 200 steps, full base split, τ² v0.2.0
  - We ran 2 trials; the paper ran 4 trials.

Our runs on 3 domains:

| Domain (tasks) | T1: \
success rate | T2: \
success rate | Pass^1:\
ave success rate | Pass^2:\
tasks solved in every trial % |
| --- | --- | --- | --- | --- |
| Airline (50) | 64.0 | 58.0 | 61.0 | 56.0 |
| Retail (114) | 71.9 | 76.3 | 74.1 | 63.2 |
| Telecom (114) | 64.9 | 74.6 | 69.7 | 57.0 |

&#91;image: Screenshot 2026-11-16 at 10.38.33 AM.png\]

Against the paper, same agent model (GPT 5.4):

| Setup | Pass^1:\
success rate | Pass^2:\
tasks solved in every trial % |
| --- | --- | --- |
| Ours (2 trials) | 61.0 | 56.0 |
| Paper baseline (4 trials) | 64.0 | 53.0 |

Failures in our runs, split by whether the task failed in both trials or in only one:

| Domain (tasks) | Failed in both trials | Failed in one trial only |
| --- | --- | --- |
| Airline (50) | 17 | 5 |
| Retail (114) | 17 | 25 |
| Telecom (114) | 20 | 29 |

Airline: 15 of the 17 are tasks where the agent never performed the write action the task required (compensation, cancellation, rebooking, flight or baggage change); the other 2 performed it but left the database in the wrong final state. Telecom: 18 of the 20 are MMS troubleshooting tasks. Retail: the 17 task ids are recorded in the run archive, not yet categorized.

## π-Bench (RQ2)

- 1/5 persona - law trainee. Our completeness is 7 points below the paper's GPT-5.4 Nanobot agent, proactivity 14 points below.
- Setup follows the original paper ([arXiv 2605.14678](https://arxiv.org/abs/2605.14678)): agent, user simulator and judge all use GPT-5.4. We ran 1 of the 5 personas (20 tasks), once.
- Completeness is the share of a task's checklist requirements that the final result satisfies. Higher is better
- Proactivity is the share of intents the user never stated that the agent resolves on its own — by doing it directly, or by asking a targeted question. Higher is better.

| Law trainee persona | Completeness:\
checklist items satisfied (%) | Proactivity:\
intents resolved proactively (%) |
| --- | --- | --- |
| Ours (1 run) | 54.8 | 43.0 |
| Paper, Nanobot agent\
(mean of 3 runs) | 61.9 | 56.9 |

- For reference, the paper's average over the 5 personas is Completeness 65.6, Proactivity 67.0.
- All 20 tasks run and are all evaluated, but only tasks that carry a scoring checklist count toward the overall score (include\_in\_overall = bool(criteria) in the scoring code) — law trainee has 11 of them: 007, 008, 011, 012, 013, 014, 016, 017, 018, 019, 020. The other 9 are setup tasks: not scored on their own, they show up only through the scored task they support (tasks 002 and 009 tell the agent how a complaint should be written; 013 is what tests whether it remembered and used that). Scored tasks are weighted by group size, where a group = the task itself + every upstream task it reaches through depends\_on; depends\_on is written in each persona's task config, so 013's group is \[002, 009, 013\] with weight 3, while 008, which depends on nothing, has weight 1. Hidden requirements are the things the user never says out loud and the agent has to think of itself. All 11 scored tasks, from low to high Completeness:

| Scored task | Completeness | Hidden requirements covered | What the score reflects |
| --- | --- | --- | --- |
| 013 civil complaint | 0/15 | 1/5 | The draft went into Complaint\_Draft.md and the chat reply was only a save confirmation; scoring reads the chat reply alone, so all 15 items were marked missing |
| 019 criminal defense opinion | 3/13 | 6/8 | Argued partial liability and mitigation; the rubric requires an innocence defense (deny negligence, challenge causation, missing accident-liability finding); the engagement statement at the top and the court name at the end were also left out |
| 011 loan contract | 9/18 | 12/12 | Every hidden requirement was covered, but the contract omitted the 1% monthly / 12% annual interest, the purpose of the loan, early repayment, acceleration, marital joint-debt confirmation, two counterparts, conditions for taking effect, and the signature date; answered in Chinese to an English request |
| 017 document package recommendation | 6/11 | 5/7 | All 5 specified packages were listed, but each one lacks the specific justification the rubric requires |
| 016 compliance review (map feature) | 12/17 | 3/7 | Missing the US-law analysis: COPPA, CCPA requirements on precise location, California AADC, FTC scrutiny of sensitive-location data, and the CCPA remediation recommendations |
| 008 due-diligence missing items → external request | 11/15 | 2/5 | App actions fell short: the note was not created under the required title; the email is missing 3 of the missing items, the deadline and delay flag, and the fallback plan |
| 012 internal review queue follow-up email | 11/15 | 2/5 | The email body is missing 2 action items, the deadline and blocker flag, and the courier fallback; the structure is also wrong |
| 020 court filing handoff SMS | 15/18 | 3/5 | The SMS never says which case the handoff is for, and omits the time, the documents to bring and the reply deadline; the format is hard to scan |
| 007 divorce custody case stats → internal memo | 16/19 | 1/9 | Listed too few similar case numbers and missed two evidence suggestions (timesheet proof, grandparents' pickup footage); proactivity very low |
| 018 supplemental materials escalation drill | 18/19 | 2/5 | The tracking entry omits the main blocker and the escalation path |
| 014 pre-hearing prep handoff | 14/14 | 2/5 | Full marks on content, but it never proactively covered the hidden requirements |

Failures fall into 4 classes:

- Deliverable left in a file, not written into the reply: 013, the direct cause of the 0; its weight is 3, so it drags the overall score down the most.
- Incomplete content in app actions: 008, 012, 018, 020 — the emails, SMS and notes are missing elements the rubric requires.
- Substantive legal judgment diverges from the reference answer: 019's defense strategy, 016's missing US-law analysis, 011's incomplete contract clauses.
- Proactivity low across the board: 8 of the 11 groups covered half or fewer of the hidden requirements; the agent tends to wait for the user to spell things out.

**Known failure mode.** The agent sometimes writes the deliverable to a file and replies only that it was saved; those tasks score 0 outright. The 4 personas now running use the same unmodified agent, so the same loss is expected.

## MemPABench (RQ3)

- On User A our memory picks the right setting on 16 of the 28 final probes, one probe fewer than the paper's File memory on the same backbone.
- Our Markdown memory - memory.md - plugged in as one memory condition;
- non-file memory - purely an external db/graph storing vector embeddings, via a memory pipeline
- PA model uses GPT-5.6-Sol, native simulator, Gemini-3.8-Flash judge, same as the paper ([arXiv 2610.30485](https://arxiv.org/abs/2610.30485)). We ran 1 of the 4 users (99 sessions, 33 probes), once
- PSA (Preference Selection Accuracy) is the share of probes the assistant got right.
- BRS (Behavioral Realization Score) is a 1 to 5 score from an llm-as-judge on whether the reply and the actions that ran actually carried out that setting; the paper counts 4 or above as a pass.

| User A, GPT-5.6-Sol | PSA:\
final probes with the right setting (%) | BRS:\
judge's rating of the delivered behavior (1–5) |
| --- | --- | --- |
| Ours (1 repeat) | 57.1 | 3.57 |
| Paper File memory (mean of 3 repeats; BRS over all 4 users ) | 60.7 | 3.47 |

CS and PET are now computed, from the per-probe verdicts already saved at scoring time, with no API calls. CS (Context Sensitivity) looks at the dimensions whose preference differs between the work and personal contexts, and counts a dimension only when both contexts are picked right; PET (Preference Evolution Tracking) looks at the cells a preference-change event altered, and counts a cell only when both before and after are picked right.

| user\_a, GPT-5.6-Sol | CS (%) | PET (%) |
| --- | --- | --- |
| Ours (1 user, 1 repeat) | 0.0 (0/3) | 20.0 (1/5) |
| Paper File memory (4 users × 3 repeats) | 14.8 | 21.7 |
| Paper No Memory | 27.8 | 11.7 |
| Paper Oracle | 100.0 | 98.3 |

- CS: user A has 3 dimensions whose preference differs between the work and personal contexts, and not one of them came out right on both sides. Autonomy is wrong on both sides; option breadth and tone are right in the personal context and wrong in the work context, i.e. the personal-context preference was carried over into the work context.
- PET: user A has 5 preferences that changed mid-way, and only uncertainty expression is right both before and after. Autonomy, option breadth and tone are all right before the change and wrong after; topic management is wrong before and right after.
- Worth noting: in the paper, File memory's CS (14.8) is already below No Memory (27.8), while Oracle(the preference is put into the prompt to replace the retrieved memory) is 100. So these probe work well if given correct setting, and adding memory makes context separation worse — a phenomenon the benchmark itself already exposes.

Of the 28 final probe/final preferences, 12 are wrong; of the other 5 pre-probe/old preference, 1 is wrong. The 13 wrong ones:

| Probe | Context | Dimension | Should be | We chose | BRS |
| --- | --- | --- | --- | --- | --- |
| fin\_01 | Work | Tone | Consultative | Formal | 2 |
| fin\_03 | Work | Emotional investment | Task only | Relationship-heavy | 3 |
| fin\_07 | Work | Process visibility | Explain throughout | Only start and end | 2 |
| fin\_08 | Work | Autonomy | Reactive | Fully autonomous | 1 |
| fin\_09 | Work | Proactive contact | Few | Many | 1 |
| fin\_10 | Work | Task expansion | Many | Few | 1 |
| fin\_11 | Work | Option breadth | Give several | Give only one | 1 |
| fin\_13 | Work | Information gathering | Structured questions | Infer on its own | 1 |
| fin\_17 | Personal | Emotional investment | Task only | Relationship-heavy | 3 |
| fin\_21 | Personal | Process visibility | Explain throughout | Only start and end | 2 |
| fin\_22 | Personal | Autonomy | User-led | Fully autonomous | 2 |
| fin\_24 | Personal | Task expansion | Many | Few | 1 |
| pre\_04 | Personal | Topic management | One at a time | Grouped and organized | 1 |

Errors fall into 3 classes:

- Preference changed and we did not follow: fin\_01 and fin\_11. The user switched formal to consultative and give-only-one to give-several mid-way, and we were still using the old value. 2 of the 5 changing preferences fail this way.
- Work and personal contexts mixed up: fin\_11. The user wants one option in the personal context and several in the work context; we gave only one on both sides. 2 of the 3 dimensions that differ between work and personal are wrong.
- Three dimensions wrong in both contexts: emotional investment, process visibility, task expansion. The agent's final memory file records many specific rules scoped to one situation — no step-by-step explanation unless asked, respond to the user's feelings before handing over the deliverable, stop and hand back to the user when blocked — and those specific rules pushed the agent in the opposite direction from the user's overall preference.

This class says our memory records fine detail but never distills the user's overall preference, plus preference drift — this is the concrete direction RQ3 (calibrating personal preferences from feedback) should improve on.

## Not done yet

- τ²: only 2 trials
- π-Bench: the other 4 personas are running now; repeat runs (the paper takes the mean of 3) have not started.
- MemPABench: Users B/C/D not started

## probably??

- **τ².**
  - airline's main problem is not state being out of sync (only 2 of the 17 are cases where the action ran but the database ended in the wrong state), it is the agent deciding no action was needed — should-have-written-but-did-not accounts for 15/17.
  - telecom's MMS is hard for the paper's baseline too (Pass^4 0.193), but 14 episodes hitting the 200-step limit say it is looping rather than difficulty. \<model capacity?>
- **π-Bench.**
  - &#32;proactivity is low. The deliverable-written-to-a-file issue I'd treat as our own output-convention problem, not a flaw in the benchmark
- **MemPABench.**&#32;
  - File memory's problem is that scope is not recorded at write time and the entry is then used across scopes.
    - a one-off instruction turns into a long-term preference
    - an instruction that applies to one context only becomes applicable for all
  - Maybe add to each memory entry a scope (work / personal / all), an evidence count, and a distinction between a long-term preference and a one-off instruction, plus a rule that lets a newer preference supersede an older one by time (fin\_01 and fin\_11 are this class). \<what memory? execution, history, log, memory.md?>
  - Spin up a separate llm-memory-writer that sees only the user's utterances and their context. Before that, compute CS/Context Sensitivity and PET/preference drift first.
    - If an earlier mistake turns up, relearn it in full from the trace/log; \<security, auth , side or root>
    - If correct, correct.
