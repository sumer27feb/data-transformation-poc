// Offline frontend contract and initial-render smoke tests. No AWS, Docker or running API.
// Run: node --test tests/run-api-smoke.cjs
const assert = require('node:assert/strict')
const { test } = require('node:test')
const fs = require('node:fs')
const path = require('node:path')
const Module = require('node:module')
const ts = require('typescript')
const React = require('react')
const { renderToStaticMarkup } = require('react-dom/server')

// Compile project TS/TSX in memory with the project's installed TypeScript.
// No dependencies added and no production files are written.
const modules = new Map()
function load(relative) {
  const base = path.resolve(__dirname, '../src', relative)
  return loadFile(base)
}
function loadFile(base) {
  const file = [base, base+'.ts', base+'.tsx'].find(p=>fs.existsSync(p)&&fs.statSync(p).isFile())
  if (!file) throw new Error('Cannot load '+base)
  if (file.endsWith('.css')) return {}
  if (modules.has(file)) return modules.get(file).exports
  const m = new Module(file, module)
  m.filename = file
  m.paths = Module._nodeModulePaths(path.dirname(file))
  const original = m.require.bind(m)
  m.require = name => name.startsWith('.') ? loadFile(path.resolve(path.dirname(file),name)) : original(name)
  modules.set(file,m)
  const output = ts.transpileModule(fs.readFileSync(file,'utf8'),{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.CommonJS,jsx:ts.JsxEmit.ReactJSX,esModuleInterop:true}}).outputText
  m._compile(output,file)
  return m.exports
}

