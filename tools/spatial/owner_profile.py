"""149 研究存档。仅供离线轨迹回放和合成测试使用。"""
from collections import Counter, deque
from dataclasses import dataclass
import json
import math
from pathlib import Path

from src.kibo.route import (
    BUNDLED_OBSTACLES, FlightHeight, Navigator as RouteNavigator, Route, Waypoint,
    OWNER_CAL_CLIFF_S, OWNER_CAL_CLIMB_GUARD_M, OWNER_FLOOR_M, OWNER_OPEN_FLOOR_M,
    OWNER_OPEN_GAP_S, OWNER_OPEN_LIMIT, OWNER_OPEN_MARGIN_M, OWNER_OPEN_QUIET_S,
    OWNER_OPEN_RISE_AHEAD_M, OWNER_OPEN_UP_BEHIND_M, OWNER_OPEN_UP_LONG_M,
    OWNER_TAKEOFF_DOWN_SKIP_M, OWNER_TREE_AHEAD_M, TRACK_SCORE, _project,
    angle_diff, bearing, owner_height_max,
)

PROFILE_PATH = Path(__file__).with_name("owner_profile_v1.json")
PROFILE_SEGMENTS = tuple(f"full-{region}-{i:02}" for region, count in (("fls", 5), ("xysg", 3))
                         for i in range(1, count + 1))


def owner_profile(route, offset=0, path=PROFILE_PATH):
    """只接受同名同区且原航点逐一相符的内置段或其断点后缀。"""
    if route.name not in PROFILE_SEGMENTS or route.name.split("-")[1] != route.region or offset < 0:
        return ()
    try:
        data = json.loads(path.read_bytes())
        if not isinstance(data, list) or len(data) != len(PROFILE_SEGMENTS):
            return ()
        points, groups = data[PROFILE_SEGMENTS.index(route.name)]
        if (not isinstance(points, list) or not isinstance(groups, list) or len(route.waypoints) < 2
                or points[offset:] != [[w.x, w.y] for w in route.waypoints]):
            return ()
        for group in groups:
            if not isinstance(group, list) or len(group) < 2:
                return ()
            for row in group:
                if (not isinstance(row, list) or len(row) != 3 or not 0 < row[2] <= 150
                        or not all(type(v) in (int, float) and math.isfinite(v) for v in row)):
                    return ()
        return groups
    except (OSError, ValueError, TypeError, OverflowError, RecursionError):
        return ()


@dataclass(frozen=True)
class ProfileSample:
    t: float
    xy: tuple
    heading: float
    height: float
    anchor: float | None
    confidence: float


