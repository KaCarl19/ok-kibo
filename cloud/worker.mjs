// D1 binding DB. No report read route, request logging or client credentials.
const regions = ["首次定位前", "新芽山谷", "弗利斯城邦", "其他区域"];
const fields = ["事件数", "已定位", "丢失次数", "同区恢复次数", "恢复总毫秒", "最长恢复毫秒"];
const exact = (o, keys) => o && typeof o === "object" && !Array.isArray(o)
  && Object.keys(o).length === keys.length && keys.every(k => Object.hasOwn(o, k));
const count = (v, max) => Number.isSafeInteger(v) && v >= 0 && v <= max;
function valid(r) {
  if (!exact(r, ["格式", "版本", "区服", "分辨率档位", "观测中断次数", "区域统计"])
      || r.格式 !== "ok-kibo-map-v1" || r.版本 !== "v1.0.9-beta.4"
      || !["不提供", "国服", "日服", "繁中服", "其他"].includes(r.区服)
      || !["不提供","720p","900p","1080p","1440p","2160p","其他"].includes(r.分辨率档位)
      || !count(r.观测中断次数, 30000) || !r.区域统计 || typeof r.区域统计 !== "object") return false;
  let total = 0;
  for (const [area, row] of Object.entries(r.区域统计)) {
    if (!regions.includes(area) || !exact(row, fields)) return false;
    const [n, ok, lost, found, ms, longest] = fields.map(k => row[k]);
    if (!count(n, 30000) || !n || !count(ok, n) || !count(lost, Math.min(ok, n-ok))
        || !count(found, lost) || !count(ms, 900000) || !count(longest, ms)
        || ms > longest * found || (area === regions[0] && ok)) return false;
    total += n;
  }
  return total > 0 && total <= 30000 && r.观测中断次数 <= total;
}

const page = `<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>ok-kibo · 开发进度</title><style>
*{box-sizing:border-box}body{margin:0;background:#f1f6f4;color:#163837;font:16px/1.6 system-ui,"Microsoft YaHei",sans-serif;font-variant-numeric:tabular-nums}
main{width:min(92%,840px);margin:22px auto 56px}
header,.line,nav{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:6px 12px}
header{padding:6px 3px 20px}header b{font-size:23px;letter-spacing:-1px}
#status{border-radius:20px;background:#fff0ce;color:#754700;font-size:14px;padding:5px 14px}
#status.on{background:#d5f4e7;color:#076352}#status:before{content:"";display:inline-block;width:8px;height:8px;border-radius:50%;background:currentColor;margin-right:8px}
article{background:radial-gradient(ellipse at 100% 5%,#216761,transparent 66%),#103437;color:white;border-radius:24px;padding:clamp(21px,5vw,38px)}
h1{margin:0;font-size:clamp(20px,4vw,27px)}strong{font-size:clamp(50px,10vw,80px);line-height:1.36;letter-spacing:-2px}
p,footer,small{color:#506c6b;font-size:14px}article p{color:#d7eae6;margin:8px 0 18px}
nav{border-top:1px solid #ffffff36;padding-top:16px}nav b{color:#8df3cc}
progress{appearance:none;width:100%;height:9px;border:0;background:#dfe9e8;border-radius:10px;overflow:hidden;accent-color:#118278}
progress::-webkit-progress-bar{background:#dfe9e8}progress::-webkit-progress-value{background:#118278;border-radius:10px}
article progress{height:13px}article progress::-webkit-progress-bar{background:#466568}article progress::-webkit-progress-value{background:#7ce6c0}
#times{margin:12px 4px 22px}h2{font-size:20px;margin:20px 4px 8px}
#focus{margin:0 4px 14px;color:#18685f}section{background:white;padding:16px 22px;border-radius:15px;margin:10px 0}
section .line{font-size:17px;font-weight:600}section small{color:#11746a;margin-right:10px}section p{margin:3px 0 0}
footer{padding:14px 5px}a{color:#086b61}footer a{display:inline-block;margin-top:10px}
</style><script defer src="/board.js"></script></head>
<body><main><header><b>◈　ok-kibo</b><span id="status" role="status">正在连接</span></header>
<noscript>请开启 JavaScript 查看实时进度。</noscript>
<article><h1>开发进度 · 已进入验证</h1><div class="line"><strong id="percent">—</strong><span id="count"></span></div>
<progress id="total" aria-label="已进入验证的任务比例"></progress>
<p>包括离线验证、实机观察、待返工和已验收的任务。仍在验证的功能可能会变化。</p>
<nav><span>实机观察或已验收　<b id="seen">—</b></span><span>正式验收　<b id="done">—</b></span></nav></article>
<p class="line" id="times"><span id="change">等待进度数据</span><span id="sync">北京时间</span></p>
<h2>各方向验证进度</h2><p id="focus"></p><div id="groups"></div>
<footer>前台每 15 秒检查一次。同步暂停时保留上次数据。最近方向按任务更新时间列出。<br>
每项只计一次，包含规划、暂停及可选功能。正式验收须有独立实机证据。百分比无法用来推算发布日期。<br>
非官方社区项目 · 此页仅展示开发进度，玩家报告不公开。<br>
<a href="https://github.com/KaCarl19/ok-kibo/releases/tag/v1.0.9-beta.4">查看 Beta 4 测试说明 ↗</a></footer></main></body></html>`;

