"""Small JSON-schema model client shared by agent adapters."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from pathlib import Path

OPENAI_RESPONSES_URL = "https://api.openai.com/v1/responses"
OPENROUTER_RESPONSES_URL = "https://openrouter.ai/api/v1/responses"


def responses_endpoint(key: str) -> str:
    """Pick the Responses endpoint: MODEL_API_URL override, else by key type."""
    override = os.environ.get("MODEL_API_URL", "").strip()
    if override:
        return override
    # OpenRouter keys carry the "sk-or-" prefix; every other key goes to OpenAI.
    return OPENROUTER_RESPONSES_URL if key.startswith("sk-or-") else OPENAI_RESPONSES_URL


class OpenAIClient:
    def __init__(self, model: str, key_file: Path, response_hook=None):
        self.model = model
        self.key_file = key_file.resolve()
        self.key = key_file.read_text().strip()
        if not self.key:
            raise ValueError("Empty API key")
        self.endpoint = responses_endpoint(self.key)
        self.usage = {"calls": 0, "input_tokens": 0, "output_tokens": 0}
        self.response_hook = response_hook

    def _json(self, name: str, schema: dict, instructions: str, payload: dict,
              max_output_tokens: int = 1200) -> dict:
        body = {
            "model": self.model,
            "input": [
                {"role": "system", "content": instructions},
                {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
            ],
            "text": {"format": {"type": "json_schema", "name": name, "schema": schema, "strict": True}},
            "max_output_tokens": max_output_tokens,
        }
        # Non-reasoning models (e.g. gpt-4.1) reject "reasoning"; callers set effort None
        # and may set a sampling temperature instead.
        effort = getattr(self, "reasoning_effort", "low")
        if effort is not None:
            body["reasoning"] = {"effort": effort}
            # A readable reasoning summary is returned alongside the encrypted reasoning and kept
            # in raw_response; None omits it for providers that reject the field.
            summary = getattr(self, "reasoning_summary", "auto")
            if summary is not None:
                body["reasoning"]["summary"] = summary
        temperature = getattr(self, "temperature", None)
        if temperature is not None:
            body["temperature"] = temperature
        if "openrouter.ai" in self.endpoint:
            # Route only to providers that honor every parameter (strict schema, reasoning).
            # Optional caller routing (e.g. a pinned provider order) is merged on top.
            body["provider"] = {"require_parameters": True, **(getattr(self, "provider_routing", None) or {})}
        request = urllib.request.Request(
            self.endpoint,
            data=json.dumps(body).encode(),
            headers={"Authorization": f"Bearer {self.key}", "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                result = json.load(response)
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"Model API HTTP {exc.code} from {self.endpoint}: {exc.read().decode()[:500]}") from exc
        self.usage["calls"] += 1
        for key in ("input_tokens", "output_tokens"):
            self.usage[key] += result.get("usage", {}).get(key, 0)
        if self.response_hook is not None:
            self.response_hook({
                "provider": "openai", "response_id": result.get("id"), "requested_model": self.model,
                "endpoint": self.endpoint,
                "returned_model": result.get("model"), "status": result.get("status"),
                "usage": result.get("usage", {}),
                # Whitelisted response body, never request headers/credentials.
                # Preserves malformed/truncated generated text for newer runners.
                "raw_response": result,
            })
        messages = [output for output in result.get('output', []) if output.get('type') == 'message']
        finals = [output for output in messages if output.get('phase') == 'final_answer']
        if not finals:
            finals = [output for output in messages if output.get('phase') is None]
        text = "".join(
            content["text"] for output in finals
            for content in output.get("content", []) if content.get("type") == "output_text"
        )
        if result.get("status") == "incomplete":
            # A truncated generation is an invalid decision the caller can repair, not a transport failure.
            reason = (result.get("incomplete_details") or {}).get("reason")
            raise ValueError(f"Model output incomplete ({reason}); return a shorter complete JSON object")
        if not text:
            raise RuntimeError(f"No output text: {result.get('status')}")
        return json.loads(text)

    def _tools(self, name: str, schema: dict, instructions: str, payload: dict,
               max_output_tokens: int = 1200) -> dict:
        """Same decision as `_json`, transported as one native tool call (Chat Completions).

        `schema` must be {"operation": {"anyOf": [branches with a one-value `kind` enum]}};
        each branch becomes one function. The call is mapped back to {"operation": {...}} so
        the caller validates and expands it exactly as a JSON-schema decision.
        """
        branches = schema["properties"]["operation"]["anyOf"]
        tools = []
        for branch in branches:
            kind = branch["properties"]["kind"]["enum"][0]
            parameters = {**branch, "properties": {k: v for k, v in branch["properties"].items() if k != "kind"},
                          "required": [k for k in branch.get("required", []) if k != "kind"]}
            tools.append({"type": "function", "function": {
                "name": kind, "description": f"Decision operation '{kind}'; see the system instructions.",
                "parameters": parameters}})
        body = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": instructions + TOOL_TRANSPORT_NOTE},
                {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
            ],
            # parallel_tool_calls is not sent: several OpenRouter providers reject it; extra calls are handled below.
            "tools": tools, "tool_choice": "required",
            "max_tokens": max_output_tokens,
        }
        effort = getattr(self, "reasoning_effort", "low")
        if effort is not None:
            body["reasoning"] = {"effort": effort}
        endpoint = chat_endpoint(self.endpoint)
        if "openrouter.ai" in endpoint:
            body["provider"] = {"require_parameters": True, **(getattr(self, "provider_routing", None) or {})}
        request = urllib.request.Request(
            endpoint, data=json.dumps(body).encode(),
            headers={"Authorization": f"Bearer {self.key}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=getattr(self, "timeout", 180)) as response:
                result = json.load(response)
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"Model API HTTP {exc.code} from {endpoint}: {exc.read().decode()[:500]}") from exc
        usage = normalized_chat_usage(result.get("usage") or {})
        self.usage["calls"] += 1
        for key in ("input_tokens", "output_tokens"):
            self.usage[key] += usage.get(key, 0)
        choice = (result.get("choices") or [{}])[0]
        if self.response_hook is not None:
            self.response_hook({
                "response_id": result.get("id"), "requested_model": self.model, "endpoint": endpoint,
                "returned_model": result.get("model"), "status": choice.get("finish_reason"),
                "usage": usage, "transport": "tools", "raw_response": result,
            })
        calls = (choice.get("message") or {}).get("tool_calls") or []
        if choice.get("finish_reason") == "length":
            raise ValueError("Model output incomplete (max_output_tokens); call one operation tool with shorter arguments")
        if not calls:
            raise ValueError("Call exactly one operation tool (read, act, commit, reply or wait); no tool call was made")
        operations = []
        for call in calls:
            function = call.get("function") or {}
            try:
                arguments = json.loads(function.get("arguments") or "{}")
            except ValueError as exc:
                raise ValueError(f"Tool arguments for {function.get('name')} are not valid JSON: {exc}") from exc
            operations.append({"kind": function.get("name"), **arguments})
        if len(operations) == 1:
            return {"operation": operations[0]}
        # Several reads in one turn are one read operation with their calls combined.
        if all(op["kind"] == "read" for op in operations):
            merged = {"kind": "read", "calls": [c for op in operations for c in op.get("calls", [])],
                      "reason": "; ".join(op.get("reason", "") for op in operations if op.get("reason")),
                      "sources": list(dict.fromkeys(s for op in operations for s in op.get("sources", [])))}
            return {"operation": merged}
        raise ValueError("Call exactly one operation tool per turn; combine reads into one read call")


# Appended to the decision instructions when the decision is transported as a tool call.
TOOL_TRANSPORT_NOTE = """

