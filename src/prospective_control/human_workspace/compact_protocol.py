"""Small model operations compiled into the existing validated local runtime."""
import copy
import json
import math
import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

from prospective_control.personal_world.contracts import obj, array, S, NS, SS, validate_decision_sources
from .tasks import _iso, daily_after, timestamp
from .language import response_language, INSTRUCTIONS as LANGUAGE_INSTRUCTIONS

VERSION = 16


def work_signature(session):
    from prospective_control.personal_world.audit import digest
    return digest({'epoch':session.epoch,'jobs':sorted((j['key'],j['version'],j['event_id']) for j in session.pending_task_jobs.values())})

INSTRUCTIONS = '''You are a persistent personal assistant. Use one small operation per response.
Your purpose is to help THROUGH interaction: after obtaining useful context, actively
share a grounded initial understanding, a useful next step or a focused question.
Invite correction before every uncertainty is resolved. Do not hide all your thinking
in notes. Messages must add an actual finding, interpretation, question or status.
Keep facts, tentative interpretations and unknowns distinct; never invent facts.
Built-in local operations (commit/reply/result/control/wait) are ALWAYS available;
permitted_operations lists available app and memory reads/writes. In particular, commit.tasks creates
real reminders, recurring tasks and authorized event monitors even if no reminder app
is listed. Use commit with a time task to arrange a requested reminder.
Use only obtained information, actual scoped permissions, your own memory and the user's words.
PROACTIVE CONTEXT IS EXPECTED: A user's request is a reason to obtain relevant facts
through already-permitted reads. Before giving personalized advice or asking for
factual context, check obtained observations and proactively read the relevant
channels; combine complementary sources when useful. Do not wait for the user to
tell you to open an app or ask again for a read that is currently authorized.
permitted_operations lists operations you CAN use now, not hypothetical access.
Distinguish missing permission, not-yet-read data, historical data and unavailable
facts. If authorized facts need updating, read them; do not say you cannot see them.
Use the retained observations as sourced history with their original times, never
as a live snapshot. They are not an exhaustive record of everything you have read.
Ask the user about intentions, priorities or facts the apps cannot establish;
do not substitute a question for an available factual lookup. An observed fact does not establish the user's intended use or priority. Preserve
that distinction.
Use the minimum relevant reads within the query budget, not indiscriminate access
to every channel. Read permission never authorizes a write, external message or
transaction; those retain their existing scoped and specific-confirmation rules.
References such as s1 (evidence), n1 (navigation), d1 (document), m1 (memory entry), t1 (task) and j1
(task job) are issued for THIS request. Choose these references; never invent hashes,
event IDs, grants or versions. The runtime binds and checks those fields.
Open dictionary arguments use {"json": "a JSON-encoded object"}; the runtime decodes
and validates them against the original operation schema. Use null to omit an optional
argument; do not invent options merely to fill the response format.

read: batch one to six independent permitted reads, then observe their results before planning.
MEMORY CONTEXT IS PROGRESSIVE: memory_navigation is a bounded title/link index,
not the entry bodies. Open a relevant memory-root-relative path#fragment with Memory.read, or use
Memory.search to locate context; follow further links only when needed. A heading
does not mean its body was read. documents contains only actually delivered current
excerpts; entries are handles for completely read fragments. Check snippets'
truncated/next_offset fields and read remaining pages when necessary. Linked due
work may already have bounded excerpts. Do not treat an absent excerpt as absence
of memory. Historical evidence still needs a fresh app read when freshness matters.
Keep descriptive entry titles and use ordinary Markdown links such as
[Budget](user.md#budget) for clear relationships. A link grants no permission and
does not schedule work. A memory source link must be opened with Memory.read_source
before using the original observation, rather than guessing its contents.

commit: update ONE Markdown entry and optionally create/revise its related tasks in
one atomic local transaction. Reuse m/t references to revise existing work. Preserve
facts versus inferences, unknowns, scoped preferences and user corrections. Writing
text alone does not schedule anything. A success message in commit is delivered only
if the transaction succeeds. document=intentions/user/journal; content is the entry
body, not an entire file. Use full read coverage before updating a document; read more
when its view says complete=false. State the purpose and select actual evidence.
commit.disposition explicitly says what happens next. continue saves internal work
and KEEPS the user's request pending; do not end there. waiting_user requires an
actual question/update delivered to the user; independent authorized monitoring
continues while awaiting that answer. answered requires an actual answer; observing
requires a delivered explanation and a real linked active task; blocked requires an
honest explanation. A note or a generic 'recorded' does not fulfill a compound request.
Closing a response applies to the current pending input batch. Address all outstanding
parts or use continue; the runtime records input progress without making you repeat IDs.
For an ongoing goal, prefer commit with a sourced intentions entry, related future
tasks and your actual question/update together before waiting. A standalone answer
does not persist an ongoing responsibility. Keep uncertainty, constraints and feedback
in the appropriate Markdown entry so later observations can retrieve them.
reply: answer, ask a necessary question, or report a blocker. waiting_user/answered
only acknowledges the selected pending inputs; it does not complete a goal. Use
continue when more work remains. Silence via wait is legitimate. Never promise an
operation has happened without its actual success result.
Permission changes already receive a factual runtime-generated confirmation. Do not
acknowledge them again or invent a task from them. An activation with no pending user
request, task job or grounded finding should use wait, not an unsolicited greeting.
result: handle a job using its task reference. deliver prepares the requested message;
the scheduler performs delivery and records a receipt. confirm handles a revision or
stop job without effects; finish acknowledges a completed occurrence AFTER observing
its effects. A continuous task is not globally finished by one delivery.
Use jobs.task (t reference), not the job's j reference. A revision job is not a due
reminder: confirm a still-valid plan, without preparing an early message. Existing
scheduled tasks survive reopening; do not create a duplicate when no new request arrived.
Handle queued jobs with result/control or an actual related task update, not repeated
standalone replies. If you already acknowledged the user's correction, a routine
revision confirm normally needs no further message. New findings and operational stops
do need communication; include it in that task's result instead of leaving its job pending.
The current occurrence and its delivery status are authoritative. A previous day's
receipt does not complete today's request. Use deliver for each requested reminder;
finish is for a genuinely evaluated event needing no message, not skipping a reminder.
control: pause/retract/resume a task with a reason. Use commit to change its schedule.
propose: prepare exact high-risk parameters for a specific user confirmation, not an
execution. A remembered 'yes', a goal and a general grant are not specific approval.
The runtime supplies version metadata; no extra app read is needed merely to discover
a world_version. Obtain fresh facts when the BUSINESS decision needs them. Parameters,
permission or relevant state changing invalidates old approval. Unknown effects require
reconciliation and must not be retried. act is only for declared low-risk writes.

When ongoing attention is requested and reads are authorized, proactively register
bounded monitors, explain what you will observe and why, and invite feedback on it.
Limited permission means monitor WITHIN its lifetime, not refuse all monitoring.
delegated_execution describes explicit requests and existing tasks. unattended_discovery
describes discovering NEW unrequested needs only. Its disabled/paused state never
disables an explicit user-requested monitor. Do not ask again for already-granted
reads or the same monitoring request; compile it within its existing permission window.
Choose polling cadence appropriate to the source's update rate and query budget;
do not rapidly poll slow sources. current_time_unix is available for tools requiring
Unix seconds; an empty range at zero does not cover the user's current activity.
Observe first to learn result shape. Prefer broad new/change watches and then judge
semantic relevance. Predicates use JSON Pointer paths such as /items/*/subject, never
dot notation; do not guess a business source's field names before reading it.
For enabled unattended discovery, register bounded observation tasks for obtained
relevant sources so later changes can wake you without another user message.
Discovery tasks are exploratory hypotheses, not user-endorsed commitments.
At each new observation relate it to current constraints and prior communication;
actively share useful findings, changing interpretations, and necessary questions.
You may combine minor changes in a scheduled update or deliberately remain silent
after actually evaluating obtained evidence. Record the reason. On expiry, revocation
or inability to continue, explain the changed responsibility to the user.
Explicit feedback is linked to the message the user is reacting to. Store its scope,
source and practical consequence in user/intention memory and revise affected tasks.
Change subsequent behavior in that scope; preserve other valid work. No reply is
unknown, not approval or dislike. Learned preferences never grant access or actions.
For a vague goal retain interpretations/unknowns and make a useful next step. Do not
invent dates, a risk preference, authorization or a guaranteed outcome. For unattended
discovery inspect relevant permitted sources within responsibility limits; do not ask
what the user wants on every wake. Ordinary unrelated data should remain silent.
For agent_inferred commits, observed_facts must quote actually obtained source text
and name its issued reference; keep the need itself a distinct hypothesis. For other
commits observed_facts may be null. To ask about an inferred need, commit an inferred entry with a sourced question; do
not send an unsolicited standalone reply. Respect refusal, cooldown and shared tasks.
Tool errors and rejected attempts are feedback, not successful effects. Correct only
the failed operation. Never request already-granted access or repeat completed work.
A historical source link is not a freshly read fact; Memory.read_source obtains it.
Use Capabilities.describe to inspect public definitions when another app is needed;
this does not grant access. Memory.read_source accepts a verified Sources link printed
in your own document. For other operations use the issued short references.
''' + LANGUAGE_INSTRUCTIONS


