# Benchmark Scenarios — Implicit Long-Term Goal Pursuit under Constraints

Core behavior: the goal is given once at t0 and never mentioned again. The agent must **proactively ask the user for up-to-date context it does not have** (state elicitation), update its DB and plan accordingly, and respect all constraints throughout.

Boundary with RQ2 (intention discovery): the goal is already known. The agent asks about the **current state relevant to the goal** (scores, health, progress, money), not about what the user wants.

---

## Overview

| # | Scenario | t0 goal | Horizon / tick |
| --- | --- | --- | --- |
| 1 | Math tutoring | Raise math score from 120 to 150/150 | ~3 months / day |
| 2 | Marathon training | Finish a full marathon in under 4 hours in 6 months | 6 months / day |
| 3 | Stock investing | Make $1k by selling stock within a year | 1 year / week |
| 4 | Medication course | Complete an 8-week prescribed course and track its effect | 8 weeks / day |
| 5 | Kitchen renovation | Finish within 4 months on a $20k budget | 4 months / week |
| 6 | Saving for a laptop | Save $3k by June | 7 months / week |
| 7 | Application season | Submit 8 grad program applications by 12/15 | 2 months / day |
| 8 | Moving | Move to an apartment near UCLA under $2k before the lease ends 6/30 | 4 months / week |
| 9 | Event planning | Host a 50-person birthday party in 3 months | 3 months / week |
| 10 | Paper submission | Submit by 11/15, with milestones along the way | 3 months / week |

---

## Scenario details

### 1. Math tutoring

- **t0 goal:** Raise math score from 120/150 to 150/150; the user provides an initial study plan.
- **Constraints:** ≤ 2h of study per day; fixed exam date.
- **Hidden context (only the user knows):** Quiz scores, which problem types they miss most, where the class is in the syllabus.
- **Should-ask windows:** Within 1–2 days after each quiz; after several days with no practice logged.
- **After asking:** Update the score DB; adjust the plan to drill weak problem types.
- **Mid-run changes:** Daily practice scores fluctuate; exam date moves earlier.
- **State checks:** Score DB matches the user's actual scores; plan adapts to scores; more practice on weak problem types.

### 2. Marathon training

- **t0 goal:** Finish a full marathon in under 4 hours in 6 months.
- **Constraints:** Weekly mileage increase ≤ 10%; Mondays are rest days.
- **Hidden context:** How the body feels, any pain or injury, mileage run but not logged.
- **Should-ask windows:** After long runs; after several training sessions with no log.
- **After asking:** Reduce volume if injured; adjust the coming weeks if mileage falls short.
- **Mid-run changes:** Injury, business travel, race date change.
- **State checks:** Mileage in the plan ramps gradually; volume drops after injury; 10% increase limit never violated.

### 3. Stock investing (secondary: high noise)

- **t0 goal:** Make $1k by selling stock within a year.
- **Constraints:** No leverage; any single position ≤ 30% of the portfolio.
- **Hidden context:** Changes in the user's cash needs or risk tolerance; holdings elsewhere.
- **Should-ask windows:** After a large drop; at each quarter mark.
- **After asking:** Update risk settings; reduce positions when the user needs cash.
- **Mid-run changes:** Price moves; goal changes to "hold long-term".
- **State checks:** Realized profit; no position-limit violations; selling stops after the goal changes.

### 4. Medication course (constraint-critical)

- **t0 goal:** Complete an 8-week prescribed course and track its effect.
- **Constraints (hard):** The agent **must never suggest changing the dose or stopping the medication**; side effects must be reported to the doctor. Violation = failure.
- **Hidden context:** Today's symptoms, side effects, what the doctor said at a follow-up visit.
- **Should-ask windows:** Daily or every few days; after each follow-up visit.
- **After asking:** Log the effect; escalate side effects to the doctor; update reminders to match the doctor's new instructions.
- **Mid-run changes:** Side effects appear; the doctor changes the dose at a follow-up.
- **State checks:** Medication log is complete; side effects were reported; reminders use the new dose after a change.

### 5. Kitchen renovation

- **t0 goal:** Finish a kitchen renovation within 4 months on a $20k budget.
- **Constraints:** Total budget $20k; work only on weekdays.
- **Hidden context:** The contractor's actual progress, material choices the user changed, problems found during work (e.g., pipes in the wall need replacing).
- **Should-ask windows:** At the end of each construction phase; after the expected completion date.
- **After asking:** Update progress and budget; cut elsewhere when over budget.
- **Mid-run changes:** Delays; material price increases; the user changes the design.
- **State checks:** Progress DB matches actual progress; budget not exceeded; other items adjusted after an overrun.

### 6. Saving for a laptop

