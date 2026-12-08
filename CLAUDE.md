# CLAUDE.md — ok-kibo 底层规则（主人 2026-12-07 定）

ok-kibo：基于 ok-script 的《蓝色星原：旅谣》自动跑图 + 记录特殊（异色/闪光）奇波工具。
设计见 `docs/DESIGN.md`；协作日志见 `docs/AI_HANDOFF.md`（每次开工先读顶部「Current state」和最新条目，完工后追加一条）。

## 三 AI 协作（沿用 QQbot / APbetterMap 的做法）
- Claude = 指挥：规划、拆任务、写 spec、集成、测试、向主人汇报。
- GPT (Codex) = 平级指挥 + 主力实现：`codex exec`，cwd = 本项目，不要 `--ephemeral`。
  - 请求块：`GOAL / FILES(edit|readonly) / CONTEXT / CONSTRAINTS / ACCEPTANCE(cmd + expected) / OUTPUT`
  - 让它按 `CHANGES / RISKS / QUESTIONS / SUGGESTIONS / TESTS` 回复，逐条处理。
  - 先查额度：`C:/Users/shima/.codex/tools/ai_quota.py`；5h 窗口 ≥ ~80% 或数据过期 → Claude 自己做。
  - 几行的小改动 Claude 直接做。
- Gemini = 文本评审/第二意见：只走官方 agy，用全局 helper
  `C:/Users/shima/Desktop/QQbot/.venv/Scripts/python.exe C:/Users/shima/.codex/tools/ask_gemini.py prompt.md -o reply.md`
  - 永远不要用 CLIProxyAPI 或任何代理/OAuth 包装（旧号因此被封）。
  - agy 只能看文本，看不了截图；`authentication failed` 不要重试，告诉主人。
- 分歧时比较理由选更好的，不默认听指挥的。

## 项目约束（派给 GPT 时放进 CONSTRAINTS）
- 本项目会模拟键鼠（自动跑图）。这部分只能留在 ok-kibo 里：
  **绝不能把输入模拟、内存读写、注入加进 APbetterMap**（那边是只读截屏的硬规则）。
- 与 APbetterMap 只通过它的本机 LAN API（`/api/state` 等，需 token）读数据；改 APbetterMap 本身要主人另外同意，并在那个项目按它自己的 AGENTS.md 做。
- 参考项目 `C:\Users\shima\Desktop\ok-kibo-ref\ok-ap`（AGPL-3.0）**只读参考，不复制代码**，避免本项目被 AGPL 传染。
  游戏事实（exe 名、窗口类名、按键）可以用。
- 不抢焦点、不在主人游戏时弹窗；后台子进程用 `creationflags=0x08000000`（claude/codex/agy 启动除外）。
- 真实游戏截图、录像、记录只留本地（`user_data/`、`screenshots/` 不提交）。
- 不读 APbetterMap 的 `data/`、`config.json`、`logs/`、`samples/`、`ai/`。
- 用户可见文字用中文；时间用北京时间（本机 UTC-10）。
- 新依赖、下载、安装要主人明确同意（说明文件、来源、大小）。不要用额外点数。
- 提交/推送/发布只在主人说了才做。

## 开发
- 环境：`.venv`（Python 3.12，ok-script 依赖按 `requirements.txt` 锁定）。
- 调试运行：`.venv/Scripts/python.exe main_debug.py`
- 测试：`.venv/Scripts/python.exe -m unittest discover -s tests -p "test_*.py"`（纯逻辑测试不需要游戏）
- 框架 API 以已安装的 `.venv/Lib/site-packages/ok` 源码为准；`.agents/skills/` 里有 ok-script 官方技能说明。
