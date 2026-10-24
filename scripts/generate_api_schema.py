#!/usr/bin/env python3
"""Generate the reviewed v1 OpenAPI contract; no credentials or user data."""
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]

def ref(name):return {'$ref':'#/components/schemas/'+name}
def obj(props,required=()):return {'type':'object','properties':props,'required':list(required)}
def array(item):return {'type':'array','items':item}
def nullable(value):return {'anyOf':[value,{'type':'null'}]}
S={'type':'string'};B={'type':'boolean'};I={'type':'integer'}
line=obj({'id':{'type':'integer','minimum':1},'t':S,'text':S},['id','t','text'])
card=obj({k:S for k in ['term','cat','ex','why','src','t','created_at','context','detail']})
card['properties'].update(id=I,line_id=nullable(I),occurrences=array(obj({'line_id':I,'t':S},['line_id','t'])))
card['required']=['id','term','ex','t','occurrences','context']
review=obj({k:S for k in ['id','title','t','context','background','explanation']})
review['properties'].update(line_id=nullable(I),pending_line=B,done=B,messages=array(obj({'role':S,'content':S},['role','content'])))
review['required']=['id','title','t','line_id','context','messages','done']
state=obj({k:S for k in ['status','engine','source','llm','started_at','elapsed','partial','note','summary','save_file','session_id','session_ts','ai_status','summary_status','summary_error','note_file','provider']},['status','started','elapsed','session_id','line_count','card_count','review_count'])
state['properties'].update({k:B for k in ['started','paused','save_on','llm_on','llm_ready']})
state['properties'].update({k:I for k in ['revision','line_count','card_count','review_count']})
state['properties'].update(in_rms={'type':'number'},in_peak={'type':'number'})
base={'ok':{'type':'boolean','const':True},'api_version':{'type':'integer','const':1}}
def response_schema(props,required=()):return obj({**base,**props},['ok','api_version',*required])
profile=obj({'base_url':S,'model':S,'has_key':B},['base_url','model','has_key'])
settings=response_schema({'provider':{'enum':['glm','deepseek']},'profiles':obj({'glm':profile,'deepseek':profile},['glm','deepseek']),'llm_enabled':B,'save_media':B,'cloud_disabled':B,'report_archive':B},['provider','profiles','llm_enabled','save_media','cloud_disabled','report_archive'])
schemas={
 'Line':line,'Card':card,'Review':review,'State':state,
 'Health':response_schema({'service':S,'backend_version':S,'session_id':S,'pid':I,'ready':B,'demo':B,'closing':B,'safe_to_exit':B,'shutdown_error':S,'capabilities':array(S)},['service','ready','session_id','closing','safe_to_exit']),
 'Settings':settings,
 'Delta':response_schema({'session_id':S,'reset':B,'state':ref('State'),'lines':array(ref('Line')),'next_line':I,'has_more':B,'revision':I,'cards':nullable(array(ref('Card'))),'reviews':nullable(array(ref('Review')))},['session_id','reset','state','lines','next_line','has_more','revision','cards','reviews']),
 'Job':response_schema({'job_id':S,'kind':S,'key':S,'status':{'enum':['running','done','error']},'result':{},'error':S},['job_id','kind','status']),
 'Accepted':response_schema({'job_id':S},['job_id']),
 'Error':obj({'ok':{'const':False},'api_version':I,'error':obj({'code':S,'message':S},['code','message'])},['ok','error']),
 'Session':obj({'lines':array(ref('Line')),'cards':array(ref('Card')),'reviews':array(ref('Review')),'session_id':S,'session_ts':S,'started_at':S,'status':S,'summary':S,'summary_status':S},['lines','cards','session_id']),
}
paths={}
schemas['Report']=obj({'markdown':S,'status':{'type':'string','enum':['idle','running','done','error']},'generated_at':S,'model':S,'error':S},['markdown','status','generated_at','model','error'])
schemas['Delta']['properties']['report']=nullable(ref('Report'))
schemas['Session']['properties']['report']=ref('Report')
def query(name,schema,required=False):return {'name':name,'in':'query','required':required,'schema':schema}
def add(path,method,summary,response,body=None,params=(),markdown=False):
    responses={'200':{'description':'Success','content':{'text/markdown' if markdown else 'application/json':{'schema':response}}}}
    for code in ['400','403','404','409','500']:
        responses[code]={'description':'Request or service error','content':{'application/json':{'schema':ref('Error')}}}
    operation={'summary':summary,'responses':responses,'parameters':list(params)}
    if method=='post':
        operation['parameters'].append({'name':'Idempotency-Key','in':'header','required':False,'schema':{'type':'string','minLength':1,'maxLength':128},'description':'Reuse for retries of the same action; last 256 accepted keys retained per process.'})
        operation['requestBody']={'required':False,'content':{'application/json':{'schema':body or obj({})}}}
    paths.setdefault(path,{})[method]=operation
