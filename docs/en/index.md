# ok-kibo user guide

![ok-kibo](../images/ok-kibo.svg)

[简体中文](../index.md) · [繁體中文](../zh-TW/index.md) · [Project home](https://kacarl19.github.io/ok-kibo/) · [Progress](https://ok-kibo-feedback.shimakazebz.workers.dev/)

See where you are in Azur Promilia, fly 新芽山谷 and 弗利斯城邦 automatically, and save the location of rare Kibo on your own PC. You catch rare Kibo yourself. This page describes 1.1.0, which has a completely new interface. The app's own text is in Chinese only, so button names are given in Chinese with a translation.

**Automatic runs, egg collection and Kibo farming can all get your account banned.** The app presses keys and moves the mouse for you, which may break the game's rules. This is also true when it runs in the background. If the publisher detects it, you may be banned and lose your characters, Kibo and anything you paid for. You take this risk yourself. To avoid it, use only the map or 帮我盯着 (Watch for me) on the app's home page. Neither uses your mouse or keyboard.

## Download and install

You need 64-bit Windows 10 or 11 and the PC client. Automatic features have only been tested on the mainland China server. On the Japanese and Traditional Chinese servers, please use the map only for now.

- Open the [latest stable release](https://github.com/KaCarl19/ok-kibo/releases/latest) and pick one file under Assets. Both contain the same app, and there is no longer a separate version for China and other regions. The `.exe` whose name starts with `ok-kibo-setup` is the installer. The `.7z` whose name starts with `ok-kibo-portable` is the portable version: extract all of it into a new folder and run `ok-kibo.cmd`. Use only English letters and digits in the folder name.
- The Quark and Baidu mirrors on the project home page get the new version a little later. Check the version number in the file name before you download.
- If you already have 1.0: opened through its launcher (ok-kibo 启动器), it changes to the new version by itself, without asking. Opened from the ok-kibo icon, or as the portable version, it tells you and changes only after you click 更新 (Update). To go back to the old interface after updating, open 设置 (Settings), click 用回旧界面 (Use the old interface) under 更新和关于 (Updates and about), then exit the app and open it again.

## Map only

Enter the open world with the whole minimap visible at the top left, then click 地图 (Map) on the left to see where you are and what is nearby. If you want to play yourself while the app notes rare Kibo, click 帮我盯着 (Watch for me) on the home page. Both only look at the game picture, and you do not have to tick the risk box.

Use a 1920×1080 or 2560×1440 game picture. 1280×720 and 1600×900 have never been flown in the real game. Ultrawide is not supported.

## Automatic runs

The app's home page takes you through three steps.

1. **Choose where it runs.** 在后台跑，不打扰我 (In the background) is recommended. The game runs on a second, hidden desktop and leaves your mouse and keyboard free. The first time needs a few minutes of setup. To start right away, choose 用我现在的桌面 (On my current desktop), enter the open world yourself first, and leave the mouse and keyboard alone while it runs.
2. **Prepare two things in the game.** Change the four game settings shown on the home page, then get on the butterfly mount. Carry mount food.
3. **Read the risk notice and tick the box yourself.** Nothing starts until you tick 我已了解键鼠模拟的封号风险 (I understand the ban risk of simulated input).

Then click 开始跑图 (Start). The first run covers only 新芽山谷 and takes about 45 minutes. You can change the map on the home page later. To stop, click 停止 (Stop) or press F9.

- **Flight height:** the default is 贴着地面飞 (Fly close to the ground). It follows the real terrain around mountains and goes back for missed spots at the end. To fly the way 1.0 did, switch to 进阶 (Advanced) at the top right, open 自动跑图 (Automatic run) and choose 照录制的高度飞 (Recorded height).
- **Mount:** for the default route, get on the butterfly mount first. The app does not change it for you. Only a few other flying mounts have been tried, and mounts that can only glide do not work. For a route you drew or one the app planned, put a mount with both a green and an orange icon on the wheel. For your own recording (experimental), use the mount you recorded with.
- **Results:** 发现 (Found) has one line per sighting, with a time, a place and a screenshot. Positions can be a few metres off, and those marked 位置是估的 (estimated) can be further off, so check them in the game. The full report is `summary.md` in the folder of that run. In Advanced, open it from 每趟结果 (Results per run) under 发现.
- **Paid content:** by default the app does not click anything in gacha, top-up or shop screens. It stops and waits for you. Please leave 允许操作氪金内容 (Allow paid content) off.

## Egg collection and repeated farming

- **Egg collection:** do a run first. The app notes which nests have eggs as it passes them. Then click 去捡蛋 (Collect eggs) on the home page. Large nests guarded by Kibo cannot be collected.
- **Repeated farming, 反复打奇波 (experimental):** found in Advanced, background only. The longest session so far was 22 minutes, so please watch the first few. Ordinary Kibo of other kinds are fought only when they stand in the way. Rare ones of any kind are never fought. When a rare one appears, the app stops and calls you. It lowers your world level first, so check the top left of the in-game map afterwards to make sure it was restored.

## What has and has not been tested

Everything was tested on one PC only, the author's, on the mainland China server, mostly at 1920×1080 in the background. Running on your current desktop has only had one short test. Other people's PCs, the WeGame version, and the Japanese and Traditional Chinese servers have not been tested. The author's PC crashed with a blue screen twice during runs, and the cause is not known yet. Save your work before you start.

## Help and community

- **The app cannot tell where you are:** close the game's menus so the whole minimap is visible, and check that the minimap is set to 锁定方向 (Fixed direction).
- **It keeps turning too far:** switch to 进阶 (Advanced), open 自动跑图 (Automatic run) and click 开始量 (Start measuring) under 重新校准 (Recalibrate). Do it on open ground. It takes less than 20 seconds.
- [QQ group 1125272810](https://qm.qq.com/q/8X1QPu2DQc) · [Full guide](https://github.com/KaCarl19/ok-kibo/blob/main/README_en.md) · [Report an issue](https://github.com/KaCarl19/ok-kibo/issues). Send the file made by 打包 (Pack) under 帮助 (Help) to the author privately. Do not post it in an issue or in the group.

Free to use. Selling the software is prohibited under the [license and additional terms](https://github.com/KaCarl19/ok-kibo/blob/main/LICENSE).
