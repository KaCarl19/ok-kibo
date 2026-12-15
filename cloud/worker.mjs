// D1 binding DB. No read route, request logging or client credentials.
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

const reply = status => new Response(null, {status, headers: {"Cache-Control":"no-store"}});
export default {
  async fetch(req, env) {
    const url = new URL(req.url);
    if (url.pathname === "/" && ["GET","HEAD"].includes(req.method)) {
      const page = await fetch("https://raw.githubusercontent.com/KaCarl19/ok-kibo/codex/feat/beta-feedback/public/progress.html",
        {redirect:"manual", cf:{cacheEverything:true, cacheTtl:300}});
      if (!page.ok) return reply(503);
      return new Response(req.method === "GET" ? page.body : null, {headers:{
        "Content-Type":"text/html; charset=utf-8",
        "Cache-Control":"public, max-age=300",
        "Content-Security-Policy":"default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
        "Referrer-Policy":"no-referrer",
        "X-Content-Type-Options":"nosniff"
      }});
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
