// Real browser cross-site mutation regression. Disposable loopback fixtures only.
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const http=require('node:http'),fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'../..'),out=path.resolve(process.argv[2]||path.join(__dirname,'.work/security-browser'));
fs.mkdirSync(out,{recursive:true});
const script=String.raw`
import importlib.util,json,os,pathlib,sys,tempfile
from http.server import ThreadingHTTPServer
root=pathlib.Path(sys.argv[1]);out=pathlib.Path(sys.argv[2])
with tempfile.TemporaryDirectory(dir=out) as tmp:
 config=pathlib.Path(tmp)/'config.json';config.write_text('{"client_back_buffer_s":0}')
 os.environ['ROOFTOPTV_CONFIG']=str(config)
 spec=importlib.util.spec_from_file_location('security_browser_server',root/'server/server.py')
 s=importlib.util.module_from_spec(spec);spec.loader.exec_module(s)
 server=ThreadingHTTPServer(('127.0.0.1',0),s.Handler)
 print(json.dumps({'port':server.server_port}),flush=True)
 server.serve_forever()
`;
(async()=>{
 let child,browser,attacker;
 try{
 child=spawn(process.env.PYTHON||'python',['-u','-c',script,root,out],{stdio:['ignore','pipe','pipe']});
 let err='';child.stderr.on('data',c=>err+=c);
 const port=await new Promise((resolve,reject)=>{let text='';child.stdout.on('data',c=>{text+=c;const line=text.split('\n')[0];try{resolve(JSON.parse(line).port)}catch{}});child.once('exit',code=>reject(new Error('Fixture exited '+code+': '+err)));setTimeout(()=>reject(new Error('Fixture readiness timed out: '+err)),15000).unref()});
 const target=`http://127.0.0.1:${port}`;
 attacker=http.createServer((req,res)=>{res.setHeader('Content-Type','text/html');res.end('<!doctype html><title>Cross-site fixture</title>')});
 await new Promise(resolve=>attacker.listen(0,'127.0.0.1',resolve));
 const origin=`http://localhost:${attacker.address().port}`;
 browser=await chromium.launch({headless:true,executablePath:process.env.BROWSER_EXE||(process.platform==='win32'?'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe':undefined)});
 const p=await browser.newPage();await p.goto(origin);
 const responses=[];p.on('response',r=>{if(r.url().startsWith(target))responses.push({url:r.url(),status:r.status()})});
 await p.evaluate(async target=>{await fetch(target+'/api/config',{method:'POST',mode:'no-cors',headers:{'Content-Type':'text/plain'},body:JSON.stringify({client_back_buffer_s:23})});await fetch(target+'/api/restart',{method:'POST',mode:'no-cors'})},target);
 const response=await p.request.get(target+'/api/config');assert.equal(response.status(),200);
 const view=await response.json();const value=view.items.find(i=>i.key==='client_back_buffer_s').value;
 assert.equal(value,0);assert.equal(responses.filter(r=>r.status===403).length,2);
 const result={pass:true,origin,target,requests:responses,storedValue:value,scope:'Real Edge loopback cross-site requests, not a public-site Local Network Access bypass test'};
 fs.writeFileSync(path.join(out,'result.json'),JSON.stringify(result,null,2));console.log('PASS real browser cross-site JSON and bodyless restart rejected; fixture configuration unchanged');
 }finally{if(browser)await browser.close();if(attacker)await new Promise(r=>attacker.close(r));if(child){child.kill();await new Promise(r=>{if(child.exitCode!==null)r();else child.once('exit',r)})}}
})().catch(e=>{console.error(e);process.exitCode=1});
