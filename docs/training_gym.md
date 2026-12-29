# Personal-agent training gym

The RQ2 gym ports the venue-change scenario from primary repository commit
`20cac31`. It uses the sharable CoreAgent and native ARE Calendar and Mail apps.
Both rollouts start from the same saved world, simulated clock and agent checkpoint
for a given scenario seed. The organizer confirms the move in one branch and
describes a tentative venue in the other. A deterministic simulated user gives
feedback based on the actual calendar state. The judge checks mail reads,
calendar location and time, and premature writes.

## Run

Install Python 3.11 and uv, then prepare the pinned ARE environment.

```sh
make setup-web
make training-gym ARGS="--prepare-only"
make training-gym ARGS="--model gpt-6-luna --seed 7 --key-file /absolute/path/to/openai-key.txt"
```

Preparation verifies native state restoration and the CoreAgent forks with zero
model calls. The live command uses the OpenAI Responses API. The default key path
is `credentials/.api_key_openai.txt` and the default model is `gpt-5-mini`. Use
`--branches confirmed` for one branch. The defaults allow up to six decisions
before feedback and two after. The scenario seed controls the synthetic world.
The API receives no model seed.

## Evidence

Each run writes `report.md`, `trajectories.json`, `scores.json`, `usage.json`,
`decision_examples.json`, and `artifacts.json` under
`outputs/RQ2/personal_agent_gym/`. The examples are unreviewed training
candidates. The scenario is developer-visible and both branches share one
template. The score covers calendar behavior and excludes preference retention.

Exact audit ledgers, checkpoints and prompt/response traffic are in the
verified archive referenced by `artifacts.json`. Restore after `git lfs pull`.

```sh
python3 experiments/RQ2/manage_artifacts.py verify --manifest <manifest-path>
python3 experiments/RQ2/manage_artifacts.py restore --manifest <manifest-path> --destination /tmp/gym-evidence
```

See the [12-trajectory GPT-6 Luna smoke report](analysis/2026_12_06/training_gym_gpt_6_luna.md).