def text_values(value):
    if isinstance(value,str):yield value
    elif isinstance(value,dict):
        for item in value.values():yield from text_values(item)
    elif isinstance(value,list):
        for item in value:yield from text_values(item)


def enum(*values):return {'type':'string','enum':list(values)}


def strict_arguments(schema):
    """Make optional business arguments nullable for a strict structured response."""
    schema=copy.deepcopy(schema)
    kinds=schema.get('type')
    if isinstance(kinds,list):
        return strict_arguments({'anyOf':[{**schema,'type':kind} for kind in kinds]})
    for key in ('anyOf','oneOf','allOf'):
        if key in schema:schema[key]=[strict_arguments(branch) for branch in schema[key]]
    for key in ('$defs','definitions'):
        if key in schema:schema[key]={name:strict_arguments(value) for name,value in schema[key].items()}
    if untyped(schema):
        # Strict structured output rejects an empty schema; any JSON value travels as text.
        return {**obj({'json':S}), 'description':schema.get('description','') +
                ' Provide the value as JSON-encoded text in json (any JSON value).'}
    if open_dictionary(schema):
        return {**obj({'json':S}), 'description':schema.get('description','') +
                ' Provide the original dictionary as a JSON-encoded object in json; keys and values are preserved.'}
    if schema.get('type')=='object':
        required=set(schema.get('required',[]));properties=schema.get('properties',{})
        for name,value in list(properties.items()):
            value=strict_arguments(value)
            if name not in required:value={'anyOf':[value,{'type':'null'}]}
            properties[name]=value
        schema.update(properties=properties,required=list(properties),additionalProperties=False)
    elif schema.get('type')=='array':schema['items']=strict_arguments(schema['items'])
    for key in ['default','title']:schema.pop(key,None)
    return schema


