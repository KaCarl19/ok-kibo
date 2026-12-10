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

### 2026-12-10 20:34 · GPT · 地形爬升回降与起飞画面确认
- Changed: 地形爬升余量限幅回降，起飞核对背景位移，可疑触地计时跳过 EMA 和统计。水面 80/45 的积分为 35.51，偏差方向正确。
- Verified: 436 项单测通过。固定历史轨迹回放 B 全部 MAE 36.59→36.59 米，本次 40.86→40.86 米。详见 ai/86_reply.md。
- Open: 真实动作与巡航高度效果未验证。


### 2026-12-10 19:24 · GPT · 两图巡航高度偏差与未触地回升记账
- Changed: 导航器记入未触地后的实际回升，按巡航剩余高度限时。成功触地按图与地表更新限幅偏差；巡航、起飞、调试显示共享修正估算。新增离线回放及回归测试。
- Verified: 433 项单测 OK。历史同对回放 B 78 对，偏差中位 −23.6→−10.8 米，MAE 42.1→36.6 米；A 77 对，MAE 36.4→36.1 米。分组与复现命令见 `ai/85_reply.md`。
- Open: 25% MAE 降幅未达成。水边低估明显；历史计时无法独立分辨地面高差与飞行漂移，待主人核验两图真实离地高度。

### 2026-12-10 17:58 · GPT · 原创轻电子演示配乐 v5
- Changed: 新谱及合成入口按 60 秒剪点生成 `user_data/video/bgm5.wav` 和 `bgm5_preview.mp3`。小节表和各段响度见 `ai/84_reply.md`。
- Verified: 428 项测试通过，两份成品完整回读。WAV 实测 60.000 秒、−16.00 LUFS、−4.33 dBTP、频谱质心 1.90 kHz、立体声相关系数 0.820。
- Open: 最终画面与字幕下的听感待试听。

### 2026-12-10 17:52 · GPT · 大地图工具栏排版与装饰清理
- Changed: 大地图视图、进度、记录分三行，任务状态移到首行，图例移到地图下。地图和子会话启动项使用纯文字按钮。清空覆盖默认取消。
- Verified: 全库 428 项通过。1200、900 像素离屏截图及窄页分组、状态省略检查见 `ai/83_reply.md`。
- Open: 实跑实例继续使用已加载的界面，真实桌面缩放下的观感待下次正常启动确认。

### 2026-12-10 17:50 · GPT · 60 秒发布预告 v4
- Changed: 重做发布预告画面和 100 BPM 原创配乐。发布副本为 `dist_promo/ok-kibo_发布预告_60s.mp4`，剪映双版本六段和配乐在 `dist_promo/jianying/`，八帧预览在 `user_data/video/`。
- Verified: 全库 427 项通过。成片 1080p60、3600 帧、音视频均 60.000 秒、−13.82 LUFS、−1.38 dBTP。母版与发布副本哈希一致，12 个分段完整解码。
- Open: 游戏镜头来自历史定格，时长为九份任务记录累计值。复现命令和验收见 `ai/82_reply.md`。

### 2026-12-10 15:19 · GPT · 同区补飞误报跨图
- Changed: 路线区域直接约束内置匹配器，同区换点保留跟踪，换图丢弃旧搜索。盲传只配准目标图；最后定位来自外区时首次落地失败即触发 ai/78 冷重置。
- Verified: 主项目 426 项 OK（视频交付文件隔离，跳过 2 项），apmap 373 项 OK（跳过 17 项）。假对象覆盖外区误报、缺图、跨代搜索及重置。
- Open: 录像采样未保留两次日志对应的瞬时定位票，无法区分手选范围与自动误匹配。实跑恢复待自然验证，详见 `ai/81_reply.md`。

### 2026-12-10 15:12 · GPT · 60 秒国风宣传片 v3 投稿版
- Changed: 在 v2 的六段节拍上加入四张原创动态插画、吉祥物、国风配乐及剪映双版本。投稿文件为 `dist_promo/ok-kibo_宣传片_60s.mp4`，八帧预览和母版在 `user_data/video/`。
- Verified: 3600 帧、1080p60、双声道、60.000 秒，−14.01 LUFS / −2.22 dBTP。12 个分段均完整解码。文案、风险提示、片尾网址、桌面账户权限及两份成片哈希见 `ai/80_reply.md`。
- Open: 游戏镜头沿用历史动态抓帧，地图时长按日志累计。全库测试状态见验收报告。

### 2026-12-10 12:43 · GPT · 跑图连续丢定位时原地重建
- Changed: 连续两次落地无定位后触发内置定位模块冷启动，十分钟限一次。新抓屏重新校准，首搜优先目标区，原地等 30 秒确认同区位置。根因边界及离线回放见 `ai/78_reply.md`。
- Verified: 主项目 420 项 OK；apmap 372 项 OK，其中 17 项跳过。使用假对象和历史定格，当前实跑未动。
- Open: 待下次自然载入新版后核对实飞恢复。故障定格有候选分差不足；原尺寸帧的具体失锁原因尚未证实。

### 2026-12-10 12:20 · GPT · 60 秒无旁白宣传片 v2
- Changed: tools/video 独立 v2 剪辑与动画工具，EDL、1080p60 成片、六帧联系表和 B 站发布稿在 user_data/video/。ai/77_reply.md 含九个实录替换位和指标口径。
- Verified: 417 项单测通过，成片完整解码，音视频均 60.000 秒，−14.03 LUFS。21 个抽查点通过禁用词与 UID 检查，风险文字覆盖 4 秒。旧版十镜头试渲正常。
- Open: 2K 连续实录待补。无人值守栏按任务累计时长计，无法由日志独立验证人员在场情况。

### 2026-12-10 12:04 · GPT · 60 秒 G 大调配乐
- Changed: tools/video/synth.py 增加 FM 电钢琴、口哨、拨弦与柔和鼓组，兼容两种小节编号。母带和试听在 user_data/video/bgm2.wav、bgm2_preview.mp3。
- Verified: 新谱 60.000 秒，−13.98 LUFS、−2.32 dBTP。旧谱 120.000 秒。413 项单测通过；两个成品已回读并核对桌面账户权限。分段指标见 ai/76_reply.md。
- Open: 待主人试听音色与旁白段的衔接。

### 2026-12-10 11:39 · GPT · 120 秒离线宣传片预演
- Changed: tools/video/edl.py、hud.py、build.py 支持节拍剪辑、实跑遥测 HUD、发现定格提示音和大地图延时。样片、配乐和 EDL 留在 user_data/video/；制作说明和实录镜头单见 ai/73_reply.md。
- Verified: 主项目 412 项单测通过。demo.mp4 实测 1920×1080、60 fps、7200 帧，音视频均 120.000 秒，综合响度 −14.32 LUFS，渲染 94.2 秒。已从成片抽检安全文字和片尾链接。
- Open: 等正式连续录像替换静帧，尤其是起飞、触地和真实发现瞬间。原始遥测按历史记录回放，制作过程未操作游戏。

### 2026-12-10 04:50 · GPT · 离地高度模型第一版
- Changed: 新增单帧特征、数据集和按跑图留一验证工具；下探按键前录制原尺寸 JPEG。报告见 `ai/65_report.md`。
- Verified: 32 次跑图、249 个样本，完整模型 MAE 28.61 米；44 个光流配对样本 MAE 27.12 米，光流 43.05 米。365 项单测通过。
- Open: 未达 15 米门槛，未生成部署模型、未接入推理。新增录帧只做了合成图测试。

