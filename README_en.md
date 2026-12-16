<p align="center">
  <img src="docs/images/ok-kibo.svg" width="100%" alt="ok-kibo · Map and Kibo sighting tracker for 蓝色星原：旅谣">
</p>

<p align="center">
  <strong>Map and Kibo sighting tracker for 《蓝色星原：旅谣》</strong><br>
  Check your heading, follow a flight route and save the coordinates of rare Kibo sightings locally.
</p>

<p align="center">
  <a href="https://github.com/KaCarl19/ok-kibo/releases/latest"><strong>Download</strong></a> ·
  <a href="https://kacarl19.github.io/ok-kibo/">Website</a> ·
  <a href="https://ok-kibo-feedback.shimakazebz.workers.dev/">Progress</a> ·
  <a href="https://github.com/KaCarl19/ok-kibo/issues">Issues</a> ·
  <a href="README.md">简体中文</a>
</p>

## Quick start

1. Open the [latest stable release](https://github.com/KaCarl19/ok-kibo/releases/latest). Under **Assets**, choose the `.exe` installer with `Global-setup` or `China-setup` in its name. For a portable copy, extract the entire `.7z` archive and run `ok-kibo.cmd`.
2. Enter the open world with the minimap fully visible. Open **大地图** in ok-kibo and check your position and heading. The map reads screenshots only. It sends no input and never reads or writes game memory.
3. For optional route automation, review the requirements below. Start with a single region and choose **记录并停止** to stop when the app records a new sighting.

## Requirements

| Item | Supported in 1.0 |
| --- | --- |
| Platform | 64-bit Windows 10 or 11, Chinese or Japanese PC game client |
| Regions | 新芽山谷 and 弗利斯城邦 |
| Game client area | 1920×1080 and 2560×1440 tested in game |
| Other sizes | 1280×720 and 1600×900 tested in offline replays only. Ultrawide layouts are unsupported. |

> [!CAUTION]
> **Automated routes simulate mouse and keyboard input and may result in an account ban.** Only enable them if you accept the risk by checking 我已了解键鼠模拟的封号风险. This is optional for map users. Keep the game in the foreground and stop the task before using your mouse or keyboard.

Leave paid options and separate AI controls disabled. Stop the task if a shop, price prompt or unfamiliar dialog appears. Handle launcher updates and daily reward screens manually.

## Choosing a mount

Open **自动跑图记录特殊奇波**, check your key bindings, unlock the teleport points along your route and pack mount food. Feeding is automatic. The task pauses if food runs out.

| Route mode | Mount |
| --- | --- |
| 整图全覆盖 | Start on the butterfly mount used to record the route. The task keeps your current mount. Other mounts may climb at different rates and hit terrain. |
| Route file or automatic planning | Set 使用坐骑格 to 自动. Place a mount with both the green ground and orange flight icons on the wheel. Use open, level terrain for the first trial. |
| 回放我的录制 (experimental) | Use the same mount as in your recording. Record a short flight with 录制路线, then select the saved `.json`. Avoid landing, menus and combat while recording. |

## Reviewing a run

Open **`user_data/runs/<Beijing time>/summary.md`** after the route ends. It lists segments, skipped waypoints, coverage and sighting coordinates. Check uncertain markers in game. Edge-only sightings can have large position errors.

- Estimated coverage includes targets confirmed using the upper height bound. Do not add the two counts.
- Follow-up flights take up to 20 minutes by default. Set 跑完后补飞(分钟) to `0` to skip them.
- If positioning fails, check the minimap and client size first. Once positioning is stable, use 仅校准转向 in a safe area if the camera turns too far.

[Join the QQ group (1125272810)](https://qm.qq.com/q/8X1QPu2DQc) or [open an issue](https://github.com/KaCarl19/ok-kibo/issues) with your app version, client size, route mode and steps to reproduce. Keep raw logs, recordings and personal markers private.

## Development and license

See the [source setup instructions](README.md#从源码运行) for Windows and Python 3.12. Built with [ok-script](https://github.com/ok-oldking/ok-script) and APbetterMap.

ok-kibo is free to use. [GitHub Sponsors](https://github.com/sponsors/KaCarl19) and [爱发电](https://ifdian.net/a/kacarl) support development without unlocking extra features.

[Apache License 2.0 with the Commons Clause and additional terms](LICENSE) applies. **Selling the software is prohibited.** Third-party map tiles, point data, game imagery and the separately distributed proprietary height model are excluded.
