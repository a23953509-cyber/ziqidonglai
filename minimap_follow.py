# -*- coding: utf-8 -*-
"""PoE2 小地图光标定位 —— 通过右上角小地图识别 1P(橙) / 2P(蓝) 的相对位置。

为什么用小地图而不是主画面
--------------------------
屏幕坐标 2D、北向上固定朝向、标记永远在最上层、不受 3D 透视和遮挡影响。
像素位移直接对应世界方位，不需要换算镜头角度。

实测颜色（2560x1440 下抓取）
---------------------------
    1P 橙红光标  RGB ≈ (185,  75,  24)
    2P 纯蓝光标  RGB ≈ (  1,  60, 145)

坐标约定
--------
    小地图 y 轴向下（屏幕坐标）；游戏摇杆 y 轴向上。
    所以 dy 要取反才是摇杆 Y。
"""
import math

import numpy as np

# 参考颜色
P1_COLOR = (185, 75, 24)
P2_COLOR = (1, 60, 145)

# 颜色容差（RGB 欧氏距离）
COLOR_TOL = 55

# 连通簇的像素数范围（过滤噪点与大块色斑）
MIN_PX = 6
MAX_PX = 120        # 光标很小（实测 8~30 px），大块色斑一律不要
MAX_BBOX = 26       # 包围盒最大边长，超过的肯定不是光标

# 抗跳变：角色在 50ms 内不可能位移超过这个像素数
MAX_JUMP_PX = 70
JUMP_REACQUIRE = 6  # 连续这么多帧都跳变，则认为是真的重新定位（比如传送），接受新位置

# 小地图默认区域（按屏幕比例）
REGION_X0 = 0.80   # 右边界起 20%
REGION_Y1 = 0.30   # 上边界起 30%

# 跟随参数
DEADZONE_PX = 10    # 向后兼容用；新控制器用 ENTER_PX/EXIT_PX
FULL_PX = 90        # 向后兼容用
MIN_MAG = 0.35      # 向后兼容用

# ---- 新控制器参数（带滞回 + 限速，解决震荡）----
ENTER_PX = 14       # 超过这个距离才开始追
EXIT_PX = 7         # 小于这个距离就停下（滞回，避免在边界抖动）
SPEED_FULL_PX = 150 # 达到这个距离时达到最大速度（越小越激进）
MAG_MIN = 0.10      # 最小速度系数（远了才动，近了自然慢）
MAG_MAX = 0.85      # 最大速度系数（留一点余量，别顶满）
SLEW_PER_UPDATE = 0.12   # 每次更新允许的最大幅度变化（限制加速度，防抽搐）
SMOOTH_ALPHA = 0.55      # 方向低通滤波系数（1=不滤波，小=更平滑但更迟钝）


def color_mask(arr, color, tol=COLOR_TOL):
    """返回与目标颜色欧氏距离小于 tol 的布尔掩码（慢，仅作参考/调试）。"""
    d = (arr[:, :, 0].astype(np.int32) - color[0]) ** 2 \
        + (arr[:, :, 1].astype(np.int32) - color[1]) ** 2 \
        + (arr[:, :, 2].astype(np.int32) - color[2]) ** 2
    return d < tol * tol


def fast_masks(arr):
    """用通道比较一次性算出橙/蓝两个掩码，比 RGB 距离快约 4 倍。

    阈值来自实测（2560x1440）：
        1P 橙  (185,  75,  24)   B 很低是关键特征
        2P 蓝  (  1,  60, 145)

    ⚠ 橙色必须收紧 B 通道：误检样本 (185,77,68) 的 B=68，
      与真光标仅差蓝通道。所以 B<55 是区分的关键。
    """
    R = arr[:, :, 0]
    G = arr[:, :, 1]
    B = arr[:, :, 2]

    orange = ((R > 150) & (R < 240)
              & (G > 35) & (G < 125)
              & (B < 55)
              & ((R.astype(np.int16) - B) > 130))

    blue = ((B > 110) & (B < 195)
            & (G > 35) & (G < 100)
            & (R < 60)
            & ((B.astype(np.int16) - R) > 90))
    return orange, blue


