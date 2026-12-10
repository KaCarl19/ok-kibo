rt = get_task('src.tasks.KiboRouteTask.KiboRouteTask')
c = rt.config
for k in [k for k in list(c.keys()) if k not in rt.default_config]:
    dict.pop(c, k)
c["从第几段开始"] = 21
c["整图地图"] = "弗利斯城邦"
c['巡航离地高度(米)'] = 50.0
c['长按空格时长(秒)'] = 1.5
c["中途传送最少省时(秒)"] = 20
c["触地校准间隔(秒)"] = 0
c["视角放平(像素)"] = 1040
c["地势提示(试验)"] = True
c["高度标定(调试)"] = False
c["前进爬升对照(调试)"] = False
c["逐只坐骑标定(调试)"] = False
c["使用坐骑格"] = "上"
c["轮盘选择方式"] = "仅点击"
c["跑图录像(供分析)"] = True
c["自动关闭每日月卡画面"] = True
c.save_file()
(c['从第几段开始'], c['巡航离地高度(米)'])