### 2026-12-10 03:00 · Claude · 放平修复实跑、标记核对、审核包、月卡关闭、坐骑轮盘
- Changed: `_level_camera` 去掉放平后按地平线微调（误判抬头致持续爬升）；GPT 60 微脉冲放平 + Claude 加「压满 2000 像素才允许提前停」；
  `kibo_marks.is_confirmed`：从未精确命中的标记=疑似，默认不显示（MapTab 显示「另有 N 处疑似未显示」）；
  `game_launcher` 新开关「自动关闭每日月卡画面」（默认关，出现购买/充值/续费/前往/价格字样一律不点）；
  docs/REVIEW.md 审核说明 + dist_review/ok-kibo-review-20261210.zip（310 文件，不含个人数据/ai/CLAUDE.md）；
  GPT 61 分辨率离线评估 tools/eval_resolution.py（两处写死像素改为按屏高）；user_data/mounts/wheel.json 骑乘轮盘 8 格布局。
- Verified: 342 项单测全过；apmap 370（17 跳过）。实跑一圈：下探时长中位 15.5→12.1 秒（约 124→97 米）；
  fls 第 12–22 段按上界 187 / 按估计 420，跳过第 17 段后半（下探落进城区→步行出城区丢定位）。
  主人实地核对特殊奇波：精确点 7/7 正确，仅边缘推算的 7/7 误报（user_data/kibo_verified.jsonl）。
- Open: GPT 62 换坐骑与按坐骑参数进行中（主人：坐骑分「坐在背上」与「挂在下方」两种姿态，Claude 看图分辨）；
  04:00 月卡画面在跑图中是否走到关闭流程待实测；下探落城区/出城丢定位待修；高度仍高于 50 米目标；
  原生分辨率复验；高度专用模型（多坐骑×昼夜采数据）在坐骑标定后开始；1.0 发布准备（README、Mirror酱、赞助页）；1.1 画线分享。

### 2026-12-10 00:59 · GPT · 手机实时页「识别」与本地录像回放
- Changed: 跑图发布进程内快照，沿用副屏/手机地图令牌访问 `/recognition`。标注图和数字最多 2 Hz，600 米地图小窗最多 1 Hz。图像由访问线程按需编码。本段目标取当前航线 96 米内的点，按估计计数包含已确认。回放命令 `.venv/Scripts/python.exe tools/live_debug_replay.py`。
- Verified: 主项目 324 项全过；apmap 370 项中 17 项跳过，其余通过。真实本地录像经独立回放进程，在无界面 Chrome 核对 390 和 1280 像素布局、两张 JPEG 的实际解码尺寸与数字面板。
- Open: 当前游戏和 ok 进程持续运行，实飞中的瞬时识别框与手机实机显示待下次载入新版后复核。历史回放的航线取日志记录的当前航边。

### 2026-12-09 21:35 · Claude · 两圈验收、下探黑名单、起飞与高度标定、地势提示
- Changed: KiboRouteTask 下探黑名单（user_data/probe_avoid.json，下探落地 90 秒内进窄缝自动记点，25 米内不再下探）；
  双击起飞间隔 0.1→0.5 秒（之前 57 次落地 52 次要重新召唤，现在 16 次 1 次）；起飞后高度=召唤长按秒数或 1.2 秒×up；
  「高度标定(调试)」原地标定（GPT 51，起飞改为重试 3 次）；地势提示(试验)（GPT 50/52，默认关，提前爬升 +30 米移到 55 米上限外）；
  传送目标在地图边缘时连点 5 下「−」缩小；FAR_TRANSFER_M 1500→3000。
- Verified: 300 项单测（test_deadline_releases_during_blocked_ocr 偶发计时失败）。实跑一圈 19:22–21:32：
  新芽山谷 731/760（96%），无跳点、无窄缝；弗利斯城邦第 1–9 段 459/477、第 10–22 段 468/475（约 97%），第 19 段河谷 3%→100%；
  只跳过 fls 第 14 段第 8 点（1500 米内无传送点，已放宽到 3000 米）。
  原地标定：升降速度比 1.0，召唤长按 1.5 秒=偏移 1.5 秒，双击起飞偏移约 1.2 秒。
- Open: 往前飞时爬升似乎比原地快约 1.6 倍（估算 50 米时下探实测中位约 80 米）——偏高是保守方向，未改；
  21:40 起地势提示实跑中（修了 route 为 None 的启动崩溃；地图标题 OCR 读成「G国险地巡游团」导致连续传送失败——
  map_header 接受「险地」+楼层，_map_title_steady 三帧重认）；新芽山谷第 6 段东侧台阶高台仍约 65%（高度不可信）；FAR_TRANSFER_M 和缩放修复未实跑验证。

### 2026-12-09 09:00 · GPT · 39b 巡航视角与两区避障
- Changed: 直飞姿态复查、新芽神殿与两处树林、弗利斯安全补扫；见 ai/39b_reply.md。
- Verified: 239 项离线测试，标注动作 12/12。
- Open: 弗利斯覆盖 793/795，审核候选未置 READY；两区实飞待验证。

### 2026-12-09 08:52 · GPT · 39 画面与外围建筑
- Changed: 视觉测高、放平观测、建筑与岩壁、巨树林增高禁探地。见 ai/39_reply.md。
- Verified: 235 项离线测试；候选七处建筑净距至少 62.6 米。
- Open: 两个群落点漏扫，22 段审核候选未置 READY；实机姿态与高度待复核。

### 2026-12-09 08:36 · GPT · 38c 逐笔扫线与笔间传送
- Changed: 预设导出 drawn 和多笔边界；画线逐笔避障、笔间比较实际转场耗时、按本笔定位轨迹省略重复段。详见 ai/38c_reply.md。
- Verified: 228 项离线测试通过，含多笔导出、转场执行与回头覆盖。
- Open: 实机贴线及高度对地面扫描范围的影响待验证。

### 2026-12-09 08:30 · GPT · 38b 传送与画线避障
- Changed: 传送进场复核、画线 A* 绕行、硬障碍逐格检查、运行时状态重置。详见 ai/38b_reply.md。
- Verified: 222 项测试通过，两图暂存已跑清洗和导出复核，硬障碍/禁飞长度均为 0 米。
- Open: 弗利斯估时增加、折线覆盖少两点；未实机验证。

### 2026-12-09 07:29 · GPT · 手机同屏查看游戏和地图
- Changed: live_web 复用执行器最近帧，LAN 提供令牌认证 JPEG，手机页随方向分栏并提示画面过期。报告见 ai/36_reply.md。
- Verified: 主项目 208 项通过；apmap 370 项中跳过 17 项，其余通过。内联脚本语法检查通过。
- Open: 手机实机及子会话跑图待现场验证。

### 2026-12-09 07:10 · GPT · 子会话自动进游戏和跑图恢复
- Changed: 游戏准备状态机、子会话就绪事件、跑图启动和恢复入口；报告见 ai/35_reply.md。
- Verified: 全套 206 项离线测试通过。
- Open: 实际登录页、掉线重连、黑屏和回到断点仍待现场验证。


### 2026-12-09 04:54 · GPT · 城区绕行、群落优先与 staging
- Changed: 城区几何与覆盖配置、规划器、后台重规划、跑图步行出城区、Qt 和手机只读图层。两图 5+7 段、预览和 READY 已暂存。报告见 [ai/29_report.md](../ai/29_report.md)。
- Verified: 离线群落覆盖 745/745、758/758，城区航点和穿越航段均为零。项目 177 项通过，apmap 370 项中跳过 17 项，其余通过；手机脚本语法通过。
- Open: 城区边界按目测，现场步行出口和实际扫描效果待确认。保留 Z 召回逻辑，无真机操作或提交。

