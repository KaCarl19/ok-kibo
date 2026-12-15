import {DatabaseSync} from "node:sqlite";
import {readFileSync} from "node:fs";
import assert from "node:assert/strict";
import worker from "./worker.mjs";

const db = new DatabaseSync(":memory:");
db.exec(readFileSync(new URL("schema.sql",import.meta.url),"utf8"));
const env = {DB:{prepare(sql){return {bind(...args){return {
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
