rt = get_task('src.tasks.KiboRouteTask.KiboRouteTask')
c = rt.config
for k in [k for k in list(c.keys()) if k not in rt.default_config]:
    dict.pop(c, k)
c["从第几段开始"] = 7
c['巡航离地高度(米)'] = 50.0
c['长按空格时长(秒)'] = 1.5
c["中途传送最少省时(秒)"] = 0
c["自动关闭每日月卡画面"] = True
c.save_file()
(c['从第几段开始'], c['巡航离地高度(米)'])
