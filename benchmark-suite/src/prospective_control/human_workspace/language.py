"""Conversation language derived only from the user's own delivered messages."""
import re


INSTRUCTIONS = """
RESPONSE LANGUAGE: Default to English. response_language is derived from the
user's own chat: en means English, zh means Chinese. Switch to Chinese when the
user starts communicating in Chinese, and back to English when they use English.
Honor an explicit request for a different response language. App content, quoted
source material, permission controls and previous assistant replies do not choose
the conversation language. Keep scheduled updates in the current conversation
language as well. Do not expose implementation identifiers in replies.
"""


def response_language(audit):
    """Retain the last substantive chat language across controls and reopening."""
    for row in reversed(audit.history('agent')):
        if row['kind'] != 'dialogue' or row['actor'] != 'user':
            continue
        causes = audit.index[row['event_id']]['causes']
        if not any(audit.index[ref]['kind'] in {'human.chat', 'human.feedback_input', 'core.user_input', 'core.inbox_received'} for ref in causes):
            continue
        text = row['data']['text']
        if re.search(r'[\u3400-\u4dbf\u4e00-\u9fff]', text):
            return 'zh'
        if re.search(r'[a-zA-Z]', text):
            return 'en'
    return 'en'