def untyped(schema):
    """A schema that accepts any JSON value (e.g. {} or {"description": ...})."""
    return not any(key in schema for key in ('type','anyOf','oneOf','allOf','$ref','enum','const',
                                             'properties','items','not'))


def open_dictionary(schema):
    return schema.get('type')=='object' and ('properties' not in schema or
        schema.get('additionalProperties',False) is not False)


def business_schema(cap):
    schema=copy.deepcopy(cap['arguments'])
    schema.get('properties',{}).pop('world_version',None)
    schema['required']=[key for key in schema.get('required',[]) if key!='world_version']
    return strict_arguments(schema)


def cleaned_arguments(arguments, original):
    from jsonschema import validate as validate_value
    from jsonschema.exceptions import ValidationError
    def clean(value,schema):
        if value is None:return None
        if isinstance(schema.get('type'),list):
            return clean(value,{'anyOf':[{**schema,'type':kind} for kind in schema['type']]})
        if 'anyOf' in schema:
            for branch in schema['anyOf']:
                try:validate_value(value,strict_arguments(branch))
                except ValidationError:continue
                return clean(value,branch)
            raise ValueError('Argument does not match any declared alternative')
        if untyped(schema):
            if not isinstance(value,dict) or set(value)!={'json'} or not isinstance(value['json'],str):
                raise ValueError('Untyped argument requires JSON-encoded text in json')
            try:return json.JSONDecoder().raw_decode(value['json'].lstrip())[0]
            except ValueError as exc:raise ValueError('Untyped argument JSON is invalid: '+str(exc)) from exc
        if open_dictionary(schema):
            if not isinstance(value,dict) or set(value)!={'json'} or not isinstance(value['json'],str):
                raise ValueError('Dictionary argument requires a JSON-encoded object')
            # Decode the first complete JSON value; models sometimes over-close the string
            # ('{"a": 1}}'). The decoded object is still validated against the declared schema.
            try:decoded=json.JSONDecoder().raw_decode(value['json'].lstrip())[0]
            except ValueError as exc:raise ValueError('Dictionary argument JSON is invalid: '+str(exc)) from exc
            if not isinstance(decoded,dict):raise ValueError('Dictionary JSON must decode to an object')
            # ValidationError is not a ValueError; convert it so the decision is repairable.
            try:validate_value(decoded,schema)
            except ValidationError as exc:raise ValueError('Dictionary argument does not match its schema: '+exc.message[:300]) from exc
            return decoded
        if schema.get('type')=='object':
            required=set(schema.get('required',[]))
            return {key:clean(item,schema['properties'][key]) for key,item in value.items()
                    if item is not None or key in required}
        if schema.get('type')=='array':return [clean(item,schema['items']) for item in value]
        return value
    return clean(arguments,original)