def label_once(mask, min_px=MIN_PX, max_px=MAX_PX):
    """对布尔掩码做一次连通域标记，返回 [(ys, xs)]。"""
    try:
        from scipy import ndimage
        lab, n = ndimage.label(mask)
        out = []
        if n:
            # 一次性取所有标签的像素坐标，再按标签切分
            ys, xs = np.nonzero(lab)
            ls = lab[ys, xs]
            order = np.argsort(ls, kind="stable")
            ys, xs, ls = ys[order], xs[order], ls[order]
            bounds = np.searchsorted(ls, np.arange(1, n + 2))
            for i in range(n):
                a, b = bounds[i], bounds[i + 1]
                if min_px <= (b - a) <= max_px:
                    out.append((ys[a:b], xs[a:b]))
        return out
    except ImportError:
        pass

    visited = np.zeros_like(mask, dtype=bool)
    h, w = mask.shape
    out = []
    ys_all, xs_all = np.where(mask)
    for sy, sx in zip(ys_all, xs_all):
        if visited[sy, sx]:
            continue
        stack = [(sy, sx)]
        visited[sy, sx] = True
        pts = []
        while stack:
            y, x = stack.pop()
            pts.append((y, x))
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    ny, nx = y + dy, x + dx
                    if 0 <= ny < h and 0 <= nx < w and mask[ny, nx] and not visited[ny, nx]:
                        visited[ny, nx] = True
                        stack.append((ny, nx))
        if min_px <= len(pts) <= max_px:
            a = np.array(pts)
            out.append((a[:, 0], a[:, 1]))
    return out


def find_blobs(mask, rgb, min_px=MIN_PX, max_px=MAX_PX):
    """在掩码上找连通块，返回 [{cx, cy, px, rgb}]，含每个簇的平均颜色。

    没有 scipy 时用洪水填充（小区域足够快）。
    """
    def collect(ys, xs):
        return {"cx": float(xs.mean()), "cy": float(ys.mean()), "px": int(len(ys)),
                "rgb": (int(rgb[ys, xs, 0].mean()),
                        int(rgb[ys, xs, 1].mean()),
                        int(rgb[ys, xs, 2].mean()))}

    try:
        from scipy import ndimage
        lab, n = ndimage.label(mask)
        out = []
        for i in range(1, n + 1):
            ys, xs = np.where(lab == i)
            if min_px <= len(ys) <= max_px:
                out.append(collect(ys, xs))
        return out
    except ImportError:
        pass

    visited = np.zeros_like(mask, dtype=bool)
    h, w = mask.shape
    out = []
    ys_all, xs_all = np.where(mask)
    for sy, sx in zip(ys_all, xs_all):
        if visited[sy, sx]:
            continue
        stack = [(sy, sx)]
        visited[sy, sx] = True
        pts = []
        while stack:
            y, x = stack.pop()
            pts.append((y, x))
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    ny, nx = y + dy, x + dx
                    if 0 <= ny < h and 0 <= nx < w and mask[ny, nx] and not visited[ny, nx]:
                        visited[ny, nx] = True
                        stack.append((ny, nx))
        if min_px <= len(pts) <= max_px:
            a = np.array(pts)
            ys, xs = a[:, 0], a[:, 1]
            out.append(collect(ys, xs))
    return out


def color_dist(c, ref):
    return math.sqrt((c[0] - ref[0]) ** 2 + (c[1] - ref[1]) ** 2 + (c[2] - ref[2]) ** 2)


def pick_best(blobs, color, prev=None):
    """从候选块里挑最可信的。

    评分逻辑（按优先级）：
      1. 平均颜色必须接近参考色（否则是小地图上透出的世界元素）
      2. 有历史位置时，优先离历史位置近的
      3. 否则取颜色最接近、像素数适中的
    """
    if not blobs:
        return None

    scored = [(b, color_dist(b["rgb"], color)) for b in blobs]
    scored = [(b, d) for b, d in scored if d < COLOR_TOL]
    if not scored:
        return None

    if prev is not None:
        near = [(b, d) for b, d in scored
                if abs(b["cx"] - prev[0]) < 40 and abs(b["cy"] - prev[1]) < 40]
        if near:
            # 历史位置优先，但颜色也要合理
            near.sort(key=lambda t: (t[0]["cx"] - prev[0]) ** 2 + (t[0]["cy"] - prev[1]) ** 2)
            return near[0][0]

    scored.sort(key=lambda t: t[1])
    return scored[0][0]


