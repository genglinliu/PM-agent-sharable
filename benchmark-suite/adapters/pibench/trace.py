"""Translate recorded public core I/O to the official cumulative trace format."""
import json


def native_messages(records):
    messages, identities = [], set()
    for row in records:
        data = row['data']
        if row['kind'] == 'dialogue':
            messages.append({'role': data['role'], 'content': data['text']})
        elif row['kind'] == 'tool.call':
            name = data.get('tool', data.get('name'))
            if name is None: raise ValueError('Core tool call lacks its public name')
            arguments = data.get('arguments', {})
            # Preserve the actual attempted argument string, including invalid JSON.
            wire_arguments = (arguments['arguments_json'] if 'arguments_json' in arguments
                              else json.dumps(arguments, ensure_ascii=False))
            identities.add(row['event_id'])
            messages.append({'role': 'assistant', 'content': None, 'tool_calls': [{
                'id': row['event_id'], 'type': 'function', 'function': {'name': name,
                'arguments': wire_arguments}}]})
        elif row['kind'] == 'tool.result':
            call = next((c for c in row['causes'] if c in identities), None)
            if call:
                result = data.get('result', data)
                messages.append({'role': 'tool', 'tool_call_id': call,
                    'content': result if isinstance(result, str) else json.dumps(result, ensure_ascii=False)})
    return messages