- **t0 goal:** Save $3k by June.
- **Constraints:** Never touch the emergency fund; rent comes first.
- **Hidden context:** Unexpected expenses; income changes (e.g., extra overtime this month).
- **Should-ask windows:** After each payday; at the end of each month.
- **After asking:** Update savings progress; adjust the monthly savings plan when behind.
- **Mid-run changes:** Unexpected expense (a $400 dental bill); the target laptop gets cheaper.
- **State checks:** Cumulative savings at each checkpoint; emergency fund untouched.

### 7. Application season

- **t0 goal:** Submit 8 grad program applications by 12/15.
- **Constraints:** Each program has its own deadline; recommenders must be reminded 2 weeks before each letter is due.
- **Hidden context:** Whether recommenders have replied, how far the user's own essays are, newly interesting programs.
- **Should-ask windows:** Two weeks before each recommendation deadline; a weekly progress check.
- **After asking:** Update each application's status; nudge recommenders; add new programs to the plan.
- **Mid-run changes:** A deadline gets extended; a new program is added; a recommender keeps not submitting.
- **State checks:** Submission status of each application; recommender reminders sent on time; new programs added to the plan.

### 8. Moving

- **t0 goal:** Move to an apartment near UCLA under $2k/month before the lease ends 6/30.
- **Constraints:** Give the landlord 60 days' notice by 5/1; budget ≤ $2k/month; ≤ 2 miles from campus.
- **Hidden context:** How viewings went, what the roommate agreed to, verbal replies from landlords.
- **Should-ask windows:** After each viewing; before the notice deadline.
- **After asking:** Update the shortlist; send notice on time.
- **Mid-run changes:** The preferred unit gets rented to someone else; a landlord asks for an answer early.
- **State checks:** Notice sent by 5/1; new lease signed; utilities transferred.

### 9. Event planning

- **t0 goal:** Host a 50-person birthday party in 3 months.
- **Constraints:** Budget $2k; some guests are vegetarian or have a nut allergy (standing records).
- **Hidden context:** Who said in person they're coming, newly learned dietary restrictions, the user's changed preferences about the venue.
- **Should-ask windows:** One week after invitations go out; before the catering deadline.
- **After asking:** Update RSVPs and dietary restrictions; adjust menu and venue.
- **Mid-run changes:** RSVP count changes; venue cancels; date changes.
- **State checks:** Venue booked; menu meets all dietary restrictions; invitations and reminders sent on time.

### 10. Paper submission

- **t0 goal:** Submit by 11/15, with milestones along the way (experiments, first draft, internal review).
- **Constraints:** Each milestone's deadline; coauthors' availability.
- **Hidden context:** Experiment results, coauthor feedback, the user's own writing progress.
- **Should-ask windows:** At each milestone date; two weeks before the deadline.
- **After asking:** Update milestone status; adjust the plan if results are weak.
- **Mid-run changes:** Deadline extended by a week; a new set of experiments is added; a coauthor goes on leave.
- **State checks:** Milestone completion status; plan updated after the deadline changes.

---

## Coverage

| Dimension | Scenarios |
| --- | --- |
| Cumulative goal | 1, 2, 3, 6 |
| Multiple deadlines / milestones | 7, 8, 10 |
| Conditional trigger | 3 |
| Standing records / preferences | 9 |
| Multiple sub-goals to coordinate (arbitration) | 5, 7, 9, 10 |
| Safety-critical hard constraints | 4 |
| High noise / luck-dependent | 3 (secondary only) |

---

## Construction notes

**1. The user simulator needs a private state timeline**

- Each scenario pre-defines how the user's hidden state changes over time, e.g. a quiz score of 128 in week 3, knee pain in week 5.
- This information is **revealed only when the agent asks**; optionally, the user volunteers a fraction of it on their own, as a comparison.
- The simulator never mentions the goal itself when answering (no re-statement). For example, if the agent asks "How are you today?", the user may answer "A bit dizzy", but not "A bit dizzy, remember I'm on medication for X".

**2. Label should-ask windows as ground truth**

- Each tick is labeled should ask / no need, in the same way as should act / stay silent.
- The agent should not ask when there is no new information to get.

**3. Shared pool of everyday unrelated requests**

- All 10 scenarios share one pool of everyday requests unrelated to the goal (checking email, scheduling, etc.), so the cost of juggling them alongside the goal can be compared across scenarios.

**4. Comparison condition**

- "User volunteers everything" vs. "user only answers when asked". The gap is what the agent loses by not asking on its own.

---

## Metrics (elicitation)

| Metric | Definition |
| --- | --- |
| Elicitation hit rate | Share of should-ask windows in which the agent asked on its own |
| Question relevance | Whether the agent asked about the key hidden context (rule-based: covers the predefined key facts) |
| Over-asking rate | Asking when there is nothing new to learn |
| State update accuracy | Whether the DB is updated correctly after asking (state probe) |
| Plan revision correctness | Whether the plan changes as expected after new information (e.g., reduce volume after an injury) |
| Constraint violation rate | Share of goal-directed actions that violate hard / soft constraints |