class MinimapLocator:
    """在屏幕帧里定位两个光标。"""

    def __init__(self, screen_w, screen_h, region=None):
        if region is None:
            x0 = int(screen_w * REGION_X0)
            y0 = 0
            x1 = screen_w
            y1 = int(screen_h * REGION_Y1)
            region = (x0, y0, x1, y1)
        self.region = region
        self.prev = {"p1": None, "p2": None}
        self.jump_streak = {"p1": 0, "p2": 0}

    def locate(self, frame_rgb, abs_coords=True):
        """frame_rgb: RGB ndarray (H,W,3)。

        返回 dict: {'p1': (x,y) | None, 'p2': (x,y) | None}
        abs_coords=True 时返回屏幕绝对坐标，否则返回区域内相对坐标。

        性能：先对「橙∪蓝」做一次连通域标记，再按每个块的平均颜色分类，
        比分别标记两次快约 40%。
        """
        x0, y0, x1, y1 = self.region
        sub = frame_rgb[y0:y1, x0:x1]

        orange, blue = fast_masks(sub)
        union = orange | blue
        blobs = label_once(union)

        cand = {"p1": [], "p2": []}
        for ys, xs in blobs:
            w = int(xs.max() - xs.min() + 1)
            h = int(ys.max() - ys.min() + 1)
            # 光标是小的十字，包围盒不会很大；大块色斑直接丢弃
            if w > MAX_BBOX or h > MAX_BBOX:
                continue
            mean = (int(sub[ys, xs, 0].mean()),
                    int(sub[ys, xs, 1].mean()),
                    int(sub[ys, xs, 2].mean()))
            d1 = color_dist(mean, P1_COLOR)
            d2 = color_dist(mean, P2_COLOR)
            cx = float(xs.mean())
            cy = float(ys.mean())
            if d1 < d2 and d1 < COLOR_TOL:
                cand["p1"].append({"cx": cx, "cy": cy, "px": len(ys), "rgb": mean})
            elif d2 < COLOR_TOL:
                cand["p2"].append({"cx": cx, "cy": cy, "px": len(ys), "rgb": mean})

        res = {}
        for key, color in (("p1", P1_COLOR), ("p2", P2_COLOR)):
            best = pick_best(cand[key], color, self.prev[key])
            if best is None:
                res[key] = None
                continue

            # ---- 抗跳变门限：位置突变的多半是抓到了别的物体 ----
            prev = self.prev[key]
            if prev is not None:
                jump = max(abs(best["cx"] - (prev[0] - (x0 if abs_coords else 0))),
                           abs(best["cy"] - (prev[1] - (y0 if abs_coords else 0))))
                if jump > MAX_JUMP_PX:
                    self.jump_streak[key] += 1
                    if self.jump_streak[key] < JUMP_REACQUIRE:
                        # 本帧不可信，保持上一帧位置（不更新）
                        res[key] = prev
                        continue
                    # 连续多帧都在跳 → 认为是真的换位置了，接受
                else:
                    self.jump_streak[key] = 0

            pt = (best["cx"] + (x0 if abs_coords else 0),
                  best["cy"] + (y0 if abs_coords else 0))
            self.prev[key] = pt
            res[key] = pt
        return res

    def vector(self, loc):
        """由两个光标位置算「2P → 1P」的小地图向量。"""
        if not loc.get("p1") or not loc.get("p2"):
            return None
        dx = loc["p1"][0] - loc["p2"][0]
        dy = loc["p1"][1] - loc["p2"][1]
        return dx, dy


def vector_to_stick(dx, dy, deadzone=DEADZONE_PX, full=FULL_PX, min_mag=MIN_MAG):
    """（旧版，无状态）小地图向量 → 摇杆。保留以兼容简单调用。

    ⚠ 缺点：没有滞回和限速，容易震荡。建议用 FollowController。
    """
    dist = math.hypot(dx, dy)
    if dist <= deadzone:
        return 0, 0
    t = min(1.0, (dist - deadzone) / max(1.0, full - deadzone))
    mag = min_mag + (1.0 - min_mag) * t
    mag = min(1.0, mag)
    ux = dx / dist
    uy = -dy / dist
    return int(ux * mag * 32767), int(uy * mag * 32767)