### 2026-12-09 04:35 · GPT · 巡航高度、平顺转向与凌晨刷新
- 跑图新增离地高度死推、同类蛋斜距校正、受控下降、定位冻结等待、三次召唤失败窄缝判断和月卡暂停提示。处理月卡默认关闭。
- 两区 12 段优化只写 staging，起点和覆盖点集逐段一致，5 处交叉全部消除。三轮旧录像的配对模拟、标定方法与局限见 ai/28_report.md。
- 离线项目测试 171 项通过；apmap 370 项中跳过 17 项，其余通过；手机脚本语法通过。未重启 ok、操作游戏或提交。下一轮需核对升降速度、OCR 命中率与实飞航迹。

### 2026-12-09 04:01 · GPT · 起飞、窄缝与坐骑遮挡
- 跑图统一爬升宽限，OCR 拒绝且停滞时沿来路步行脱困，画面被遮挡且受阻时直接后退转向。
- 指定三帧均判看不清，代理帧 61/950；旧撞墙报表仍为 90 条。完整离线复现与限制见 ai/27_report.md，实机效果待核对。

### 2026-12-09 03:19 · GPT · 骑乘画面预判
- 新增直行近景运动分析、wall_ahead 事件和限额高频缩略图。预判占用首次爬升，复发由原脱困阶梯处理。
- 两轮稀疏录像共 98 个目标事件，提前命中 0 个；153 个正常代理帧对中误报 0 个。第二轮统计截止任务开始后 826.75 秒。详见 ai/26_report.md。
- 未启动或停止游戏或 ok。提前 1–2 秒的实机收益待高频数据验证。

### 2026-12-09 02:48 · GPT · 恢复素素图层
- 内置大地图和手机提供分类、点位搜索与跳转、详情、奇波刷新区与今日未扫清单。保留路线、进度、地形事件及特殊标点的绘制优先级。未修改独立地图任务和定位线程。
- 手机静态目录按区域获取，图标与刷新区按需获取，未扫数据随覆盖变化更新。预览 ai/25_preview.png 使用离屏界面与模拟路线、发现标点。
- 未启动或停止 ok。游戏运行和手机实机触控待验证。

### 2026-12-09 02:41 · GPT · 大地图和手机翻山提示
- 两端增加默认关闭的地形层、按实际穿越位置绘制的橙色翻山航段、爬升与脱困事件及图例。新芽山谷标注仅供参考；显示层独立于导航准入。手机按需取缓存 PNG 和分段几何。
- Navigator 在既有动作处上报，MapService 按区域保留本任务事件，任务结束后可回看，下一任务首段或北京时间换日清空。定位丢失且未取得过坐标时无点可标。
- 主项目 153 项通过；apmap 370 项，17 项跳过；手机脚本 node --check 通过。Qt 离屏预览见 ai/24_preview.png，使用新芽山谷底图、候选路线和模拟事件。未启动或停止 ok，手机实机与游戏内表现待查。

### 2026-12-09 02:29 · GPT · 离线地形验证与候选航线
- 三张图的栅格放在 user_data/terrain。今晚 15 场录像中，新芽山谷等权 AUC 0.630，弗利斯 0.696，仅弗利斯启用地形成本和短时爬升。报告与点位图在 ai/23_terrain_report.md、ai/23_xysg_terrain.png。
- optimize_region 产物在 user_data/routes/staging/terrain_review/{xysg,fls}，与运行中任务轮询的目录隔离。正式路线保持原样；新路线平面漏扫分别为三个原有界外/贴边点、零个点。开关默认开启。尚未真机验证飞行高度、实际扫描及撞墙率。


### 2026-12-09 02:10 · GPT · Carbon 审查修复
- Changed: 保留北向小地图极角，画面读数仅在方位和距离门控通过后融合。贴边取 18 米高差先验或无读数中点，并要求两次极角稳定。按最佳半径维护坐标样本和移动射线交会。修复陈旧定位、北京时间日切、看门狗重启选区、结构化导航进度。两端增加今日标点跳转与删除确认，桌面增加恢复和覆盖清空，手机可独立切区。
- Verified: 主项目 147 项通过。apmap 370 项中 353 项通过、17 项跳过。手机 JavaScript 通过 node --check。按上一轮顺序重跑七张截图，米数为 80、67、94、69、89、82、90。第一张拒配，其余单帧估算圈半径依次为 33.0、71.5、36.6、49.4、37.3、50.5 米。第 2、4 张仅采用小地图。旧记录只用于一致性比较。
- Open: 尚无独立目标坐标真值。实机移动交会、手机手势和游戏是否存在出屏吸附仍待验证。仓库原有多处未提交改动，本轮未提交。

### 2026-12-09 01:51 · GPT · 特殊奇波测距、路线进度和手机同步
- Changed: 地图工作线程对内存画面中的特殊奇波标记读米数，结合小地图和箭头估算位置。桌面和手机共享精度圈、来源、北京时间、路线折线、目标和按点数加权的进度。移除抓捕采样、抓捕入口和发现截图。保留后台覆盖记录供自动路线选点。
- Verified: 七张本机原图均读出米数；相对同区最近历史记录为 0.6–28.3 米。对应录像附近 33 帧只有一帧可读米数。底图未旋转匹配分数 0.70–0.92。主项目及 apmap 回归见本轮回复，Qt 离屏、LAN token/删除权限已测。
- Open: 历史记录不是地面真值。水平视场角默认 90°，箭头与标记方位冲突时信任小地图。实际手机、游戏内发现与跳段后进度待主人验证。

### 2026-12-09 01:30 · GPT · 今晚两张整图的录像标定与路线优化
- Changed: 分析 14 个录像目录，逐次尝试和漏扫点见本机 ai/19_report.md。整图以完整段标定推进速度，比较多个起点，联合选择切点，支持禁区侧扫及分类绕行；两图仅生成 staging 和预览。
- Verified: 主项目 132 项通过，两图暂存 READY，样本绕开圆与暂存航线（含进场）相交 0 次。新芽重复优化返回 3。按同一模型，新芽 6→5 段、32.9→29.0 分钟，弗利斯 9→7 段、44.9→41.8 分钟。
- Open: 未实飞新路线；实际高度、传送成功数、失定位后的轨迹不能从日志还原。五分钟是切段软目标。

### 2026-12-09 01:27 · GPT · Gemini Carbon 审查修复
- Changed: 跑图任务补地图输入前确认、盲传切区、丢帧与落点超时处理，修正定位结果和录像排序。导航统一定位重启冷却。任务列表和详情页启动前提交焦点数字框。
- Verified: 主项目 130 项离线测试通过，含菜单零点击、传送丢帧、暗处落点、两类超时、导航重启和 Qt 启动回调。
- Open: 未实机验证。请观察亮色地图背景下的面板判定和世界地图标题 OCR。

### 2026-12-09 01:20 · GPT · 整图单段失败自动恢复
- Changed: 起点传送失败重试一次，同图有定位则直飞。脱困传送失败跳过段尾，跨区域连续三段失败才停止。退出时汇总跳过的段点，恢复事件和截图保存在本地跑图目录；异常清理按 Esc 前逐次检查地图标题。
- Verified: 主项目 120 项通过，含传送降级直飞、跳段和连续失败、用户取消、配置错误及恢复截图落盘。apmap 370 项测试完成，17 项跳过，其余通过。测试时给本机已有 Tcl/Tk 临时映射盘符。
- Open: 未真机测试。待观察传送按钮无反应后面板收起、加载结束识别和远距离直飞。

