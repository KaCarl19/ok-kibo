import {DatabaseSync} from "node:sqlite";
import {readFileSync} from "node:fs";
import assert from "node:assert/strict";
import worker from "./worker.mjs";

const db = new DatabaseSync(":memory:");
db.exec(readFileSync(new URL("schema.sql",import.meta.url),"utf8"));
const env = {DB:{prepare(sql){return {run(){return db.prepare(sql).run()},bind(...args){return {
  run(){return {meta:db.prepare(sql).run(...args)}},
  first(){return db.prepare(sql).get(...args)}
}}}}}};
const row = {事件数:9,已定位:7,丢失次数:1,同区恢复次数:1,恢复总毫秒:1000,最长恢复毫秒:1000};
const report = {格式:"ok-kibo-map-v1",版本:"v1.0.9-beta.4",区服:"不提供",分辨率档位:"不提供",观测中断次数:0,区域统计:{新芽山谷:row}};
const req = async (r, i=1) => {
  const body = JSON.stringify({id:i.toString(16).padStart(32,"0"),report:r});
  const headers = {"content-length":String(Buffer.byteLength(body)), "content-type":"application/json"};
  return (await worker.fetch(new Request("https://example.org/v1/map",{method:"POST",headers,body}), env)).status;
};
const count = () => db.prepare("SELECT count(*) n FROM reports").get().n;
assert.equal((await worker.fetch(new Request("https://example.org/v1/map"),env)).status,405);
for(const data of [{...report,ip:"not-allowed"}, {...report,区服:"other"}, {...report,区域统计:{foo:row}},
  {...report,区域统计:{新芽山谷:{...row,x:12}}}, {...report,区域统计:{新芽山谷:{...row,事件数:-1}}}]){
  assert.equal(await req(data),400);
}
assert.equal(count(),0);
const now = Date.now();
Date.now = () => now;
for(let i=1;i<=8;i++)assert.equal(await req(report,i),204);
assert.equal(await req(report,1),204);
assert.equal(await req(report,9),429);
assert.equal(count(),8);
await worker.scheduled({scheduledTime:now+15*86400000},env);
assert.equal(count(),0);
console.log("Worker D1 checks passed");
const page = async path=>worker.fetch(new Request("https://example.org"+path),env);
assert.match(await (await page("/")).text(),/board.js/);
const js=await (await page("/board.js")).text();
const keys=await crypto.subtle.generateKey({name:"ECDSA",namedCurve:"P-256"},true,["sign","verify"]);
const pub=Buffer.from(await crypto.subtle.exportKey("raw",keys.publicKey)).toString("base64");
const source=readFileSync(new URL("worker.mjs",import.meta.url),"utf8").replace(/const publicKey = ".*?";/,'const publicKey = "'+pub+'";');
const testWorker=(await import("data:text/javascript;base64,"+Buffer.from(source).toString("base64"))).default;
const at=Math.floor(now/1000);
const sample={at,rows:Array.from({length:5},()=>[8,4,3,1]),focus:[2,0]};
async function post(obj,w=testWorker,mutate=false){
  const body=JSON.stringify(obj);
  const signature=await crypto.subtle.sign({name:"ECDSA",hash:"SHA-256"},keys.privateKey,Buffer.from("ok-kibo-progress-v1\n"+body));
  const headers={"content-type":"application/json","content-length":String(Buffer.byteLength(body)),
    "X-Progress-Signature":Buffer.from(signature).toString("base64")};
  return (await w.fetch(new Request("https://example.org/v1/progress",{method:"POST",body:mutate?body.replace("8","9"):body,headers}),env)).status;
}
const get=async()=> (await page("/v1/progress")).json();
db.exec("DROP TABLE public_progress");
assert.equal(await post(sample,worker),403);
assert.equal(await post(sample,testWorker,true),403);
for (const data of [{extra:"x"},{at:at-91},{at:at+91},{focus:[1,1]},{focus:[5]},{rows:[]},
  {rows:sample.rows.map(()=>[8,3,2,3])}]) assert.equal(await post({...sample,...data}),400);
assert.equal((await page("/v1/progress")).status,503);
assert.equal(await post(sample),204);
assert.equal(await post(sample),409);
assert.equal(await post({...sample,at:at-1}),409);
assert.equal(await post({...sample,at:at+1}),204);
assert.deepEqual(await get(),{...sample,at:at+1,changed:at,now:at});
assert.equal(await post({...sample,at:at+2,focus:[0]}),204);
assert.equal((await get()).changed,at+2);
assert.equal(db.prepare("SELECT COUNT(*) n FROM public_progress").get().n,1);
assert.equal(count(),0);
const nodes={},doc={hidden:true,addEventListener(){},getElementById(id){return nodes[id]??={}}};
const display=new Function("document","window","setInterval",js+";return display;")(doc,doc,()=>{});
display({...sample,changed:at,now:at});
assert.equal(nodes.percent.textContent,"50.0%");
assert.equal(nodes.status.textContent,"同步正常");
display({...sample,changed:at,now:at+151});
assert.equal(nodes.status.textContent,"同步暂停");
assert.equal(nodes.percent.textContent,"50.0%");
console.log("Signed progress, isolation, stale UI checks passed");
