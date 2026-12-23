"""离线回放的感知时序校验。单线程按事件顺序调用，全部时间为同源 monotonic_ns。"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Frame:
    epoch: int
    seq: int
    captured_ns: int


class ReplayGate:
    """只跟踪送入推理的帧。切场景或重启后须递增 epoch，禁止复用。"""

    def __init__(self, max_age_ns):
        if type(max_age_ns) is not int or max_age_ns <= 0:
            raise ValueError("有效期必须为正整数纳秒")
        self.max_age_ns = max_age_ns
        self.epoch = -1
        self.clock = -1
        self.latest = None
        self.reason = "未开始"

    def reset(self, epoch):
        self.reason = "等待新场景"
        if type(epoch) is not int or epoch <= self.epoch:
            self.reason = "场景无效"
            raise ValueError("场景序号必须递增")
        self.epoch = epoch
        self.latest = None

    def submit(self, frame):
        if self.reason == "场景无效" or self.epoch < 0:
            return self.reason
        if type(frame.epoch) is not int or frame.epoch != self.epoch:
            return "非当前场景"
        old = self.latest
        if (type(frame.seq) is not int or frame.seq < 0 or
                type(frame.captured_ns) is not int or frame.captured_ns < 0 or
                (old and (frame.seq <= old.seq or frame.captured_ns <= old.captured_ns))):
            self.reason = "采集顺序异常"
        else:
            self.latest = frame
            self.reason = "等待结果"
        return self.reason

    def complete(self, frame, finished_ns, *, reliable):
        if frame != self.latest or self.reason != "等待结果":
            return "过期或重复回调"
        if type(finished_ns) is not int or finished_ns < frame.captured_ns:
            self.reason = "完成时间异常"
        elif reliable is not True:
            self.reason = "低可信"
        else:
            self.finished_ns = finished_ns
            self.reason = "待校验"
        return self.reason

    def check(self, now_ns):
        """每次消费前重查。超时或时钟异常后旧结果不可恢复。"""
        if type(now_ns) is not int or now_ns < 0 or now_ns < self.clock:
            if self.reason != "场景无效":
                self.reason = "时钟异常"
            return self.reason
        self.clock = now_ns
        if self.reason in ("等待结果", "待校验", "有效"):
            if now_ns < self.latest.captured_ns or (self.reason != "等待结果" and now_ns < self.finished_ns):
                self.reason = "时钟异常"
            elif now_ns - self.latest.captured_ns >= self.max_age_ns:
                self.reason = "过期"
            elif self.reason == "待校验":
                self.reason = "有效"
        return self.reason


class PublishedGate(ReplayGate):
    """仅在等待下一帧时允许复用上次可信结果；消费方必须先调用 check。"""

    def __init__(self, max_age_ns):
        super().__init__(max_age_ns)
        self._published = None

    def reset(self, epoch):
        self._published = None
        super().reset(epoch)

    def submit(self, frame):
        state = super().submit(frame)
        if state not in ("等待结果", "非当前场景"):
            self._published = None
        return state

    def complete(self, frame, finished_ns, *, reliable):
        state = super().complete(frame, finished_ns, reliable=reliable)
        if state == "待校验":
            self._published = (self.latest, finished_ns)
        elif state != "过期或重复回调":
            # 当前帧无法确认环境，禁止用上一帧掩盖失效。
            self._published = None
        return state

    def check(self, now_ns):
        state = super().check(now_ns)
        if state != "等待结果":
            if state != "有效":
                self._published = None
            return state
        if self._published is None:
            return state
        frame, finished = self._published
        if now_ns < finished:
            self._published = None
            self.reason = "时钟异常"
            return self.reason
        if now_ns - frame.captured_ns >= self.max_age_ns:
            self._published = None
            return "过期"
        return "有效"