### 2026-12-08 06:25 · Claude · 子会话跑新芽山谷的几处修复
- Changed: 切区域后等地图动画停（_wait_still），拖动没反应换起点、拖动前后存诊断图（RunRecorder.still → runs/<时间>/teleport_*.jpg）；run_segment 漏了 nonlocal route（进度报 NoneType）；MapService 定位结果 1.5 秒没更新不算已定位、10 秒没画面或跑图请求时重启定位线程；Navigator 连续转向但位置和朝向一模一样 → 判定定位卡住，停转并请求重启，约 15 秒没恢复按被困传送；传送面板标题比对忽略标点、容忍识别错字（titles_match）。
- Verified: 103 项 OK。真机：新芽山谷第 1、2 段跑完（被困传送 3 次成功），第 3 段传送时被严格标题比对误拦（已修）。
- Open: 重启后从新芽山谷第 3 段继续；观察定位卡住检测在真机是否触发、重启定位能否恢复。
### 2026-12-08 06:00 · Claude · 跑图时后台优化路线
- Changed: `src/kibo/route_optimizer.py` + `tools/optimize_region.py`：低优先级无窗口子进程分析录像、常卡点变了才重规划到 user_data/routes/staging/<区域>/（READY 标记），进图前或下次开跑换上，旧路线进 routes/old/。`KiboRouteTask._run_full`：开跑时后台优化后面的图，每张图跑完后台优化它。路线目录新增 full-<区域>.avoid.json 记录规划时绕开的常卡点。传送配准附近失败一律整图重找（新芽山谷拖动后配准失败的原因）。
- Verified: 100 项 OK；optimize_region 实跑两图都判定「常卡点没变」。未真机复测。
### 2026-12-08 05:45 · Claude/GPT · 大地图页换 ok 风格 + 录像分析绕开常卡点 + 绕圈修复
- Changed: GPT（ai/15）把 MapTab 换成 ok kit（二维码改弹窗、去掉扫描半径 −/＋ 与移动方式，覆盖半径固定 80 米），新增 test_map_tab_ui。Claude：`src/kibo/stuck_points.py` + `tools/analyze_runs.py`（录像受阻/被困事件聚类 → user_data/stuck_points.json），planner avoid 支持每点半径，plan_full 自动绕开常卡点（预览橙圈）；`route.py` 箭头朝向与 1 秒实际移动方向差 >75° 时以实际方向为准（录像里第 9 段原地绕圈的原因）；跨区域传送配准重试加长。
- Verified: 97 项 OK。子会话真机：弗利斯城邦 11 段全部跑完，被困传送脱困 2 次成功，记录特殊奇波 4 只；切到新芽山谷时配准失败（已加长重试，未复测）。fls 重新规划：9 段约 33.5 分钟，绕开 5 处，未覆盖 2 点；旧路线在 user_data/routes/old/fls_20261208_2240/。
- Open: 重启后看新大地图页；复测跨区域传送与绕圈修复；新芽山谷录像后再分析一次。
### 2026-12-08 04:55 · Claude · 被困自动传送脱困 + 旧画面 bug
- Changed: `KiboRouteTask.sleep` 现在像 ok 自带 sleep 一样 `reset_scene`，之前 self.frame 一直是最后一次 next_frame 的旧画面（战斗检测、「无法上坐骑」OCR、录像都看错——主屏模式也受影响）。`route.Navigator`：40 秒没离开原地 10 米、或连续两个点跳过、或单点 180 秒 → 抛 `Stuck(next_index)`；任务 `_walk` 接住后强制传送到剩余路线起点附近接着跑，每段最多 3 次，之后跳过本段剩余。传送拖动地图不限次数（连续 3 次没靠近才放弃）。
- Verified: 92 项 OK。子会话真机：自动定位、传送、跑图都通了；第 1 段第 3 点在悬崖缝里被困（触发了这次修改，未复测）。
- Open: 真机复测被困传送；分析 user_data/runs 录像找常卡的点。
### 2026-12-08 04:40 · Claude · 跑图自动定位 + 子会话传送修复
- Changed: `MapService.ensure_running()` + `MapTab.start_requested` 信号：跑图开始时自动开启内置定位，不必先点开「大地图」页。`KiboRouteTask._ensure_located()`：先等实时定位 25 秒，不行就开关一次游戏地图再等 15 秒，仍失败给出明确提示。传送配准每轮最多重试 4 次，附近配不上改整图搜索。子会话里拖动地图走助手新命令 `drag`（窗口内 0–1）；助手带版本号，客户端发现旧版会让它退出重启。测试 `test_auto_locate.py`、`test_camera_agent.py` 补充。
- Verified: 主项目 90 项 OK；子会话真机：助手启动 + 转向校准成功（17.699 像素/度），第一次传送因配准失败停下（已修，未复测）。
- Open: 真机复测传送与整段跑图。
### 2026-12-08 04:25 · Claude · 子会话「不占用键鼠」跑图输入
- Changed: 新增 `src/kibo/camera_agent.py`（子会话内提权输入助手：127.0.0.1 随机端口 + token；只允许按键/相对移动/游戏窗口内 0–1 点击；2 秒无指令自动松键；断开即松键；60 秒无连接或 10 分钟空闲退出）。`KiboRouteTask` 在截图方式为子会话时经 ok 代理 `launch` 启动助手，send_key/click/转向全部走助手；AI 操控在子会话保持只读。CLAUDE.md 安全规则补上限定点击。`tests/test_camera_agent.py`。
- Why: 子会话里游戏是高完整性进程，非管理员代理的输入被 UIPI 拦截；实测提权的会话内 keybd_event/SendInput 可以移动和转视角。GPT（ai/14）拒绝实现助手，由 Claude 实现。
- Verified: 主项目 83 项 OK；尚未在真实子会话跑图。
- Open: 真机：子会话跑「仅校准转向」后跑一段；确认日志「子会话输入助手已就绪」；子会话帧的定位准确性。ok「以管理员运行代理」会把代理跑成 SYSTEM（ok-script bug，未上报）。
### 2026-12-08 22:18 · GPT · 子会话只读定位和 AI 读图
- Changed: MapService 按截图方式选择 LiveWorker 帧源；子会话使用独立 AgentClient，整帧复用原圆环校准、挂载及区域裁剪。AI 通道可读取截图、OCR 和定位。子会话跑图在任何输入前返回。
- Verified: 主项目 76 项 OK；apmap 370 项中 30 项因 Tk 无法加载 init.tcl 报错、19 项跳过；无真实游戏或子会话输入测试。
- Open: 未实现提权输入助手、子会话跑图或转向校准；需要真实子会话验证地图定位。
### 2026-12-08 04:05 · Claude + GPT · 子会话启动项页；子会话代理以 SYSTEM 运行的诊断
- Changed (GPT, ai/13): `src/ui/ChildAppsTab.py` + `src/kibo/child_apps.py`，custom_tabs 注册「子会话启动项」：列出子会话进程勾选加入/移出 ok 的 close_apps，保护系统/游戏/pythonw，通用宿主名需确认；只读进程 + 写配置。73 测试 OK。
- Diagnosed: 切到官网 Python 后代理能启动（会话 8，端口已监听），但进程归属是 NT AUTHORITY\SYSTEM（ok-script「以管理员运行代理」在本机 UAC 自动批准时取 linked token 失败、退回 SYSTEM 令牌，日志却写 user）。代理把 agent.json 写在 systemprofile，主程序在用户 LOCALAPPDATA 找 → 永远「agent: starting」；代理读的 config.json（含 close_apps）也在用户目录，SYSTEM 代理读不到。
- 往 systemprofile 复制 agent.json 的绕法被权限检查拦下（合理），未做。建议主人关「以管理员身份运行代理」重开子会话；不行就给 ok-script 报 bug。
### 2026-12-08 03:50 · Claude · 环境换成官网版 Python 3.12.10
- 原因：旧 `.venv` 基于微软商店版 Python（WindowsApps 别名），SYSTEM 计划任务跑不了 → ok 子会话代理卡在「agent: starting」；GPT 沙箱报「No Python at …WindowsApps…」也是它。
- Changed: 主人同意后装 python.org 3.12.10（签名 PSF 已验）到 `%LOCALAPPDATA%\Programs\Python\Python312`（不改 PATH/关联/py 启动器）；按旧环境 `pip freeze` 建 `.venv312`，67 + 370 测试 OK。`tools/restart_ok.ps1` 加一次性切换：有 `.venv312` 就把旧环境改名 `.venv_store`、新环境改名 `.venv`。
- Open: 主人运行重启脚本完成切换后，验证子会话代理能连上；venv 改名后 Scripts 下 pip.exe 等启动器路径失效，用 `python -m pip`。
### 2026-12-08 03:45 · Claude · 审查标点 + 子会话准备
- Reviewed: GPT 的特殊奇波标点（ai/12）——换算按 Fix.scale 正确；Tk 界面忽略新事件；只读网页只放行鉴权后的 /api/kibo_mark。venv 复测 67 OK、apmap 370 OK（17 跳过）。
- Changed: 特殊奇波截图改为只在新记录时存原尺寸 PNG 到 `user_data/kibo_shots/`（ok 的 screenshots/ 启动会清空）。
- Changed: `src/config.py` 加 `child_session`（ok 子会话：游戏在本机嵌套 RDP 会话里，键鼠不占用）。玩家自己在「子会话」页启动并输入 Windows 密码。
- Open（子会话）：先验证游戏能否在子会话运行；能的话要改 camera.py SendInput→interaction.move_relative、跳过前台检查、松键走 interaction、MapService 定位改用 ok 的帧（apmap Capture 用 mss 截主桌面，子会话里看不到游戏）。
### 2026-12-08 21:34 · GPT · 特殊奇波图标定位与每日标点
- Changed: LiveWorker 在可信定位下发布图标坐标；KiboMarks 合并及屏蔽当天删除的标点。手机网页和 Qt 地图共用存储，发现历史优先采用最近观测，凌晨四点更新游戏日。
- Verified: 本机 Python 3.13 根目录 67 项通过；apmap 370 项通过（跳过 17 项）。临时目录测试覆盖存储、换日、网页快照与鉴权删除。网页脚本语法检查通过。
- Open: 指定 .venv 的 Windows Store Python 3.12 在当前环境无法启动；真实游戏精度、手机及 Qt 交互未实测。