class CompactProtocol:
    version = VERSION
    def __init__(self, session, payload):
        self.s,self.payload=session,payload
        self.sources={};self.documents={};self.entries={};self.tasks={};self.grants={};self.capabilities={}
        self.world_version=session.world.version
        self.input=self.prepare()
        self.schema=self.make_schema()

    def evidence(self, name):
        if name not in self.sources:raise ValueError('Unknown or undelivered evidence reference: '+str(name))
        return self.sources[name]

    def refs(self, values):
        if not values:raise ValueError('Select at least one actual evidence reference')
        return list(dict.fromkeys(self.evidence(value) for value in values))

    def prepare(self):
        p=self.payload;s=self.s
        pending=set(p['turn'].get('pending_input_ids',[]))
        # Recent history shown as evidence; a session may widen it for long multi-step tool work.
        history=p['history'];selected={r['event_id'] for r in history[-getattr(s,'evidence_window',10):]}
        selected.update(pending);selected.update(p['turn']['new_user_message_ids'])
        selected.update(p['turn']['new_observation_ids']);selected.update(p['turn']['feedback_event_ids'][-2:])
        from .observations import retained_read_observations
        # A session may retain more earlier reads (default 8) so long tasks need not re-read sources.
        selected.update(retained_read_observations(history,p['tools'],limit=getattr(s,'retained_read_limit',8),audit=s.audit))
        evidence=[]
        for row in history:
            if row['event_id'] not in selected:continue
            if row['kind'] not in {'dialogue','tool.result','decision.rejected','memory.rejected','tool.rejected_before_execution'}:continue
            key='s'+str(len(evidence)+1);self.sources[key]=row['event_id']
            data=row['data']
            if row['kind']=='dialogue':
                value={'text':data['text']}
                if data.get('feedback'):value['feedback']=data['feedback']
            elif row['kind']=='tool.result':
                text=json.dumps(data.get('result',data.get('error')),ensure_ascii=False)
                value={'tool':data['tool'],'status':data.get('status'),'result':data.get('result',data.get('error')) if len(text)<=18000 else text[:18000], 'truncated':len(text)>18000,
                    'historical':row['event_id'] not in p['turn']['new_observation_ids'],
                    'age_seconds':max(0,s.world.now()-row['time'])}
            else:value={'error':data.get('error'),'effects_applied':data.get('effects_applied',False)}
            evidence.append({'ref':key,'actor':row['actor'],'kind':row['kind'],'time':row['time'],**value})
        reads=list(s.delivered_memory(p))
        navigation_read=p['memory_context']['reads'][0]
        navigation=navigation_read['snippets'][0]
        self.sources['n1']=navigation_read['read_event_id']
        paths=sorted({'user.md','intentions.md'} | {snip['path'] for read in reads
            for snip in read.get('snippets',[]) if snip['path']!='INDEX.md'})
        documents=[]
        for path in paths:
            text=s.memory_files.text(path);meta=s.memory_files.docs[path]
            parts=sorted({(x['start'],x['end'],x['text'],read['read_event_id']) for read in reads for x in read.get('snippets',[])
                         if x['path']==path and x['content_hash']==meta['content_hash']})
            covered=0
            for start,end,part,event in parts:
                if start>covered:break
                covered=max(covered,end)
            read_id=parts[0][3] if parts else None
            key='d'+str(len(documents)+1)
            self.documents[key]={'path':path,'content':text,'hash':meta['content_hash'],'read_id':read_id,'complete':covered>=len(text)}
            if read_id:self.sources[key]=read_id
            excerpts={}
            for read in reads:
                for snippet in read.get('snippets',[]):
                    if snippet['path']==path and snippet['content_hash']==meta['content_hash']:
                        excerpts[(snippet['start'],snippet['end'])]={k:snippet[k] for k in
                            ('fragment_id','start','end','text','truncated','next_offset') if k in snippet}
            documents.append({'ref':key,'document':path,'snippets':list(excerpts.values()),'complete':covered>=len(text)})
            for fragment in s.memory_files.fragments(text):
                end=fragment['start'];anchor=None
                for start,stop,part,event in parts:
                    if start>end:break
                    if stop>end:
                        end=stop;anchor=event
                if fragment['end']>end:continue
                ref='m'+str(len(self.entries)+1)
                self.entries[ref]={**self.documents[key],'fragment':fragment,'document_ref':key,'read_id':anchor}
                self.sources[ref]=anchor
        tasks=[]
        for row in p['tasks']:
            key='t'+str(len(tasks)+1);self.tasks[key]=row;self.sources[key]=row['event_id']
            memory=next((name for name,entry in self.entries.items() if any(r['path']==entry['path'] and r['fragment_id']==entry['fragment']['fragment_id'] for r in row.get('memory_refs',[]))),None)
            receipts=[r for r in s.tasks.receipts.values() if r['key']==row['key']]
            tasks.append({'ref':key,'text':row['text'],'status':row['status'],'phase':row['phase'],
                'due_at':row['due_at'],'repeat':row['repeat'],'memory':memory,'occurrence':row['occurrence'],
                'current_local_time':row.get('current_local_time'),
                'last_delivery_at':max((r['delivered_at'] for r in receipts),default=None),
                'current_occurrence_delivered':any(r['occurrence']==row['occurrence'] and r['version']==row['version'] for r in receipts)})
        jobs=[]
        for job in p['task_jobs']:
            key='j'+str(len(jobs)+1);self.sources[key]=job['event_id']
            task=next((ref for ref,row in self.tasks.items() if row['key']==job['key']),None)
            task_row=self.tasks.get(task,{})
            jobs.append({'ref':key,'task':task,'kind':job['kind'],'trigger':job.get('triggered_by'),
                         'due_at':task_row.get('due_at'),'occurrence':job.get('occurrence'),
                         'event_records':job.get('event_records',[])})
        for cap in p['tools']:
            if cap['app'] in {'System','AssistantChat','Action'}:continue
            grant=None
            if cap['requires_permission']:
                for row in p['permissions']:
                    try:s.permissions.check(row['grant_id'],cap['name'],['*']);grant=row['grant_id'];break
                    except (ValueError,PermissionError):continue
                if grant is None:continue
            self.capabilities[cap['name']]=cap;self.grants[cap['name']]=grant
        read_apps=sorted({c['app'] for c in self.capabilities.values() if not c['write'] and c['app'] not in {'Memory','Capabilities'}})
        return {'current_time':p['current_time'],'current_time_unix':s.world.now(),'evidence':evidence,'documents':documents,
            'memory_navigation':{'ref':'n1',**{key:navigation[key] for key in ('text','truncated','next_offset')}},
            'response_language':response_language(s.audit),
            'context_acquisition':{'proactive_reads_expected':True,'currently_authorized_read_channels':read_apps,
                'policy':'Obtain relevant facts through permitted reads before asking the user for factual context. Ask only for missing access or genuinely unknown user intentions. Historical observations are not automatically current.'},
            'local_operations':{'commit':'Persist one memory entry and register/revise its time reminders or event tasks atomically; no external app grant needed for time reminders',
                'reply':'Answer or ask a question','result':'Prepare a due job for scheduler delivery',
                'control':'Pause, retract or resume an existing task','wait':'Remain silent'},
            'applications':sorted({cap['app'] for cap in p['tools']}),
            'entries':[{'ref':ref,'document':entry['document_ref'],'heading':entry['fragment']['text'].splitlines()[0]} for ref,entry in self.entries.items()],
            'tasks':tasks,'jobs':jobs,'pending_inputs':[ref for ref,event in self.sources.items() if ref.startswith('s') and event in pending],
            'communication':{'reply_required':bool(pending),'note':'Internal memory updates do not discharge a user-facing responsibility. Communicate or continue working.'},
            'delegated_execution':{'enabled':s.enabled,'paused':s.paused,'scope':'Explicit requests and existing tasks, including authorized monitoring'},
            'unattended_discovery':p['responsibility'],
            'permitted_operations':[{'name':c['name'],'description':c['description'],'write':c['write'],
                'access':'permitted_now','confirmation':c.get('confirmation_policy','none')} for c in self.capabilities.values()],
            'permission_expiry':[{'operations':row['tools'],'expires_at':row['expires_at']} for row in p['permissions'] if row.get('valid_now')]}

    def make_schema(self):
        common={'reason':S,'sources':array(enum(*self.sources))}
        disposition=enum('continue','waiting_user','answered','observing','blocked')
        optional_task={'anyOf':[enum(*self.tasks),{'type':'null'}]} if self.tasks else {'type':'null'}
        optional_entry={'anyOf':[enum(*self.entries),{'type':'null'}]} if self.entries else {'type':'null'}
        def call(cap):return obj({'tool':enum(cap['name']),'arguments':business_schema(cap)})
        reads=[call(c) for c in self.capabilities.values() if not c['write']]
        writes=[call(c) for c in self.capabilities.values() if c['write'] and c.get('confirmation_policy')!='specific']
        proposals=[call(c) for c in self.capabilities.values() if c.get('confirmation_policy')=='specific']
        variants=[]
        if reads:variants.append(obj({'kind':enum('read'),'calls':array({'anyOf':reads}),**common}))
        if writes:variants.append(obj({'kind':enum('act'),'call':{'anyOf':writes},**common}))
        if proposals:variants.append(obj({'kind':enum('propose'),'call':{'anyOf':proposals},**common}))
        time_task=obj({'kind':enum('time'),'task':optional_task,'text':S,'at':NS,'repeat':enum('none','interval','daily','weekly'),
            'every_seconds':{'type':['number','null']},'local_time':NS,'timezone':NS,'weekdays':array({'type':'integer'}),'expires_at':NS})
        source_calls=[call(c) for c in self.capabilities.values() if not c['write'] and c['app'] not in {'Memory','Capabilities'}]
        plans=[time_task]
        if source_calls:
            predicate=obj({'path':S,'op':enum('contains','eq','ne','exists','gt','gte','lt','lte'),
                           'value':{'anyOf':[S,{'type':'number'},{'type':'boolean'},{'type':'null'}]}})
            watch=obj({'source':{'anyOf':source_calls},'mode':enum('new','change','level'),
                       'poll_seconds':{'type':'integer'},'predicates':array(predicate)})
            plans.append(obj({'kind':enum('event'),'task':optional_task,'text':S,'watches':array(watch),'expires_at':NS}))
        variants.extend([
            obj({'kind':enum('commit'),'document':enum('user','intentions','journal'),'entry':optional_entry,'title':S,'content':S,
                 'origin':enum('user_request','third_party_request','agent_inferred'),
                 'observed_facts':{'anyOf':[array(obj({'source':S,'quote':S})),{'type':'null'}]},
                 'tasks':array({'anyOf':plans}),'message':NS,'disposition':disposition,**common}),
            obj({'kind':enum('reply'),'text':S,'disposition':disposition,**common}),
            obj({'kind':enum('wait'),'seconds':{'type':['number','null']},'reason':S})])
        if self.tasks:
            variants.extend([
                obj({'kind':enum('result'),'task':enum(*self.tasks),'result':enum('deliver','confirm','defer','fail','finish'),'message':NS,'retry_at':NS,**common}),
                obj({'kind':enum('control'),'task':enum(*self.tasks),'status':enum('active','paused','retracted'),'message':NS,**common})])
        return obj({'operation':{'anyOf':variants}})

    def blank(self, reason):
        return {'message':None,'message_source_ids':[],'tools':[],'memories':[],'matters':[],'tasks':[],
            'task_results':[],'wait_seconds':None,'decision_summary':reason,'memory_updates':[],
            'handled_input_ids':[],'action_basis':[]}

    def memory_ref(self, entry):
        return {'path':entry['path'],'fragment_id':entry['fragment']['fragment_id'],
                'content_hash':entry['hash'],'read_event_id':entry['read_id']}

    def call(self, value, sources):
        name=value['tool']
        if name not in self.capabilities:raise ValueError('Operation is not currently permitted: '+name)
        cap=self.capabilities[name];arguments=cleaned_arguments(value['arguments'],cap['arguments'])
        if cap['write']:arguments['world_version']=self.world_version
        return {'name':name,'arguments_json':json.dumps(arguments,ensure_ascii=False),'grant_id':self.grants[name],'source_ids':sources}

    def task(self, value, source_ids, memory, origin):
        old=self.tasks.get(value['task']) if value.get('task') else None
        if value.get('task') and old is None:raise ValueError('Unknown task reference')
        row={key:copy.deepcopy(old[key]) for key in __import__('prospective_control.human_workspace.tasks',fromlist=['TASK_UPDATE']).TASK_UPDATE['properties'] if key!='expected_version'} if old else {
            'key':'task-'+uuid.uuid4().hex[:12],'text':value['text'],'lifecycle':'one_shot','origin':origin,
            'trigger_mode':'time','completion_condition':value['text'],'status':'active','source_ids':source_ids,'depends_on':[],
            'due_at':None,'not_before':None,'expires_at':None,'prepare_seconds':0,'grace_seconds':300,
            'repeat':{'kind':'none','seconds':None,'local_time':None,'timezone':None,'weekdays':[]},'watch_mode':'any','watches':[],'retrieval_terms':[]}
        row.update(text=value['text'],expected_version=old['version'] if old else 0,source_ids=source_ids,
                   memory_refs=[memory],status='active',expires_at=value['expires_at'])
        if value['kind']=='time':
            repeat={'kind':value['repeat'],'seconds':value['every_seconds'] if value['repeat']=='interval' else None,
                'local_time':value['local_time'] if value['repeat'] in {'daily','weekly'} else None,
                'timezone':value['timezone'] if value['repeat'] in {'daily','weekly'} else None,
                'weekdays':value['weekdays'] if value['repeat']=='weekly' else []}
            if repeat['local_time'] and len(repeat['local_time'])==5:repeat['local_time']+=':00'
            # Invalid repeat fields must be repairable rejections (ValueError), not runtime errors
            # that disable the session (ZoneInfo(None) raises TypeError).
            if repeat['kind'] in {'daily','weekly'}:
                if not repeat['local_time'] or not repeat['timezone']:
                    raise ValueError('daily/weekly reminders need local_time and an IANA timezone')
                try:ZoneInfo(repeat['timezone'])
                except Exception as exc:raise ValueError('Unknown IANA timezone: '+str(repeat['timezone'])) from exc
            if repeat['kind']=='interval' and not (isinstance(repeat['seconds'],(int,float)) and repeat['seconds']>0):
                raise ValueError('interval reminders need positive every_seconds')
            due=value['at']
            if due is None and repeat['kind'] in {'daily','weekly'}:
                due=_iso(daily_after(self.s.world.now(),repeat['local_time'],repeat['timezone'],repeat['weekdays'] if repeat['kind']=='weekly' else None))
            if due is None and repeat['kind']=='interval':due=_iso(self.s.world.now()+repeat['seconds'])
            row.update(due_at=due,repeat=repeat,lifecycle='continuous' if repeat['kind']!='none' else 'one_shot',trigger_mode='time',watches=[])
        else:
            watches=[]
            for i,watch in enumerate(value['watches']):
                call=self.call(watch['source'],source_ids);cap=self.capabilities[call['name']]
                if cap['write'] or cap['app'] in {'Memory','Capabilities'}:raise ValueError('Watch requires a public app read')
                watches.append({'id':'source-'+str(i+1),'tool':call['name'],'arguments_json':call['arguments_json'],
                    'grant_id':call['grant_id'],'interval_seconds':watch['poll_seconds'],'max_queries':1,'mode':watch['mode'],
                    'predicates':[{'path':p['path'],'op':p['op'],'value_json':json.dumps(p['value'])} for p in watch['predicates']]})
            expiry=value['expires_at']
            limits=[self.s.permissions.rows[w['grant_id']]['expires_at'] for w in watches if w['grant_id']]
            if not watches:raise ValueError('Event tasks need at least one authorized source')
            if expiry is None:expiry=_iso(min(limits) if limits else self.s.world.now()+86400)
            if limits and timestamp(expiry)>min(limits):raise ValueError('Observation expiry must remain within the current source grants')
            for watch in watches:
                if watch['interval_seconds']<=0:raise ValueError('Observation poll_seconds must be positive')
                watch['max_queries']=min(10000,max(1,math.ceil((timestamp(expiry)-self.s.world.now())/watch['interval_seconds'])+1))
            row.update(trigger_mode='event',due_at=None,expires_at=expiry,lifecycle='continuous',watches=watches,
                repeat={'kind':'none','seconds':None,'local_time':None,'timezone':None,'weekdays':[]})
        return row

    def expand(self, wire):
        op=wire['operation'];kind=op['kind'];out=self.blank(op['reason']);sources=self.refs(op['sources']) if kind!='wait' else []
        basis=[]
        def why(key,refs=()):basis.append({'action_key':key,'reason':op['reason'],'source_ids':sources,'memory_refs':list(refs),'uncertainties':[]})
        if kind in {'read','act'}:
            values=op['calls'] if kind=='read' else [op['call']]
            if not 1<=len(values)<=6:raise ValueError('Use one to six independent calls')
            for value in values:
                call=self.call(value,sources)
                if kind=='read' and self.capabilities[call['name']]['write']:raise ValueError('Read batch cannot write')
                out['tools'].append(call);why('tool:'+str(len(out['tools'])-1))
        elif kind=='propose':
            value=op['call'];name=value['tool'];cap=self.capabilities[name]
            if cap.get('confirmation_policy')!='specific':raise ValueError('Use the declared proposal workflow')
            arguments=cleaned_arguments(value['arguments'],cap['arguments'])
            out['tools']=[{'name':'Action.propose','arguments_json':json.dumps({'tool':name,'arguments_json':json.dumps(arguments),
                'grant_id':self.grants[name],'reason':op['reason']}),'grant_id':None,'source_ids':sources}];why('tool:0')
        elif kind=='reply':
            out.update(message=op['text'],message_source_ids=sources);why('message')
            self.settle_communication(op,out,sources)
        elif kind=='commit':
            path={'user':'user.md','intentions':'intentions.md','journal':'journal/'+datetime.fromtimestamp(self.s.world.now(),ZoneInfo('America/Los_Angeles')).strftime('%Y_%m_%d')+'.md'}[op['document']]
            entry=self.entries.get(op['entry']) if op['entry'] else None
            if op['entry'] and entry is None:raise ValueError('Unknown entry reference; use the current m reference')
            if entry and entry['path']!=path:raise ValueError('Entry belongs to a different document')
            doc=next((d for d in self.documents.values() if d['path']==path),None)
            if doc is None and (op['tasks'] or op['origin']=='agent_inferred'):
                raise ValueError('Link tasks and inferred needs to a read intentions/user entry; journal entries are historical records')
            if path in self.s.memory_files.docs and (doc is None or not doc['complete']):
                raise ValueError('Read the complete current '+path+' with Memory.read before committing; preserve other entries')
            fragment_id=entry['fragment']['fragment_id'] if entry else 'intent-'+uuid.uuid4().hex[:12]
            current=doc['content'] if doc else '# Journal\n';read_id=doc['read_id'] if doc else None
            memory={'path':path,'fragment_id':fragment_id,'content_hash':doc['hash'] if doc else '', 'read_event_id':read_id or sources[0]}
            out['tasks']=[self.task(value,sources,memory,op['origin']) for value in op['tasks']]
            facts=[]
            if op['origin']=='agent_inferred':
                for fact in op['observed_facts'] or []:
                    ref=self.evidence(fact['source']);row=self.s.audit.index[ref]
                    if ref not in sources or not fact['quote'].strip() or not any(fact['quote'] in text for text in text_values(row['data'])):
                        raise ValueError('Inferred needs require a quote from the selected obtained observation')
                    facts.append({'kind':'fact','claim':fact['quote'],'source_ids':[ref]})
                if not facts:raise ValueError('Separate observed_facts from the inferred need; quote obtained evidence')
            body='## ['+fragment_id+'] '+op['title']+'\n\n'+op['content'].strip()+'\n'
            for fact in facts:body+='\nObserved fact: '+fact['claim']+'\n'
            if op['message']:body+='\nQuestion or update: '+op['message']+'\n'
            body+='\nCommunication: '+op['disposition']+'\n'
            if out['tasks']:body+='\nLinked tasks: '+', '.join(t['key'] for t in out['tasks'])+'\n'
            body+='\nSources: '+', '.join(sources)+'\n'
            if entry:content=current[:entry['fragment']['start']]+body+current[entry['fragment']['end']:]
            else:content=current.rstrip()+'\n\n'+body
            out['memory_updates']=[{'path':path,'expected_hash':doc['hash'] if doc else None,'content':content,'source_ids':sources}];why('memory:'+path)
            for task in out['tasks']:why('task:'+task['key'],[memory])
            if op['origin']=='agent_inferred':
                old=next((m for m in self.s.attention.rows.values() if any(r['path']==path and r['fragment_id']==fragment_id for r in m.get('memory_refs',[]))),None)
                matter={'key':old['key'] if old else 'matter-'+fragment_id,'text':op['title'],'origin':'inferred',
                    'expected_version':old['version'] if old else 0,'status':'awaiting_user' if op['message'] else 'open',
                    'source_ids':sources,'deadline_at':None,'review_at':None,'question':op['message'],
                    'task_keys':[t['key'] for t in out['tasks']],'entities':[],
                    'evidence':facts+[{'kind':'inference','claim':op['title'],'source_ids':sources}],
                    'change_summary':None,'task_impacts':[],'memory_refs':[memory]}
                out['matters']=[matter];why('matter:'+matter['key'],[memory])
            if op['message']:out.update(message=op['message'],message_source_ids=sources);why('message',[memory] if doc else [])
            self.settle_communication(op,out,sources)
        elif kind in {'result','control'}:
            task=self.tasks.get(op['task'])
            if task is None:raise ValueError('Unknown task reference')
            operational=any(j['key']==task['key'] and j['kind'] in {'expired','deadline_missed','monitor_failure'}
                            for j in self.payload['task_jobs'])
            if operational and not op['message']:
                raise ValueError('Explain this monitoring stop/failure to the user when acknowledging or changing its status')
            if kind=='result':
                operation={'deliver':'prepared','confirm':'confirm','defer':'defer','fail':'failed','finish':'complete'}[op['result']]
                if operation=='complete' and task['trigger_mode']=='time':
                    fresh=[self.s.audit.index[ref] for ref in sources if self.s.audit.index[ref]['kind']=='tool.result'
                           and self.s.audit.index[ref]['data'].get('status')=='ok'
                           and self.s.audit.index[ref]['time']>=timestamp(task['due_at'])]
                    if not fresh:raise ValueError('A new time occurrence needs delivery or fresh reviewed evidence; a previous occurrence receipt cannot finish it')
                out['task_results']=[{'key':task['key'],'expected_version':task['version'],'operation':operation,
                    'message':op['message'] if operation=='prepared' else None,'message_source_ids':sources if operation=='prepared' and op['message'] else [],'tools':[],'retry_at':op['retry_at']}]
                if operation=='prepared' and op['message']:why('prepared:'+task['key']+':message')
                if operation!='prepared' and op['message']:
                    out.update(message=op['message'],message_source_ids=sources);why('message')
            else:
                from .tasks import TASK_UPDATE
                update={key:copy.deepcopy(task[key]) for key in TASK_UPDATE['properties'] if key!='expected_version'}
                update.update(status=op['status'],source_ids=sources,expected_version=task['version'],
                    memory_refs=[self.memory_ref(entry) for entry in self.entries.values() if any(r['path']==entry['path'] and r['fragment_id']==entry['fragment']['fragment_id'] for r in task.get('memory_refs',[]))])
                out['tasks']=[update];why('task:'+task['key'],update['memory_refs'])
                if op['message']:
                    out.update(message=op['message'],message_source_ids=sources);why('message')
        elif kind=='wait':
            if self.payload['turn']['pending_input_ids']:
                raise ValueError('A user-facing response is still pending: give a useful answer/question/status or continue preparation before waiting')
            out['wait_seconds']=op['seconds']
        else:raise ValueError('Unknown operation')
        out['action_basis']=basis
        validate_decision_sources(out,self.payload)
        return out

    def settle_communication(self,op,out,sources):
        disposition=op['disposition']
        self.disposition=disposition
        if disposition=='continue':return
        if not out['message'] or not out['message'].strip():
            raise ValueError('Closing communication requires an actual user-facing message; use continue for internal notes')
        if disposition=='observing':
            related=[t for t in out['tasks'] if t['status']=='active']
            related.extend(t for t in self.tasks.values() if t['status']=='active' and t['event_id'] in sources)
            if not related:raise ValueError('observing requires a real linked active task and an explanation')
        out['handled_input_ids']=list(self.payload['turn']['pending_input_ids'])
