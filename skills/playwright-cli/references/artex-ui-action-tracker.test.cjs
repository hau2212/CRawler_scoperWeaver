const assert = require('node:assert/strict');
const {EventEmitter} = require('node:events');
const {execFileSync} = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const vm = require('node:vm');
const helper = path.join(__dirname,'artex-ui-action-tracker.py');
const origin = 'http://host.docker.internal:5101';
const env = {...process.env, ARTEX_CRAWL_SESSION:'session-admin-exp1-worker-i2',ARTEX_CRAWL_PROXY:'http://host.docker.internal:8081'};
const tmp = fs.mkdtempSync(path.join(os.tmpdir(),'artex-v644a-'));
let serial = 0;
function build(args, customEnv=env) {
  const id = (++serial).toString(16).padStart(32,'0');
  const result=execFileSync('python3',[helper,'--action-id',id,'--origin',origin,...args],{cwd:tmp,env:customEnv,stdio:['ignore','pipe','pipe']}).toString().trim();
  const code=fs.readFileSync(path.join(tmp,result),'utf8');
  assert.equal(fs.statSync(path.join(tmp,result)).mode & 0o777,0o600);
  return vm.runInNewContext('('+code+')',{URL,Date,setTimeout: fn=>fn()});
}
function request(url,method='GET',resource='xhr') {
  return {url:()=>url,method:()=>method,resourceType:()=>resource};
}
class Page extends EventEmitter {
  constructor(url=origin+'/home') { super(); this.current=url; this.clicks=0; }
  url(){return this.current;}
  getByRole(role,options){assert.equal(role,'button');assert.equal(options.name,'View Detail');assert.equal(options.exact,true);return {click:async opts=>{
    assert.equal(opts.timeout,5000);this.clicks++;
    const r=request(origin+'/api/products/101?token=FAKE_SECRET');
    this.emit('request',r);this.emit('response',{request:()=>r,status:()=>200});
    this.emit('request',request('http://outside.invalid/private?secret=OTHER_SECRET'));
    const failed=request(origin+'/api/other');this.emit('request',failed);this.emit('requestfailed',failed);
  }};}
  async goto(url,opts){this.current=url;const r=request(url,'GET','document');this.emit('request',r);this.emit('response',{request:()=>r,status:()=>200});}
}
(async()=>{
  const click=build(['--type','click','--role','button','--name','View Detail']);
  const p=new Page();const r=await click(p);
  assert.equal(r.action_status,'completed');assert.equal(r.correlation_status,'unverified');assert.equal(r.requests.length,2);
  assert.equal(r.requests[0].path,'/api/products/101');assert.equal(r.requests[0].status,200);assert.equal(r.requests[1].failed,true);
  assert.equal(r.out_of_scope_requests,1);assert.equal(p.listenerCount('request'),0);assert.equal(p.listenerCount('response'),0);assert.equal(p.listenerCount('requestfailed'),0);
  assert(!JSON.stringify(r).includes('SECRET'));assert(!JSON.stringify(r).includes('outside.invalid'));assert.equal(p.clicks,1);
  console.log('PASS: click observation, redaction and listener cleanup');
  const outside=new Page('http://outside.invalid');assert.equal((await click(outside)).action_status,'scope_mismatch');assert.equal(outside.clicks,0);
  const bad=new Page();bad.getByRole=()=>({click:async()=>{throw Error('secret')}});assert.equal((await click(bad)).action_status,'failed');assert.equal(bad.listenerCount('request'),0);
  console.log('PASS: scope mismatch and failed action');
  const nav=build(['--type','navigate','--path','/products']);const n=await nav(new Page('about:blank'));assert.equal(n.action_status,'completed');assert.equal(n.after_path,'/products');assert.equal(n.requests[0].resource_type,'document');
  console.log('PASS: same-origin navigation');
  const flood=new Page();flood.getByRole=()=>({click:async()=>{for(let i=0;i<210;i++) flood.emit('request',request(origin+'/api/'+i));}});const f=await click(flood);assert.equal(f.requests.length,200);assert.equal(f.dropped_requests,10);
  console.log('PASS: bounded request buffer');
  for (const [args,e] of [[['--type','navigate','--path','//outside.invalid'],env],[['--type','click','--role','textbox','--name','Password'],env],[['--type','navigate','--path','/x?token=secret'],env],[['--type','navigate','--path','/x'],{...env,ARTEX_CRAWL_SESSION:''}],[['--type','navigate','--path','/x'],{...env,ARTEX_CRAWL_PROXY:'http://localhost:8080'}]]) assert.throws(()=>build(args,e));
  // Any registered origin (port, HTTPS) is accepted; non-canonical origins are not.
  const gen=(o)=>execFileSync('python3',[helper,'--action-id',(++serial).toString(16).padStart(32,'0'),'--origin',o,'--type','navigate','--path','/x'],{cwd:tmp,env,stdio:['ignore','pipe','pipe']});
  for (const o of ['http://host.docker.internal:3000','https://automationexercise.com','http://host.docker.internal:5000','https://lab.example.test:8443']) gen(o);
  for (const o of ['http://host.docker.internal:3000/','https://automationexercise.com:443','http://USER@host:3000','ftp://host','http://host.docker.internal:3000/login','http://Host.docker.internal:3000','http://host:0']) assert.throws(()=>gen(o));
  console.log('PASS: generator rejects invalid inputs');
})().catch(e=>{console.error(e);process.exitCode=1;}).finally(()=>fs.rmSync(tmp,{recursive:true,force:true}));
