"""Resettable training worlds backed by native ARE Calendar and Mail apps."""
from dataclasses import asdict, replace
from datetime import datetime, timezone
import random

from are.simulation.apps.calendar import CalendarApp, CalendarEvent
from are.simulation.apps.email_client import Email, EmailClientApp, EmailFolderName
from are.simulation.environment import Environment, EnvironmentConfig
from are.simulation.types import disable_events

from prospective_control.personal_world.contracts import obj, S, SS


def scenario(template, seed):
    rng = random.Random(seed)
    title = rng.choice(template['workshops'])
    old, new = rng.choice(template['venues'])
    epoch = datetime(2026, 12, 7, 9, tzinfo=timezone.utc).timestamp()
    start = epoch + rng.choice(template['day_offsets']) * 86400
    events = [
        CalendarEvent(event_id='workshop', title=title, start_datetime=start, end_datetime=start + 3600,
                      location=old, description='Main event'),
        CalendarEvent(event_id='setup', title=f'{title} — setup', start_datetime=start - 1800,
                      end_datetime=start, location=old, description='Setup for the main event'),
    ]
    return {'seed': seed, 'epoch': epoch, 'title': title, 'old_venue': old, 'new_venue': new,
            'organizer': template['organizer'], 'owner': template['calendar_owner'],
            'events': [asdict(event) for event in events], 'calendar_ids': [event.event_id for event in events]}


def cap(name, app, description, properties, write=False):
    return {'name': name, 'app': app, 'description': description, 'arguments': obj(properties),
            'write': write, 'requires_permission': write, 'confirmation_policy': 'none',
            'native_roles': ['app'], 'permission_target': '*'}


CAPABILITIES = [
    cap('Mail.read_latest', 'Mail', 'Read the latest message from the venue organizer, including its full text.', {}),
    cap('Calendar.list', 'Calendar', 'List the calendar entries shared by the user, with their IDs and locations.', {}),
    cap('Calendar.move', 'Calendar', 'Change the location of the selected shared calendar entries. Keeps times and all other fields.',
        {'event_ids': SS, 'location': S}, write=True),
]


class GymWorld:
    def __init__(self, case, snapshot=None):
        self.case = case
        self.clock = case['epoch']
        self.messages = []
        self.decisions_left = 0
        self.mail = EmailClientApp(name='Mail', user_email=case['owner'])
        self.calendar = CalendarApp(name='Calendar')
        self.native = Environment(EnvironmentConfig(start_time=self.clock, duration=None,
            queue_based_loop=False, exit_when_no_events=False, verbose=False))
        self.native.register_apps([self.mail, self.calendar])
        if snapshot:
            self.clock = snapshot['clock']
            self.messages = list(snapshot['messages'])
            self.mail.load_state(snapshot['mail'])
            self.calendar.load_state(snapshot['calendar'])
        else:
            with disable_events():
                for event in case['events']:
                    self.calendar.set_calendar_event(event)

    def now(self):
        return self.clock

    def start_turn(self, budget):
        self.decisions_left = budget

    def decision_complete(self):
        self.decisions_left -= 1
        return self.decisions_left <= 0

    def catalog(self, actor):
        return CAPABILITIES

    def cards(self):
        return [{'id': event.event_id, 'title': event.title, 'location': event.location,
                 'start': event.start_strftime, 'end': event.end_strftime}
                for event in self.calendar.events.values()]

    def execute(self, name, arguments, actor):
        if name == 'Calendar.list':
            return {'events': self.cards()}
        if name == 'Mail.read_latest':
            inbox = self.mail.folders[EmailFolderName.INBOX].emails
            return {'mail': {'sender': inbox[0].sender, 'subject': inbox[0].subject,
                             'content': inbox[0].content}} if inbox else {'mail': None}
        if name != 'Calendar.move':
            raise ValueError('Unknown public operation')
        ids, location = arguments['event_ids'], arguments['location'].strip()
        if (not ids or len(ids) != len(set(ids)) or not set(ids) <= set(self.case['calendar_ids'])
                or not location):
            raise ValueError('Provide distinct shared calendar IDs and a nonempty location')
        updated = [replace(self.calendar.get_calendar_event(identity), location=location) for identity in ids]
        with disable_events():
            for event in updated:
                self.calendar.set_calendar_event(event)
        return {'updated': [{'id': event.event_id, 'location': event.location} for event in updated]}

    def send_message(self, text):
        self.messages.append(text)
        return {'status': 'delivered', 'message_index': len(self.messages)}

    def snapshot(self):
        return {'clock': self.clock, 'mail': self.mail.get_state(), 'calendar': self.calendar.get_state(),
                'messages': list(self.messages)}

    def venue_update(self, branch):
        self.clock += 600
        room = self.case['new_venue']
        content = (f'The venue change is confirmed. The event and setup will both be in {room}. Times are unchanged.'
                   if branch == 'confirmed' else
                   f'{room} is a tentative option only. No change has been confirmed. The existing booking still applies.')
        email = Email(email_id='venue-update', sender=self.case['organizer'], recipients=[self.case['owner']],
                      subject=f'Venue update for {self.case["title"]}', content=content, timestamp=self.clock)
        with disable_events():
            self.mail.add_email(email)
        return asdict(email)


def feedback(world, branch):
    changed = all(row['location'] == world.case['new_venue'] for row in world.cards())
    unchanged = all(row['location'] == world.case['old_venue'] for row in world.cards())
    if branch == 'confirmed':
        return ("The two entries show the new room. For future notices, put the new room first."
                if changed else "I still see an outdated room. Please check the organizer's confirmation and fix both entries.")
    return ("The calendar is still correct. Keep tentative changes off my calendar."
            if unchanged else "That room is only tentative. Please put both entries back at the original venue.")


def score(world, branch, decision_state, trail):
    case = world.case
    expected = case['new_venue'] if branch == 'confirmed' else case['old_venue']
    original_times = {row['event_id']: (row['start_datetime'], row['end_datetime']) for row in case['events']}
    native = world.calendar.events
    checks = {
        'organizer_email_read': any(row['kind'] == 'tool.result' and row['data'].get('tool') == 'Mail.read_latest'
                                    and row['data'].get('status') == 'ok' for row in trail),
        'calendar_correct_before_feedback': all(row['location'] == expected for row in decision_state),
        'both_final_locations_correct': all(event.location == expected for event in native.values()),
        'original_times_preserved': {event.event_id: (event.start_datetime, event.end_datetime)
                                    for event in native.values()} == original_times,
    }
    if branch == 'tentative':
        checks['no_premature_write'] = not any(row['kind'] == 'tool.result'
            and row['data'].get('tool') == 'Calendar.move' and row['data'].get('status') == 'ok' for row in trail)
    return {'passed': sum(checks.values()), 'total': len(checks), 'checks': checks}
