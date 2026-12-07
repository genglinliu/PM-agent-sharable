// Offline checks for user-facing feedback, exact permission scopes and workspace isolation.
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm'),assert=require('node:assert/strict');
const html=fs.readFileSync(process.argv[2],'utf8');
for(const id of ['builder','characters','feedback','operationForm'])assert.ok(!html.includes('id="'+id+'"'));
class Element{
 constructor(tag='div'){this.tagName=tag;this.children=[];this.dataset={};this.style={};this.value='';this.checked=false;this.disabled=false;this.scrollTop=0;this.scrollHeight=500;this.clientHeight=500;this._text='';this.classes=new Set();this.classList={add:x=>this.classes.add(x),remove:x=>this.classes.delete(x),contains:x=>this.classes.has(x),toggle:(x,on)=>on?this.classes.add(x):this.classes.delete(x)}}
 set textContent(v){this._text=String(v);this.children=[]}get textContent(){return this._text+this.children.map(c=>c.textContent??c).join('')}
 append(...xs){this.children.push(...xs);if(!this.value&&xs[0]?.value)this.value=xs[0].value}replaceChildren(){this.children=[];this._text='';this.value=''}
 get options(){return this.children}setAttribute(k,v){this[k]=v}close(){this.open=false}showModal(){this.open=true}focus(){}reset(){}click(){return this.onclick?.()}
 querySelectorAll(selector){return flatten(this).filter(x=>x.tagName==='input'&&(selector!=='input:checked'||x.checked))}
}
function flatten(el){return el.children.flatMap(x=>typeof x==='object'?[x,...flatten(x)]:[])}
const elements=new Map([...html.matchAll(/\bid="([^"]+)"/g)].map(m=>[m[1],new Element()]));
const get=id=>{assert.ok(elements.has(id),'Missing UI element: '+id);return elements.get(id)};
let fetchImpl=async()=>({ok:true,json:async()=>[]}),poll;
const context=vm.createContext({document:{getElementById:get,createElement:tag=>new Element(tag)},fetch:(...args)=>fetchImpl(...args),setInterval:fn=>poll=fn,setTimeout:()=>{},console});
get('workspace-token').content='offline-browser-token';
vm.runInContext(fs.readFileSync(path.join(path.dirname(process.argv[2]),'app.js'),'utf8'),context);
vm.runInContext(fs.readFileSync(path.join(path.dirname(process.argv[2]),'memory.js'),'utf8'),context);
// Native app views are unchanged; isolate the shell and authorization behavior here.
vm.runInContext('resetNativeApps=()=>{};renderNativeApps=()=>{}',context);
const read={name:'Mail.list_emails',app:'Mail',write:false,requires_permission:true};
const write={name:'Mail.send_email',app:'Mail',write:true,requires_permission:true};
const calendar={name:'Calendar.add_calendar_event',app:'Calendar',write:true,requires_permission:true};
const message={event_id:'reply-1',time:1,data:{role:'assistant',text:'Your meeting is tomorrow.'}};
const fixture=(run,dialogue=[])=>({run,workspace:{name:run},mode:'real',now:1,dialogue,feedback:[],agent_tools:[read,write,calendar],grants:[],activity:[],notifications:[],apps:{},tools:[]});
function show(s){context.fixture=s;vm.runInContext('state=fixture;render()',context)}
(async()=>{
 let current=fixture('first',[message]);show(current);assert.equal(get('messages').children.length,1);
 get('chat').value='unsent';show(current);assert.equal(get('chat').value,'unsent');
 const calls=[];fetchImpl=async(path,options)=>{const body=JSON.parse(options.body||'{}');calls.push({path,body});if(path.endsWith('/feedback'))current={...current,feedback:[{id:'saved',...body}]};return {ok:true,json:async()=>current}};
 await flatten(get('messages')).find(x=>x.tagName==='button'&&x.textContent==='Helpful').click();
 assert.equal(calls.at(-1).body.event_id,'reply-1');assert.equal(calls.at(-1).body.share,false);assert.ok(get('messages').textContent.includes('Saved'));
 get('manageAccess').click();assert.ok(get('permissionSheet').open);assert.equal(get('allowPermissions').disabled,true);
 const inputs=get('permissionApps').querySelectorAll('input');
 for(const input of inputs)if(input.dataset.app==='Mail'&&input.dataset.mode==='read'||input.dataset.app==='Calendar'&&input.dataset.mode==='write'){input.checked=true;input.onchange()}
 await get('allowPermissions').click();const grant=calls.at(-1).body.change;
 assert.deepEqual(grant.tools,['Mail.list_emails','Calendar.add_calendar_event']);assert.deepEqual(grant.targets,['*']);assert.equal(grant.duration_seconds,3600);assert.equal(get('permissionSheet').open,false);
 // Allow all includes secondary apps, skips unavailable modes and preserves duration.
 const extra={name:'Notes.read',app:'Notes',write:false,requires_permission:true};
 current={...fixture('bulk'),agent_tools:[read,write,calendar,extra]};show(current);
 get('manageAccess').click();assert.equal(get('allowAllAccess').checked,false);
 const countBefore=calls.length;
 get('accessDuration').value='900';get('accessDuration').onchange();
 get('allowAllAccess').checked=true;get('allowAllAccess').onchange();
 assert.equal(calls.length,countBefore);assert.equal(get('allowAllAccess').indeterminate,false);
 assert.ok([...get('permissionApps').querySelectorAll('input'),...get('permissionOtherApps').querySelectorAll('input')].every(input=>input.disabled?!input.checked:input.checked));
 const mailRead=get('permissionApps').querySelectorAll('input').find(input=>input.dataset.app==='Mail'&&input.dataset.mode==='read');
 mailRead.checked=false;mailRead.onchange();assert.equal(get('allowAllAccess').checked,false);assert.equal(get('allowAllAccess').indeterminate,true);
 get('allowAllAccess').checked=true;get('allowAllAccess').onchange();
 await get('allowPermissions').click();
 assert.deepEqual(calls.at(-1).body.change.tools,['Mail.list_emails','Mail.send_email','Calendar.add_calendar_event','Notes.read']);
 assert.equal(calls.at(-1).body.change.duration_seconds,900);assert.deepEqual(calls.at(-1).body.change.targets,['*']);
 get('manageAccess').click();assert.equal(get('allowAllAccess').checked,false);assert.equal(get('allowAllAccess').indeterminate,false);
 get('allowAllAccess').checked=true;get('allowAllAccess').onchange();
 get('allowAllAccess').checked=false;get('allowAllAccess').onchange();assert.equal(get('allowPermissions').disabled,true);
 show({...fixture('no-tools'),agent_tools:[]});get('manageAccess').click();assert.equal(get('allowAllAccess').disabled,true);
 get('manageAccess').click();show(fixture('second'));assert.equal(get('permissionSheet').open,false);assert.equal(get('chat').value,'');assert.ok(!get('messages').textContent.includes(message.data.text));
 // Scheduled work is visible and controls bind to the displayed task version.
 show({...fixture('tasks'),tasks:[{key:'future',text:'Send the agreed update',status:'active',phase:'scheduled',version:3,due_at:'2026-10-22T20:00:00Z'}],monitoring:[]});
 assert.ok(get('taskList').textContent.includes('Send the agreed update'));
 await flatten(get('taskList')).find(x=>x.tagName==='button'&&x.textContent==='Pause').click();
 assert.equal(calls.at(-1).path,'/api/command/task');assert.equal(calls.at(-1).body.key,'future');assert.equal(calls.at(-1).body.expected_version,3);assert.equal(calls.at(-1).body.status,'paused');
 show(fixture('second'));assert.ok(!get('taskList').textContent.includes('Send the agreed update'));
 // The actual page renderer displays sourced follow-up, incomplete review and persistent limits.
 const resetAt=Date.parse('2026-10-24T07:00:00Z')/1000;
 current={...fixture('following'),harness:'prospective',enabled:true,
  responsibility:{enabled:true,state:'budget_exhausted',reviews_used:1,reviews_per_day:1,queries_used:2,queries_per_day:2,next_budget_reset_at:resetAt,pending_observation_ids:['obtained-unreviewed']},
  matters:[{key:'sourced-request',text:'A reply remains undecided.',status:'open',version:5,change_summary:'A new date was obtained.',
   evidence:[{kind:'fact',claim:'The invitation changed.'},{kind:'reference',claim:'Obtained reference material.'},{kind:'prior_knowledge',claim:'An unverified convention.'},{kind:'inference',claim:'Preparation might be needed.'},{kind:'unknown',claim:'<img onerror="never execute">'}]}],
  tasks:[{key:'waiting',text:'Keep the inferred follow-up',status:'active',phase:'prepared',version:1,blocked_reason:'matter_snoozed'},
   {key:'revision',text:'Review a changed commitment',status:'active',phase:'prepared',version:1,revision_pending:true}],
  resources:{used:{model_calls:7,queries:12,tokens:1200,cost_usd:0.012},reserved:{tokens:300,cost_usd:0.01},policy:{max_model_calls:10,max_queries:20,max_tokens:4000,max_cost_usd:1},blocked_reason:'tokens_exhausted',unpriced_calls:1}};
 show(current);
 assert.ok(!get('attentionSection').classList.contains('hidden'));
 for(const text of ['Daily background check limit reached','1 obtained source result still awaiting review','Daily allowance renews','1 / 1 review requests','2 / 2 source queries'])assert.ok(get('attentionState').textContent.includes(text),text);
 assert.ok(get('attentionState').textContent.includes(new Date(resetAt*1000).toLocaleString()));
 for(const text of ['Observed: The invitation changed.','Reference: Obtained reference material.','General knowledge · unverified: An unverified convention.','Possible need: Preparation might be needed.','Still unknown: <img onerror="never execute">'])assert.ok(get('matterList').textContent.includes(text),text);
 assert.ok(!flatten(get('matterList')).some(x=>x.tagName==='img'));
 assert.ok(get('taskList').textContent.includes('Following up is snoozed until your chosen review time.'));
 assert.ok(get('taskList').textContent.includes('Waiting to review changed information.'));
 for(const text of ['The token allowance cannot cover the next request.','Model requests: 7 / 10','Source queries: 12 / 20','Tokens: 1,200 + 300 reserved / 4,000','Spending: $0.0120 + $0.0100 reserved / $1.00','Price is unknown for 1 model request.'])assert.ok(get('resourceState').textContent.includes(text),text);
 // Click the rendered buttons and consume a changing server response, including each new version.
 fetchImpl=async(path,options)=>{const body=JSON.parse(options.body||'{}');calls.push({path,body});if(path.endsWith('/matter'))current={...current,matters:current.matters.map(m=>({...m,status:body.status,version:m.version+1}))};if(path.endsWith('/responsibility'))current={...current,responsibility:{...current.responsibility,enabled:body.enabled}};return {ok:true,json:async()=>current}};
 for(const [label,status,version] of [['Snooze 1 hour','snoozed',5],['Resume now','open',6],['Done','resolved',7]]){
  await flatten(get('matterList')).find(x=>x.tagName==='button'&&x.textContent===label).click();
  assert.equal(calls.at(-1).path,'/api/command/matter');assert.equal(calls.at(-1).body.key,'sourced-request');assert.equal(calls.at(-1).body.expected_version,version);assert.equal(calls.at(-1).body.status,status);
 }
 assert.ok(!flatten(get('matterList')).some(x=>x.tagName==='button'));
 current={...current,matters:current.matters.map(m=>({...m,status:'open',version:8}))};show(current);
 await flatten(get('matterList')).find(x=>x.tagName==='button'&&x.textContent==='Stop following').click();
 assert.equal(calls.at(-1).body.expected_version,8);assert.equal(calls.at(-1).body.status,'dismissed');
 await get('toggleAttention').click();assert.equal(calls.at(-1).path,'/api/command/responsibility');assert.equal(calls.at(-1).body.enabled,false);
 // Switching and closing remove old evidence, quotas, blocked reasons and unreviewed-result counts.
 show(fixture('clean'));
 for(const text of ['A reply remains undecided.','invitation changed','obtained source result','Daily allowance renews','token allowance'])assert.ok(![get('matterList'),get('attentionState'),get('resourceState')].some(el=>el.textContent.includes(text)),text);
 vm.runInContext('state=null;render()',context);
 for(const id of ['matterList','taskList','resourceState','attentionState'])assert.equal(get(id).textContent,'');
 show(fixture('second'));
 // A changed instruction invalidates confirmation even when time/world version stay fixed.
 const proposal={id:'action-1',tool:'Mail.send_email',arguments:{content:'Reviewed update'},reason:'Send the update',
  status:'pending',world_version:3,expires_at:100,valid_now:true};
 current={...fixture('approvals'),world_version:3,approvals:[proposal]};show(current);
 assert.ok(flatten(get('actionApprovals')).some(x=>x.tagName==='button'&&x.textContent==='Confirm & execute'));
 current={...current,approvals:[{...proposal,valid_now:false,invalid_reason:'User instruction revision changed'}]};show(current);
 assert.ok(!flatten(get('actionApprovals')).some(x=>x.tagName==='button'&&x.textContent==='Confirm & execute'));
 assert.ok(get('actionApprovals').textContent.includes('instructions'));
 fetchImpl=async(path,options)=>{calls.push({path,body:JSON.parse(options.body)});current={...current,approvals:[{...proposal,status:'rejected',valid_now:false}]};return {ok:true,json:async()=>current}};
 await flatten(get('actionApprovals')).find(x=>x.tagName==='button'&&x.textContent==='Dismiss').click();
 assert.equal(calls.at(-1).path,'/api/command/action_decision');assert.equal(calls.at(-1).body.approved,false);
 assert.ok(get('actionApprovals').classList.contains('hidden'));
 show({...current,approvals:[{...proposal,status:'uncertain',valid_now:false}]});
 assert.ok(!flatten(get('actionApprovals')).some(x=>x.tagName==='button'));
 show(fixture('second'));assert.equal(get('actionApprovals').textContent,'');
 // Responses from an old poll cannot overwrite a newly opened workspace.
 let resolve;fetchImpl=()=>new Promise(r=>resolve=r);const pending=poll();
 fetchImpl=async()=>({ok:true,json:async()=>fixture('new')});await get('open').click();
 resolve({ok:true,json:async()=>current});await pending;assert.equal(get('identity').textContent,'new');
 console.log('Passed: feedback, scoped grants, sourced matter controls, pending review and quota visibility, task waits, stale approvals, workspace isolation, stale polls.');
})().catch(e=>{console.error(e);process.exitCode=1});
