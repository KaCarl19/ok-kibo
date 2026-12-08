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
- ok 左侧有原生 Qt「大地图」页：点位/图标/分类只用素素地图（`tools/fetch_susu.py` 下载到 `apmap/maps/susu/`），定位、区域、特殊奇波提醒并记录；扫图/画线/完成标记等仍在独立 Tk 窗口。
- 任务：`MapTask`（打开大地图，只读，子进程运行 `apmap/app.py`）；`KiboRouteTask`（自动跑图，需勾选风险确认，仍经 `/api/state` 取定位）。
- 阶段 2：定位/识别改为在 ok 进程内用 ok 截图直接调用 `apmap/bsm`，不再走 HTTP；之后地图界面逐步重写为 Qt 页面。
- 尚未在真实游戏中运行过；heading 约定和转向灵敏度未校准（见 `docs/DESIGN.md` 待验证）。
- 模板示例任务文件（`MyOneTimeTask` 等）仍在，已不注册；可后续删除。

## Log
### 2026-12-08 · Claude(统筹) + GPT(实现) + Gemini Carbon(审查) · 大地图改用素素地图
- Changed (GPT, spec ai/01、02、04)：`src/kibo/susu.py`（解析素素 apmap/3 数据、空间索引、世界坐标防重叠、搜索、计数、底板解析）；`tools/fetch_susu.py`（下载 map.json 与图标/底板，`--refresh` 更新）；`src/ui/MapTab.py`（只用素素点位与图标、底板合成缓存、素素式分类侧边栏、悬停提示、设置防抖保存）；`tests/test_susu.py`。旧 promilia 点位已从 Qt 页移除。
- Changed (Claude)：`apmap/tests/test_bluestarmap.py` 缺本地样本时跳过（生成地图缓存后这组测试不再整体跳过）。
- Review：Gemini 两轮（spec 审查、代码审查）；Claude 采纳 8 条，驳回 2 条（线程竞争：状态只在 Qt 线程改；坐标越界：8421 点全在 0–8192）。
- Verified：ok-kibo 25 测试 OK；apmap 测试 OK（17 跳过）；离屏渲染确认图标、底板、侧边栏、整页布局；平移重绘约 6 ms/帧。数据：8421 点、368 个图标/底板，存 `apmap/maps/susu/`（已忽略，CC BY-NC 4.0）。
- Open：真机定位下的跟随与悬停未验证；旧 Tk 窗口仍用 promilia 点位（完成进度挂在旧点位 ID 上），是否也换成素素待主人决定；HiDPI 图标清晰度。
### 2026-12-08 · Claude · ok 内置原生 Qt 大地图页（第一轮）
- Changed: `src/kibo/map_service.py`（进程内跑 apmap LiveWorker，按名 apmap_app 加载 app.py）；`src/ui/MapTab.py`（Qt 画布复用 bsm.render 的 viewport_image / pin / player_marker）；`src/config.py` 注册 custom_tabs；跑图任务优先用 MapService，没开时退回 HTTP；`src/kibo/window.py` + MapTask 切前台。
- Verified: 离屏渲染底图+点位+玩家箭头（模拟 heading=45° 指向东北，正确）；三区域地图和点位都加载；真机定位未验证（测试时小地图不可见）。
- Open: 扫图、画线、完成标记、搜索、悬浮小地图、手机同步、自动标记、抓捕识别还没搬到 Qt 页；Qt 页与独立地图同时开会重复截屏。
### 2026-12-08 · Claude · 合并 APbetterMap
- Changed: `apmap/`（subtree）；`src/tasks/MapTask.py`；跑图任务加风险确认开关；`src/config.py` 注册任务；CLAUDE.md / AGENTS.md 安全分层规则。
- Verified: venv 装了 `mss==10.2.0`（主人同意）。ok-kibo 7 个测试通过；`apmap/` 366 个测试 OK（15 个因缺本地 samples/ 或 ai/ 自动跳过：test_calibrate、test_round4 用 read_image 包装跳过，test_round30 模块级跳过）。
- Open: `mss` 还没写进 pyproject/requirements（打包前要加）；用户数据（进度/设置）迁移；阶段 2 进程内定位。
### 2026-12-08 · Claude · 项目初始化
- Changed: 模板落地；新增 `src/kibo/*`、`src/tasks/KiboRouteTask.py`、`tests/test_kibo_logic.py`、`docs/DESIGN.md`、CLAUDE.md / AGENTS.md / GEMINI.md；`src/config.py` 指向 AzurPromilia.exe 并注册任务。
- Verified: 单元测试（纯逻辑）。
- Open: 真机联调、路线录制任务、到点扫描、卡地形处理。