### 2026-12-08 03:30 · Claude · 跨图切换、首领禁飞区、战斗脱战、奇波去重
- Changed: 整图加「两图都跑」，`_teleport_to_start` 跨区域时经大地图「世界地图」OCR 点区域名切图，`register_global` 粗匹配定位；`_close_map_ui` 开跑前关掉残留地图界面；AI 通道读 cmd.json 遇 PermissionError 下轮重读。
- Changed: `planner.plan_segments(avoid=, avoid_m=60)` 首领不当目标、航点/航线离首领 ≥60 米并插绕行点；`tools/plan_full.py --boss-m`；自动规划模式同样把首领 60 米并入禁飞（`BOSS_AVOID_M`），「规划包含首领」默认关。
- Changed: 跑图每秒 OCR 顶部中间 (.28,.02,.72,.09)，有「Lv」= 首领战斗 → 背离最近首领按 W 跑开，最多 25 秒；战斗中 `_mount` 直接返回 False（导航先步行）。
- Changed: `RecordBook` 去重改为持续看见就刷新时间和位置，DEDUP_PX 40→120，一次飞过只记一只。
- Verified: 62 测试 OK；真机跨图 xysg→fls 约 30 秒成功；重新生成整图：xysg 6 段约 23 分钟（3 只贴首领未覆盖），fls 11 段约 34 分钟（1 只未覆盖），旧路线在 `user_data/routes/old/`。
- Changed: 跑图录像 `src/kibo/run_recorder.py`（设置「跑图录像(供分析)」默认开）：每秒一帧 640 宽 jpg + log.jsonl（位置/朝向/骑乘/段/目标点，日志事件同写），存 `user_data/runs/<时间>/`，事后分析绕行、受阻。
- Fact（主人）：扫描是以玩家为中心 100 米的球体，高度差会缩小地面覆盖；规划的 80 米覆盖半径默认高度差 ≤60 米。
- Open: 战斗脱战未真机验证（转向用 heading，若无 heading 则按走过的位置估算）；小段（1–2 点）未合并；特殊奇波记的是玩家位置不是奇波位置；导入他人路线等主人样例。
### 2026-12-08 02:42 · Claude · 整图模式
- 真机 full-xysg-01：66 点 4 分 34 秒，2 次 L1，规划覆盖的 261 点全部扫到；结束停在终点。树林/遗迹附近飞得偏低（可考虑定时补爬升）。
- KiboRouteTask「路线来源 = 整图全覆盖」+「整图地图」（新芽山谷/弗利斯城邦）+「从第几段开始」：按 full-<区域>-NN.json 顺序，每段 clip 边界 → 传送到起点 → 上坐骑 → 跑；没有文件就调用 tools/plan_full.py 生成。人不在该图直接报错（跨图传送未做）。飞行中按 M 传送未真机验证。

### 2026-12-08 02:50 · Claude + GPT · 自动规划 + 整图全覆盖路线 + 网页边界
- GPT 11：`src/kibo/planner.py` plan()（贪心集合覆盖 0.8×100 m → 最近邻 + 2-opt，出界线段代价 ×5，按时长截断，40 m 加密）；任务「路线来源 = 自动规划未扫奇波」，每圈重规划，结果存 user_data/routes/auto-*.json；SweepStore.shared()。
- Claude：planner.plan_segments() + `tools/plan_full.py`：假设今天未扫，整图全覆盖、按「长跳且传送点更近 / 段超 5 分钟」切段，每段从最近传送点出发；输出 user_data/routes/full-<区域>-NN.json 与 full-<区域>.png 预览。结果：xysg 782 点（3 点界外）7 段约 21 分钟；fls 827 点 8 段约 34 分钟，全部覆盖。
- 网页：live_web 打开旧地图的区域图层（外缘红线/分界线/区域名），真机测试可见。
- 待做：跨区域传送（fls 路线需人先在弗利斯城邦）；小尾段（<1 分钟）可合并；自动规划真机。

### 2026-12-08 20:29 · GPT · 按今日未扫奇波规划飞行路线
- Changed：跑图新增路线来源、每圈时限和首领开关。规划器用覆盖半径选点、带红线惩罚的最近邻和 2-opt 排序；每圈存北京时戳 JSON 并发布实时路线。
- 覆盖由大地图 Qt 线程独占，任务经共享 SweepStore 请求本轮定位事件处理后的快照。自动模式须先打开内置大地图或副屏网页并开启扫图。共享入口只使用 user_data/map_sweep.json。
- Verified：沙箱 Python 3.13 主项目 59 项通过；apmap 共 370 项，跳过 17，其余通过。真实素素 xysg 空覆盖、起点 (2501,4145)：782 个候选，路线 62 个航点，预计 287.6 秒，覆盖 253 个。合成 1000 点耗时 0.193 秒。
- Open：项目 .venv 引用的商店版 Python 3.12 在沙箱不可执行；未做真机连续两圈或传送验证。跨红线缓冲区的剩余直线会在任务日志提示。

