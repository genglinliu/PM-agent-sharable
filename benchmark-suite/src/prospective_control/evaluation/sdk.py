"""Capture native OpenAI SDK traffic without changing prompts or response semantics."""
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from prospective_control.personal_world.audit import Audit


@contextmanager
def record_async_openai(directory, actor='judge'):
    import openai
    original = openai.AsyncOpenAI
    audit = Audit(Path(directory) / (actor + '.jsonl'))

    def factory(*args, **kwargs):
        kwargs.setdefault('max_retries', 0)
        client = original(*args, **kwargs)
        create = client.chat.completions.create

        async def recorded(**request):
            event = audit.append(actor, 'model.request', {'transport': 'native_OpenAI_chat_completions',
                'request': request, 'model_seed_support': 'native_request_as_recorded'})
            try:
                response = await create(**request)
                usage = response.usage
                audit.append(actor, 'model.response', {'raw_response': response.model_dump(mode='json'),
                    'usage': {'input_tokens': usage.prompt_tokens if usage else 0,
                              'output_tokens': usage.completion_tokens if usage else 0}}, (event,))
                return response
            except BaseException as error:
                audit.append(actor, 'model.failure', {'error': str(error)}, (event,))
                raise
        client.chat.completions.create = recorded
        return client

    with patch.object(openai, 'AsyncOpenAI', factory):
        yield audit
