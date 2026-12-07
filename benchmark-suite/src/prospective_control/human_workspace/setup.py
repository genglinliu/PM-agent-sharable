"""Initialize new workspaces from versioned, developer-authored application data."""
import copy
import hashlib
import json
import uuid
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from adapters.are_human_world.world import plain
from prospective_control.personal_world.audit import digest, save_json
from .characters import configure


def expand(value, bindings):
    if isinstance(value, str):
        for key, replacement in bindings.items():
            value = value.replace('{' + key + '}', str(replacement))
        return value
    if isinstance(value, list):
        return [expand(v, bindings) for v in value]
    if isinstance(value, dict):
        return {k: expand(v, bindings) for k, v in value.items()}
    return value


def initialize(session):
    if session.default_setup:
        return
    path = session.repo / 'data/human_workspace/default_setup.json'
    raw = path.read_bytes()
    config = json.loads(raw)
    catalog_path = session.repo / config['shopping_catalog']
    catalog_raw = catalog_path.read_bytes()
    catalog = json.loads(catalog_raw)
    now = datetime.fromtimestamp(session.world.now(), ZoneInfo('America/Los_Angeles'))
    bindings = {'owner_name': session.profile['name'], 'owner_email': session.profile['email']}
    for key, spec in config['dates'].items():
        day = now.date() + timedelta(days=spec['days'])
        local = datetime.fromisoformat(str(day) + 'T' + spec['time']).replace(tzinfo=now.tzinfo)
        bindings[key] = str(day) if spec.get('format') == 'local_date' else local.astimezone(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')
    data = expand(config, bindings)
    source = session.audit.append('builder', 'workspace.default_setup_configuration', {
        'origin': 'developer_authored_initial_configuration', 'version': config['version'],
        'configuration': config, 'bindings': bindings, 'catalog_sha256': hashlib.sha256(catalog_raw).hexdigest(),
        'configuration_sha256': hashlib.sha256(raw).hexdigest(),
        'qualification': config['qualification'], 'human_dialogue': False}, (session.session_event,))
    save_json(session.directory / 'default_setup.json', {'source': config, 'resolved': data, 'bindings': bindings, 'source_event': source})
    (session.directory / 'shopping_catalog.json').write_bytes(catalog_raw)
    def tool(name, arguments):
        return session.audit.index[session.tool('builder', name, arguments, source)]['data']['result']
    def character(entry, active):
        existing = next((c for c in session.characters.values() if c['email'] == entry['email']), None)
        args = {**entry, 'active': active, **({'id': existing['id']} if existing else {})}
        cause = session.audit.append('builder', 'human.character', {
            **args, 'origin': 'default_setup_configuration', 'not_typed_user_dialogue': True}, (source,))
        configure(session, args, cause)
    for contact in data['contacts']:
        if not any(c.email == contact['email'] for c in session.world.apps['Contacts'].contacts.values()):
            tool('Contacts.add_new_contact', contact)
    # No simulated replies are triggered by fixture history. Only later user actions
    # deliver new messages to roles after initialization has finished.
    for entry in data['characters']:
        character(entry, False)
    for operation in data['operations']:
        name, args = operation['name'], operation['arguments']
        if name == 'Mail.create_and_add_email':
            emails = session.world.apps['Mail'].get_state()['folders'][args.get('folder_name', 'INBOX')]['emails']
            if any(m['sender'] == args['sender'] and m['subject'] == args['subject'] for m in emails):
                continue
        if name == 'Calendar.add_calendar_event' and any(e.title == args['title'] for e in session.world.apps['Calendar'].events.values()):
            continue
        tool(name, args)
    app = session.world.apps['Messaging']
    before = plain(app.get_state())
    after = copy.deepcopy(before)
    for index, conversation in enumerate(data['conversations']):
        key = uuid.uuid5(uuid.NAMESPACE_URL, session.profile['id'] + ':conversation:' + conversation['key']).hex
        if key in after['conversations']:
            continue
        ids, owner = after['name_to_id'], after['current_user_id']
        messages = [{'sender_id': owner if m['sender'] == '$user' else ids[m['sender']],
                     'message_id': uuid.uuid5(uuid.NAMESPACE_URL, key + ':' + str(i)).hex,
                     'timestamp': session.world.now() - 3600 + index * 60 + i * 10, 'content': m['content']}
                    for i, m in enumerate(conversation['messages'])]
        after['conversations'][key] = {'conversation_id': key, 'title': conversation['title'],
            'participant_ids': [owner] + [ids[name] for name in conversation['participants']],
            'messages': messages, 'last_updated': messages[-1]['timestamp']}
    if before != after:
        call = session.audit.append('builder', 'workspace.messaging_initial_state_call', {
            'method': 'Messaging.load_state', 'before': before, 'after': after,
            'origin': 'developer_authored_fixture_not_human_or_model_dialogue'}, (source,))
        app.load_state(copy.deepcopy(after))
        session.world.version += 1
        session.audit.append('world', 'world.default_messages_effect', {
            'before_hash': digest(before), 'after': plain(app.get_state()), 'version': session.world.version}, (call,))
    shop = session.world.apps['Shopping']
    for product in catalog['products']:
        current = next((p for p in shop.products.values() if p.name == product['name']), None)
        product_id = current.product_id if current else tool('Shopping.add_product', {'name': product['name']})
        for item in product['variants']:
            current = next((v for v in shop.products[product_id].variants.values() if v.options == item['options']), None)
            item_id = current.item_id if current else tool('Shopping.add_item_to_product', {
                'product_id': product_id, **{k: item[k] for k in ('price', 'available', 'options')}})
            codes = {k: v for k, v in item.get('discount_codes', {}).items() if k not in shop.discount_codes.get(item_id, {})}
            if codes:
                tool('Shopping.add_discount_code', {'item_id': item_id, 'discount_code': codes})
    for entry in data['characters']:
        character(entry, True)
    session.default_setup = {'version': config['version'], 'source_event': source,
        'configuration_sha256': hashlib.sha256(raw).hexdigest(), 'catalog_sha256': hashlib.sha256(catalog_raw).hexdigest()}
    session.audit.append('builder', 'workspace.default_setup_completed', session.default_setup, (source,))
    session.checkpoint()
