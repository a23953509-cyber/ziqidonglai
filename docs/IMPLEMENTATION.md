# 单手柄双开（一控二）实现思路

> 一份"别人照着做能少走弯路"的技术记录。
> 以 PoE2 本地双人为例，方法可移植到其他支持同屏双人的游戏。

---

## 0. 一句话原理

```
一个物理手柄 ──读一次──┬──→ 虚拟手柄 A ──→ 游戏（玩家1）
                      └──→ 虚拟手柄 B ──→ 游戏（玩家2）
```

游戏以为有两个手柄，实际上是同一个手柄在驱动两个角色。

**关键认知：这不是"模拟按键"，是"创建一个系统级虚拟手柄设备"。**
游戏无法分辨虚拟手柄和真手柄，所以不需要任何注入或破解。

---

## 1. 技术选型（都是免费的，不要买商业软件）

| 用途 | 选什么 | 为什么 |
|---|---|---|
| 虚拟手柄驱动 | **ViGEmBus** | 内核驱动，系统级，所有游戏自动识别；作者 Nefarius，开源 |
| Python 绑定 | **vgamepad** | 封装 ViGEmBus，`VX360Gamepad()` 一行创建虚拟 Xbox 手柄 |
| 读物理手柄 | **XInput API**（ctypes 直接调） | 零依赖，Xbox 系手柄原生支持，不用装库 |
| 屏幕抓图 | **mss** | 走 GDI/BitBlt，比 PIL.ImageGrab 快 3~5 倍 |
| 像素运算 | **numpy** | 零拷贝转换，矩阵运算 |
| 连通域标记 | **scipy.ndimage.label** | 把颜色散点聚成"块" |
| 全局热键 | **pynput** | 不需要管理员权限（`keyboard` 库需要） |

**不要用**：
- ❌ **reWASD + InputMapper 串联** —— 见坑 #1，多层虚拟手柄会互相打架
- ❌ 读游戏内存 —— 违反绝大多数游戏的服务条款，直接封号
- ❌ 模拟键鼠注入（SendInput）—— 游戏常常只认手柄，键盘注入无效

---

## 2. 分五阶段，每阶段有验收标准

**最重要的原则：先花 10 分钟证伪最贵的假设，再动手做功能。**

### 阶段 0：验证游戏认不认（10 分钟，先做这个）

不要先写功能！先验证最可能让整件事报废的假设。

```python
# 最简原型：创建一个虚拟手柄，看游戏能不能识别为"第二个玩家"
import time, vgamepad as vg
pad = vg.VX360Gamepad()
print("虚拟手柄已创建，启动游戏看有没有出现「玩家2加入」提示")
time.sleep(300)
```

**验收标准：游戏里出现"第二个玩家加入"的入口。**

```
出现 → 继续做
不出现 / 要求第二个账号 → 停手，后面全白做
```

**这一步用 10 分钟省掉几天。**

### 阶段 1：确认虚拟手柄真的存在

创建后**必须等 0.8 秒**再枚举 XInput（坑 #3）。

```python
import ctypes, ctypes.wintypes as wt
class S(ctypes.Structure):
    _fields_=[("dwPacketNumber", wt.DWORD), ("Gamepad", ctypes.c_byte*16)]
xi = ctypes.WinDLL("xinput1_4.dll")

def slots():
    return [i for i in range(4) if xi.XInputGetState(i, ctypes.byref(S())) == 0]

before = slots()          # 创建前
pad = vg.VX360Gamepad()
time.sleep(0.8)           # ⚠ 必须等
after = slots()           # 创建后

assert len(after) - len(before) == 1, "虚拟手柄没生效"
```

**验收标准：`after` 比 `before` 多一个槽位。**

### 阶段 2：输入镜像（开环）

