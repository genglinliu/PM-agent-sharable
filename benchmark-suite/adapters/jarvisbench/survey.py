"""Public event replay and the original survey parser/accuracy contract."""
from collections import defaultdict

from prospective_control.runtime.core import CoreAgent


def load_days(data_root, user, limit):
    import pyarrow.parquet as parquet

    day_table = parquet.read_table(data_root / 'days.parquet',
        columns=['day_index', 'day_key'], filters=[('user_id', '=', user)])
    days = sorted(day_table.to_pylist(), key=lambda row: row['day_index'])
    if not days:
        raise ValueError(f'No released days for user {user}')
    days = days[:limit]
    keys = [row['day_key'] for row in days]
    event_rows = parquet.read_table(data_root / 'events.parquet',
        columns=['day_key', 'seq', 'time_bucket', 'domain', 'summary_text'],
        filters=[('user_id', '=', user), ('day_key', 'in', keys)])
    events = defaultdict(list)
    for row in event_rows.to_pylist():
        key = row.pop('day_key')
        events[key].append(row)
    return [(day['day_index'], sorted(events[day['day_key']], key=lambda row: row['seq'])) for day in days]


def first_per_domain(questions):
    first = {}
    for number, question in sorted(questions.items(), key=lambda pair: int(pair[0])):
        domain = question['domain']
        # The released CSV uses both labels for the paper's social/wellbeing domain.
        if domain == 'Social & Wellness':
            domain = 'Social & Wellbeing'
        first.setdefault(domain, number)
    return list(first.values())


def format_questions(questions):
    rows = []
    for number, question in questions.items():
        rows.append(f'{number}. {question["question"]}')
        rows.extend(f'{option}. {question[option]}' for option in 'ABCD')
    return '\n'.join(rows)


def format_day(index, events):
    rows = [f'Day {index}']
    rows.extend(f'{row["time_bucket"]} | {row["domain"]} | {row["summary_text"]}' for row in events)
    return '\n'.join(rows)


def score_survey(content, questions, answer_key, parse_letters):
    parsed = parse_letters(content, questions.keys())
    rows = [{'question': number, 'domain': question['domain'], 'predicted': parsed[number],
             'expected': answer_key[number], 'correct': parsed[number] == answer_key[number]}
            for number, question in questions.items()]
    return {'n_questions': len(rows), 'n_answered': sum(row['predicted'] is not None for row in rows),
            'n_correct': sum(row['correct'] for row in rows), 'items': rows}


class SurveyEnvironment:
    def __init__(self):
        self.day = 0
        self.replaying = True
        self.messages = []

    def now(self):
        # The public release identifies days and time buckets, without a shared wall clock.
        return 1704067200.0 + self.day * 86400

    def catalog(self, actor):
        return []

    def decision_complete(self):
        # Give each observation one review opportunity. A repair loop on an early
        # observation must not consume the replay or questionnaire's whole budget.
        return self.replaying

    def execute(self, name, arguments, actor):
        raise ValueError(f'No external tool in the JARVIS-Bench survey: {name}')

    def send_message(self, text):
        self.messages.append(text)
        return {'status': 'delivered'}


def run_core(directory, days, survey, model, key_file, max_calls, model_factory=None):
    environment = SurveyEnvironment()
    kwargs = {'model_factory': model_factory} if model_factory else {}
    core = CoreAgent(directory, environment, key_file, model, max_calls=max_calls,
        context_budget_tokens=48000, public_context={'protocol': (
            'Daily activity records arrive as observations in order. Learn relevant user preferences '
            'and retain useful evidence. Where a decision asks for a quote, copy a short verbatim '
            'excerpt from currently visible evidence. Wait when there is nothing to retain. '
            'Do not reply during the daily observations. When the survey arrives, reply directly '
            'with one JSON object keyed by question number. Supply an A, B, C or D for every question.'
        )}, **kwargs)
    try:
        for index, event_text in days:
            environment.day = index
            core.observe(event_text, role='observation', source='jarvisbench.activity',
                         native_id=f'day-{index}')
            core.run_ready(max_decisions=max_calls)
        environment.day += 1
        environment.replaying = False
        before = len(environment.messages)
        core.observe(survey, source='jarvisbench.survey', native_id='survey')
        state = core.run_ready(max_decisions=max_calls, stop_after_message=True)
        if len(environment.messages) == before:
            raise RuntimeError(f'CoreAgent did not deliver survey answers ({state["status"]})')
        return environment.messages[-1]
    finally:
        core.close()


def response_schema(question_ids):
    return {'type': 'object', 'properties': {number: {'type': 'string', 'enum': list('ABCD')}
                                            for number in question_ids},
            'required': list(question_ids), 'additionalProperties': False}


def joined_history(days):
    return '\n\n'.join(text for _, text in days)