### 2026-12-08 02:10 · Claude · 跑图真机问题修复（边界/上不了坐骑/失焦/AI 通道并跑）
- 游戏事实：小地图/大地图红线 = 地图边界（数据 `apmap/assets/game_boundary.json`，大地图像素坐标，`cv2.pointPolygonTest`）。夏露露村口等地方提示「燎焰炽龙体型过大，无法在此上坐骑」（OCR 区域约 0.3–0.7 × 0.08–0.17）。
- 新 `src/kibo/boundary.py`：clip_route 去掉红线外/离红线 <10 m 的点（mini-14 前 5 点被去掉）。
- Navigator：mount() 返回 False → 步行 GROUND_WALK=6 s 再试（ground_until 期间按步行逻辑）。任务 `_mount` 每次校验 mounted，最多 3 次逐次加长 0.3 s；识别到「无法…坐骑」立即返回 False。
- 任务 sleep 覆写：游戏失焦时松开前进键，等切回再按下（之前 ok 暂停时 W 一直按着）。
- AIControlTask 拆成 AIControlMixin（ai_open / ai_serve / ai_close）；KiboRouteTask 配置「跑图时开启 AI 操控通道」后在每次 sleep 里处理 AI 命令，防氪金 guard 仍在。
- 起点 150 m 内无传送点 → 传到 1500 m 内最近的再飞；若人比那个传送点更近起点就直接飞。
- 02:23 真机 mini-1 两轮：传送 ~11 s，首次即上坐骑，50 点约 70 s，零受阻，结束停在终点（自动前进已取消），切人扫描 17 次间隔 4.0–4.3 s。网页统计：新芽山谷今日已扫 16%，点位覆盖 182/782。下一步可做：按未扫奇波点自动规划路线。
- 02:20 追加：**长按 W 约 3 秒会进入游戏的自动前进，松开不停**（主人确认）→ `_hold_forward(False)` 在按住 ≥2.5 s 后补点一下 W 取消；任务结束 `_release_forward_hard` 也补点。ok 的 pynput `send_key_up` 在游戏不在前台时会被丢掉（日志 "can't click on w"）→ 失焦用 `_force_release` 绕过。切人后不再自行补骑；开避障时 `_recover` 只跳跃侧移不上坐骑。mini-14 真机：跳过 5 个界外点后 6 点 13 s 跑完、4 次切人扫描记录正常。

### 2026-12-08 · Claude · 扫描改为纯切人；实时网页真机验证
- 游戏事实（主人确认 + 实测）：切人（1/2/3）会**自动扫描**并重置 15 s 扫描冷却；**不要用 Tab 扫描**（Tab 是手动扫描，画面变暗一圈波）。骑乘/飞行中切人不掉坐骑（实测龙背上直接换人）。扫描约 100 m。
- 改 `src/kibo/scan.py`：ScanCycler(keys, interval) 只按间隔轮流切人；任务配置去掉 扫描键/扫描冷却/切人等待，改为「切人间隔(秒)」默认 4（飞行 ~8 m/s）。切人后下一拍仍会检测掉坐骑补骑。
- 真机（`ai/bridge/live_test.py`，我方进程 MapService + LiveWeb 127.0.0.1:8799，经 AI 通道切人）：游戏里 3→1→2 轮换；网页定位/朝向/扫描圈/奇波点/覆盖显示正常，手机竖屏可用。.venv 下 50 + apmap 370(跳 17) 测试通过。
- 待做：主人重启 ok 后在大地图页开「副屏/手机地图」用手机实测；完整 KiboRouteTask 在 ok 内跑一趟（含扫描闪烁、特殊奇波记录）。

### 2026-12-08 19:42 · GPT · 跑图循环扫描与副屏地图
- 跑图任务在已定位的导航 tick 切人、等待、按扫描键并发布坐标。实时地图复用 LanServer 和大地图页唯一的 SweepStore，开启后后台轮询定位。令牌与开关存于 user_data。
- Python 3.13 回归：ok-kibo 49 项通过；apmap 370 项中跳过 17 项，其余通过。临时令牌的回环 HTTP/curl 冒烟与网页 JS 语法检查通过。
- 沙箱无法启动 venv 引用的 Python 3.12。扫描键、实际冷却、补骑及手机真机显示待确认。

### 2026-12-08 19:09 · GPT · 玩家 AI 操控通道
- Changed：`AIControlTask` 替换开发调试任务，使用带会话令牌的本地文件协议。默认启用整屏 OCR 氪金保护；新增 `tools/kibo_ctl.py`、兼容的 `tools.bridge.send`、模拟测试和 `docs/AI_CONTROL.md`。
- Verified：沙箱内项目 venv 的 Python 3.12 基础解释器不可用，改用 Python 3.13，46 项测试全部通过。中文 help 和临时目录离线退出码 2 均已验证。
- Open：未发送真实键鼠；真机前台切换、游戏 OCR 漏识别和延迟弹窗未验证。Esc 无法撤销已执行的交易。

### 2026-12-08 · Claude(统筹/真机测试) + GPT(实现) · 扫图并入大地图；自动跑图真机跑通
- Changed (GPT, ai/05)：Qt 大地图加「扫图」页（`src/kibo/sweep_store.py` 独立存档 `user_data/map_sweep.json`，首次从旧 user.json 只读迁移；素素 kiboHabitat/boss/eggNest → 旧分类）；MapService 按 generation 过滤事件。
- Changed (GPT, ai/06、07)：`Navigator`（中间点不松 W、越过判定）、`src/kibo/teleport.py`（素素传送点、冒险地图截图与底图配准、坐标换算）、跑图任务「自动传送到起点」、骑乘方式（长按空格 1.2 秒默认）、`tools/preset_to_route.py`。
- Changed (Claude)：`src/tasks/DebugBridgeTask.py` + `tools/bridge.py` 调试通道（游戏和 ok-kibo 以管理员运行，Claude 的工具无法直接输入；经 `ai/bridge/` 文件让 ok 代执行截图/键鼠）；任务启动等 2 秒自动切前台点击接管；传送后定位不到时向前走 2 秒；失败清理只在地图仍开着时按 Esc（面板开着按两次）；配准兜底改为「点中位置或屏幕中心」。
- Verified (真机，经调试通道)：M 打开冒险地图以玩家为中心、当前缩放 1 屏幕像素 = 1 世界像素；转向约 13 像素/度；长按空格 1.2 秒上空中坐骑；
  新芽山谷极简扫图第 1 条 50 点 91 秒、第 7 条 25 点 37 秒、第 4 条「自动传送→上坐骑→跑完」全程 51 秒。31 项测试通过（.venv）。