```python
while True:
    g = 读物理手柄(物理槽位)
    pad.left_joystick(g.sThumbLX, g.sThumbLY)
    pad.right_joystick(g.sThumbRX, g.sThumbRY)
    pad.left_trigger(g.bLeftTrigger)
    pad.right_trigger(g.bRightTrigger)
    # 按键要算增量，只发变化的
    changed = g.wButtons ^ prev_buttons
    for bit, vgbtn in 按键映射.items():
        if changed & bit:
            pad.press_button(vgbtn) if (g.wButtons & bit) else pad.release_button(vgbtn)
    pad.update()
    prev_buttons = g.wButtons
    time.sleep(0.008)     # 125Hz
```

**验收标准：两个虚拟手柄读到的摇杆数值完全一致。**

```python
# 验证方法：同时读两个槽位，打印对比
print(读(0).sThumbLX, 读(1).sThumbLX)   # 应该相等
```

### 阶段 3：模式切换（按需关闭某些输入）

用"通道"概念，每个通道决定虚拟手柄收到什么：

| 通道 | 含义 |
|---|---|
| `full` | 摇杆 + 扳机 + 全部按键 |
| `move` | 只摇杆，按键全松 |
| `none` | 完全归零 |

```python
ROUTING = {
    "both":   ("full", "full"),    # 两个都能操作
    "follow": ("full", "move"),    # 2P 只跟路
    "p1":     ("full", "none"),    # 2P 站着
}
```

**切换模式时必须先归零再切换**，否则会残留按键：

```python
if channel != self.channel:
    self.pad.reset(); self.pad.update()   # ⚠ 先归零
    self.channel = channel
```

热键用 pynput，**在游戏运行时也能响应**：

```python
from pynput import keyboard
KEYMAP = {keyboard.Key.f5: "both", keyboard.Key.f6: "follow", keyboard.Key.f7: "p1"}
listener = keyboard.Listener(on_press=lambda k: KEYMAP.get(k) and state.set(KEYMAP[k]))
listener.daemon = True
listener.start()
```

### 阶段 4：视觉闭环（小地图跟随）

**为什么用小地图而不是主画面**：

| 对比 | 主画面识别 | 小地图 |
|---|---|---|
| 坐标 | 3D 透视投影 | **2D 平面** |
| 朝向 | 镜头会转 | **固定北向上** |
| 遮挡 | 被特效/怪物挡住 | **标记永远最上层** |
| 出视野 | 跑出镜头就没了 | **范围内始终可见** |
| 识别区域 | 整屏 | **约 500×430** |

```
① 抓图      mss 只抓小地图那块矩形
② 转 RGB    np.frombuffer(bgra).reshape(h,w,4)[:,:,2::-1]   ← 零拷贝
③ 颜色阈值  纯通道比较（见下）
④ 连通域    「两色合并」做一次标记，再按平均色分类
⑤ 求向量    dx,dy → 归一化 → 摇杆（y 要取反）
```

**颜色阈值必须先用截图量准**，不能猜：

```python
# 从截图里量出来的精确值
P1_COLOR = (185, 75, 24)    # 橙
P2_COLOR = (  1, 60, 145)   # 蓝

# 用通道比较（比 RGB 距离快 4 倍）
orange = (R > 130) & (R < 245) & (G > 20) & (G < 130) & (B < 80) & ((R-B) > 120)
blue   = (B > 95)  & (B < 200) & (G > 20) & (G < 115) & (R < 75) & ((B-R) > 80)
```

**向量转摇杆**（注意屏幕 y 向下、摇杆 y 向上）：

```python
dist = hypot(dx, dy)
if dist <= DEADZONE_PX:        # 已经跟上了
    return 0, 0
t = min(1.0, (dist - DEADZONE) / (FULL_PX - DEADZONE))
mag = MIN_MAG + (1 - MIN_MAG) * t          # 近慢远快，但保底
ux, uy = dx/dist, -dy/dist                 # ⚠ y 取反
return int(ux*mag*32767), int(uy*mag*32767)
```

**视觉必须放独立线程**（坑 #8）：

```python
class VisionThread(threading.Thread):
    def run(self):
        while not self.stop_evt.is_set():
            t0 = time.time()
            loc = self.locator.locate(抓图())
            v = self.locator.vector(loc)
            self.stick = vector_to_stick(*v) if v else (0, 0)
            dt = self.interval - (time.time() - t0)
            if dt > 0: self.stop_evt.wait(dt)
```

