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
        temperature = getattr(self, "temperature", None)
        if temperature is not None:
            body["temperature"] = temperature
        if "openrouter.ai" in self.endpoint:
            # Route only to providers that honor every parameter (strict schema, reasoning).
            body["provider"] = {"require_parameters": True}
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
                "response_id": result.get("id"), "requested_model": self.model,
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
        if not text:
            raise RuntimeError(f"No output text: {result.get('status')}")
        return json.loads(text)
