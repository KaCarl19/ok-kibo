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
- APbetterMap 已用 git subtree 并入 `apmap/`（来自 codex/minimap-recovery 分支，含历史）；原仓库冻结，主开发在这里。
  地图图块/点位数据（gitignored）已从旧目录复制到 `apmap/maps/`（不含 cache）。旧项目的 AI_HANDOFF / AGENTS / ai/ 都是忽略文件，没有并入。
- 任务：`MapTask`（打开大地图，只读，子进程运行 `apmap/app.py`）；`KiboRouteTask`（自动跑图，需勾选风险确认，仍经 `/api/state` 取定位）。
- 阶段 2：定位/识别改为在 ok 进程内用 ok 截图直接调用 `apmap/bsm`，不再走 HTTP；之后地图界面逐步重写为 Qt 页面。
- 尚未在真实游戏中运行过；heading 约定和转向灵敏度未校准（见 `docs/DESIGN.md` 待验证）。
- 模板示例任务文件（`MyOneTimeTask` 等）仍在，已不注册；可后续删除。

## Log
### 2026-12-08 · Claude · 合并 APbetterMap
- Changed: `apmap/`（subtree）；`src/tasks/MapTask.py`；跑图任务加风险确认开关；`src/config.py` 注册任务；CLAUDE.md / AGENTS.md 安全分层规则。
- Verified: venv 装了 `mss==10.2.0`（主人同意）。ok-kibo 7 个测试通过；`apmap/` 366 个测试 OK（15 个因缺本地 samples/ 或 ai/ 自动跳过：test_calibrate、test_round4 用 read_image 包装跳过，test_round30 模块级跳过）。
- Open: `mss` 还没写进 pyproject/requirements（打包前要加）；用户数据（进度/设置）迁移；阶段 2 进程内定位。
### 2026-12-08 · Claude · 项目初始化
- Changed: 模板落地；新增 `src/kibo/*`、`src/tasks/KiboRouteTask.py`、`tests/test_kibo_logic.py`、`docs/DESIGN.md`、CLAUDE.md / AGENTS.md / GEMINI.md；`src/config.py` 指向 AzurPromilia.exe 并注册任务。
- Verified: 单元测试（纯逻辑）。
- Open: 真机联调、路线录制任务、到点扫描、卡地形处理。
