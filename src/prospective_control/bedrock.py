"""AWS Bedrock Converse backend with the same JSON-schema interface as OpenAIClient.

Credentials and region come only from the standard AWS chain (AWS_PROFILE,
AWS_REGION/AWS_DEFAULT_REGION, ~/.aws/config, instance or IAM role). Nothing
account-specific is configured here.
"""

from __future__ import annotations

import json
import os
import re

INSTALL_HINT = 'uv pip install boto3==1.44.0  (or: pip install -e ".[bedrock]")'


def schema_name(name: str) -> str:
    """Conservative schema name: [a-zA-Z0-9_-]{1,64}."""
    return (re.sub(r'[^A-Za-z0-9_-]', '_', name) or 'output')[:64]


def default_runtime():
    try:
        import boto3
        from botocore.config import Config
    except ImportError as exc:
        raise RuntimeError('Bedrock models require boto3; install it with: ' + INSTALL_HINT) from exc
    # One attempt and a 60 s read timeout match the retained no-retry contract.
    config = Config(read_timeout=60, connect_timeout=10,
                    retries={'total_max_attempts': 1, 'mode': 'standard'})
    session = boto3.Session()
    # botocore reads AWS_DEFAULT_REGION and ~/.aws/config; the AWS CLI also honours
    # AWS_REGION, which some hosts (e.g. SageMaker/HyperPod) set alone.
    region = session.region_name or os.environ.get('AWS_REGION')
    if not region:
        raise RuntimeError('No AWS region: set AWS_REGION or AWS_DEFAULT_REGION, or a region in the AWS profile')
    return session.client('bedrock-runtime', region_name=region, config=config)


# Bedrock rejects enforced schemas it cannot compile before any generation.
# Only these schema-complexity rejections fall back; all other errors raise.
SCHEMA_TOO_COMPLEX = ('compiled grammar is too large', 'parameters with union types',
                      'optional parameters', 'exponential compilation cost')
TOOL_DESCRIPTION = 'Submit your complete decision. Always respond by calling this tool exactly once.'


def parse_json_text(text: str) -> dict:
    """Parse one JSON object, tolerating a single surrounding Markdown code fence."""
    stripped = text.strip()
    fenced = re.fullmatch(r'```(?:json)?\s*(.*?)\s*```', stripped, re.DOTALL)
    return json.loads(fenced.group(1) if fenced else stripped)


class BedrockClient:
    """Converse native structured output (outputConfig.textFormat json_schema).

    reasoning_effort maps to outputConfig.effort (low/medium/high), mirroring
    the OpenAI Responses reasoning effort. Bedrock compiles enforced schemas into
    a size-limited grammar; when it rejects a schema as too complex to compile, the same
    request is sent once with the schema as a single non-strict tool (tool
    choice auto; forced choice is unsupported on current Claude models). Callers
    validate every decision against the schema either way, and the mode is
    recorded as structured_output.
    """

    def __init__(self, model: str, key_file=None, response_hook=None, runtime=None):
        self.model = model
        self.runtime = runtime if runtime is not None else default_runtime()
        self.usage = {'calls': 0, 'input_tokens': 0, 'output_tokens': 0}
        self.response_hook = response_hook
        self.reasoning_effort = 'low'
        self.unenforceable = set()  # schema texts Bedrock rejected as too complex

    def _converse(self, **request):
        try:
            return self.runtime.converse(modelId=self.model, **request)
        except Exception as exc:
            if exc.__class__.__module__.startswith('botocore'):
                raise RuntimeError(f'Bedrock API error: {str(exc)[:500]}') from exc
            raise

    def _json(self, name: str, schema: dict, instructions: str, payload: dict,
              max_output_tokens: int = 1200) -> dict:
        schema_text = json.dumps(schema)
        request = {'messages': [{'role': 'user', 'content': [{'text': json.dumps(payload, ensure_ascii=False)}]}],
                   'inferenceConfig': {'maxTokens': max_output_tokens}}
        unenforced = {**request, 'system': [{'text': instructions}],
                      'outputConfig': {'effort': self.reasoning_effort},
                      'toolConfig': {'tools': [{'toolSpec': {
                          'name': schema_name(name), 'description': TOOL_DESCRIPTION, 'strict': False,
                          'inputSchema': {'json': schema}}}], 'toolChoice': {'auto': {}}}}
        fallback_mode = 'unenforced_tool_schema_too_complex'
        if schema_text in self.unenforceable:
            mode, result = fallback_mode, self._converse(**unenforced)
        else:
            try:
                mode, result = 'enforced', self._converse(**request, system=[{'text': instructions}],
                    outputConfig={'effort': self.reasoning_effort, 'textFormat': {
                        'type': 'json_schema', 'structure': {'jsonSchema': {
                            'name': schema_name(name), 'schema': schema_text}}}})
            except RuntimeError as exc:
                # Rejected before generation: no output was produced or billed.
                if not any(marker in str(exc) for marker in SCHEMA_TOO_COMPLEX):
                    raise
                self.unenforceable.add(schema_text)
                mode, result = fallback_mode, self._converse(**unenforced)
        raw_usage = result.get('usage', {})
        usage = {'input_tokens': raw_usage.get('inputTokens', 0),
                 'output_tokens': raw_usage.get('outputTokens', 0),
                 'total_tokens': raw_usage.get('totalTokens', 0)}
        self.usage['calls'] += 1
        for key in ('input_tokens', 'output_tokens'):
            self.usage[key] += usage[key]
        stop = result.get('stopReason')
        metadata = result.get('ResponseMetadata', {})
        if self.response_hook is not None:
            self.response_hook({
                'provider': 'bedrock', 'response_id': metadata.get('RequestId'),
                'requested_model': self.model, 'returned_model': self.model,
                'status': stop, 'stop_reason': stop, 'usage': usage,
                'reasoning_effort': self.reasoning_effort, 'structured_output': mode,
                # Response body without HTTP headers or request credentials.
                'raw_response': {k: v for k, v in result.items() if k != 'ResponseMetadata'},
            })
        if stop == 'max_tokens':
            raise RuntimeError('Bedrock output truncated: stop_reason max_tokens')
        content = result.get('output', {}).get('message', {}).get('content', [])
        if mode != 'enforced':
            uses = [block['toolUse']['input'] for block in content if 'toolUse' in block]
            if uses:
                return uses[0]
        text = ''.join(block['text'] for block in content if 'text' in block)
        if not text:
            if mode != 'enforced':
                # ValueError reaches the core's decision-rejection repair loop.
                raise ValueError(f'No decision tool call or JSON text: {stop}')
            raise RuntimeError(f'No output text: {stop}')
        return parse_json_text(text)
