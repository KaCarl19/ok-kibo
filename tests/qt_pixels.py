"""Qt 离屏组件取色。仅用于已知逻辑坐标的控件快照。"""


def canvas_color(image, x, y):
    """地图使用逻辑坐标，Qt 抓取得到的 QImage 使用设备像素。"""
    scale = image.devicePixelRatio()
    return image.pixelColor(round(x * scale), round(y * scale))
