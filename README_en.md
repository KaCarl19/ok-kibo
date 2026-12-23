<p align="center">
  <img src="docs/images/ok-kibo.svg" width="100%" alt="ok-kibo · Map and Kibo sighting tracker for 蓝色星原：旅谣">
</p>

<p align="center">
  <strong>Map and Kibo sighting tracker for 《蓝色星原：旅谣》 (Azur Promilia)</strong><br>
  See where you are, fly both maps automatically, and save the location of rare Kibo on your own PC.
</p>

<p align="center">
  <a href="https://github.com/KaCarl19/ok-kibo/releases/latest"><strong>Download</strong></a> ·
  <a href="https://kacarl19.github.io/ok-kibo/">Website</a> ·
  <a href="https://ok-kibo-feedback.shimakazebz.workers.dev/">Progress</a> ·
  <a href="https://github.com/KaCarl19/ok-kibo/issues">Issues</a> ·
  <a href="README.md">简体中文</a>
</p>

> [!NOTE]
> This page describes **1.1.1**, a bug-fix update to 1.1.0. Version 1.1 has a completely new interface. If you are updating from 1.0, start with [what changes](#coming-from-10). If you still use 1.0.8, read the [1.0.8 guide](https://github.com/KaCarl19/ok-kibo/blob/v1.0.8/README.md) (Chinese).
>
> The app's own text is in Chinese only. Button names below are given in Chinese with a translation.

## What it does

| You want to | Where to click | Does it use your mouse and keyboard? |
| --- | --- | --- |
| See your position and map points | 地图 (Map) on the left | No. It only looks at the game picture. |
| Play yourself while it notes rare Kibo | 帮我盯着 (Watch for me) on the home page | No. It only looks at the game picture. |
| Fly a whole map and record rare Kibo on the way | 开始跑图 (Start) on the home page | **Yes.** You have to tick a box first. |
| Collect eggs, or farm Kibo repeatedly | See [Features](#features) | **Yes.** It asks once more the first time. |

> [!CAUTION]
> **Everything that uses the mouse and keyboard can get your account banned.** The app presses keys and moves the mouse for you, which may break the game's rules. If the publisher detects it, you may get a warning, a login restriction or a ban, and you may lose your characters, Kibo and anything you paid for. The app cannot promise that it will not be detected. You take this risk yourself. **Running in the background carries the same risk.**
>
> None of these features start until you tick 我已了解键鼠模拟的封号风险 (I understand the ban risk of simulated input). You can take the tick back at any time under 设置 (Settings), 我同意过的事 (Things I agreed to).

## Install

Open the [latest release](https://github.com/KaCarl19/ok-kibo/releases/latest) and pick one file under Assets. Both contain the same app, and there is no longer a separate version for China and other regions:

- **Installer (recommended, about 470 MB):** the `.exe` whose name starts with `ok-kibo-setup`. Run it and follow the steps. It opens the launcher at the end: click 启动应用 (Start app). Later, use `ok-kibo` in the Start menu to open the app directly.
- **Portable (about 310 MB):** the `.7z` whose name starts with `ok-kibo-portable`. Extract the whole archive into a new folder, open the `ok-kibo` folder inside, and run `ok-kibo.cmd` (Windows may hide the `.cmd` part). Windows 10 cannot open `.7z` files, so install 7-Zip first.

Files with `full` or `update` in their names are used by the app to update itself. You do not need to download them.

**What Windows and your browser may show:**

- The browser says the file is not commonly downloaded: choose to keep it.
- A blue window, "Windows protected your PC": click **More info**, then **Run anyway**. The app has no paid code signature, so this can appear.
- "Do you want to allow this app to make changes to your device?": click **Yes**.

**Where to put it:** the whole path, starting from the drive letter, must be in plain English letters, digits and symbols. If your Windows user name is in Chinese, Japanese or Korean, do not use the desktop or the installer's default place on drive C. Use a folder such as `D:\ok-kibo` or `C:\ok-kibo`. `Program Files` does not work either. After the first start it takes up about 1.3 GB.

**To remove it:** uninstall ok-kibo in Windows Settings, under Apps. Your settings and records stay in the old folder. For the portable version, delete the folder.

Only trust the GitHub release page and the links on this page. Copies from other places may have been changed.

[MirrorChyan](https://mirrorchyan.com/en/projects?rid=ok-kibo) is a paid third-party download service, mainly useful in mainland China. You would buy its CDK (access key) on its website, then paste it in 设置 (Settings) → 更新和关于 (Updates and about) and click 保存 (Save). To update through MirrorChyan, click 更新 (Update) in the portable version, or 下载新版安装包 (Download the new installer) in the installed version. You do not need it: downloads and updates from GitHub are free.

## Updating

If a run is in progress, stop it first. How the update happens depends on how you open the app:

- **Through the launcher, `ok-kibo 启动器`** (the small window with a 启动应用, Start app, button): it changes to the new version by itself, **without asking**, and only shows a short message. If your desktop icon opens the launcher first, this applies to you.
- **Directly, through the `ok-kibo` icon:** a message at the bottom right says there is a new version. It changes only after you click 更新 (Update).
- **Portable version:** also only after you click 更新 (Update). It downloads about 400 MB each time.

To stop the launcher from updating by itself, switch to 进阶 (Advanced), open 设置 (Settings), 软件和游戏 (App and game), and set 怎么更新 (How to update) to 我自己更新 (I update it myself). In 1.0.8 the setting is under 设置, 应用启动器 (App launcher): choose 手动更新 (Manual update). Change it before you open the launcher.

To check yourself, open 设置 (Settings) and click 检查更新 (Check for updates) under 更新和关于 (Updates and about). If the connection drops during an update, open the app again later. If it was closed while replacing files, open the launcher first and let it finish.

### Coming from 1.0

- **Your data stays.** Settings, sightings and recorded routes carry over.
- **The interface is completely new, and you can switch back.** Open 设置 (Settings), click 用回旧界面 (Use the old interface) under 更新和关于 (Updates and about), then close the app and open it again. If it asks when you close the window, choose 退出软件 (Exit), not 留在右下角 (Keep in the tray). To return, click 换回新界面 (Use the new interface) in the old Settings page.
- **The default flight mode is now 贴着地面飞 (Fly close to the ground).** To get the 1.0 behaviour back, see [Flight height](#choosing-a-mount). It has been tested very little in the new version, so watch the first run.
- **A risk box you ticked in 1.0 still counts, so clicking Start really starts a run.** To take it back, open 设置 (Settings), 我同意过的事 (Things I agreed to). Egg collection and farming ask separately the first time.
- **If you have several game accounts,** first log in with the one you have always used. The first account the app recognises becomes the owner of your old records, and you cannot change this in the app.

## First run

The home page takes you through three steps.

1. **Choose where it runs.**
   - 在后台跑，不打扰我 (In the background): the game runs on a second, hidden desktop, so you can keep using your PC. This needs some [one-time setup](#setting-up-the-background-desktop).
   - 用我现在的桌面 (On my current desktop): works right away. Open the game yourself and enter the open world first. Leave the mouse and keyboard alone while it runs.
   - 我自己玩，只帮我盯着 (I play, it only watches): the app only looks at the picture.
2. **Prepare two things in the game.**
   - In the game, open 设置 (Settings), then 其他 (Other), and set these four options:

     | Option | Value |
     | --- | --- |
     | 小地图 (Minimap) | 锁定方向 (Fixed direction) |
     | 移动方向视角辅助 (Camera follows movement) | 关闭 (Off) |
     | 星结吸附 (Capture aim assist) | 开启 (On) |
     | 星结吸附强度 (Aim assist strength) | 低 (Low) |

   - Get on the butterfly mount. If you do not have it, see [Choosing a mount](#choosing-a-mount).
3. **Read the risk notice and tick the box yourself.** Then click 开始跑图 (Start).

The first run covers only 新芽山谷. The app first estimates 45 minutes; the author's own runs took about half an hour. You can change the map on the home page later. To stop, click 停止 (Stop) or press F9. F9 works in any window and can be changed in Settings.

When it runs in the background and the game is closed, the app opens the official launcher and gets you into the open world in about 3 minutes. If it meets a login, an update, a shop or an unknown dialog, it stops and asks you. It does not click through them.

## Requirements

| Item | Requirement |
| --- | --- |
| System | 64-bit Windows 10 or 11 |
| Memory | The game alone needs more than 9 GB, so 16 GB is tight. |
| Game | The PC client. Automatic features have only been tested on the mainland China server. On the Japanese and Traditional Chinese servers, please use the map only for now. |
| Game picture | 1920×1080 or 2560×1440. Both have been used for full runs. Version 1.1.0 was tested mostly at 1920×1080, with one short run at 2560×1440. |
| Other sizes | In the background, your screen size does not matter: that desktop is always 1920×1080. On your current desktop with a 16:10 screen such as 2560×1600, set the game to a 1920×1080 window. 1280×720, 1600×900 and 4K have never been flown in the real game. Ultrawide is not supported. |
| Maps | 新芽山谷 and 弗利斯城邦. The more teleport points you have unlocked, the better it works. |
| Mount | Ride one that can fly, and carry mount food. The app stops and tells you when the food runs out. |

## Choosing a mount

| Route | Mount |
| --- | --- |
| **Default route** | Get on the **butterfly mount** before you start. The app does not change it for you. The route was recorded on that mount, and others may fly too high or hit a mountain. |
| **Default route with 贴着地面飞 (Fly close to the ground)** | The butterfly mount is still the best choice. A few other flying mounts have worked, but were tested only a little. Mounts that can only glide do not work. |
| **Your own drawn route, or a planned route** | Leave 用哪只坐骑 (Which mount) on 软件自己选 (Let the app choose). Put a mount with both a green and an orange icon on the wheel, meaning it can run and fly. |
| **Your own recording, experimental** | Use the mount you recorded with. |

**Flight height:** switch to 进阶 (Advanced), open 自动跑图 (Automatic run) and look at 飞多高 (How high).

- 贴着地面飞 (Fly close to the ground) is the default since 1.1.0. It follows the real terrain, goes around mountains, and goes back for missed spots at the end. Below 15 metres it can easily touch trees and houses.
- 照录制的高度飞 (Recorded height) is the old way. It repeats the author's own climbs and descents, and does not go back for missed spots. This is what 1.0 used. It has been tested very little in 1.1.0.

## Features

Everything below was tested on one PC only, the author's: mostly 1920×1080, background desktop, mainland China server. Running on your current desktop has only had one short test in 1.1.0. Features marked **experimental** have been tested even less, so please watch the first few runs.

The switch at the top right changes between 简易 (Simple) and 进阶 (Advanced). Simple shows only the common pages. Switching does not affect a run in progress.

| Feature | Where | State in 1.1.0 |
| --- | --- | --- |
| Map and position | 地图 (Map) | Works |
| Automatic run | Home page, or 自动跑图 in Advanced | Works. Both maps were completed in one go twice. |
| Sightings | 发现 (Found) | Works. Each one has a time, a place and a screenshot. |
| Egg collection | 去捡蛋 (Collect eggs) under 今天的发现 (Found today) on the home page, and below the map | Works. Do a run first: the app notes which nests have eggs as it passes them. Large nests guarded by Kibo cannot be collected. |
| Repeated farming | 反复打奇波 in Advanced | **Experimental.** Background desktop only. The longest session so far was 22 minutes. |
| Go to a place | Click a spot on the map, then 去这里 (Go here) | **Experimental.** It stops outside boss areas. |
| Draw a line and fly it | 画路线 (Draw route) on the map, then 飞这条 (Fly this) | **Experimental** |
| Teams and upgrades | 配队养成 | You enter characters and levels yourself. The results have not been compared with real fights. |
| Several game accounts | Automatic | Works. Each account's records are kept apart. |
| Connect your own AI | AI in Advanced | **Experimental.** You need your own API key and pay that provider directly. |
| Local statistics | 统计 (Statistics) in Advanced | Counts how often each place was checked and what appeared there. |
| Catching Kibo automatically | No button yet | **Not available.** Please catch rare Kibo yourself. |
| Warehouse and homestead | 仓库家园 in Advanced | **Experimental.** Looks through the game pages, then suggests which Kibo could be released and how to staff the homestead. It only looks: you do the locking, releasing and assigning yourself from its lists. |

**Before you use repeated farming:**

- Kibo come back 10 minutes after they are beaten, so one round is planned to fit into 10 minutes. It sometimes takes longer: of the last 8 full rounds, the fastest took 7 min 55 s, the slowest about 12 and a half minutes, and three went over. After a slow round the app visits fewer places. The page names the ones it leaves out.
- Getting a rare one is pure luck and slow. At the author's pace, farming two kinds together takes about 20 hours on average, and a single kind takes one to four days.
- Ordinary Kibo of other species are hit only when they stand right in the way. Rare ones are never attacked, whatever the species: the app stops and calls you.
- Tall or high-flying Kibo are often not defeated.
- The app lowers your world level first and restores it when it stops. Check the top left of the in-game map afterwards.

## Setting up the background desktop

1. On the home page, choose 在后台跑，不打扰我. Then open 后台桌面 (Background desktop) on the left and click 启动 (Start).
2. If it says Windows 未启用子会话 (child sessions are off), click 启用 (Enable) below, then click 启动 again. This is needed once. If it asks for administrator rights, close the app, right-click its icon and choose Run as administrator.
3. If it asks for a password, enter your Windows account password, not your PIN. For a Microsoft account, use that account's password. It is stored in Windows Credential Manager and the app does not send it anywhere. If your Microsoft account is passwordless and automatic sign-in fails, use your current desktop instead.
4. When the desktop appears, open the game in it as you normally would, log in, enter the open world, change the four settings and get on your mount.
5. **If your clicks do nothing there, turn off 仅查看 (View only) at the bottom right of that page.** Turn it back on when you are done. Do the same whenever the app stops and asks for your help.

The game picture is shown on the same page. Closing the app also closes the background desktop and the game in it. If the setup does not work, use your current desktop instead.

## Paid content

By default the app never touches anything that costs money: no gacha, no top-ups, no purchases. When it sees such a screen, it stops and waits for you. Please leave 允许操作氪金内容 (Allow paid content) off.

At 4 a.m. Beijing time the monthly card screen appears. By default the app stops and waits until you close it. The first time, it asks whether it may close that screen itself from then on. It only clicks close.

## What leaves your PC

Sightings, screenshots and recordings stay on your PC. The items below are off by default and need your consent:

- **Your own AI:** your question and the calculated results go to the provider you chose. The AI page lists everything that was sent.
- **Phone notifications:** the notification text and where the rare Kibo is.

The app also goes online to check for and download new versions:

- Both the installed and the portable version connect to GitHub.
- If an update needs different components, the installed version also downloads them from PyPI or its Alibaba Cloud, Huawei Cloud or Tencent Cloud mirrors.
- If the portable version cannot reach GitHub, it asks MirrorChyan for the latest version number. It sends only the app's version number and that the system is Windows. The download itself still comes from GitHub.
- If you saved a MirrorChyan CDK in Settings, the app asks MirrorChyan first when it checks for updates. It sends the CDK and its version number when you click 保存 (Save) or download an update. The CDK is kept in Windows Credential Manager. 删掉 (Delete) removes it.

## After a run

- 上一趟 (Last run) on the home page shows the time, the number of finds and the missed spots.
- 发现 (Found) has one line per sighting, with a screenshot and position.
- In Advanced, 每趟结果 (Results per run) opens the folder of a run. `summary.md` in that folder is the full report.

Positions are read from the picture and can be a few metres off. Those marked as estimated can be further off, so check them in the game.

## Known problems

- The author's PC has crashed with a blue screen three times while the game and the app were both open. The crash records show that all three stopped inside the game's own anti-cheat driver. Whether it also happens without the app is not known. Save your work before you open them.
- The app and the game use a lot of memory. A PC with 16 GB may stutter.
- After a game update, flying close to the ground, egg collection and repeated farming may stop working until a new version of ok-kibo is out.

## Common questions

**The app cannot tell where I am.** Close the game's menus so the whole minimap at the top left is visible. The minimap must be set to 锁定方向 (Fixed direction). Do not stand on water.

**It keeps turning too far.** If you changed the camera sensitivity in the game or the mouse speed in Windows, it has to be measured again. Switch to 进阶 (Advanced), open 自动跑图 (Automatic run) and click 开始量 (Start measuring) under 重新校准 (Recalibrate). Do it on open ground. It takes less than 20 seconds.

**My account was logged in on another device.** The app stops and does not log back in, so it does not throw the other device out. Log out there, then click 那边退出了，接着跑 (Logged out there, go on) on the home page.

**The window does not open, or nothing reacts to clicks.** After two failed starts, the next start uses the old interface. To force it, close the app, open the folder it is installed in and go to `data\apps\ok-kibo\working\configs`. Turn on file name extensions in Explorer's View menu, create an empty text file there and rename the whole name, including `.txt`, to `old_ui.flag`. Delete the file to get the new interface back.

## Getting help

[Join the QQ group (1125272810)](https://qm.qq.com/q/8X1QPu2DQc) or [open an issue](https://github.com/KaCarl19/ok-kibo/issues). Tell us the version, what you clicked, what happened, the time, and whether it ran in the background or on your own desktop.

帮助 (Help), 打包 (Pack) puts the app's records into one file in your Downloads folder. It is not sent automatically. **Send this file to the author privately. Do not post it in an issue or in the group.** It shows when you played and where you went. With screenshots, it also shows your in-game name and UID.

## Development and license

See the [source setup instructions](README.md#从源码运行) (Windows, Python 3.12). Built with [ok-script](https://github.com/ok-oldking/ok-script) and APbetterMap.

ok-kibo is free. If you paid for it, ask the seller for a refund. [GitHub Sponsors](https://github.com/sponsors/KaCarl19) and [爱发电](https://ifdian.net/a/kacarl) support development without unlocking extra features.

[Apache License 2.0 with the Commons Clause and additional terms](LICENSE) applies. **Selling the software is prohibited.** Third-party map tiles, point data, game imagery and the separately distributed proprietary height model are excluded.