const api = load('services/executionApi')
const types = load('types/execution')
const format = load('utils/execution')
const details = load('components/execution/ExecutionDetails')
const Run = load('pages/Run').default
const id = 'e6c2a084-d501-47a0-95af-82cfa9d1f3bc'
const artifact_id = 'de1bee80-15e7-58b5-962c-023000841749'
const stamp = '2026-12-29T17:18:02.039358Z'
const checksum = 'a'.repeat(64)
const job = {
  execution_id:id,name:'Healthcare test run',description:'Contract fixture',
  artifact:{artifact_id,version:1},artifact_checksum:checksum,
  source:{source_id:'5146e83b-145c-4792-9d77-84ee7bd7f158',version:1},
  target:{target_id:'c0691f71-2286-4640-86da-f6fbd52efca9',version:1},
  mapping:{mapping_id:'376653d9-51f3-4c67-a920-d5825e56ceaa',version:1},
  input:{bucket:'fixture-bucket',key:'raw/test.ndjson',size_bytes:175020,etag:'etag',version_id:null,last_modified:stamp,checksum:null},
  runtime:{docker_image:'apache/spark:3.5.0-python3',spark_version:'3.5.0',spark_master:'local[2]',docker_cpus:2,docker_memory:'3g',driver_memory:'1g',timeout_seconds:600,container_name:'spark-runtime',container_id:null},
  status:'QUEUED',cancel_requested:false,summary:null,outputs:null,failure:null,log_file:null,
  created_at:stamp,updated_at:stamp,started_at:null,finished_at:null,
}
const file = (name,size=100,content_type='application/x-ndjson')=>({key:'processed/'+id+'/'+name,size_bytes:size,checksum,content_type})
const complete = {
  ...job,status:'SUCCEEDED',started_at:stamp,finished_at:'2026-12-29T17:19:03.750558Z',updated_at:'2026-12-29T17:19:03.750558Z',
  summary:{input_count:10,accepted_count:6,rejected_count:4},
  outputs:{accepted:file('accepted.ndjson'),rejected:file('rejected.ndjson'),summary:file('summary.json',73,'application/json')},
  log_file:file('execution.log',100,'text/plain; charset=utf-8'),
}
const request = {name:job.name,description:job.description,artifact:job.artifact,input_key:job.input.key}
function mock(t,body,status=200,headers={}) {
  const calls=[]
  t.mock.method(globalThis,'fetch',async(url,options)=>{
    calls.push({url,options})
    return new Response(typeof body==='string'?body:JSON.stringify(body),{status,headers:{'content-type':'application/json',...headers}})
  })
  return calls
}
test('submit exact revision, input key and no runtime overrides',async t=>{
  const calls=mock(t,job,202)
  assert.deepEqual(await api.submitExecution(request),job)
  assert.equal(calls[0].url,'/api/executions')
  assert.equal(calls[0].options.method,'POST')
  assert.deepEqual(JSON.parse(calls[0].options.body),request)
})
test('history supports status filter and abort',async t=>{
  const calls=mock(t,[job])
  const signal=new AbortController().signal
  assert.deepEqual(await api.listExecutions(signal,'QUEUED'),[job])
  assert.equal(calls[0].url,'/api/executions?status=QUEUED')
  assert.equal(calls[0].options.signal,signal)
  assert.equal(calls[0].options.cache,'no-store')
})
test('empty history is valid',async t=>{
  mock(t,[])
  assert.deepEqual(await api.listExecutions(),[])
})
test('history refuses unexpected response shape',async t=>{
  mock(t,{executions:[job]})
  await assert.rejects(api.listExecutions(),/Unexpected execution history/)
})
test('detail requests exact ID and preserves result fields',async t=>{
  const calls=mock(t,complete)
  assert.deepEqual(await api.getExecution(id),complete)
  assert.equal(calls[0].url,'/api/executions/'+id)
})
test('detail rejects mismatched ID',async t=>{
  mock(t,{...job,execution_id:'different'})
  await assert.rejects(api.getExecution(id),/different execution/)
})
test('cancellation pending response (202) is not terminal',async t=>{
  const calls=mock(t,{...job,cancel_requested:true},202)
  const response=await api.cancelExecution(id)
  assert.equal(response.cancel_requested,true)
  assert.equal(types.isTerminal(response.status),false)
  assert.equal(calls[0].url,'/api/executions/'+id+'/cancel')
  assert.equal(calls[0].options.method,'POST')
})
test('completed cancellation response (200)',async t=>{
  mock(t,{...job,status:'CANCELLED',cancel_requested:true,finished_at:stamp},200)
  assert.equal((await api.cancelExecution(id)).status,'CANCELLED')
})
test('results exact metadata and reconciled counts',async t=>{
  const result={execution_id:id,status:'SUCCEEDED',summary:complete.summary,outputs:complete.outputs}
  const calls=mock(t,result)
  assert.deepEqual(await api.getExecutionResults(id),result)
  assert.equal(calls[0].url,'/api/executions/'+id+'/results')
})
test('invalid reconciliation rejected',async t=>{
  mock(t,{execution_id:id,status:'SUCCEEDED',summary:{input_count:10,accepted_count:5,rejected_count:4},outputs:complete.outputs})
  await assert.rejects(api.getExecutionResults(id),/Unexpected execution results/)
})
test('successful all-rejected job remains successful',async t=>{
  const rejected={...complete,summary:{input_count:100,accepted_count:0,rejected_count:100},outputs:{...complete.outputs,accepted:file('accepted.ndjson',0)}}
  mock(t,rejected)
  const saved=await api.getExecution(id)
  assert.equal(saved.status,'SUCCEEDED')
  assert.equal(saved.summary.accepted_count,0)
  const html=renderToStaticMarkup(React.createElement(details.default,{job:saved,active:false,refreshing:false,refresh(){},requestCancel(){},cancelling:false,cancelError:null}))
  assert.match(html,/All records were rejected/)
  assert.match(html,/Succeeded/)
  assert.match(html,/100/)
})
test('logs use text response and exact content',async t=>{
  const calls=mock(t,'Spark started\nUnicode: ✓\n',200,{'content-type':'text/plain; charset=utf-8'})
  assert.equal(await api.getExecutionLogs(id),'Spark started\nUnicode: ✓\n')
  assert.equal(calls[0].url,'/api/executions/'+id+'/logs')
})
test('empty log is valid',async t=>{
  mock(t,'',200,{'content-type':'text/plain'})
  assert.equal(await api.getExecutionLogs(id),'')
})
test('wrong log content type rejected',async t=>{
  mock(t,{log:'unexpected'})
  await assert.rejects(api.getExecutionLogs(id),/Unexpected execution log/)
})
test('409 busy is surfaced without retrying POST',async t=>{
  const calls=mock(t,{detail:{code:'EXECUTION_BUSY',message:'One execution active'}},409)
  await assert.rejects(api.submitExecution(request),e=>e.code==='EXECUTION_BUSY'&&e.status===409&&e.message==='One execution active')
  assert.equal(calls.length,1)
})
test('503 runtime blocked is preserved',async t=>{
  mock(t,{detail:{code:'EXECUTION_RUNTIME_BLOCKED',message:'Runtime blocked'}},503)
  await assert.rejects(api.submitExecution(request),e=>e.code==='EXECUTION_RUNTIME_BLOCKED'&&e.status===503)
})
test('422 field diagnostic is readable',async t=>{
  mock(t,{detail:[{loc:['body','artifact','version'],msg:'Must be greater than zero'}]},422)
  await assert.rejects(api.submitExecution(request),/artifact.version: Must be greater than zero/)
})
test('404 router or execution missing is preserved',async t=>{
  mock(t,{detail:'Not Found'},404)
  await assert.rejects(api.listExecutions(),e=>e.status===404)
})
test('missing or malformed job response rejected',async t=>{
  mock(t,{...job,runtime:null})
  await assert.rejects(api.getExecution(id),/Unexpected execution metadata/)
})
test('lifecycle cancellation availability',()=>{
  for (const status of ['QUEUED','PREPARING','RUNNING']) assert.equal(types.canCancel({...job,status}),true)
  for (const status of ['PERSISTING','SUCCEEDED','FAILED','CANCELLED']) assert.equal(types.canCancel({...job,status}),false)
  assert.equal(types.canCancel({...job,cancel_requested:true}),false)
})
test('initial Run markup has labelled controls and disabled submission',()=>{
  const html=renderToStaticMarkup(React.createElement(Run,{active:false,artifact:null,onArtifact(){},onTransform(){}}))
  assert.match(html,/New execution/)
  assert.match(html,/aria-label="PySpark artifact"/)
  assert.match(html,/aria-label="Artifact revision"/)
  assert.match(html,/aria-label="Raw dataset"/)
  assert.match(html,/<button[^>]*type="submit"[^>]*disabled/)
  assert.match(html,/Execution history/)
})
test('failure diagnostic is visible, no fabricated progress or output counts',()=>{
  const failed={...job,status:'FAILED',finished_at:stamp,failure:{stage:'PREPARING',code:'WORKSPACE_FAILED',message:'Staging failed',exit_code:null,occurred_at:stamp}}
  const html=renderToStaticMarkup(React.createElement(details.default,{job:failed,active:false,refreshing:false,refresh(){},requestCancel(){},cancelling:false,cancelError:null}))
  assert.match(html,/WORKSPACE_FAILED/)
  assert.match(html,/Staging failed/)
  assert.doesNotMatch(html,/Input records/)
  assert.doesNotMatch(html,/Cancel run/)
})
test('byte display distinguishes zero-byte files',()=>assert.equal(format.formatBytes(0),'0 B'))