add('/health','get','Service readiness, not microphone readiness',ref('Health'))
add('/api/v1/health','get','Service lifecycle',ref('Health'))
add('/api/v1/status','get','Lightweight state',response_schema({'state':ref('State')},['state']))
add('/api/v1/state','get','Incremental transcript and revision-based collections',ref('Delta'),params=[query('session_id',S),query('after_line',{'type':'integer','minimum':0,'default':0}),query('revision',{'type':'integer','minimum':-1,'default':-1}),query('limit',{'type':'integer','minimum':1,'maximum':1000,'default':200})])
add('/api/v1/settings','get','Redacted provider settings',ref('Settings'))
add('/api/v1/jobs','get','Accepted background job status',ref('Job'),params=[query('id',S,True)])
add('/api/v1/sessions','get','Most recent 100 lessons',response_schema({'sessions':array(obj({'file':S,'started_at':S,'lines':I,'reviews':I,'session_id':S,'recordings_count':I,'recordings_bytes':I},['file','started_at','lines','reviews','session_id','recordings_count','recordings_bytes'])),'total_bytes':I},['sessions','total_bytes']))
add('/api/v1/session','get','Archived full lesson',response_schema({'session':ref('Session')},['session']),params=[query('file',S,True)])
add('/api/v1/notes.md','get','Markdown for current or archived lesson',S,params=[query('file',S)],markdown=True)
add('/api/v1/start','post','Manually start recognition',response_schema({'started':B,'already':B},['started','already']))
for name in ['pause','resume']:add('/api/v1/'+name,'post',name,response_schema({'paused':B},['paused']))
for name in ['save','llm']:add('/api/v1/'+name,'post',name,response_schema({'on':B},['on']),obj({'on':B},['on']))
config=obj({'provider':{'enum':['glm','deepseek']},'base_url':S,'model':S,'api_key':{'type':'string','writeOnly':True,'description':'Empty preserves existing key'},'on':B})
add('/api/v1/settings','post','Persist candidate provider settings',response_schema({'settings':obj({'provider':S,'profiles':obj({'glm':profile,'deepseek':profile})},['provider','profiles'])},['settings']),config)
add('/api/v1/settings/test','post','Test candidate settings without saving',ref('Accepted'),config)
add('/api/v1/review','post','Mark a source line, card, or current speech',response_schema({'review':ref('Review')},['review']),obj({'line_id':{'type':'integer','minimum':1},'card_id':{'type':'integer','minimum':1},'title':S}))
add('/api/v1/review/update','post','Update mastery and optionally title',response_schema({}),obj({'id':S,'done':B,'title':S},['id','done']))
add('/api/v1/ask','post','Ask a source-aware follow-up',ref('Accepted'),obj({'review_id':S,'question':S},['review_id','question']))
for name in ['finish','shutdown']:add('/api/v1/'+name,'post',name+' lesson; shutdown also exits after persistence',ref('Accepted'),obj({'summarize':{'type':'boolean','default':True}}))
archive_file={'type':'string','pattern':'^[0-9-]+$','description':'Session filename stem, without .json; omit for the current lesson.'}
add('/api/v1/report','get','Read current or archived lesson report',response_schema({'report':ref('Report')},['report']),params=[query('file',archive_file)])
add('/api/v1/report','post','Generate a current or archived full-source lesson report asynchronously',ref('Accepted'),obj({'regenerate':{'type':'boolean','default':False},'file':archive_file}))
doc={'openapi':'3.1.0','info':{'title':'Lecture Companion Native Backend','version':'1.0.0','description':'Loopback API. Discover actual base_url from stdout ready. See NATIVE_BACKEND_API.md for merge and shutdown semantics.'},'servers':[{'url':'http://127.0.0.1:{port}','variables':{'port':{'default':'8765','description':'Replace with ready.base_url port; do not hardcode this example.'}}}],'paths':paths,'components':{'schemas':schemas}}
(ROOT/'docs/native-backend.openapi.json').write_text(json.dumps(doc,ensure_ascii=False,indent=2)+'\n')
print('Generated OpenAPI v1 contract with',len(paths),'paths.')