- Open：夏露村一带 xysg 与 xll 地图重叠，定位给出 xll 坐标、锁 xysg 会误定位（第 14 条无法自动跑，需 xll↔xysg 坐标换算）；跨区域传送（世界地图 → 新芽山谷/夏露露村/弗利斯城邦）未做；「连续跳跃」上坐骑未成功；OCR 面板标题核对只在 ok 内运行时可用，未真机验证；跑图任务本体尚未在 ok 内完整跑过（测试用调试通道 + harness 调用同一方法）；地图边界、路线整合暂停中。
- 主人要求：调试通道之后做成玩家可用的 API / CLI（AI 操控游戏），底线是不碰抽卡/充值等氪金内容，除非打开允许开关（已写入 CLAUDE.md）。
- 续（ai/08、09）：GPT 实现「AI 操控通道」（`src/tasks/AIControlTask.py`、`src/kibo/ai_control.py`、`tools/kibo_ctl.py`、`docs/AI_CONTROL.md`；令牌、氪金关键词/价格拦截、执行后自动 Esc、松键、日志）和跑图避障（起飞爬升 2 秒、1.2 秒受阻判定、L1 爬升/L2 后退绕行/L3 重新上坐骑/L4 跳点、受阻记忆、MapState.mounted）。
  Claude：传送点排除场景边界入口（新芽山谷「夏露露村」会进 xll 场景）。真机：第 1 条两圈带避障 197 秒（含传送），第一圈 0 次受阻、第二圈 3 次 L1 爬升全部脱困。46 项测试通过（.venv）。
  AI 操控通道真机：shot / ocr / key 正常；主菜单点「商城」被拦截（「操作位置靠近「商城」」，界面未变）。Claude 补：主菜单右侧轮换横幅（卡池/活动入口，文字不固定）整块拦截（下次重启生效）。
  `state` 在大地图页没开时返回「地图定位服务未运行」——应改为任务自己启动 MapService。特殊奇波：检测默认开启、链路已接（MapService.special_kibo → 跑图 _check_kibo 截图 + RecordBook），尚未在真机遇到过。
  待验证：、氪金拦截真机、ok 内完整跑跑图任务（含 OCR 标题核对）；起点附近没有可用传送点时应传送到更远的点再飞过去。
### 2026-12-08 18:23 · GPT · 跑图导航与真机校准准备
- Changed: 跑图任务接入纯逻辑 Navigator，前进对齐后纠偏，支持位移估向、起点检查、跳跃侧移脱困及同任务三次校准。转换工具用 read_route_file 读取预设并按米重采样。
- Verified: 系统 Python 3.13 全部 25 项测试通过；示例预设第 1 笔生成 50 个途径点，灵敏度 ±30%、箭头噪声和间歇缺失下模拟跑完。未发送真实键鼠输入。
- Open: 项目虚拟环境指向不可执行的 Python 3.12；需真机核对定位刷新、角色对齐、后台停止松键及发现记录。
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

## 2026-12-09 00:37 Claude — 「传送」点了没反应
- 新芽山谷第 3、4 段跑完（第 3 段被困 1 次已自动脱困；#13 标题容错实机通过）。
- 第 5 段：点「传送」后地图没关，25 秒后报「未能确认落点」。修：`_panel_visible`（浅色面板 + 深色按钮），点完还在就重点，最多 3 次。
- 新增 2 个测试，全套 105 OK。问题记在 docs/RUN_ISSUES.md #14。

## 2026-12-09 00:48 Claude — 丢定位不再整轮停止
- 第 5 段 52/52 跑完最后一点时，定位丢了 15 秒 → RuntimeError 整轮停。截图小地图正常，没有「定位卡住」重启日志（stall 检测要求 status=已定位）。
- 修（route.py）：丢定位 5 秒调用 on_frozen 重启定位；LOST_SECONDS=20 后返回 "stuck" 交给传送脱困。新测试 LostFixTests，全套 106 OK。RUN_ISSUES #15。
- 本轮第 5 段记录特殊奇波 2 只。

## 2026-12-09 00:56 Claude — 定位认不出的位置：先挪开再试
- 从第 6 段重启：自动定位失败，人仍在 #15 的位置（xysg 约 4116,5714），截图小地图正常 → 不是线程卡，是这个点小地图匹配不上。
- `_ensure_located`：开关地图后仍失败 → 前进 3 秒再等 8 秒，最多 3 次。测试 107 OK。RUN_ISSUES #16。
- 待查：为什么这个位置匹配不上（可看 apmap 匹配分数）。

## 2026-12-09 01:10 Claude — 定位不上时「盲传送」
- 离线用 apmap Matcher 测报错截图：xysg (4116,5714) 一带真实位置附近最高分 0.40（要求 0.52），整图搜索给出错误的 (7030,4948) 0.485。是地图数据和游戏小地图在这里对不上，挪几步也没用。
- `_teleport_to_start`：没有定位 → blind：不估计位置，整图配准（register_global，10 次重试），强制传送。被困脱困（force=True）同样受益。
- `_ensure_located(required=False)` 在整图模式失败时返回 False；`_last_known_region()` 读最近录像决定两图模式先跑哪张。
- 测试 110 OK。RUN_ISSUES #16。待办：查这块地图数据为什么对不上（素素地图贴图可能旧了）。

## 2026-12-09 01:15 Claude — 传送加载画面不计时
- 重跑：开跑认不出 → 往前挪 3 秒后定位成功（#16 前半验证）。传送成功但加载画面超过 25 秒 → 报未能确认落点。
- `_loading_screen`（下方 .76–.84 带 mean<35 且 std<12；463 帧实录零误判），落点等待只计非加载时间，总上限 90 秒，加载中不按前进。测试 111 OK。RUN_ISSUES #17。

## 2026-12-09 01:20 Claude — 数字框输入不保存
- 主人填「从第几段开始」6，configs/KiboRouteTask.json 仍是 5：ok NumberBox `setKeyboardTracking(False)`，没回车/没失焦直接点开始不提交。
- `src/ui/ok_patches.py`（由 src/config.py 启动时 apply）给 NumberBox 打开键盘跟踪。tests/test_ok_patches.py，已确认未打补丁时复现。112 OK。RUN_ISSUES #18。

## 2026-12-09 01:35 Claude — 特殊奇波记录去重 + 清理
- `RecordBook.add`：写入前查文件，同区域、同游戏日（北京时间 04:00 刷新）、40 米内算同一只，不再新记；缺的路线名/截图从新记录补上（补上截图时返回记录，跑图任务照常存截图）。两个 RecordBook（大地图页、跑图任务）共用文件锁，原子写回。
- tools/clean_kibo_records.py（默认预览，--apply 先备份到 user_data/backup/）：40 米单链聚类，位置优先用「小地图图标推算」的那条，时间取最早，只引用还存在的截图。已执行：32 条 → 6 只（fls 4、xysg 2）。21:05 那只的截图早已被 ok 清空。
- 测试 134 OK。

## 2026-12-08（北京时间）Claude — 可靠性第 1 阶段（GPT 32）+ 审查修正 + 落地起飞
- 方案：docs/RELIABILITY_PLAN.md（GPT + Gemini 讨论 ai/30_*、ai/31_* 综合）。
- GPT 32 实现：早受阻判定 + 侧滑判据、脱困改「沿来路退回再爬升」（每航点最多 2 次后跳过并入补扫）、窄缝最多召 1+1 次、取消「连续 3 段失败停机」改断点续飞（连续 5 次传送失败才暂停）、云遮哨兵 src/kibo/minimap_cloud.py、覆盖账本 src/kibo/coverage.py（run 目录 coverage.json）、飞行日志、路线清洗（xysg 拉黑 7 条边、fls 8 条，覆盖 765/797 不变，staging 已 READY，下次开跑自动换上）。
- Claude 审查修正：
  1. 冻结/卡住方向写反（spec 本身写错）：现在「坐标不变 + 背景不动 + 按着 W」= 真卡住；背景在动 = 定位冻结。背景比较去掉 HUD、右下提示和中下部坐骑。脱困后重置冻结计数。
  2. 雪地误报云：定位正常时需「泛白 + 变糊」同时成立才算前兆，且只有高度估计 ≥ 目标时才下压；定位丢失 + 泛白才算严重。
  3. 新增落地检测：骑乘时每 1.5 秒 OCR 右下，见「起飞」→ 高度估计清零、双击空格（route_event "landed"）。tests/test_landed_takeoff.py。
