# AI 操控游戏

在 ok-kibo 的任务列表选择「AI 操控通道」，勾选「我已了解键鼠模拟的封号风险」，启动任务。游戏以管理员身份运行时，ok-kibo 也需要管理员权限。AI 和脚本可以使用普通权限。默认连续 30 分钟没有有效命令时关闭通道。

在项目根目录运行：

```powershell
python tools/kibo_ctl.py help
python tools/kibo_ctl.py shot w=1280
python tools/kibo_ctl.py ocr 'region=[0,0,1,0.5]'
python tools/kibo_ctl.py state
python tools/kibo_ctl.py click x=0.5 y=0.5
python tools/kibo_ctl.py key key=esc
python tools/kibo_ctl.py stop
```

每条命令返回一行 JSON。退出码 0 表示成功，1 表示被拦截、执行失败或超时，2 表示通道未运行。超时后先核对画面和日志，重复发送可能造成第二次操作。用 `--timeout 60` 设置等待秒数。修改任务的「通道目录」后，用 `--dir "目录路径"` 指向同一目录。

| 命令 | 参数与结果 |
|---|---|
| shot | 可选 `region=[左,上,右,下]` 和输出宽度 `w`。返回 PNG 的 path、width、height |
| ocr | 可选相同的 region。返回 boxes，每项含文字 text 和相对整张游戏画面的四边坐标 region |
| state | 读取运行中的地图服务，返回 region、x、y、heading、m_per_px；定位不可用时返回原因 |
| click / move | x、y；点击可加 key，取 left、right 或 middle |
| drag | x1、y1、x2、y2；可加 duration（秒） |
| scroll | x、y、count；正数向上 |
| key | key，可加 duration（秒），如 `key=space duration=1.2` |
| down / up | key；按住或松开键盘按键，鼠标使用 mouse_left、mouse_right、mouse_middle |
| mouse | dx、可选 dy，单位为相对移动像素 |
| wait | seconds，最长 60 秒；长等待请相应增加客户端超时 |
| release_all / stop | 松开通道按住的所有按键和鼠标按钮；stop 同时关闭会话 |

位置逐轴换算，0–1 表示游戏画面的比例，大于 1 表示原图像素。缩放或裁剪截图后，应先把坐标还原到完整画面再操作。

## Python 调用

```python
from tools.kibo_ctl import Client

c = Client(timeout=30)
print(c.shot(w=1280))
print(c.state())
print(c.click(.5, .5))
```

通道未启动时客户端抛出 `tools.kibo_ctl.Offline`。旧脚本可继续使用 `from tools.bridge import send`。它先查默认目录，再查 `ai/bridge` 中已启动的新会话。

## 给 Claude Code 或 Codex 的提示词

> 用本机 tools/kibo_ctl.py 帮我查看当前地图定位。先调用 state，需要看画面时再 shot。遇到抽卡、购买、充值、价格或拦截提示就停止，告诉我命中了什么。完成后 release_all。

## 氪金保护和日志

「允许操作氪金内容」默认关闭，只在启动任务时读取。输入前检查整屏 OCR；点击和拖动起点靠近商城、抽卡等文字时会被拦截。出现购买、支付、充值或价格时，只允许按 Esc 和安全松键。输入后再次检查，发现付费界面会发送一次 Esc，并在结果中报告。空白识别结果或 OCR 故障会中断操作。OCR 可能漏识别或误判，弹窗也可能在采样之后出现。Esc 无法撤销已发生的交易。

开启此开关后，通道跳过氪金识别，可能消耗游戏货币或真实资金，每条结果均标注「已允许氪金」。命令参数无法更改开关。

默认目录为 `user_data/ai_control/`。截图保存在此目录，`log.jsonl` 每行记录北京时间、命令、参数和结果，日志不含截图图像。每次启动生成新的 `session.json`，退出时删除。能读写该目录的本机程序都可能操作当前会话，请使用私有的本地目录。