TRANSPORT: respond by calling exactly ONE operation tool (read, act, commit, reply or wait).
The tool name is the operation kind; its arguments are that operation's fields."""


def chat_endpoint(responses_url: str) -> str:
    """Chat Completions URL on the same host as the configured Responses endpoint."""
    return responses_url.rsplit("/responses", 1)[0] + "/chat/completions"


def normalized_chat_usage(usage: dict) -> dict:
    """Chat Completions usage in the Responses field names the runtime records."""
    prompt = usage.get("prompt_tokens_details") or {}
    completion = usage.get("completion_tokens_details") or {}
    return {**usage, "input_tokens": usage.get("prompt_tokens", 0), "output_tokens": usage.get("completion_tokens", 0),
            "input_tokens_details": {"cached_tokens": prompt.get("cached_tokens", 0)},
            "output_tokens_details": {"reasoning_tokens": completion.get("reasoning_tokens", 0)}}


def is_bedrock_model(model: str) -> bool:
    """Bedrock Claude IDs: bare, regional/global inference profiles, or Bedrock ARNs."""
    return "anthropic." in model or model.startswith("arn:aws:bedrock:")


def make_client(model: str, key_file, response_hook=None, **options):
    """Choose the backend from the model ID; the OpenAI key file is read only for OpenAI models."""
    if is_bedrock_model(model):
        from prospective_control.bedrock import BedrockClient
        return BedrockClient(model, key_file, response_hook=response_hook, **options)
    return OpenAIClient(model, Path(key_file), response_hook=response_hook)
