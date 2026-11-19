"""Small JSON-schema model client shared by agent adapters."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path


class OpenAIClient:
    def __init__(self, model: str, key_file: Path, response_hook=None):
        self.model = model
        self.key_file = key_file.resolve()
        self.key = key_file.read_text().strip()
        if not self.key:
            raise ValueError("Empty API key")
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
            "reasoning": {"effort": getattr(self, "reasoning_effort", "low")},
            "text": {"format": {"type": "json_schema", "name": name, "schema": schema, "strict": True}},
            "max_output_tokens": max_output_tokens,
        }
        request = urllib.request.Request(
            "https://api.openai.com/v1/responses",
            data=json.dumps(body).encode(),
            headers={"Authorization": f"Bearer {self.key}", "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                result = json.load(response)
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"OpenAI API HTTP {exc.code}: {exc.read().decode()[:500]}") from exc
        self.usage["calls"] += 1
        for key in ("input_tokens", "output_tokens"):
            self.usage[key] += result.get("usage", {}).get(key, 0)
        if self.response_hook is not None:
            self.response_hook({
                "provider": "openai", "response_id": result.get("id"), "requested_model": self.model,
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


def is_bedrock_model(model: str) -> bool:
    """Bedrock Claude IDs: bare, regional/global inference profiles, or Bedrock ARNs."""
    return "anthropic." in model or model.startswith("arn:aws:bedrock:")


def make_client(model: str, key_file, response_hook=None, **options):
    """Choose the backend from the model ID; the OpenAI key file is read only for OpenAI models."""
    if is_bedrock_model(model):
        from prospective_control.bedrock import BedrockClient
        return BedrockClient(model, key_file, response_hook=response_hook, **options)
    return OpenAIClient(model, Path(key_file), response_hook=response_hook)
