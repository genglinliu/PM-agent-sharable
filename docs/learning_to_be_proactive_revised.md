# Learning Proactivity in Language Agents

## 1. Motivation

Language agents can plan, use tools, and complete complex tasks with increasing autonomy. Most interactions still begin with an explicit task from the user. In a dynamic environment, however, new tasks can arise from an existing goal as the world changes.

Consider an agent that helps a researcher prepare for a conference. The researcher wants to arrive before the presentation. An airline later changes the flight schedule. A proactive agent should identify the risk, investigate alternatives, and seek approval for a new itinerary before the available options expire. The original goal provides the basis for each of these decisions.

This capability is fundamental to sustained agency. Users cannot specify every future task when they delegate a long-term goal. An agent must independently identify the conditions required to achieve the goal, monitor relevant changes, and decide when to act.

**Research question:** Can language agents learn to discover and pursue valuable instrumental goals through reinforcement learning from verifiable outcomes?

## 2. Definition of Proactivity

Research in psychology provides a theoretical basis for proactivity. [Bandura (2001)](https://doi.org/10.1146/annurev.psych.52.1.1) identifies intentionality and forethought as core properties of human agency. [Parker et al. (2010)](https://doi.org/10.1177/0149206310363732) describe proactivity through two processes: proactive goal generation and proactive goal striving. [Lieder and Iwama (2021)](https://doi.org/10.3758/s13415-021-00884-y) relate proactive cognitive control to the value of forming and retrieving intentions for future situations.

We define **proactivity** as the capacity to anticipate future states, independently identify opportunities for goal-directed action, and initiate behavior to shape those states.

Three related capabilities form a progression:

| Capability | Decision problem |
|---|---|
| Execution autonomy | Given a task, how should the agent complete it? |
| Prospective memory | Given an intention, when should the agent realize it? |
| Proactivity | Given a persistent goal and an evolving world, what intentions should the agent form and pursue? |

Our prior work on [PM-Bench](https://arxiv.org/abs/2607.12385) studies prospective memory in language agents. This project extends that direction to the formation of intentions. We focus on explicit high-level user goals from which the agent must derive implicit instrumental goals. The agent must also determine whether an opportunity justifies intervention and when to reconsider its decision.

## 3. Recent Progress and Research Gap

Recent research on personal agents increasingly addresses persistent goals, latent needs, and autonomous initiation. [PROBE](https://arxiv.org/abs/2510.19771), [HALO](https://arxiv.org/abs/2610.39086), and [ρ-Bench](https://arxiv.org/abs/2612.03181) study proactive task discovery and assistance. [ARE / Gaia2](https://facebookresearch.github.io/meta-agents-research-environments/) and [VibeLifeBench](https://arxiv.org/abs/2608.10875) provide dynamic environments for extended agent interactions. [ProActor](https://aclanthology.org/2026.acl-long.832/) and [Proactivity-Gym](https://arxiv.org/abs/2609.37267) explore proactive decision-making and its evaluation or learning.

MatrAIx's [PersonalAgentEval](https://personalagenteval.com/) reports an average proactivity score of 35.2 across 40 personal-agent configurations, compared with 67.2 for execution. Proactivity receives the lowest score among the eight evaluated dimensions. These results motivate a systematic investigation of the mechanisms that support initiative.

Current always-on systems such as [Nanobot](https://github.com/HKUDS/nanobot) and [OpenClaw](https://github.com/openclaw/openclaw) provide persistent memory, scheduled inference, and event monitoring. These mechanisms enable future computation. The model must still determine which events matter, when to allocate computation, and which actions advance the user's goal.

Our research focuses on learning this decision policy. We hypothesize that post-training can improve proactive goal discovery, information acquisition, intervention, and self-scheduling under a minimal runtime. We will study how model scale, targeted training, and engineered harnesses contribute to these capabilities.

## 4. Problem Formulation

Let $g$ denote a persistent user goal. Let $\Phi_g=\{\phi_1,\ldots,\phi_n\}$ denote its instrumental requirements, where $n$ is the number of requirements and each $\phi_i$ is a condition relevant to achieving $g$, indexed by $i=1,\ldots,n$. The agent identifies these conditions and assesses whether current or anticipated world states support them. This process reveals latent needs and opportunities for action.

The environment is partially observable. At time $t$, let $s_t$ denote the true world state and $h_t$ the history of observations and actions available to the agent. The belief $b_t(s)=P(s_t=s\mid h_t,g)$ is the conditional probability that the current state equals a possible state $s$, given the history and goal.

Consider a single-step decision with a fixed set of feasible actions $\mathcal A$. Let $u_g(s,a)$ denote the utility of taking action $a\in\mathcal A$ in state $s$ with respect to goal $g$. The expected value of perfect information defines the decision-relevant information gap:

$$
\mathcal G(b_t,g)=
\mathbb E_{s\sim b_t}\left[\max_{a\in\mathcal A}u_g(s,a)\right]
-\max_{a\in\mathcal A}\mathbb E_{s\sim b_t}[u_g(s,a)].
$$

Here, $\mathbb E_{s\sim b_t}$ denotes expectation over states drawn from the belief $b_t$. The first term gives the expected utility when the agent knows the true state before selecting an action. The second gives the best expected utility under its current belief. Both terms use the same action set and utility function. The resulting gap $\mathcal G(b_t,g)$ measures the value of resolving all state uncertainty for this decision. The agent should acquire information when its expected improvement in decision utility exceeds its total acquisition cost.

For sequential decisions, let $\pi_\theta(a_t\mid h_t,g)$ denote the probability that a policy with parameters $\theta$ selects action $a_t$ at time $t$, given the available history and goal. Actions include reasoning, observation, intervention, requests for approval, scheduling, and waiting. Let $\tau$ denote an episode trajectory of world states and actions up to termination. Let $U_g(\tau)$ denote the utility of the resulting outcomes for goal $g$, and let $C(\tau)$ denote the total cost of the trajectory. We define the expected net utility $J_g$ and optimize the policy parameters:

$$
\max_\theta J_g(\pi_\theta),\qquad
J_g(\pi_\theta)=
\mathbb E_{\tau\sim\pi_\theta}[U_g(\tau)-C(\tau)].
$$

The expectation covers trajectories generated by the policy and the stochastic environment under the scenario distribution for goal $g$. Optimization is subject to authorization and safety constraints. The cost $C(\tau)$ includes computation, information acquisition, intervention, and user attention. Each cost enters the objective once. This objective supports timely intervention and appropriate restraint.

## 5. Environment Design

Our primary approach is to build a fully controllable, lightweight game simulator for LLM agents. We draw on the programmatic verification used in [Terminal-Bench](https://arxiv.org/abs/2601.11868) and the procedural environment generation used in [Crafter](https://arxiv.org/abs/2109.06780).

The simulator will contain persistent user goals, causal world dynamics, partial observations, structured tools, action costs, permissions, and a programmatic reward function. World time advances independently of model inference. The agent receives the high-level goal and discovers relevant tasks through interaction.

A candidate environment is a workshop with orders, inventory, equipment, suppliers, and delivery deadlines. The user wants to complete orders on time while controlling costs. A shipment may arrive too late for production. The agent can investigate the risk, order backup materials, request approval, or wait.

Let $c$ be the fixed cost of a backup order, $L$ the loss from missing the deadline, and $p$ the increase in the probability of meeting the deadline due to the backup order compared with waiting. Assume that the order has no other effects on utility. Its expected net benefit $\Delta Q$ relative to waiting is

$$
\Delta Q=pL-c.
$$

All utility and cost terms use the same units. A positive $\Delta Q$ favors the backup order over waiting, provided that the order is authorized.

We can vary the goal, delay probability, cost, deadline, and available information independently. We can also generate temporary discounts, equipment failures, and opportunities to coordinate orders. Some scenarios will favor immediate action. Others will favor further investigation or waiting.

This design isolates proactive decisions from complex software execution. It also supports low-cost rollouts, reproducible experiments, and counterfactual simulation. Realistic personal-agent environments can serve as a subsequent test of transfer.

## 6. Learning Proactivity

We will first apply reinforcement learning with verifiable rewards (RLVR) to optimize episode-level net utility. The simulator verifies the consequences of the agent's actions and supplies a reward without requiring explicit labels for intermediate tasks.

We will then investigate counterfactual supervision to improve credit assignment. At time $t$, consider a candidate action $a$ and a specified waiting action $\mathrm{wait}$ that advances time by a fixed interval. Let $\pi$ denote the continuation policy used after either initial action. Let $Q_g^\pi(h_t,a)$ denote the expected net utility from the decision at history $h_t$ until episode termination, conditional on taking action $a$ first and then following $\pi$ under goal $g$. Define $Q_g^\pi(h_t,\mathrm{wait})$ in the same way for the waiting action. The marginal value $\Delta_g^\pi(h_t,a)$ of acting relative to waiting is

$$
\Delta_g^\pi(h_t,a)=Q_g^\pi(h_t,a)-Q_g^\pi(h_t,\mathrm{wait}).
$$

Both values average over the possible current states and future events conditional on the available history and goal. Each branch permits subsequent decisions. We can estimate the difference through paired simulator rollouts with matched initial states and exogenous randomness. This approach builds on counterfactual reinforcement learning, including [Look Back](https://arxiv.org/abs/2611.29259).

Counterfactual simulation also enables the study of missed decision opportunities. For example, an agent may schedule its next inference after a valuable opportunity has expired. Alternative schedules allow us to estimate the value of earlier activation and assign feedback to the original scheduling decision. Training targets must reflect the information available at that decision point.

The runtime will provide persistence, tools, a clock, and event-based scheduling. The learned policy will determine when to observe, act, sleep, or arrange future inference. We will compare direct RLVR with counterfactual supervision and evaluate their sample efficiency.

## 7. Experiments and Expected Contributions

We propose three stages:

1. **Characterize proactivity.** Compare agents given explicit intermediate tasks with agents given only persistent goals. Control observations, tools, and activation opportunities. Measure the discovery gap and isolate failures in information acquisition, timing, and execution.
2. **Develop a verifiable learning environment.** Build a procedurally generated simulator with matched scenario variants, programmatic rewards, and counterfactual branching. Test sensitivity to goals, causal dependencies, intervention costs, and permissions.
3. **Train and evaluate proactive policies.** Compare base and trained models under minimal and engineered harnesses at matched resource budgets. Evaluate net utility, missed opportunities, unnecessary interventions, scheduling efficiency, and generalization to unseen goals and causal structures.

The central hypothesis is that language agents can learn to generate useful intentions and regulate their future cognition through feedback from long-term consequences. The proposed experiments will establish which aspects of proactivity benefit from model training and which benefit from external decision mechanisms.
