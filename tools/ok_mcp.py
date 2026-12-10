"""Claude 2026-12-08：调用本机 ok-script MCP（http://127.0.0.1:<port>/mcp）的小工具。
主人 2026-12-08 授权自主推进：可启动/停止任务和在 ok 进程内改配置（run_task/run_code）。
键鼠一律走需勾选风险确认的 AI 操控通道（CLAUDE.md 安全分层）。
用法：python tools/ok_mcp.py TOOL [json参数]"""
import asyncio, json, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ALLOWED = {"list_tasks", "reload_tasks", "get_run_status", "screenshot", "list_skills", "get_skill", "stop_task", "run_task", "run_code"}


def connection():
    files = sorted((ROOT / "logs/mcp/connections").glob("*.json"), key=lambda p: p.stat().st_mtime)
    return json.loads(files[-1].read_text(encoding="utf8"))


async def main(tool, args):
    if tool not in ALLOWED:
        raise SystemExit(f"不允许通过 MCP 调用 {tool}（键鼠请走 AI 操控通道）")
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client
    import mcp.client.streamable_http as sh
    httpx = sh.httpx2 if hasattr(sh, "httpx2") else __import__("httpx")
    c = connection()
    url = c.get("url") or f"http://127.0.0.1:{c['port']}/mcp"
    client = httpx.AsyncClient(headers={"Authorization": f"Bearer {c['token']}"}, timeout=60)
    async with streamable_http_client(url, http_client=client) as streams:
        r, w = streams[0], streams[1]
        async with ClientSession(r, w) as s:
            await s.initialize()
            res = await s.call_tool(tool, args)
            for item in res.content:
                print(getattr(item, "text", item))


if __name__ == "__main__":
    # 中文参数经命令行会乱码：用 `code 文件.py` 在 ok 进程里执行脚本，或 `TOOL @args.json` 从文件读参数。
    tool, rest = sys.argv[1], sys.argv[2:]
    if tool == "code":
        tool, args = "run_code", {"source": Path(rest[0]).read_text(encoding="utf8")}
    elif rest and rest[0].startswith("@"):
        args = json.loads(Path(rest[0][1:]).read_text(encoding="utf8"))
    else:
        args = json.loads(rest[0]) if rest else {}
    asyncio.run(main(tool, args))
