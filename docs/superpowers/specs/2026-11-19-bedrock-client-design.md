# Bedrock (Claude) model backend — short design

## Intent

Run the shared core and the benchmark launchers on Claude models through AWS
Bedrock as well as on OpenAI GPT models, side by side. One run may mix
backends, for example a Claude agent with a GPT τ² user simulator. AWS
credentials come from the machine's configuration and are never written into
the repository.

## Goals

- Pass a Bedrock Claude ID such as `global.anthropic.claude-sonnet-5-5` to the
  existing `--model` or `--user-model` flag, and that call runs on Bedrock.
- OpenAI behavior stays unchanged.
- Claude-only runs need no OpenAI key file.
- Every recorded `model.response` says which provider served it, and its usage
  uses the same `input_tokens` / `output_tokens` keys as today.

## Non-goals and anti-goals

- No credentials, account IDs, profile names or regions anywhere in the code.
- No new retry behavior. The current contract is no retries and a 60 s timeout.
- No change to the prompts, schemas, scoring or benchmark protocols.
- No paid reruns of earlier evidence.
- Anti-goal: a Claude reply that skips the schema validation GPT replies go through.

## Approaches

- **A. Choose the backend from the model ID (picked).** One factory sends
  Bedrock-style IDs to Bedrock and everything else to OpenAI. There are no
  new flags, mixing backends works automatically, and the name alone decides
  the backend, so a model can't be paired with the wrong one.
- B. An explicit `--provider` flag. This needs plumbing through four launchers
  plus a second τ² flag, and allows provider/model mismatches.
- C. A `bedrock:` prefix on the model string. This gives non-standard model
  names that end up in recorded artifacts.

## Design

1. **`BedrockClient`** goes in a new module `src/prospective_control/bedrock.py`.
   It has the same interface as `OpenAIClient`: `_json(name, schema,
   instructions, payload, max_output_tokens)`, plus `usage`,
   `reasoning_effort` and `response_hook`. It works as follows:
   - It uses the Bedrock Runtime Converse API. The system prompt is the
     instructions, and the user message is the JSON payload.
   - Structured output uses Converse `outputConfig.textFormat`
     (`json_schema`, with the requested schema). Existing callers still
     validate the reply with jsonschema. *Revised during implementation:* the
     forced-tool approach was rejected by Bedrock for
     `global.anthropic.claude-sonnet-5-5` ("tool_choice: type tool and any are
     not supported for this model").
   - `boto3` is imported lazily, so the core still installs and tests without it.
   - It creates the session with `boto3.Session()`, which follows the standard
     AWS chain: `AWS_PROFILE`, `AWS_REGION`/`AWS_DEFAULT_REGION`,
     `~/.aws/config`, and the instance or IAM role. On this machine that is the
     IAM role in `us-east-2`. To use another profile, prefix the command with
     `AWS_PROFILE=name`.
   - It uses a botocore config with `read_timeout=60` and a single attempt,
     which matches the existing no-retry contract.
   - It normalizes usage to `input_tokens` / `output_tokens` / `total_tokens`.
     The hook receives `provider: "bedrock"`, the requested model, the stop
     reason and the response body without HTTP headers.
   - *Revised after the first smoke run:* the core agent's compact-protocol
     schema exceeds Bedrock's grammar limit ("The compiled grammar is too
     large"). Each operation variant fits alone, but read+commit+reply together
     do not. For such schemas the client sends one non-strict tool (tool choice
     `auto`) with the schema. A prompt-only fallback was tried first and
     rejected: Claude replied with `<invoke>` markup instead of JSON. Rejected
     schemas are remembered per client, and the mode is recorded as
     `structured_output`.
   - `reasoning_effort` (default `low`) is sent as `outputConfig.effort`.
   - Region: `session.region_name`, falling back to `AWS_REGION`. The pinned
     botocore 1.44 reads only `AWS_DEFAULT_REGION` and the config file, and
     this host sets only `AWS_REGION`.
2. **Factory:** `make_client(model, key_file, response_hook=None)` goes in
   `src/prospective_control/agent.py`.
   - An ID routes to Bedrock when it contains `anthropic.` (bare,
     `us.`/`eu.`/`apac.`/`global.` inference profiles) or starts with
     `arn:aws:bedrock:`. Everything else routes to `OpenAIClient`.
   - `OpenAIClient` adds `provider: "openai"` to its hook payload.
3. **Call sites switched to the factory:**
   - `Model` (default `factory`), in `personal_world/model.py`
   - the τ² `ResponsesUser`, in `adapters/tau2/user.py`
   - supporting characters, in `human_workspace/characters.py`

   The launchers keep `--key-file`. It is only read when an OpenAI model is used.
4. **Dependencies:**
   - Add an optional extra `bedrock = ["boto3==1.44.0"]` in `pyproject.toml`
     (the same pin as `rq1_core_requirements.lock.txt`).
   - `.venv-rq1` already includes boto3.
   - A missing boto3 raises a clear error naming the install command.
5. **Tests:** offline unit tests with a fake Bedrock client. They cover:
   - routing
   - the request shape (system, tool schema, forced choice, max tokens)
   - tool-input extraction
   - usage normalization
   - the hook payload, with no headers or credentials
   - region fallback
   - errors for missing output text, `max_tokens` truncation and missing boto3

   Then `make test`.
6. **Docs:** Add a short Bedrock section to `README.md` and `docs/core.md`
   with validated commands.
7. **Validation:** one paid smoke run,
   `bash experiments/RQ1/run_core_benchmark.sh pmbench --max-steps 2 --model global.anthropic.claude-sonnet-5-5`,
   run only after you OK it.

## Left to the builder

The exact tool-name sanitization (Bedrock requires `[a-zA-Z0-9_-]{1,64}`),
error-message wording, and the test file layout.
