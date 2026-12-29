// Local integration test using a fake Spark HTTP service; no Docker required.
// Run only when local ports 4040 and 18080 are free.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { createServer as httpServer } from 'node:http'
import { createServer } from 'vite'

const listen = (server, port) => new Promise((resolve, reject) => {
  server.once('error', reject)
  server.listen(port, '127.0.0.1', () => {server.removeListener('error', reject); resolve()})
})
const close = server => new Promise(resolve => server.close(resolve))

test('native Spark proxy preserves framing, context, assets and redirects', async t => {
  const mock = port => httpServer((req,res)=>{
    const context = req.headers['x-forwarded-context']
    if(req.url === '/redirect') {res.writeHead(302,{Location:'/jobs/'}).end();return}
    if(req.url === '/absolute') {res.writeHead(302,{Location:'http://127.0.0.1:'+port+'/jobs/?x=1'}).end();return}
    if(req.url === '/already') {res.writeHead(302,{Location:context+'/jobs/'}).end();return}
    if(req.url === '/external') {res.writeHead(302,{Location:'https://example.com/outside'}).end();return}
    res.writeHead(200, {'X-Frame-Options':'SAMEORIGIN','Content-Type':'application/json'})
    res.end(JSON.stringify({port,path:req.url,context}))
  })
  const live = mock(4040), history = mock(18080)
  await listen(live,4040);t.after(()=>close(live))
  await listen(history,18080);t.after(()=>close(history))
  const vite = await createServer({server:{host:'127.0.0.1',port:0,strictPort:true},logLevel:'silent'})
  t.after(()=>vite.close())
  await vite.listen()
  const root = 'http://127.0.0.1:'+vite.httpServer.address().port
  for (const [prefix,port] of [['/spark-live',4040],['/spark-archive',18080]]) {
    for (const pathname of ['/','/jobs/','/static/bootstrap.css','/api/v1/applications?limit=1']) {
      const response=await fetch(root+prefix+pathname)
      assert.equal(response.status,200)
      assert.equal(response.headers.get('x-frame-options'),'SAMEORIGIN')
      assert.deepEqual(await response.json(),{port,path:pathname,context:prefix})
    }
    for (const [source,dest] of [['/redirect',prefix+'/jobs/'],['/absolute',prefix+'/jobs/?x=1'],['/already',prefix+'/jobs/'],['/external','https://example.com/outside']]) {
      const response=await fetch(root+prefix+source,{redirect:'manual'})
      assert.equal(response.status,302)
      assert.equal(response.headers.get('location'),dest)
    }
  }
})
