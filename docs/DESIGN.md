# ok-kibo 设计（2026-12-07）

## 目标
《蓝色星原：旅谣》PC：按预设路线**全自动跑图**，发现**异色/闪光奇波**时**记录**（北京时间、区域、坐标、截图），可选择记录后继续或停止。

## 2026-12-08 更新：APbetterMap 已并入 `apmap/`
主开发迁到 ok-kibo。阶段 1：地图以子进程运行，跑图经本机 `/api/state` 取定位。
阶段 2：在 ok 进程内用 ok 截图直接调用 `apmap/bsm` 定位/识别，去掉 HTTP。阶段 3：地图界面重写为 ok 的 Qt 页面。
地图功能永远只读；键鼠模拟只在跑图任务里，需用户勾选风险确认。

## 与现有工具的分工（初版）
| 组件 | 职责 | 备注 |
| --- | --- | --- |
| APbetterMap（主人自己的项目） | 小地图定位、朝向、特殊奇波小地图图标识别（`bsm/special_kibo.py`）、抓捕结算「异色/星彩」识别（`bsm/kibo_catch.py`） | 只读截屏，**不得**加入任何输入模拟 |
| ok-kibo（本项目） | 读 APbetterMap `/api/state` → 转视角 + 按键前进 → 记录奇波 | 基于 ok-script 3（`ok` 包），需管理员运行、游戏前台 |
| ok-ap（longer-sausage，AGPL-3.0） | 已有「固定路线刷闪」（发现闪光即停下通知） | 只作参考，不复制代码 |

ok-kibo 相对 ok-ap 的差异：发现后**记录并继续**（批量扫图统计），坐标直接落在 APbetterMap 地图坐标系，后续可在地图上显示。

## 数据流
```
游戏画面 ──截屏──> APbetterMap ──/api/state (region,x,y,heading,fix,m_per_px,notice)──> ok-kibo
                                                                                       │
                                                         SendInput 转视角 + W/坐骑键 <──┘
                                                         user_data/kibo_records.jsonl + 截图
```
- 接口：`GET http://127.0.0.1:8765/api/state`，Cookie `apk=<令牌>`（令牌在 APbetterMap 手机同步链接 `?k=` 里，主人手动填到 ok-kibo 设置）。
- `notice` 字段在 APbetterMap 检测到特殊奇波图标后的一段时间内出现。

## 模块
- `src/kibo/apmap_client.py` 读状态
- `src/kibo/route.py` 路线 JSON + 导航数学（bearing / angle_diff / steer）
- `src/kibo/camera.py` SendInput 相对鼠标转视角
- `src/kibo/records.py` 记录与去重（60 秒内 40px 内只记一次）
- `src/tasks/KiboRouteTask.py` 一次性任务「自动跑图记录特殊奇波」

路线文件 `user_data/routes/*.json`：
```json
{"name": "新芽山谷北线", "region": "<APbetterMap 区域 id>", "arrive_m": 6,
 "waypoints": [{"x": 1234, "y": 567, "scan": true, "mount": false}]}
```

## 待验证 / 下一步
1. **heading 约定**：确认 APbetterMap 的 heading 是否 0°=北、顺时针，及其与游戏相机朝向的关系（角色是否朝镜头方向跑）。
2. **转向灵敏度**：游戏里实测「像素/度」；确认 SendInput 相对移动在游戏内生效。
3. **路线录制**：做一个「录制路线」任务——人跑一遍，按热键记录当前坐标为途径点。可选：从 APbetterMap 的「画线」导入。
4. **到点扫描**：`scan=true` 的点停下原地转 360°，给 APbetterMap 时间识别。
5. **坐骑/卡地形**：长时间位置不变 → 跳跃/后退/重试；超时跳过该点。
6. **画面直接识别**（不依赖 APbetterMap）：屏幕上的闪光标记识别，需要主人提供截图样本做模板。
7. **地图联动**：在 APbetterMap 显示 ok-kibo 的记录 —— 需改 APbetterMap（只读文件导入方式），主人另行同意。