const script = `
const names = ["定位与导航","基础动作","净空与避障","巡图与覆盖","特殊目标与扩展"];
const el = id => document.getElementById(id);
const pct = (value,total) => (100*value/total).toFixed(1)+"%";
const time = stamp => new Date((stamp+8*3600)*1000).toISOString().slice(0,19).replace("T"," ");
let busy = false, last = 0;
function state(label,ok=false) {
  el("status").textContent=label;
  el("status").className=ok?"on":"";
}
function display({rows,focus,at,changed,now}) {
  if(at<last) return;
  const [n,started,seen,done]=rows[0].map((_,i)=>rows.reduce((s,row)=>s+row[i],0));
  el("percent").textContent=pct(started,n);
  el("count").textContent=started+" / "+n+" 项";
  el("total").max=n;
  el("total").value=started;
  el("seen").textContent=seen+" 项";
  el("done").textContent=done+" / "+n+" 项（"+pct(done,n)+"）";
  el("change").textContent="进度变更　"+time(changed);
  el("sync").textContent="最近同步　"+time(at)+" 北京时间";
  el("focus").textContent=focus.length?"最近验证方向　"+focus.map(i=>names[i]).join("、"):"";
  el("groups").innerHTML=rows.map(([size,count,live,passed],i)=>
    '<section><div class="line"><span><small>0'+(i+1)+'</small>'+names[i]+'</span><b>'+pct(count,size)+'</b></div>'+
    '<progress aria-label="'+names[i]+'" max="'+size+'" value="'+count+'"></progress>'+
    '<p>进入验证 '+count+'/'+size+' 项　·　实机观察或已验收 '+live+' 项　·　验收通过 '+passed+' 项</p></section>').join("");
  last=at;
  if(now-at>150) state("同步暂停");
  else state("同步正常",true);
}
async function refresh() {
  if(busy || document.hidden) return;
  busy=true;
  const ctrl=new AbortController();
  const timer=setTimeout(()=>ctrl.abort(),9000);
  try {
    const r=await fetch("/v1/progress",{cache:"no-store",signal:ctrl.signal});
    if(!r.ok) throw Error();
    display(await r.json());
  } catch {
    state(last?"连接中断 · 保留上次数据":"连接失败 · 正在重试");
  } finally { clearTimeout(timer); busy=false; }
}
document.addEventListener("visibilitychange",refresh);
window.addEventListener("online",refresh);
window.addEventListener("offline",()=>state("网络离线"));
setInterval(refresh,15000);
refresh();`;

const publicKey = "BIuzu472Lu9q5072AcI433Pg3CNzLLRgSPLRdWXluqjatUXSA0U5t8snMyRrUJ8Wq/AxBYA8ho/rtI9A8vMLMhI=";
const decode = s => Uint8Array.from(atob(s),c=>c.charCodeAt(0));
const validStats = ({rows,focus}) =>
  Array.isArray(rows) && rows.length===5 && rows.every(row=>
    Array.isArray(row) && row.length===4 && row[0]>0 &&
    row.every((n,i)=>count(n,i ? row[i-1] : 10000))) &&
  Array.isArray(focus) && focus.length<=2 && new Set(focus).size===focus.length &&
  focus.every(i=>count(i,4) && rows[i][1]>0);

