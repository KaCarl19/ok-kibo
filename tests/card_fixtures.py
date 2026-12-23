"""模拟已独立核实的完整库存，勿将此构造方式用于截图或快捷编号。"""
from src.kibo.capture_cards import CardWheel, InventoryPage


def inventory(cards, selected):
    return CardWheel.from_pages(tuple(
        InventoryPage(1, "虚拟清单", index+1, index, cards[index:index+5], selected,
                      first=index == 0, last=index == len(cards)-5, unfiltered=True, verified=True)
        for index in range(len(cards)-4)))