主循环每 8ms 读一次 `vthread.stick`，手柄写入保持 125Hz 流畅。

---

## 3. 踩过的坑（这部分最值钱）

| # | 现象 | 根因 | 解法 |
|---|---|---|---|
| **1** | 串联 reWASD + InputMapper 后按键重复触发 / 卡住 | 第二个工具的输入就是第一个的输出，游戏同时看到两个手柄 | **不要串联**。物理手柄可见时只需要 1 个虚拟手柄；物理隐藏时才需要 2 个 |
| **2** | 按键疯狂抖动、松手还在动 | 脚本扫"第一个连上的手柄"，读到了**自己创建的虚拟手柄**，形成自镜像死循环 | 在**创建虚拟手柄之前**锁定物理槽位；提供 `--slot N` 手动指定 |
| **3** | 刚创建虚拟手柄就检测，报告"没有新设备"（假警报） | ViGEm 创建设备后需要时间才进 XInput 枚举 | 创建后 `time.sleep(0.8)` 再枚举 |
| **4** | 强杀脚本后，下次启动游戏看到 3 个手柄、认错玩家 | 强杀只杀外层进程，python 子进程存活，虚拟手柄一直挂着 | 启动时自动清理旧实例（见下方代码） |
| **5** | 颜色识别抓到错误目标（地形/UI 图标） | 颜色容差太大，或选错了区分通道 | **先从截图量准确 RGB**；本例靠 `R-B>120` 把真橙色和近似的 `(185,77,68)` 分开 |
| **6** | 每帧处理 19~20ms，太慢 | 走了 `PIL.Image.frombytes` 转换 | `np.frombuffer(raw.bgra).reshape(...)[:,:,2::-1]` 零拷贝，省 5~8ms |
| **7** | 还是 15ms | 两种颜色各做一次连通域标记 | **橙∪蓝合并标记一次**，再按每块平均色分类 → 13.7ms |
| **8** | 视觉开起来后手柄有明显卡顿 | 截图+识别 14ms 阻塞了 125Hz 的主循环 | 视觉放独立线程，主循环只读共享变量 |
| **9** | 视觉模式下 2P 进不了游戏 | 视觉通道不按任何键，没法"按 A 加入" | 用"完全同步"模式先进游戏，再切视觉 |
| **10** | "只操作 2P" 做不到 | 物理手柄在槽位 0 游戏直接认它当 1P，脚本拦不住它的按键 | 要么接受（只有 3 种模式），要么装 HidHide 隐藏物理手柄 + 2 个虚拟手柄（复杂、多一个内核驱动，性价比低） |
| **11** | `.bat` 启动器乱码/不执行 | 批处理对编码敏感 | **bat 内容保持纯 ASCII**，中文只放在 Python 里 |
| **12** | `mss.mss()` 报警告 | 新版已改名 | 用 `mss.MSS()` |

### 坑 #4 的自清理代码

```python
import os, subprocess

def kill_stale_instances():
    """启动前杀掉旧的同名进程，避免残留虚拟手柄。"""
    me = os.getpid()
    ps = (
        "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | "
        "Where-Object { $_.CommandLine -like '*你的脚本名.py*' -and $_.ProcessId -ne %d } | "
        "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
        % me
    )
    subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)
```

---

## 4. 性能数据（实测）

| 环节 | 耗时 |
|---|---|
| mss 抓 512×432 | 6.5 ms |
| BGRA→RGB 零拷贝 | 0.3 ms |
| 两次颜色掩码 | 2.2 ms |
| 连通域标记（合并后一次） | 5.3 ms |
| **单帧合计** | **13.7 ms** |
| 视觉刷新 | 20 Hz（50ms） |
| 摇杆写入 | 125 Hz（8ms） |
| **端到端跟随延迟** | **约 60ms**（采样 25 + 处理 14 + 下发 4 + 帧 16） |
| CPU 占用 | 约 3~4%（视觉线程） |

**延迟最大的一项是"采样等待"（25ms 平均）**，不是处理速度。想再快就提频率：