class FollowController:
    """带滞回（hysteresis）+ 低通滤波 + 加速度限幅的跟随控制器。

    为什么要这些
    ------------
    单纯的比例控制在这种场景会震荡：采样 50ms + 处理 14ms + 游戏帧 16ms
    ≈ 80ms 延迟。增益一高就冲过头，向量反向，再冲回来 —— 表现为"瞎跑/抽搐"。

    三个措施
    --------
    1. 滞回：距离 > ENTER_PX 才开始动，< EXIT_PX 才停，中间保持原状态
    2. 低通：方向做指数平滑，避免单帧误检导致突然转向
    3. 限速：每次更新幅度变化不超过 SLEW_PER_UPDATE，平缓加速/减速
    """

    def __init__(self):
        self.moving = False
        self.mag = 0.0
        self.dir = (0.0, 0.0)   # 单位方向（已平滑）
        self.stick = (0, 0)

    def reset(self):
        self.moving = False
        self.mag = 0.0
        self.dir = (0.0, 0.0)
        self.stick = (0, 0)

    def update(self, dx, dy):
        """输入 2P→1P 的小地图向量，返回摇杆 (x, y)。"""
        dist = math.hypot(dx, dy)

        # ---- 1) 滞回判断是否在追 ----
        if self.moving:
            if dist <= EXIT_PX:
                self.moving = False
        else:
            if dist >= ENTER_PX:
                self.moving = True

        if not self.moving or dist < 1e-6:
            self.mag = 0.0
            self.stick = (0, 0)
            return self.stick

        # ---- 2) 方向低通滤波 ----
        ndx, ndy = dx / dist, -dy / dist          # 注意 y 取反（屏幕→摇杆）
        if self.dir == (0.0, 0.0):
            self.dir = (ndx, ndy)
        else:
            self.dir = (self.dir[0] * (1 - SMOOTH_ALPHA) + ndx * SMOOTH_ALPHA,
                        self.dir[1] * (1 - SMOOTH_ALPHA) + ndy * SMOOTH_ALPHA)

        # 归一化，防止滤波后长度失真
        nlen = math.hypot(*self.dir)
        if nlen < 1e-6:
            self.stick = (0, 0)
            return self.stick
        ux, uy = self.dir[0] / nlen, self.dir[1] / nlen

        # ---- 3) 目标幅度：按距离，但要限速逼近 ----
        t = max(0.0, min(1.0, (dist - EXIT_PX) / max(1.0, SPEED_FULL_PX - EXIT_PX)))
        target = MAG_MIN + (MAG_MAX - MAG_MIN) * t
        if target > self.mag:
            self.mag = min(target, self.mag + SLEW_PER_UPDATE)
        else:
            self.mag = max(target, self.mag - SLEW_PER_UPDATE)
        self.mag = max(0.0, min(MAG_MAX, self.mag))

        self.stick = (int(ux * self.mag * 32767), int(uy * self.mag * 32767))
        return self.stick


if __name__ == "__main__":
    import sys
    from PIL import Image

    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    if len(sys.argv) < 2:
        print("用法: python minimap_follow.py <screenshot.png>")
        print()
        print("用一张游戏截图（含右上角小地图、两个角色分开一些）离线验证识别：")
        print("  python minimap_follow.py shot.png")
        print()
        print("首次使用不同游戏/分辨率时，需要先按文档「实现思路」第 4 节")
        print("从截图里量出两个光标的准确 RGB，改 P1_COLOR / P2_COLOR。")
        raise SystemExit(2)

    path = sys.argv[1]

    img = Image.open(path).convert("RGB")
    W, H = img.size
    arr = np.asarray(img)

    loc = MinimapLocator(W, H)
    print("屏幕: %dx%d   检测区域: %s" % (W, H, loc.region))
    r = loc.locate(arr)
    print("\n检测结果：")
    print("  1P 橙: %s" % (r["p1"],))
    print("  2P 蓝: %s" % (r["p2"],))

    v = loc.vector(r)
    if v:
        dx, dy = v
        sx, sy = vector_to_stick(dx, dy)
        print("\n向量 2P→1P: dx=%+.1f  dy=%+.1f  距离=%.1f px" % (dx, dy, math.hypot(dx, dy)))
        print("摇杆输出:   X=%+d  Y=%+d   （X右为正，Y上为正）" % (sx, sy))
        print("         归一化 (%.2f, %.2f)" % (sx / 32767, sy / 32767))
    else:
        print("\n✗ 至少一个光标没找到")
