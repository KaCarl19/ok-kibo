# 1.0 发布准备清单（2026-12-10）

## 需要主人提供（账号相关，Claude 不能代办）
- [x] 仓库名 ok-kibo（主人 2026-12-10）；按原 APbetterMap 账号暂定 `KaCarl19/ok-kibo`，已写入 config / pyappify / workflows。
- [ ] （晚点）Mirror酱（docs: github.com/MirrorChyan/docs）：没有自助注册——要先在 GitHub 发一个带实际产物的 Release，再联系官方「项目接入 QQ」，提供仓库地址；官方分配 rid（不一定等于 ok-kibo，配置里的 `ok-kibo` 只是占位，拿到后替换），并给本仓库提交接入 PR（上传/更新日志 workflow，以官方 PR 为准，模板里的两个 mirrorchyan workflow 可能被替换）；注册开发者、创建项目，告诉 Claude 项目 ID（rid）；上传密钥填到 GitHub 仓库 Secrets `MirrorChyanUploadToken`（不要发给 Claude）。
      分成：文档只说「根据用户订阅情况向开发者提供分成」，比例/结算/海外能否收款都没写，需当面问官方。
- [ ] （晚点）赞助：Ko-fi / GitHub Sponsors 等链接；如有二维码图片放到 `assets/sponsor/`。
- [ ] （晚点）交流群（QQ 群 / Discord）链接，没有就不显示。

## 1.0.1 计划（主人 2026-12-10 定）
- [ ] 接入 Mirror酱。v1.0.0 Release 带安装包后，由主人联系官方（项目接入 QQ）拿 rid 和上传密钥；
      密钥填到仓库 Secrets `MirrorChyanUploadToken`（不发给 Claude）。Claude 把 pyappify.yml 与两个 mirrorchyan workflow 里的
      占位 rid `ok-kibo` 换成官方分配值（以官方接入 PR 为准），发 1.0.1 后手动运行 mirrorchyan_release 上传。
- [ ] 修复或移除模板带来的 Docs workflow（docs/ 里链接了未提交的 ai/ 草稿，mkdocs strict 失败）。

## Claude 拿到信息后改
- [x] `src/config.py` `links`：已换成本项目 GitHub，删掉模板作者的 Discord / QQ；`sponsor`、交流群待补。
- [x] 国内 git 镜像：不用 cnb.cool / Gitee（都要中国实名，主人 2026-12-10）。国内玩家更新主要走 Mirror酱 更新包，GitHub 兜底；git 源与海外同为 ok-kibo-update。
- [ ] 海外精简更新库：GitHub 建空仓库 `KaCarl19/ok-kibo-update`；生成能推送它的 GitHub 令牌 → Secrets `OK_GH`。
      （发版时 build.yml 只把 deploy.txt 列出的文件同步到这个库，玩家增量更新更快。）
- [x] workflows 的 owner / repo / rid / 文件名已改；发布说明文字待 README 定稿后同步。
- `README.md` / `README_en.md`：现在是模板 README，重写为 ok-kibo 介绍、安装、风险说明（键鼠模拟封号风险）、赞助（国内 / 海外两块）。
- 「关于」页赞助说明 + 赞助者名单（读 `assets/sponsor/sponsors.json`）；跑图结束总结里一行不打扰的「支持作者」链接。
- 许可证：确认 ok-script 许可证与本项目许可证兼容；不含 ok-ap（AGPL）代码。
- 已知：日志里 pyappify 检查更新报错「git checkout ...」——本地开发目录不是发布结构，发布包里再实测一次自动更新（旧版→新版）。

## 发布前验收
- 两张图连续一圈无人干预（不跳点、不卡死、标记合理）。
- 1280×720 与 2560×1440 实机各跑一段。
- 打包 exe 在干净目录里安装、启动、自动更新各测一次。
