# CLAUDE.md — ok-kibo 底层规则（主人 2026-12-07 定）

ok-kibo：基于 ok-script 的《蓝色星原：旅谣》自动跑图 + 记录特殊（异色/闪光）奇波工具。
设计见 `docs/DESIGN.md`；协作日志见 `docs/AI_HANDOFF.md`（每次开工先读顶部「Current state」和最新条目，完工后追加一条）。

## 三 AI 协作（沿用 QQbot / APbetterMap 的做法）
- Claude = 指挥：规划、拆任务、写 spec、集成、测试、向主人汇报。
- GPT (Codex) = 平级指挥 + 主力实现：`codex exec`，cwd = 本项目，不要 `--ephemeral`。
  - 请求块：`GOAL / FILES(edit|readonly) / CONTEXT / CONSTRAINTS / ACCEPTANCE(cmd + expected) / OUTPUT`
  - 让它按 `CHANGES / RISKS / QUESTIONS / SUGGESTIONS / TESTS` 回复，逐条处理。
  - codex.exe 在 Codex 桌面版包里：`(Get-AppxPackage OpenAI.Codex).InstallLocation\app\resources\codex.exe`。
    调用：`codex.exe exec -C <项目> -s workspace-write -o ai/NN_reply.md - < ai/NN_spec.md`（spec/回复放 `ai/`，已忽略）。
  - 先查额度：`C:/Users/shima/Desktop/QQbot/scripts/ai_quota.py`（`poll_codex()` 后看 `blocked('gpt')`；键名是 gpt，`blocked('codex')` 永远为空）。主人 2026-12-08：5h 用完时允许 GPT 用额外点数。
  - 主人 2026-12-08：需要时把实现交给 GPT，Claude 只做审查和统筹。
  - 几行的小改动 Claude 直接做。
- Gemini = 文本评审/第二意见：只走官方 agy，用全局 helper
  `C:/Users/shima/Desktop/QQbot/.venv/Scripts/python.exe C:/Users/shima/.codex/tools/ask_gemini.py prompt.md -o reply.md --model gemini-4-carbon-high`
  - 主人 2026-12-08：Gemini 可以用 Carbon（`gemini-4-carbon-high` / `-medium` / `-low`）。用于设计审查、代码审查（贴代码文本）。
  - 永远不要用 CLIProxyAPI 或任何代理/OAuth 包装（旧号因此被封）。
  - agy 只能看文本，看不了截图；`authentication failed` 不要重试，告诉主人。
- 分歧时比较理由选更好的，不默认听指挥的。

## 项目约束（派给 GPT 时放进 CONSTRAINTS）
- **APbetterMap 已并入 `apmap/`（git subtree，2026-12-08），主开发在 ok-kibo**；原仓库 KaCarl19/APbetterMap 冻结，发布/改 README 前问主人。
- **安全分层（硬规则）**：`apmap/` 和所有地图功能只读截屏，绝不加键鼠模拟、内存读写、注入。
  键鼠模拟只允许出现在 `src/kibo/camera.py`、`src/kibo/camera_agent.py`（子会话输入助手）、`src/kibo/input_backend.py` 与跑图/AI 操控任务里，
  且这些任务必须由用户勾选「我已了解键鼠模拟的封号风险」才运行；子会话输入助手只由这些任务启动，只提供按键、鼠标相对移动、以及限定在游戏窗口内的点击/拖动地图（坐标 0–1，窗口外一律拒绝）。
- **AI 操控游戏的底线（主人 2026-12-08）**：调试通道 / 将来给玩家的 AI 操控 API、CLI 绝不碰任何氪金内容（抽卡、充值、商城购买等），
  除非玩家在设置里打开明确的「允许」开关（默认关）。这条也放进派给 GPT 的 CONSTRAINTS。
- `apmap/` 内部的约束沿用原 APbetterMap 规则：Tk 调用只在 Tk 线程；启动交还焦点；测试不碰主人数据。
- 不读 `apmap/data/`、`apmap/config.json`、`apmap/logs/`、`apmap/samples/`（个人数据）。
- 参考项目 `C:\Users\shima\Desktop\ok-kibo-ref\ok-ap`（AGPL-3.0）**只读参考，不复制代码**，避免本项目被 AGPL 传染。
  游戏事实（exe 名、窗口类名、按键）可以用。
- 不抢焦点、不在主人游戏时弹窗；后台子进程用 `creationflags=0x08000000`（claude/codex/agy 启动除外）。
- 真实游戏截图、录像、记录只留本地（`user_data/`、`screenshots/` 不提交）。
- 用户可见文字用中文；时间用北京时间（本机 UTC-10）。
- 新依赖、下载、安装要主人明确同意（说明文件、来源、大小）。额外点数主人已允许使用（2026-12-08），派活时仍留意额度。
- 提交/推送/发布只在主人说了才做。

## 开发
- 环境：`.venv`（Python 3.12，ok-script 依赖按 `requirements.txt` 锁定）。
- 调试运行：`.venv/Scripts/python.exe main_debug.py`
- 测试：`.venv/Scripts/python.exe -m unittest discover -s tests -p "test_*.py"`（纯逻辑测试不需要游戏）
  地图部分：在 `apmap/` 下 `../.venv/Scripts/python.exe -m unittest discover -s tests -p "test_*.py"`
- 框架 API 以已安装的 `.venv/Lib/site-packages/ok` 源码为准；`.agents/skills/` 里有 ok-script 官方技能说明。