class ProfileTrim:
    """偏置记为已下调米数，零对应原回放。正请求下降，负请求撤回。"""
    LIMIT = 4.
    RATE = .8
    RETURN_RATE = 2.
    GAP = 1.25
    DEAD = 2.5

    def __init__(self, groups, now):
        self.groups = groups
        self.bias = 0.
        self.last_action = self.last_sample = -math.inf
        self.window = deque()
        self.report_at = now
        self.pairs = 0
        self.reasons = Counter()
        self.returning = False

    def report(self, now, log, final=False):
        if final or now - self.report_at >= 60:
            why = "，".join(f"{k} {v}" for k,v in self.reasons.most_common()) or "无"
            log(f"主人高度剖面 · 下调偏置 {self.bias:.2f} 米，配对 {self.pairs}，拒绝原因 {why}")
            self.report_at = now
            self.pairs = 0
            self.reasons.clear()

    def interrupt(self, reason):
        self.window.clear()
        self.returning = self.bias > 0
        self.reasons[reason] += 1

    def match(self, obs, scale):
        # 仅取真实观测。组端不向缺口延伸，沿行进方向须有前后支撑。
        candidates = []
        for g, group in enumerate(self.groups):
            for i, (x,y,h) in enumerate(group):
                d = math.dist(obs.xy, (x,y))*scale
                if d <= 8:
                    candidates.append((d, g, i, h))
        if not candidates:
            return None, "参考缺读"
        d, g, i, h = min(candidates)
        group = self.groups[g]
        if d > 5 or i == 0 or i == len(group)-1:
            return None, "对齐或缺口"
        if any(abs(v-h) > 5 or (j != g and dist < 5) for dist,j,_,v in candidates):
            return None, "参考分层"
        a,b = group[max(0,i-3)],group[min(len(group)-1,i+3)]
        if (math.dist(a[:2], b[:2])*scale < 3
                or abs(angle_diff(bearing(*a[:2], *b[:2]), obs.heading)) > 20
                or any(math.dist(u[:2], v[:2])*scale > 8 for u,v in
                       ((group[i-1],group[i]), (group[i],group[i+1])))):
            return None, "方向或间距"
        if b[2] < h-3 or abs(a[2]-b[2]) > 5:
            return None, "坡顶"
        return (g,i,h), None

    def request(self, now, obs, scale, along, veto=None):
        if veto:
            self.interrupt(veto)
        elif obs is None or obs.t == self.last_sample:
            if now-self.last_sample > self.GAP and (self.window or self.bias and not self.returning):
                self.interrupt("测高超时")
        elif (not all(math.isfinite(v) for v in (obs.t, *obs.xy, obs.heading, obs.height,
                                                 obs.confidence, scale, along))
              or not 0 <= now-obs.t <= .4 or obs.t < self.last_sample
              or obs.confidence < .7 or scale <= 0 or obs.height <= 0):
            self.interrupt("读数无效")
        else:
            if obs.t-self.last_sample > self.GAP and (self.window or self.bias):
                self.interrupt("配对中断")
            self.last_sample = obs.t
            pair, reason = self.match(obs, scale)
            if reason:
                self.interrupt(reason)
            else:
                self.pairs += 1
                if not self.returning:
                    return self._paired(obs, pair, along, scale)
        return self._return(now)

    def _return(self, now):
        if self.returning:
            return -min(self.bias, max(0., now-self.last_action)*self.RETURN_RATE)
        return 0.

    def _paired(self, obs, pair, along, scale):
        g,i,ref = pair
        diff = obs.height-ref
        reason = None
        if abs(diff) > 35:
            reason = "差值离群"
        elif diff < 0:
            reason = "偏低"
        elif (ref < OWNER_FLOOR_M or diff > .65*ref or obs.anchor is None
              or not math.isfinite(obs.anchor) or abs(obs.height-obs.anchor) > 6):
            # 两个稳定单峰仍可能各锁在不同层。必须有独立触地链支持，拒绝大比例层差。
            reason = "地面或树冠不明"
        elif min(obs.height, obs.anchor) <= OWNER_OPEN_FLOOR_M:
            reason = "净空不足"
        elif self.window:
            last, prev, old_s = self.window[-1]
            dt = obs.t-last.t
            step = math.dist(last.xy, obs.xy)*scale
            if (g != prev[0] or i <= prev[1] or not 1 <= step <= 25*dt
                    or not 0 < along-old_s <= step+3
                    or abs(angle_diff(bearing(*last.xy, *obs.xy), obs.heading)) > 25):
                reason = "位置不连续"
            elif (abs(obs.height-last.height) > 5 or abs(ref-prev[2]) > 4
                  or obs.height < last.height-3 or ref < prev[2]-3):
                reason = "高度不稳或上坡"
        if reason:
            self.interrupt(reason)
            return self._return(obs.t)
        if diff <= self.DEAD:
            self.window.clear()
            self.reasons["死区"] += 1
            return 0.
        self.window.append((obs, pair, along))
        while obs.t-self.window[0][0].t > 4:
            self.window.popleft()
        first, start, s = self.window[0]
        dt = obs.t-first.t
        values = [v.height for v,_,_ in self.window]
        refs = [p[2] for _,p,_ in self.window]
        if max(values)-min(values) > 6 or max(refs)-min(refs) > 5:
            self.interrupt("双峰或漂移")
            return self._return(obs.t)
        if (len(self.window) < 3 or dt < 1.5 or along-s < 10
                or math.dist(obs.xy, first.xy)*scale < 10
                or math.dist(self.groups[g][i][:2], self.groups[g][start[1]][:2])*scale < 8):
            self.reasons["持续不足"] += 1
            return 0.
        margin = min(min(v.height, v.anchor)-max(OWNER_OPEN_FLOOR_M, p[2]+self.DEAD)
                     for v,p,_ in self.window)
        return max(0., min(margin, self.LIMIT-self.bias, 1.2, dt*self.RATE,
                           (obs.t-self.last_action)*self.RATE))

    def applied(self, now, meters):
        self.window.clear()
        self.bias = min(self.LIMIT, max(0., self.bias+meters))
        self.last_action = self.last_sample = now
        self.returning = meters <= 0 and self.bias > 0


