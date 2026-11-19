# Bedrock Claude Backend Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Route Bedrock Claude model IDs to a new `BedrockClient`, keeping OpenAI unchanged and allowing mixed runs.

**Architecture:** `BedrockClient` (Converse API + one forced tool whose input schema is the requested schema) mirrors `OpenAIClient._json`. `make_client()` chooses the client from the model ID. Three call sites switch to the factory.

**Tech Stack:** Python 3.11, boto3/botocore 1.44.0 (optional, lazy import), unittest.

**Spec:** `docs/superpowers/specs/2026-11-19-bedrock-client-design.md`

## Global Constraints

- No credentials, account IDs, profile names or regions in code. Use `boto3.Session()` with the default chain only.
- Single attempt, `read_timeout=60`; no new retries.
- Prompts, schemas, scoring and protocols unchanged; OpenAI request body unchanged.
- boto3 imported lazily; `make test` must pass without boto3 installed.
- Usage keys are `input_tokens`, `output_tokens`, `total_tokens`; hook payload includes `provider`.
- Pin: `bedrock = ["boto3==1.44.0"]`.

## Review Focus

- A Claude reply that ends with `stop_reason == "max_tokens"` must raise, not return partial tool input. Test: `test_max_tokens_raises`.
- A reply with no `toolUse` block (text only) must raise `RuntimeError` and still call the hook with the raw body. Test: `test_missing_tool_use_raises_after_hook`.
- Schema names with dots or spaces (e.g. `personal_world_agent`, `tau2_user`) must become valid Bedrock tool names `[a-zA-Z0-9_-]{1,64}`. Test: `test_tool_name_sanitized`.
- The hook payload must not contain `ResponseMetadata.HTTPHeaders`. Test: `test_hook_strips_headers`.
- A Claude run with a nonexistent `--key-file` must not read the key file. Test: `test_bedrock_ignores_key_file`.

---

### Task 1: BedrockClient and factory

**Files:**
- Create: `src/prospective_control/bedrock.py`
- Modify: `src/prospective_control/agent.py` (add `provider`, `is_bedrock_model`, `make_client`)
- Modify: `pyproject.toml` (optional extra)
- Test: `tests/test_bedrock_client.py`

**Interfaces:**
- Produces: `BedrockClient(model: str, key_file=None, response_hook=None, runtime=None)`. `runtime` is an injected bedrock-runtime client for tests. `._json(name, schema, instructions, payload, max_output_tokens=1200) -> dict`, `.usage`, `.reasoning_effort`.
- Produces: `is_bedrock_model(model: str) -> bool`, `make_client(model, key_file, response_hook=None)`.

- [ ] **Step 1:** Write tests with a fake runtime whose `converse(**kw)` records the kwargs and returns a canned response. Assertions:
  - `system == [{"text": instructions}]`
  - the user message text is `json.dumps(payload, ensure_ascii=False)`
  - `toolConfig.tools[0].toolSpec.inputSchema.json == schema`
  - `toolChoice == {"tool": {"name": <tool>}}`
  - `inferenceConfig.maxTokens == max_output_tokens`
  - the returned dict equals the toolUse input
  - usage is `{calls:1, input_tokens:11, output_tokens:7}`
  - the hook gets `provider "bedrock"`, the requested model, `stop_reason`, `usage {input_tokens, output_tokens, total_tokens}` and `reasoning_effort_applied: False`

  Also cover routing: these return True:
  - `global.anthropic.claude-sonnet-5-5`
  - `us.anthropic.x`
  - `anthropic.claude-x`
  - `arn:aws:bedrock:us-east-2:1:inference-profile/x`

  `gpt-6-luna` returns False. `make_client('gpt-6-luna', path)` returns an `OpenAIClient`. Add the Review Focus tests above.
- [ ] **Step 2:** Run `PYTHONPATH=src:. .venv-core/bin/python -m unittest tests.test_bedrock_client -v`. Expect a failure (import error).
- [ ] **Step 3:** Implement. The default runtime is `boto3.Session().client("bedrock-runtime", config=Config(read_timeout=60, connect_timeout=10, retries={"total_max_attempts": 1, "mode": "standard"}))`. If boto3 is missing, raise `RuntimeError` naming `uv pip install boto3==1.44.0`. For tool names, replace `[^A-Za-z0-9_-]` with `_` and truncate to 64 characters. In `OpenAIClient`, add `"provider": "openai"` to the hook payload.
- [ ] **Step 4:** Rerun the tests and `make test`. Expect all to pass.

### Task 2: Switch call sites, tests and docs

**Files:**
- Modify: `src/prospective_control/personal_world/model.py` (`factory=make_client`)
- Modify: `adapters/tau2/user.py` and `src/prospective_control/human_workspace/characters.py` (`OpenAIClient(...)` becomes `make_client(...)`)
- Modify: `README.md` and `docs/core.md` (Bedrock section)

- [ ] **Step 1:** Make the swaps. Then `grep -rn "OpenAIClient(" src adapters experiments` should show only the factory.
- [ ] **Step 2:** Run `make test`. Expect it to pass. `test_runtime_core` injects its own factory, so it is unaffected.
- [ ] **Step 3:** Docs: model ID routing, the `AWS_PROFILE`/`AWS_REGION` override, the extra install, that `--key-file` is needed only for OpenAI models, and the smoke command.
- [ ] **Step 4 (paid, user OK required):** `bash experiments/RQ1/run_core_benchmark.sh pmbench --max-steps 2 --model global.anthropic.claude-sonnet-5-5`.