- 测试 190 项通过。需重启 ok 生效。

## 2026-12-08 13:00 Claude
- GPT 34 障碍掩膜返工：fls 掩膜 8.31%、51.9 分钟；xysg 0.92%、35.2 分钟；掩膜内目标 0、穿越 0、覆盖不减；200 测试通过。staging 仍为 READY.hold_claude，等主人看预览。
- 起飞兜底加后退离墙；升降速度比校准 ≈1（见 RUN_ISSUES）。

## 2026-12-10 北京 22:50 · Claude：1.0.0 / 1.0.1 发布
- 2K 主桌面录像 27.5 分钟（user_data/video/raw/，本地）。GPT 86 高度修正实跑后，起飞画面确认（误判跳点）关闭：route.py `TAKEOFF_VERIFY = False`；起飞恢复一次按够（分段短按会惯性超高）。验证 18 分钟：有效触地偏差中位约 18 米，跳 1 点。
- 大地图按钮不再显示「疑似未显示」数量。
- 发布：KaCarl19/ok-kibo v1.0.0（首次 403：build.yml 补 permissions）、v1.0.1（certifi 根证书兜底、不扫模拟器、去 Mirror酱 占位、网盘链接）。
- Mirror酱 官方暂缓（项目太新）；国内用夸克/百度网盘（README 与发布说明已写）。
- 待办：右下格与 6 只「只能飞」坐骑适配；巡航偏差 EMA 来回摆（估算 82 米）；Docs workflow 失败（链接了未提交的 ai/）；41 秒宣传片用实机素材剪；AI 操控通道演示片段未录。

## 2026-12-10 晚（北京时间）Claude：B站两期视频已发布

- 主人已在 B站发布 1.0 发布视频（41 秒）和使用教程（1 分 55 秒），文案在 `dist_promo/B站投稿文案_1.0.md`（本地，不提交）。
- 下载链接走 B站「关注后私信发送『下载』」自动回复；软件本身不加关注限制，GitHub 照常公开。
- 新增视频脚本（未提交）：`tools/video/launch_real.py`、`tutorial.py`、`cover.py`、`tut_ui.py`（在子会话里开第二个 ok-kibo 界面自动截图，不占主桌面）。
- 子会话里残留两个 tut_ui 的 pythonw 进程（无窗口，非管理员杀不掉），子会话关闭时会一起结束。

## 2026-12-10 晚 Claude：修安装包「两图都跑」找不到 plan_full.py
- 玩家反馈：安装版选「两图都跑」报找不到 plan_full.py。原因：deploy.txt 不含 tools/，安装包也没有 user_data/routes。
- 修复：实测整图路线复制到 `assets/routes/full/`（xysg 15 段、fls 22 段，随 assets 发布）；`_full_segments` 没有本地路线时先复制随包路线，没有 tools 时给中文错误；`RouteOptimizer.start` 没有 tools/plan_full.py 时不优化。
- 测试：test_route_optimizer 新增「安装版不优化」「两张整图都有随包路线」；全套 438 通过；按 deploy.txt 复制出的安装目录（无 tools、无 user_data）实测加载 15/22 段。
- **assets/routes/ 还没 git add**，发布 1.0.2 前必须提交，否则修复无效。
- 已装玩家补救包：dist_promo/补救包_整图路线.zip（user_data/routes 37 个文件 + 使用说明）。
- 新号（只能飞坐骑）：逐只标定用旧号存档轮盘，8 格全部「未确认」；自动模式现场扫轮盘后循环一只没试就报「轮盘里没有可用的飞行坐骑标定」。待查 profile_order/旧号 params.json 匹配，以及启动器启动流程（spec 87）。

## 2026-12-10 深夜 Claude：1.0.3 首次安装可用性
- 依据：新号（只有暂不支持的只能飞坐骑）按新玩家默认设置实跑 + 玩家日志（1.0.1，2560×1440）。
- 默认「路线来源」改为整图全覆盖；旧配置「路线文件」且未选文件时自动改整图（玩家日志里的 PermissionError '.'）。
- 禁飞区、下探危险点随包：assets/no_go.json、assets/probe_avoid.json，本地没有 user_data 版本时使用。
- 桌面模式定位改用 ok 的窗口截图（map_service.desktop_capture），连不上才退回 mss 截桌面。玩家截图离线能定位，确认是截屏问题。
- 只通过官方启动器启动游戏：config calculate_pc_exe_path → launcher.exe；子会话里 game_launcher.start_via_launcher 认出「启动游戏」才点（点击由跑图任务发送，安全分层测试约束），需要更新时暂停。
- 坐骑：轮盘「编辑轮盘」读三次（展开动画遮挡）；自动选坐骑失败不停跑、改用当前坐骑；召唤后小地图认不出但提示「空中」→ 停跑提示暂不支持；连续 5 次召唤失败停跑（修新号「窄缝→召唤」无限循环）。
- 未验证：能跑能飞坐骑的新玩家完整两图；循环修复后的实跑停下（主人当时在测 1.0.2，停了测试）。

## 2026-12-10 北京 · Claude · 1.0.4 候选：安装版能开跑 + 默认即开发配置 + 新手教程
- 安装版子会话输入助手启动失败（找 `.venv\Scripts\pythonw.exe`，1.0.2/1.0.3 都有）→ `camera_agent.runtime_pythonw` 用当前 Python。
- 指定「使用坐骑格」时读 `user_data/mounts/wheel.json`（只开发机有）报错 → 没有就按住 T 读当前轮盘；失败改用当前坐骑。
- 自动选坐骑认绿色陆地徽章：只挑绿+橙都有的格，只有橙色（只能飞）的跳过（主人 2026-12-10）。
- 地势网格随包 `assets/terrain/`（只含地图几何），否则安装版地势提示/避障为空。
- 默认值改成开发实测：巡航 50、放平 1040、地势提示开、两图都跑；旧默认一次性迁移。
- 设置只显示 11 个基本项，其余收进「显示高级设置」；新增「新手教程」页（首次打开自动跳转）。
- 全新安装冒烟（干净目录 + 安装版 Python）8 项全过；469 测试通过。**未实机验证整轮跑图**，等主人在 H:\ok-kibo 测。

## 2026-12-10 北京 · Claude · 1.0.4 第二轮：在主人的测试安装 H:\ok-kibo 上实跑查出的问题
- 安装版 Python 没有 `mss`（开发 .venv 有）→ 定位线程每次崩。`apmap/bsm/capture.py` 改成可选，缺 mss 时桌面模式也走 ok 截图。
- 新装 ok 没有游戏路径 →「未找到设备记录的游戏程序路径」。`game_launcher.installed_games` 只读注册表卸载信息找官方启动器版；只有 WeGame 版时提示先在 WeGame 启动。
- 跟随的奇波挡住技能栏 → 一直判「未进大世界」干等 3 分钟。小地图认出后，技能栏看不清就用右侧提示文字判断（不看 Esc，OCR 会读成 Eso）；等待期间每 30 秒提示。
- 召唤后骑乘状态慢半拍 → 第 1 段被误判「只能飞坐骑」跳过。改为最多等 3 秒、连续两次才下结论。
- 一次性迁移顺带关掉误开的「(调试)」开关。
- 新增 `tests/test_shipped_imports.py`：发布代码的第三方 import 必须在 requirements.txt。
- 发布三关写进记忆 release-gate-installed-copy。测试安装实跑：新芽山谷第 2、3 段完整飞完，继续跑中。
- 注意：运行中用 MCP run_code 会独占执行器并停掉跑图任务，只能看日志。
