# ok-kibo user guide

![ok-kibo](../images/ok-kibo.svg)

[简体中文](../index.md) · [繁體中文](../zh-TW/index.md) · [Project home](https://kacarl19.github.io/ok-kibo/) · [Progress](https://ok-kibo-feedback.shimakazebz.workers.dev/)

See where you are in Azur Promilia, fly 新芽山谷 and 弗利斯城邦 automatically, and save the location of rare Kibo on your own PC. By default you catch rare Kibo yourself; to let the app do it during a run (experimental), change 发现以后 (When something is found) on the home page. This page describes 1.3.0, which has a completely new interface. The app's own text is in Chinese only, so button names are given in Chinese with a translation.

**Automatic runs, egg collection and Kibo farming can all get your account banned.** The app presses keys and moves the mouse for you, which may break the game's rules. This is also true when it runs in the background. If the publisher detects it, you may be banned and lose your characters, Kibo and anything you paid for. You take this risk yourself. To avoid it, use only the map or 帮我盯着 (Watch for me) on the app's home page. Neither uses your mouse or keyboard.

> [!IMPORTANT]
> **Check two game settings before the first run. It cannot run without them.** Press Esc and click the gear at the top left. In 控制 (Controls), set 空中骑乘快捷操作 (Quick mount in the air) to **长按跳跃** (Hold jump); the default is different, so change it if you never have. In 其他 (Other), set 小地图锁定模式 (Minimap lock mode) to **锁定方向** (Fixed direction). For the rest, see [Game settings](https://github.com/KaCarl19/ok-kibo/blob/main/README_en.md#game-settings).

## Download and install

You need 64-bit Windows 10 or 11 and the PC client. Automatic features have only been tested on the mainland China server. On the Traditional Chinese and Japanese servers it can fly the map. For eggs and daily chests it takes one first, and repeated farming does one lap first; it then asks you whether that went right before it does more. On the Japanese server, farming works only if the game's text and the Kibo names are in simplified Chinese. The author has not tried any of this in the real game on those servers, so please stay and watch.

- Open the [latest stable release](https://github.com/KaCarl19/ok-kibo/releases/latest) and pick one file under Assets. Both contain the same app, and there is no longer a separate version for China and other regions. The `.exe` whose name starts with `ok-kibo-setup` is the installer. The `.7z` whose name starts with `ok-kibo-portable` is the portable version: extract all of it into a new folder and run `ok-kibo.cmd`. Use only English letters and digits in the folder name.
- If you already have 1.0: opened through its launcher (ok-kibo 启动器), it changes to the new version by itself, without asking. Opened from the ok-kibo icon, or as the portable version, it tells you and changes only after you click 更新 (Update). To go back to the old interface after updating, open 设置 (Settings), click 用回旧界面 (Use the old interface) under 更新和关于 (Updates and about), then exit the app and open it again.

## Map only

Enter the open world with the whole minimap visible at the top left, then click 地图 (Map) on the left to see where you are and what is nearby. If you want to play yourself while the app notes rare Kibo, click 帮我盯着 (Watch for me) on the home page. Both only look at the game picture, and you do not have to tick the risk box.

Use a 1920×1080 or 2560×1440 game picture. 1600×900 and 1280×720 windows have been flown, but never for a whole map. Ultrawide is not supported.

## Automatic runs

The app's home page takes you through three steps.

1. **Choose where it runs.** For your first run choose 用我现在的桌面 (On my current desktop). It works right away: enter the open world yourself first, and leave the mouse and keyboard alone while it runs. Once you know the app, try 在后台跑 (In the background). The game runs on a second, hidden desktop and leaves your mouse and keyboard free. The first time needs a few minutes of setup.
2. **Prepare two things in the game.** Change the game settings as described above, then get on the butterfly mount. Carry mount food.
3. **Read the risk notice and tick the box yourself.** Nothing starts until you tick 我已了解键鼠模拟的封号风险 (I understand the ban risk of simulated input).

Then click 开始跑图 (Start). The first run covers only 新芽山谷; the author's own runs took a little over 20 minutes. You can change the map on the home page later. To stop, click 停止 (Stop) or press F9. To pause, press F10; press it again to carry on.

- **Flight height:** the default is 贴着地面飞 (Fly close to the ground). It follows the real terrain around mountains and goes back for missed spots at the end. To fly the way 1.0 did, switch to 进阶 (Advanced) at the top right, open 自动跑图 (Automatic run) and choose 照录制的高度飞 (Recorded height).
- **Mount:** for the default route or one the app planned, get on the butterfly mount first. The app does not change it for you. Only a few other flying mounts have been tried, and mounts that can only glide do not work. For a route you drew, put a mount with both a green and an orange icon on the wheel. For your own recording (experimental), use the mount you recorded with.
- **Catch on the way (experimental):** set 发现以后 (When something is found) on the home page to 去抓，抓完接着跑 (Catch it, then go on). Off by default. It shows you which cards it may use and catches only after you say yes. It uses gold cards at most and never the prismatic card. Chosen here, it works only on the mainland China server, in whole-map runs close to the ground. To have it catch while farming too, choose 自动抓 (Catch automatically) in the task list; it shows you the cards and asks there as well.
- **Results:** 发现 (Found) has one line per sighting, with a time, a place and a screenshot. Positions can be a few metres off, and those marked 位置是估的 (estimated) can be further off, so check them in the game. The full report is `summary.md` in the folder of that run. In Advanced, open it from 每趟结果 (Results per run) under 发现.
- **Paid content:** by default the app does not click anything in gacha, top-up or shop screens. It stops and waits for you. Please leave 允许操作氪金内容 (Allow paid content) off.

## Egg collection and repeated farming

- **Egg collection:** do a run first. The app notes which nests have eggs as it passes them. Then click 去捡 (Collect) in the egg row under 每天刷新 (Daily) on the home page. Large nests guarded by Kibo cannot be collected.
- **Repeated farming, 反复打奇波 (experimental):** found in Advanced. It works in the background and on your own desktop. Before farming, the app can equip 星云伊欧 for you and put your team back afterwards. The longest session so far was 3 hours with more than 400 beaten, in the background, so please watch the first few. Ordinary Kibo of other kinds are fought only when they stand in the way. Rare ones of any kind are never fought. When a rare one appears, the app stops, raises the world level to the highest and calls you to catch it. It lowers the level before it starts, so check the top left of the in-game map afterwards to make sure it was restored.

## Task list and phone page

- **Task list, 挂机单子 (experimental):** on the left. Line up runs, eggs, chests and farming, start now or at a set time, and let it shut down the PC once everything is done. It counts down for 2 minutes first and you can cancel it. A list normally runs once; it can also repeat until a day and hour you choose. The longest unbroken session so far was 4 hours 40 minutes, and it ended only because the author needed the account. A whole night has not been tried yet.
- **If it is interrupted:** when the app closes unexpectedly or freezes, it opens again and continues. To continue after a PC restart too, turn on 开机自动打开，接着做挂机单子 (Open after a restart and continue the task list) in the advanced 设置 (Settings). It is off by default. If Windows asks for permission, someone has to click 是 (Yes), and the app cannot open while Windows waits at the password screen. If your account is logged in on another device, it stops at once and does not log back in.
- **On your phone, 手机上看 (experimental):** under 小工具 (Tools) on the left. With the phone on the same Wi-Fi, scan the code and click 就是这台 (This is the one) on the PC. You can then see the progress and start, pause or stop. Use it only on your own home Wi-Fi. Tried with an Android phone, not with an iPhone. Off by default.

## What has and has not been tested

Everything was tested on one PC only, the author's, on the mainland China server, mostly at 1920×1080 in the background. Running on your current desktop has been tested less: one full round of farming, and no chest collection yet. Running a task list for a whole night has not been tried. Other people's PCs, the WeGame version, and the Japanese and Traditional Chinese servers have not been tested. The author's PC has crashed with a blue screen six times while the game and the app were both open. The records show that all of them stopped inside the game's own anti-cheat driver. Whether it also happens without the app is not known. Save your work before you start.

## Help and community

- **The app cannot tell where you are:** close the game's menus so the whole minimap is visible, and check that the minimap is set to 锁定方向 (Fixed direction).
- **It keeps turning too far:** switch to 进阶 (Advanced), open 自动跑图 (Automatic run) and click 开始量 (Start measuring) under 重新校准 (Recalibrate). Do it on open ground. It takes less than 20 seconds.
- [QQ group 1125272810](https://qm.qq.com/q/8X1QPu2DQc) · [Full guide](https://github.com/KaCarl19/ok-kibo/blob/main/README_en.md) · [Report an issue](https://github.com/KaCarl19/ok-kibo/issues). Send the file made by 打包 (Pack) under 帮助 (Help) to the author privately. Do not post it in an issue or in the group.

Free to use. Without the author's permission you may not publish modified versions or sell the software. See the [license](https://github.com/KaCarl19/ok-kibo/blob/main/LICENSE).
