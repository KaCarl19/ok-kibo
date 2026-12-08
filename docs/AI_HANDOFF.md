# AI handoff log (Claude ⇄ GPT ⇄ Gemini)

开工前读「Current state」和最新条目；完工后在 `## Log` 下最上方追加一条。北京时间。

Entry format:
```
### YYYY-MM-DD HH:MM · <Claude|GPT> · <topic>
- Changed: files + one line each
- Verified: tests / real game run?
- Open: what's unfinished or unverified
```

## Current state
- 项目由 ok-script-app 模板（ok-script 3.0.19）初始化；`.venv` 为 Python 3.12。
- 唯一业务任务：`KiboRouteTask`（自动跑图记录特殊奇波），依赖 APbetterMap `/api/state`。
- 尚未在真实游戏中运行过；heading 约定和转向灵敏度未校准（见 `docs/DESIGN.md` 待验证）。
- 模板示例任务文件（`MyOneTimeTask` 等）仍在，已不注册；可后续删除。

## Log
### 2026-12-08 · Claude · 项目初始化
- Changed: 模板落地；新增 `src/kibo/*`、`src/tasks/KiboRouteTask.py`、`tests/test_kibo_logic.py`、`docs/DESIGN.md`、CLAUDE.md / AGENTS.md / GEMINI.md；`src/config.py` 指向 AzurPromilia.exe 并注册任务。
- Verified: 单元测试（纯逻辑）。
- Open: 真机联调、路线录制任务、到点扫描、卡地形处理。