```python
VISION_INTERVAL = 0.033   # 30Hz，延迟降到 ~45ms
```

**但先想清楚**：如果游戏的小地图本身刷新率低，你这边再快也没用。改完对比一下就知道瓶颈在哪。

---

## 5. 调参表（视觉跟随手感）

| 参数 | 默认 | 调大 | 调小 |
|---|---|---|---|
| `DEADZONE_PX` | 10 | 贴得近还在蹭 → 调到 15~20 | 想贴得更紧 |
| `FULL_PX` | 90 | 追得太猛、过冲 | 离远了追不上 → 调到 60~70 |
| `MIN_MAG` | 0.35 | 起步更干脆，但会抖 | 站着偶尔抽动 → 调到 0.2 |
| `VISION_INTERVAL` | 0.05 | 省 CPU | 反应慢 → 0.033 |

---

## 6. 安全设计（不要省）

```
只检测到一个光标     → 不输出（宁可不动，不要瞎跑）
连续丢 3 帧          → 摇杆归零
模式切换瞬间         → 先 reset() 再应用新通道
断连 / 退出          → 所有虚拟手柄 reset()
```

**没有这些保护，出问题时角色会自己乱跑，很难排查。**

---

## 7. 移植到其他游戏的检查清单

方法是通用的，但**每个游戏都要重新确认这几件事**：

- [ ] 游戏是否支持同屏双人？（这是前提，不支持就别做了）
- [ ] 第二个角色是否需要独立账号？
- [ ] 创建一个虚拟手柄，游戏能不能识别为玩家 2？（阶段 0）
- [ ] 小地图上两个玩家的标记**颜色是否不同**？（要能区分谁是谁）
- [ ] 如果是同一颜色 → 小地图方案失效，退回"输入镜像 + 速度配平"，或者识别主画面（难得多）
- [ ] 小地图是**固定北向上**还是随镜头旋转？（旋转的话要额外换算角度）
- [ ] 小地图是否会**自动缩放**？（影响像素距离→世界距离，但不影响方向）
- [ ] 小地图区域在屏幕上的**固定位置**（换分辨率要按比例换算）
- [ ] 游戏是否把手柄输入做了平滑/死区？（会额外增加延迟）

---

## 8. 最小可用代码骨架

```python
import ctypes, ctypes.wintypes as wt, time
import vgamepad as vg

# ---- 读物理手柄 ----
class S(ctypes.Structure):
    _fields_=[("dwPacketNumber", wt.DWORD), ("Gamepad", ctypes.c_byte*16)]
xi = ctypes.WinDLL("xinput1_4.dll")

def slots():
    return [i for i in range(4) if xi.XInputGetState(i, ctypes.byref(S())) == 0]

def read(slot):
    s = S()
    if xi.XInputGetState(slot, ctypes.byref(s)) != 0:
        return None
    return bytes(s.Gamepad)     # 16 字节原始数据，自己按结构体解析

# ---- 主流程 ----
phys = slots()[0]              # ⚠ 必须在创建虚拟手柄【之前】锁定
pad  = vg.VX360Gamepad()
time.sleep(0.8)                # ⚠ ViGEm 枚举延迟

while True:
    g = read(phys)
    if g is None: break
    # 解析并转发 ...
    pad.update()
    time.sleep(0.008)
```

---

## 9. 总结：避免弯路的六条

1. **先证伪，再建设。** 阶段 0 花 10 分钟，能省掉几天白做。
2. **不要串联两个虚拟手柄工具。** 物理手柄可见时，一个虚拟手柄就够。
3. **创建虚拟手柄之前锁定物理槽位。** 否则读到自己，死循环。
4. **识别颜色前先量准 RGB。** 拿到准确数值，识别就变成了简单的条件判断。
5. **视觉放独立线程。** 十几毫秒的阻塞会让手柄明显卡顿。
6. **启动时清理旧进程。** 强杀留下的残留虚拟手柄是最隐蔽的故障源。

---

*环境：Windows 11 · Python 3.12 · ViGEmBus 1.22.0 · vgamepad · mss 10.2 · 2560×1440*