class Navigator(RouteNavigator):
    def _profile_veto(self, state, scale, now):
        flight, here = self.flight, self.owner_progress
        if (self.takeoff_pending or self.owner_rejoining or flight.awaiting_takeoff or flight.teleport_pending
                or flight.canopy or flight.terrain_climb or flight.terrain_invalid
                or flight.floor or flight.hit_floor or flight.floor_pending or flight.terrain_credit
                or now < getattr(self, "descent_ready", -math.inf)
                or getattr(self, "owner_floor_back", None) is not None or self.owner_lost_debt
                or getattr(self, "owner_deferred_down", None) or getattr(self, "_deferred_trim_m", 0.)
                or here < max(self.owner_open_block_s, self.owner_cal_retry_s)
                or self.owner_open_count >= OWNER_OPEN_LIMIT
                or (self.owner_cum[-1]-here)*scale < 60
                or any(s is not None and (here-s)*scale < OWNER_TAKEOFF_DOWN_SKIP_M for s in
                       (self.owner_takeoff_s, getattr(self, "_deferred_takeoff_s", None)))):
            return "起降或待补偿"
        if (self._owner_obstacle_ahead(scale) is not None or self._owner_tree_ahead(scale) is not None
                or len(BUNDLED_OBSTACLES) < 5 or any(
                    p["region"] == state.region and math.dist((p["x"],p["y"]), (state.x,state.y))*scale <= OWNER_TREE_AHEAD_M
                    for group in (BUNDLED_OBSTACLES, getattr(self, "local_obstacles", ())) for p in group)):
            return "障碍或大树"
        if (self._owner_key_ahead(scale, OWNER_OPEN_UP_LONG_M)
                or self._owner_key_ahead(scale, OWNER_CAL_CLIMB_GUARD_M, "up", OWNER_CAL_CLIFF_S)
                or any(0 <= (here-a["_s"])*scale <= OWNER_OPEN_UP_BEHIND_M and a["key"] == "up"
                       for a in self.owner_actions)
                or self._valley_ridge(scale) is not None
                or self.owner_ridge_drop_at is not None and (here-self.owner_ridge_drop_at)*scale <= 90):
            return "录制升降或越岭"
        if (any(now-getattr(self, key, -math.inf) < OWNER_OPEN_QUIET_S
                for key in ("last_climb_end", "owner_wall_t", "owner_lift_t", "owner_cal_unsafe_t"))
                or now-max(self.owner_open_t, getattr(self, "owner_settle_t", -math.inf)) < OWNER_OPEN_GAP_S):
            return "动作冷却"
        if self._owner_open_blocked(scale) or not getattr(self, "_owner_open_mask", None):
            return "地形障碍"
        # 原开阔补降允许未知格和一层起伏。额外下调只接受全程已知的平地。
        levels = [level for s,_,level in self._owner_open_mask[1]
                  if -10 <= (s-here)*scale <= OWNER_OPEN_RISE_AHEAD_M]
        if not levels or None in levels or len(set(levels)) != 1:
            return "坡地或未知层"
        if not self.profile_safe(state):
            return "不宜落地"
        return None

    def _profile_tick(self, state, scale, straight):
        trim = self.profile_trim
        flight = self.flight
        now = self.clock()
        if flight.grounded != self.profile_ground:
            self.profile_ground = flight.grounded
            trim.bias = 0.
            trim.interrupt("重新起飞")
            flight.profile_sample = None
            return False
        obs, flight.profile_sample = flight.profile_sample, None
        score = getattr(state, "score", None)
        if (not straight or getattr(state, "provisional", False) or score is None
                or not math.isfinite(score) or score < TRACK_SCORE):
            trim.interrupt("非直行或弱定位")
            return False
        veto = "当前缺读或升降中" if obs is None and flight.profile_checked else None
        if not veto and obs is None and not trim.bias and not trim.window:
            return False
        if obs:
            s,d,_ = _project(self.owner_path, self.owner_cum, obs.xy, self.remaining_index-2, self.remaining_index+2)
            if (max(d, abs(s-self.owner_progress), math.dist(obs.xy, (state.x,state.y)))*scale > 8
                    or state.heading is None or abs(angle_diff(obs.heading, state.heading)) > 10):
                veto = "位置对齐"
        delta = trim.request(now, obs, scale, self.owner_progress*scale, veto)
        if delta > 0 or (trim.bias and not trim.returning and obs is not None):
            veto = self._profile_veto(state, scale, now)
            if veto:
                trim.interrupt(veto)
                delta = trim._return(now)
        if delta > 0:
            ref = owner_height_max(self.owner_heights, self.owner_progress, scale)
            floor = max(OWNER_OPEN_FLOOR_M, (ref or 0.)+OWNER_OPEN_MARGIN_M)
            recent = [v for t,v in flight.replay_samples if 0 <= now-t <= 4]
            if (not recent or not math.isfinite(flight.height) or min(*recent, flight.height, obs.anchor)-delta < floor
                    or self.clock()-obs.t > .4):
                trim.interrupt("净空余量或过期")
                return False
        rate = flight.down if delta > 0 else flight.up*flight.climb_gain
        if not math.isfinite(rate) or rate <= 0 or abs(delta) < 1e-6:
            return False
        duration = abs(delta)/rate
        if delta > 0 and duration < .08:
            trim.reasons["按键时长不足"] += 1
            return False
        if delta < 0 and duration < .08 and -delta < trim.bias:
            return False
        if delta > 0:
            # 复用悬停下降，任务负责松开前进、等停稳、恢复。
            actual = self._descend(duration)*rate
        else:
            self.forward(False)
            before = flight.height
            self._climb(duration, hover=True)
            actual = before-flight.height
            self.forward(True)
        if flight.grounded == self.profile_ground:
            trim.applied(self.clock(), actual)
        self._owner_forget_height()
        if self.record_flight:
            self.record_flight(profile_delta_m=actual, profile_bias_m=trim.bias)
        return True