async function progress(req,db) {
  const now = Math.floor(Date.now()/1000);
  if (req.method==="GET") {
    const row = await db.prepare("SELECT at,changed,payload FROM public_progress WHERE singleton=?").bind(1).first();
    if (!row) return reply(503);
    const {rows,focus}=JSON.parse(row.payload);
    if (!validStats({rows,focus})) return reply(503);
    return Response.json({rows,focus,at:row.at,changed:row.changed,now},
      {headers:{"Cache-Control":"no-store","X-Content-Type-Options":"nosniff"}});
  }
  if (req.method!=="POST") return reply(405);
  const signature=req.headers.get("X-Progress-Signature");
  if (!signature || !/^[a-zA-Z0-9+/]{86}==$/.test(signature)) return reply(403);
  if (req.headers.get("content-type")!=="application/json" || req.headers.has("content-encoding")) return reply(415);
  const length=Number(req.headers.get("content-length"));
  if (!(length>0 && length<=1024)) return reply(413);
  let data;
  try {
    const body=await req.arrayBuffer();
    if (body.byteLength!==length) return reply(400);
    const key=await crypto.subtle.importKey("raw",decode(publicKey),{name:"ECDSA",namedCurve:"P-256"},false,["verify"]);
    const text=new TextDecoder("utf-8",{fatal:true}).decode(body);
    const bytes=new TextEncoder().encode("ok-kibo-progress-v1\n"+text);
    if (!await crypto.subtle.verify({name:"ECDSA",hash:"SHA-256"},key,decode(signature),bytes)) return reply(403);
    data=JSON.parse(text);
    if (!exact(data,["at","rows","focus"]) || !Number.isSafeInteger(data.at) ||
        Math.abs(now-data.at)>90 || !validStats(data)) return reply(400);
  } catch { return reply(400); }
  const payload=JSON.stringify({rows:data.rows,focus:data.focus});
  const save=()=>db.prepare(`INSERT INTO public_progress(singleton,at,changed,payload) VALUES (1,?,?,?)
    ON CONFLICT(singleton) DO UPDATE SET at=excluded.at,payload=excluded.payload,
    changed=CASE WHEN public_progress.payload=excluded.payload THEN public_progress.changed ELSE excluded.changed END
    WHERE excluded.at>public_progress.at`).bind(data.at,data.at,payload).run();
  let result;
  try { result=await save(); }
  catch (err) {
    if (!String(err).includes("no such table: public_progress")) throw err;
    await db.prepare(`CREATE TABLE IF NOT EXISTS public_progress (
  singleton INTEGER PRIMARY KEY CHECK(singleton=1),
  at INTEGER NOT NULL,
  changed INTEGER NOT NULL,
  payload TEXT NOT NULL
);`).run();
    result=await save();
  }
  return reply(result.meta.changes===1 ? 204 : 409);
}

const reply = status => new Response(null, {status, headers: {"Cache-Control":"no-store"}});
export default {
  async fetch(req, env) {
    const url = new URL(req.url);
    if (["/","/board.js"].includes(url.pathname) && ["GET","HEAD"].includes(req.method)) {
      const html=url.pathname==="/";
      return new Response(req.method==="HEAD" ? null : (html?page:script), {headers:{
        "Content-Type":(html?"text/html":"application/javascript")+"; charset=utf-8",
        "Cache-Control":"no-store",
        "Content-Security-Policy":"default-src 'none'; script-src 'self'; connect-src 'self'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
        "Referrer-Policy":"no-referrer",
        "X-Content-Type-Options":"nosniff"
      }});
    }
    if (url.pathname==="/v1/progress" && !url.search) {
      try { return await progress(req,env.DB); }
      catch { return reply(503); }
    }
    if (url.pathname !== "/v1/map" || url.search) return reply(404);
    if (req.method !== "POST") return reply(405);
    if (req.headers.get("content-type") !== "application/json" || req.headers.has("content-encoding"))
      return reply(415);
    const length = Number(req.headers.get("content-length"));
    if (!(length > 0 && length <= 4096)) return reply(413);
    let data;
    try {
      const bytes = await req.arrayBuffer();
      if (bytes.byteLength !== length) return reply(400);
      data = JSON.parse(new TextDecoder("utf-8", {fatal:true}).decode(bytes));
      if (!exact(data, ["id", "report"]) || typeof data.id !== "string"
          || !/^[a-f0-9]{32}$/.test(data.id) || !valid(data.report)) return reply(400);
    } catch { return reply(400); }
    try {
      const hash = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(data.id));
      const id = [...new Uint8Array(hash)].map(n => n.toString(16).padStart(2, "0")).join("");
      const minute = Math.floor(Date.now()/60000);
      const result = await env.DB.prepare(
        "INSERT OR IGNORE INTO reports(id,bucket,report) SELECT ?,?,? " +
        "WHERE (SELECT COUNT(*) FROM reports WHERE bucket=?) < 8"
      ).bind(id, minute, JSON.stringify(data.report), minute).run();
      if (result.meta.changes === 1) return reply(204);
      const exists = await env.DB.prepare("SELECT 1 FROM reports WHERE id=?").bind(id).first();
      return reply(exists ? 204 : 429);
    } catch { return reply(503); }
  },
  async scheduled(event, env) {
    await env.DB.prepare("DELETE FROM reports WHERE bucket < ?")
      .bind(Math.floor(event.scheduledTime/60000) - 14*1440).run();
  }
};
