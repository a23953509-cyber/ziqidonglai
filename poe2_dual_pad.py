# -*- coding: utf-8 -*-
"""PoE2 单手柄双开 —— 带模式切换。

一个物理手柄 → 两个角色。支持在游戏运行中随时切换"哪些输入送往哪个角色"。

模式
----
    F5  完全同步   1P、2P 收到完全相同的操作（一起走、一起打）
    F6  2P跟随     1P 完整操作；2P 只收到左摇杆（跟着走，不放技能、不喝药）
    F7  仅操作1P   1P 完整操作；2P 完全静止
    F8  仅操作2P   ← 需要物理手柄已隐藏（--pads 2），否则不可用

两种硬件布局
------------
    --pads 1（默认，物理手柄对游戏可见）
        物理手柄 = 1P（脚本无法拦截，所以"仅操作2P"不可用）
        虚拟手柄 = 2P

    --pads 2（物理手柄已用 HidHide 隐藏，需要 2 个虚拟手柄）
        虚拟A = 1P，虚拟B = 2P，全部归脚本控制 → 四种模式都可用

依赖
----
    pip install vgamepad pynput
    ViGEmBus 驱动（内核驱动，需管理员安装）
    HidHide（仅在 --pads 2 时需要，同样是内核驱动）

用法
----
    python poe2_dual_pad.py                 # 物理可见，1 个虚拟手柄
    python poe2_dual_pad.py --pads 2        # 物理已隐藏，2 个虚拟手柄
    python poe2_dual_pad.py --dry-run       # 只看输入，不建虚拟手柄
    python poe2_dual_pad.py --detect        # 只检测手柄
"""
import argparse
import ctypes
import ctypes.wintypes as wt
import math as _math
import os
import sys
import threading
import time

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
except Exception:
    pass

# 2P"跟随"时是否也转发右摇杆。False = 只转发左摇杆（纯走路）。
MOVE_INCLUDE_RIGHT_STICK = False

# 2P"跟随"时是否也转发方向键。PoE2 里方向键多用于界面，默认关。
MOVE_INCLUDE_DPAD = False

MODE_ORDER = ["both", "follow", "p1", "p2", "vision"]
MODE_LABEL = {
    "both": "完全同步（1P=2P 全部操作）",
    "follow": "2P跟随（2P 只走路，不放技能）",
    "p1": "仅操作 1P（2P 静止）",
    "p2": "仅操作 2P（1P 静止）",
    "vision": "视觉跟随（2P 看小地图自动追 1P）",
}
MODE_KEYS = {
    "both": "F2",
    "follow": "F3",
    "p1": "F4",
    "p2": "F5",
    "vision": "F6",
}

# 键码 → 模式。用 Ctrl+Alt+数字 而不是 F 键：
#   F8 是 PoE2 自带的截图键，F12 是 Steam 截图，F5 常被浏览器/工具占用。
#   组合键在游戏、系统、录屏工具里几乎都不会被抢。
VK_TO_MODE = {113: "both", 114: "follow", 115: "p1", 116: "p2", 117: "vision"}
# Ctrl+Alt+0 = 干净退出（比 Ctrl+C 好：不会弹 "Terminate batch job?" 提示）
VK_QUIT = 48

# 每个模式下 (P1 通道, P2 通道)
#   full = 摇杆+扳机+全部按键
#   move = 只摇杆
#   none = 完全静止
#   vision = 由小地图视觉驱动摇杆（只走，不按键）
ROUTING = {
    "both": ("full", "full"),
    "follow": ("full", "move"),
    "p1": ("full", "none"),
    "p2": ("none", "full"),
    "vision": ("full", "vision"),
}

# 视觉跟随的刷新频率（秒）。截图+识别约 2~4ms，20Hz 足够。
VISION_INTERVAL = 0.05



# --------------------------------------------------------------------------- #
# XInput
# --------------------------------------------------------------------------- #
class XINPUT_GAMEPAD(ctypes.Structure):
    _fields_ = [
        ("wButtons", wt.WORD),
        ("bLeftTrigger", wt.BYTE),
        ("bRightTrigger", wt.BYTE),
        ("sThumbLX", ctypes.c_short),
        ("sThumbLY", ctypes.c_short),
        ("sThumbRX", ctypes.c_short),
        ("sThumbRY", ctypes.c_short),
    ]


class XINPUT_STATE(ctypes.Structure):
    _fields_ = [("dwPacketNumber", wt.DWORD), ("Gamepad", XINPUT_GAMEPAD)]


ERROR_DEVICE_NOT_CONNECTED = 1167

BUTTONS = [
    (0x1000, "A"), (0x2000, "B"), (0x4000, "X"), (0x8000, "Y"),
    (0x0100, "LB"), (0x0200, "RB"),
    (0x0020, "BACK"), (0x0010, "START"),
    (0x0040, "LS"), (0x0080, "RS"),
    (0x0001, "上"), (0x0002, "下"), (0x0004, "左"), (0x0008, "右"),
]

DPAD_MASK = 0x0001 | 0x0002 | 0x0004 | 0x0008


def load_xinput():
    for dll in ("xinput1_4.dll", "xinput1_3.dll", "xinput9_1_0.dll"):
        try:
            return dll, ctypes.WinDLL(dll)
        except OSError:
            continue
    raise RuntimeError("未能加载 xinput DLL")


def connected_slots(xi):
    st = XINPUT_STATE()
    return [i for i in range(4) if xi.XInputGetState(i, ctypes.byref(st)) == 0]


def find_gamepad(xi):
    for i in range(4):
        st = XINPUT_STATE()
        if xi.XInputGetState(i, ctypes.byref(st)) == 0:
            return i
    return None


def read_state(xi, slot):
    st = XINPUT_STATE()
    if xi.XInputGetState(slot, ctypes.byref(st)) != 0:
        return None
    return st.Gamepad


def describe(g):
    pressed = [name for bit, name in BUTTONS if g.wButtons & bit]
    f = lambda v: round(v / 327.68)
    return "按键[%-24s] 左(%4d,%4d) 右(%4d,%4d) LT=%3d RT=%3d" % (
        ",".join(pressed) if pressed else "-",
        f(g.sThumbLX), f(g.sThumbLY), f(g.sThumbRX), f(g.sThumbRY),
        g.bLeftTrigger, g.bRightTrigger)


# --------------------------------------------------------------------------- #
# 虚拟手柄接收端
# --------------------------------------------------------------------------- #
def build_button_map(vg):
    B = vg.XUSB_BUTTON
    return {
        0x0001: B.XUSB_GAMEPAD_DPAD_UP, 0x0002: B.XUSB_GAMEPAD_DPAD_DOWN,
        0x0004: B.XUSB_GAMEPAD_DPAD_LEFT, 0x0008: B.XUSB_GAMEPAD_DPAD_RIGHT,
        0x0010: B.XUSB_GAMEPAD_START, 0x0020: B.XUSB_GAMEPAD_BACK,
        0x0040: B.XUSB_GAMEPAD_LEFT_THUMB, 0x0080: B.XUSB_GAMEPAD_RIGHT_THUMB,
        0x0100: B.XUSB_GAMEPAD_LEFT_SHOULDER, 0x0200: B.XUSB_GAMEPAD_RIGHT_SHOULDER,
        0x1000: B.XUSB_GAMEPAD_A, 0x2000: B.XUSB_GAMEPAD_B,
        0x4000: B.XUSB_GAMEPAD_X, 0x8000: B.XUSB_GAMEPAD_Y,
    }


class PadSink:
    """一个虚拟手柄的写入端，按通道（full/move/none）过滤输入。"""

    def __init__(self, pad, btnmap, name):
        self.pad = pad
        self.btnmap = btnmap
        self.name = name
        self.prev_buttons = 0
        self.channel = None
        self.frames = 0
        self.last_sig = None

    def _neutral(self):
        """完全归零。"""
        try:
            self.pad.reset()
            self.pad.update()
        except Exception:
            pass
        self.prev_buttons = 0
        self.last_sig = None

    def apply(self, g, channel):
        if channel == "vision":
            # 视觉通道由外部直接写摇杆，这里不处理
            return
        if channel != self.channel:
            # 模式切换瞬间先归零，避免残留按键/摇杆
            self._neutral()
            self.channel = channel
            if channel == "none":
                return

        if channel == "none":
            return

        # 先算出「本帧真正要发出去的状态」，再做变化检测
        if channel == "move":
            sr = ((g.sThumbRX, g.sThumbRY) if MOVE_INCLUDE_RIGHT_STICK else (0, 0))
            lt = rt = 0
            allowed = DPAD_MASK if MOVE_INCLUDE_DPAD else 0
            target = g.wButtons & allowed
        else:  # full
            sr = (g.sThumbRX, g.sThumbRY)
            lt, rt = g.bLeftTrigger, g.bRightTrigger
            target = g.wButtons

        # ⚠ 状态没变就跳过 write —— 静置时能省掉 100% 的 ViGEm 调用
        sig = (g.sThumbLX, g.sThumbLY, sr[0], sr[1], lt, rt, target)
        if sig == self.last_sig:
            return
        self.last_sig = sig

        self.pad.left_joystick(x_value=g.sThumbLX, y_value=g.sThumbLY)
        self.pad.right_joystick(x_value=sr[0], y_value=sr[1])
        self.pad.left_trigger(value=lt)
        self.pad.right_trigger(value=rt)

        changed = target ^ self.prev_buttons
        for bit, vgbtn in self.btnmap.items():
            if changed & bit:
                if target & bit:
                    self.pad.press_button(button=vgbtn)
                else:
                    self.pad.release_button(button=vgbtn)
        self.pad.update()
        self.prev_buttons = target
        self.frames += 1

    def apply_stick_only(self, sx, sy):
        """只写摇杆，松开所有按键/扳机。用于视觉跟随通道。"""
        if self.channel != "vision":
            self._neutral()
            self.channel = "vision"
        sig = (int(sx), int(sy))
        if sig == self.last_sig:
            return
        self.last_sig = sig
        self.pad.left_joystick(x_value=int(sx), y_value=int(sy))
        self.pad.right_joystick(x_value=0, y_value=0)
        self.pad.left_trigger(value=0)
        self.pad.right_trigger(value=0)
        if self.prev_buttons:
            for bit, vgbtn in self.btnmap.items():
                if self.prev_buttons & bit:
                    self.pad.release_button(button=vgbtn)
            self.prev_buttons = 0
        self.pad.update()
        self.frames += 1


# --------------------------------------------------------------------------- #
# 模式管理
# --------------------------------------------------------------------------- #
class ModeState:
    def __init__(self, mode, allow_p2, allow_vision=True, allowed_modes=None):
        self.mode = mode
        self.allow_p2 = allow_p2
        self.allow_vision = allow_vision
        self.allowed_modes = allowed_modes  # None = 全部允许
        self.lock = threading.Lock()
        self.dirty = True
        self._quit = False

    def request_quit(self):
        with self.lock:
            self._quit = True

    def quit_requested(self):
        with self.lock:
            return self._quit

    def set(self, mode):
        if self.allowed_modes is not None and mode not in self.allowed_modes:
            print("\n⚠ 交换布局下只有这两个模式有意义：")
            print("  Ctrl+Alt+1  两个一起动    Ctrl+Alt+4  只动 2P")
            return
        if mode == "p2" and not self.allow_p2:
            print("\n⚠ 「仅操作2P」已取消：物理手柄对游戏可见，1P 无法被拦截。")
            print("  可用模式：Ctrl+Alt+1 同步 / +2 跟随 / +3 仅1P / +5 视觉跟随")
            return
        if mode == "vision" and not self.allow_vision:
            print("\n⚠ 视觉跟随不可用：缺少 mss / numpy / minimap_follow。")
            print("  pip install mss numpy pillow")
            return
        with self.lock:
            if self.mode != mode:
                self.mode = mode
                self.dirty = True
                print("\n→ 切换到：%s" % MODE_LABEL[mode])

    def get(self):
        with self.lock:
            return self.mode


def start_hotkeys(state):
    try:
        from pynput import keyboard
    except ImportError:
        print("⚠ 未安装 pynput，热键不可用（pip install pynput）")
        return None

    # F2~F6 直接切换模式（不用组合键）；Ctrl+Alt+0 退出
    #
    # ⚠ 注意：pynput 把 F 键给的是 Key.f2 这种枚举成员，
    #   它【没有】.vk 属性（.vk 在 .value.vk 里）。
    #   所以必须用 Key 对象直接查表，不能靠 getattr(key, "vk")。
    KEYMAP = {
        keyboard.Key.f2: "both",
        keyboard.Key.f3: "follow",
        keyboard.Key.f4: "p1",
        keyboard.Key.f5: "p2",
        keyboard.Key.f6: "vision",
    }
    pressed = set()

    def _vk_of(key):
        vk = getattr(key, "vk", None)
        if vk is None:
            vk = getattr(getattr(key, "value", None), "vk", None)
        return vk

    def on_press(key):
        pressed.add(key)

        # 模式切换：F2~F6（按 Key 对象匹配）
        mode = KEYMAP.get(key)
        if mode:
            state.set(mode)
            return

        # 兜底：万一是带 vk 的 KeyCode，也认
        vk = _vk_of(key)
        if vk is not None and vk != VK_QUIT:
            mode = VK_TO_MODE.get(vk)
            if mode:
                state.set(mode)
                return

        # 退出：Ctrl+Alt+0
        if vk == VK_QUIT:
            ctrl = (keyboard.Key.ctrl_l in pressed) or (keyboard.Key.ctrl_r in pressed)
            alt = (keyboard.Key.alt_l in pressed) or (keyboard.Key.alt_r in pressed)
            if ctrl and alt:
                print("\n→ 收到退出指令（Ctrl+Alt+0），正在清理…")
                state.request_quit()

    def on_release(key):
        pressed.discard(key)

    listener = keyboard.Listener(on_press=on_press, on_release=on_release)
    listener.daemon = True
    listener.start()
    return listener


# --------------------------------------------------------------------------- #
# 模式
# --------------------------------------------------------------------------- #
def kill_stale_instances():
    """启动前清掉旧的 poe2_dual_pad 进程。

    为什么需要：脚本被强杀（关窗口/任务管理器）时，python 子进程可能存活，
    虚拟手柄就一直挂在 XInput 里。下次再启动就会变成 2 个、3 个手柄，
    游戏会认错玩家。这里主动清理，保证每次启动都是干净状态。
    """
    import subprocess
    me = os.getpid()
    ps = (
        "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" -ErrorAction SilentlyContinue | "
        "Where-Object { $_.CommandLine -like '*poe2_dual_pad.py*' -and $_.ProcessId -ne %d } | "
        "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
        % me
    )
    try:
        subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       timeout=20)
        return True
    except Exception:
        return False


def foreground_process_name():
    """返回当前前台窗口的进程名（小写，不含 .exe 也可）。

    用途：游戏不在前台时不要往虚拟手柄写任何东西，否则你切出去之后
    2P 还在被推着走（表现为"抢控制"）。
    """
    try:
        import ctypes
        user32 = ctypes.WinDLL("user32.dll")
        kernel32 = ctypes.WinDLL("kernel32.dll")
        psapi = ctypes.WinDLL("psapi.dll")
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return ""
        pid = ctypes.wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not pid.value:
            return ""
        # PROCESS_QUERY_INFORMATION | PROCESS_VM_READ
        h = kernel32.OpenProcess(0x0410, False, pid.value)
        if not h:
            return ""
        buf = ctypes.create_unicode_buffer(512)
        psapi.GetModuleBaseNameW(h, None, buf, 512)
        kernel32.CloseHandle(h)
        return buf.value.lower()
    except Exception:
        return ""


HIDHIDE_CLI_PATHS = [
    r"F:\Program Files\Nefarius Software Solutions\HidHide\x64\HidHideCLI.exe",
    r"C:\Program Files\Nefarius Software Solutions\HidHide\x64\HidHideCLI.exe",
    r"C:\Program Files\Nefarius Software Solutions\HidHide\HidHideCLI.exe",
    r"D:\Program Files\Nefarius Software Solutions\HidHide\x64\HidHideCLI.exe",
]


def poe2_running(exe_name="PathOfExile.exe"):
    """检测游戏是否已经在运行。

    ⚠ 为什么重要：HidHide 的隐藏只对【新打开的】设备句柄生效。
      如果游戏在隐藏开启前就启动了，它仍持有物理手柄的句柄，
      「只操作 1P / 只操作 2P」都会失效 —— 必须重启游戏。
    """
    import subprocess
    try:
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq " + exe_name, "/NH"],
                             capture_output=True, text=True, timeout=10,
                             errors="ignore").stdout
        return exe_name.lower() in (out or "").lower()
    except Exception:
        return False


def ensure_hidhide_cloak():
    r"""确保 HidHide 处于「隐藏生效」状态。

    HidHideCLI.exe 不需要管理员权限，所以脚本可以自己保证这一点，
    用户不用每次手动打开 HidHide 配置客户端。

    ⚠ 如果 HidHide 配置客户端(GUI)开着，它会独占 \\.\HidHide 驱动，
       CLI 会报「拒绝访问」。这种情况下返回 False，但不影响其它功能。
    """
    return set_hidhide_cloak(True)


def set_hidhide_cloak(on=True):
    """开关 HidHide 隐藏。on=False 时其它游戏就能重新看到手柄。

    ⚠ HidHide 的隐藏是【全局】的：开启后除了白名单应用，所有程序都看不到被隐藏的手柄。
      所以本工具退出时必须关掉它，否则你玩别的游戏会找不到手柄。
    """
    import subprocess
    flag = "--cloak-on" if on else "--cloak-off"
    for p in HIDHIDE_CLI_PATHS:
        if not os.path.isfile(p):
            continue
        try:
            r = subprocess.run([p, flag], timeout=10,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return r.returncode == 0
        except Exception:
            return False
    return False


def mode_detect(xi):
    name, _ = load_xinput()
    print("XInput DLL: %s\n" % name)
    slots = connected_slots(xi)
    for i in range(4):
        print("槽位 %d: %s" % (i, "已连接" if i in slots else "空"))
    print()
    if not slots:
        print("✗ 没有手柄。检查连接/驱动。")
        return 1
    print("✓ 已连接槽位: %s" % slots)
    return 0


def mode_dry_run(xi):
    slot = find_gamepad(xi)
    if slot is None:
        print("✗ 没有检测到手柄。")
        return 1
    print("读取槽位 %d（Ctrl+C 退出）\n" % slot)
    try:
        while True:
            g = read_state(xi, slot)
            if g is None:
                print("手柄断开。")
                return 1
            sys.stdout.write("\r" + describe(g) + "  ")
            sys.stdout.flush()
            time.sleep(0.05)
    except KeyboardInterrupt:
        print("\n已退出。")
        return 0


def mode_mirror(xi, n_pads, start_mode="both", log_path=None, focus_exe="pathofexile",
                explicit_slot=None, swap=False, poll_interval=0.004):
    try:
        import vgamepad as vg
    except ImportError:
        print("✗ 缺少 vgamepad：pip install vgamepad")
        return 1

    before = connected_slots(xi)
    waiting = False
    virtual_is_p1 = bool(swap)

    if swap:
        # ---- 交换布局 ----
        # 虚拟手柄当 1P（脚本可控），物理手柄当 2P（你直接操作）。
        # 好处：「只操作 2P」变成免费 —— 把虚拟 1P 输出零即可。
        # 前提：启动时物理手柄必须断开，否则虚拟手柄抢不到 1P 的位置。
        n_pads = 1
        if before:
            print("⚠ 交换布局要求启动时【物理手柄已断开】，但现在检测到槽位 %s。" % before)
            print("  请先长按西瓜键关掉手柄，再重新运行本脚本。")
            print("  （否则虚拟手柄抢不到 1P 的位置，交换会失败）")
            return 1
        waiting = True
        print("=" * 64)
        print(" 交换布局：虚拟手柄 = 1P（脚本控制） / 物理手柄 = 2P（你控制）")
        print("=" * 64)
        print("✓ 启动时没有手柄连接，虚拟手柄将抢占 1P 的位置。")
    elif n_pads == 1:
        if not before:
            print("✗ 没有物理手柄。先唤醒手柄，或用 --dry-run 确认能读到。")
            return 1
        phys_slot = explicit_slot if explicit_slot is not None else before[0]
        if phys_slot not in before:
            print("✗ 槽位 %d 当前没有设备。已连接: %s" % (phys_slot, before))
            return 1
        print("布局：物理手柄(槽位 %d) = 1P   /   虚拟手柄 = 2P" % phys_slot)
        if len(before) > 1:
            print("⚠ 启动前已存在多个手柄 %s，只用槽位 %d" % (before, phys_slot))
            print("  这通常是上次强杀留下的虚拟手柄。若游戏里认错玩家，")
            print("  请结束所有 python.exe 后重试，或重启 ViGEmBus 服务。")
    else:
        # 双虚拟手柄布局：两个虚拟手柄抢最低的两个槽位，物理手柄被挤到后面。
        # 若 --slot 指定的槽位当前还没有设备，就先建虚拟手柄再等它出现。
        if explicit_slot is not None and explicit_slot not in before:
            waiting = True
            phys_slot = explicit_slot
            print("布局（等待式）：先创建 2 个虚拟手柄占住槽位 0/1，")
            print("               物理手柄预期落到槽位 %d，脚本会等它出现。" % phys_slot)
        else:
            phys_slot = explicit_slot if explicit_slot is not None else (
                before[0] if before else None)
            if phys_slot is None:
                print("✗ 没有物理手柄，也没指定 --slot。")
                return 1
            print("布局：虚拟A = 1P / 虚拟B = 2P （物理在槽位 %d）" % phys_slot)
            print("⚠ 若游戏里仍能看到物理手柄，1P 会被双重输入。")

    # 双虚拟手柄布局需要物理手柄对游戏隐藏 —— 自动确保 HidHide 开着
    if n_pads == 2:
        if ensure_hidhide_cloak():
            print("✓ HidHide 隐藏已确保开启（不用手动开 GUI）")
        else:
            print("⚠ 无法自动开启 HidHide（GUI 可能开着，或未安装）。")
            print("  请关闭 HidHide 配置客户端，或在它里面确认 Enable device hiding 已打开。")
        if poe2_running():
            print()
            print("╔══════════════════════════════════════════════════════════════╗")
            print("║  ⚠  游戏已经在运行，隐藏对它是无效的！                      ║")
            print("╠══════════════════════════════════════════════════════════════╣")
            print("║  HidHide 只对【新打开】的设备句柄生效。                     ║")
            print("║  游戏在你点启动之前就开着的话，它仍抓得到物理手柄，         ║")
            print("║  『只操作 1P』『只操作 2P』都会失效，角色行为也会错乱。     ║")
            print("║                                                              ║")
            print("║  → 请现在【完全退出游戏】再重新启动，然后才测模式。         ║")
            print("╚══════════════════════════════════════════════════════════════╝")
            print()

    btnmap = build_button_map(vg)
    try:
        vpads = [vg.VX360Gamepad() for _ in range(n_pads)]
    except Exception as e:
        print("✗ 创建虚拟手柄失败：%s" % e)
        print("  检查 ViGEmBus：Get-Service ViGEmBus")
        return 2

    time.sleep(0.8)
    after = connected_slots(xi)
    print("✓ 虚拟手柄已创建，XInput 现有槽位: %s（共 %d 个）" % (after, len(after)))

    # 等待式布局：虚拟手柄已占好位置，现在等物理手柄落到指定槽位
    if swap:
        vset = set(connected_slots(xi))
        print()
        print("👉 现在打开物理手柄 —— 它会加入当 2P（最多等 90 秒）")
        deadline = time.time() + 90
        while time.time() < deadline:
            now_s = connected_slots(xi)
            extra = [s for s in now_s if s not in vset]
            if extra:
                phys_slot = extra[0]
                break
            time.sleep(1)
        else:
            print("✗ 等待超时：没检测到物理手柄。请确认手柄已开机/配对。")
            print("  当前槽位: %s" % connected_slots(xi))
            return 3
        print("✓ 物理手柄已出现在槽位 %d" % phys_slot)
        print("  虚拟手柄(1P) 在槽位 %s    物理手柄(2P) 在槽位 %d"
              % (sorted(vset), phys_slot))
        print()
        print("游戏里这样操作：")
        print("  · 用虚拟手柄选角色、进图 —— 它成为 1P")
        print("  · 用物理手柄按键加入 —— 它成为 2P")
        print("  · 之后 Ctrl+Alt+1 两个一起动，Ctrl+Alt+4 只动 2P")
    elif waiting:
        print()
        print("👉 现在请打开 / 唤醒物理手柄 —— 它会落到槽位 %d（最多等 90 秒）"
              % phys_slot)
        deadline = time.time() + 90
        while time.time() < deadline:
            if phys_slot in connected_slots(xi):
                break
            time.sleep(1)
        else:
            print("✗ 等待超时：槽位 %d 一直没有设备。" % phys_slot)
            print("  当前槽位: %s   请检查手柄是否已开机/配对。" % connected_slots(xi))
            return 3
        now_slots = connected_slots(xi)
        vslots = [s for s in now_slots if s != phys_slot]
        print("✓ 物理手柄已出现在槽位 %d" % phys_slot)
        print("  最终布局：虚拟手柄在槽位 %s（游戏看到的就是这两个）" % vslots)
        print("           物理手柄在槽位 %d（若游戏只读 0/1，它就看不到）" % phys_slot)

    allow_p2 = (n_pads == 2) or swap
    state = ModeState(start_mode, allow_p2,
                      allowed_modes=(["both", "p2"] if swap else None))
    sinks = []
    if n_pads == 1:
        sinks = [PadSink(vpads[0], btnmap, "2P")]
    else:
        sinks = [PadSink(vpads[0], btnmap, "1P"), PadSink(vpads[1], btnmap, "2P")]

    # ---- 视觉跟随组件（按需初始化，失败不影响其他模式）----
    vision = None
    try:
        import minimap_follow as MF
        import mss
        from PIL import Image as _Image
        import numpy as _np

        class VisionDriver:
            def __init__(self):
                self.sct = mss.MSS()
                mon = self.sct.monitors[1]
                self.w, self.h = mon["width"], mon["height"]
                # 只抓小地图那一块，比抓整屏快约 5 倍
                x0 = int(self.w * MF.REGION_X0)
                y0 = 0
                x1 = self.w
                y1 = int(self.h * MF.REGION_Y1)
                self.rect = {"left": x0, "top": y0,
                             "width": x1 - x0, "height": y1 - y0}
                # 抓到的帧本身就是区域，所以 locator 区域内偏移为 0
                self.locator = MF.MinimapLocator(
                    self.w, self.h, region=(0, 0, x1 - x0, y1 - y0))
                self.ctrl = MF.FollowController()
                self.stick = (0, 0)
                self.last = None
                self.last_t = 0.0
                self.misses = 0
                self.hits = 0
                self.cost_ms = 0.0
                self.log = None
                if log_path:
                    import csv
                    self.log = open(log_path, "w", newline="", encoding="utf-8")
                    self.csv = csv.writer(self.log)
                    self.csv.writerow(["t", "p1x", "p1y", "p2x", "p2y",
                                       "dx", "dy", "dist", "sx", "sy", "hit"])
                    self.t0 = time.time()

            def update(self):
                t0 = time.time()
                raw = self.sct.grab(self.rect)
                # 零拷贝：直接按 BGRA 读，再切出 RGB（比走 PIL 快 5~8 倍）
                hh, ww = raw.size[1], raw.size[0]
                buf = _np.frombuffer(raw.bgra, dtype=_np.uint8)
                frame = buf.reshape(hh, ww, 4)[:, :, 2::-1]
                loc = self.locator.locate(frame)
                v = self.locator.vector(loc)
                self.cost_ms = (time.time() - t0) * 1000.0
                if v is None:
                    self.misses += 1
                    if self.misses >= 3:
                        self.ctrl.reset()
                        self.stick = (0, 0)
                    if self.log:
                        self.csv.writerow([round(time.time() - self.t0, 3),
                                           "", "", "", "", "", "", "", 0, 0, 0])
                    return loc
                self.hits += 1
                self.misses = 0
                self.stick = self.ctrl.update(*v)
                self.last = loc
                if self.log:
                    dx, dy = v
                    self.csv.writerow([round(time.time() - self.t0, 3),
                                       round(loc["p1"][0], 1), round(loc["p1"][1], 1),
                                       round(loc["p2"][0], 1), round(loc["p2"][1], 1),
                                       round(dx, 1), round(dy, 1),
                                       round(_math.hypot(dx, dy), 1),
                                       self.stick[0], self.stick[1], 1])
                return loc

        vision = VisionDriver()
        print("✓ 视觉跟随已就绪（屏幕 %dx%d）" % (vision.w, vision.h))
    except Exception as e:
        print("⚠ 视觉跟随不可用：%s" % e)
        print("  缺少依赖时执行：pip install mss numpy pillow")

    if swap and state.mode not in ("both", "p2"):
        print("交换布局下启动模式改为「完全同步」。")
        state.mode = "both"
    state.allow_vision = vision is not None
    if start_mode == "vision" and vision is None:
        state.mode = "both"
        print("  启动模式回退为：完全同步")

    # ---- 视觉放独立线程：截图+识别约 14ms，不能拖慢 125Hz 的手柄写入 ----
    vthread = None
    if vision is not None:
        class VisionThread(threading.Thread):
            def __init__(self, drv, interval):
                super().__init__(daemon=True)
                self.drv = drv
                self.interval = interval
                self.stop_evt = threading.Event()
                self.stick = (0, 0)

            def run(self):
                drv = self.drv
                while not self.stop_evt.is_set():
                    t0 = time.time()
                    try:
                        drv.update()
                        self.stick = drv.stick
                    except Exception:
                        self.stick = (0, 0)
                    dt = self.interval - (time.time() - t0)
                    if dt > 0:
                        self.stop_evt.wait(dt)

            def stop(self):
                self.stop_evt.set()

        vthread = VisionThread(vision, VISION_INTERVAL)
        vthread.start()
        print("✓ 视觉线程已启动（%dHz）" % int(1 / VISION_INTERVAL))

    start_hotkeys(state)

    print()
    print("热键（游戏运行时也可用）：")
    for m in MODE_ORDER:
        mark = "" if (m != "p2" or allow_p2) else "   ← 当前布局不可用"
        print("  %s  %s%s" % (MODE_KEYS[m], MODE_LABEL[m], mark))
    print()
    print("当前模式：%s" % MODE_LABEL[state.mode])
    print("F2~F6 切换模式　　Ctrl+Alt+0 退出（推荐，会关闭 HidHide 并归零）")
    print()

    frames = 0
    last_print = 0.0
    last_focus_t = 0.0
    was_focused = True
    try:
        while True:
            g = read_state(xi, phys_slot)
            if g is None:
                print("\n物理手柄断开，清零退出。")
                break

            if state.quit_requested():
                print("\n退出中…")
                break

            mode = state.get()
            p1_ch, p2_ch = ROUTING[mode]
            now_f = time.time()

            # ---- 前台守卫：游戏不在前台 → 全部输出零 ----
            if now_f - last_focus_t >= 0.15:
                fg = foreground_process_name()
                focused = (focus_exe == "") or (focus_exe in fg) or (fg == "")
                last_focus_t = now_f
                if focused != was_focused:
                    was_focused = focused
                    if not focused:
                        print("\n[暂停] 游戏不在前台（当前: %s），虚拟手柄已归零" % (fg or "未知"))
                    else:
                        print("\n[恢复] 游戏回到前台")
            if not was_focused:
                for s in sinks:
                    s.apply_stick_only(0, 0)
                    s.apply(g, "none")
                time.sleep(poll_interval)
                continue

            if p2_ch == "vision":
                # 视觉通道只驱动 2P；1P 照常跟随物理手柄
                if n_pads == 1:
                    if vthread is None:
                        sinks[0].apply(g, "none")
                    else:
                        sinks[0].apply_stick_only(*vthread.stick)
                else:
                    sinks[0].apply(g, p1_ch)
                    if vthread is None:
                        sinks[1].apply(g, "none")
                    else:
                        sinks[1].apply_stick_only(*vthread.stick)
            elif n_pads == 1:
                # 普通布局：物理 = 1P（不可控），虚拟 = 2P
                # 交换布局：虚拟 = 1P（可控），物理 = 2P
                sinks[0].apply(g, p1_ch if virtual_is_p1 else p2_ch)
            else:
                sinks[0].apply(g, p1_ch)
                sinks[1].apply(g, p2_ch)

            frames += 1
            now = time.time()
            if now - last_print >= 0.5:
                if mode == "vision" and vthread is not None and vision.last:
                    loc = vision.last
                    line = ("[vision] 1P=(%4.0f,%4.0f) 2P=(%4.0f,%4.0f) 摇杆=(%+6d,%+6d) 命中%d/丢%d"
                            % (loc["p1"][0], loc["p1"][1], loc["p2"][0], loc["p2"][1],
                               vision.stick[0], vision.stick[1], vision.hits, vision.misses))
                else:
                    line = "[%s] %s" % (mode, describe(g))
                sys.stdout.write("\r" + line + "   ")
                sys.stdout.flush()
                last_print = now
            time.sleep(poll_interval)
    except KeyboardInterrupt:
        print("\n收到 Ctrl+C。")
    finally:
        if vthread is not None:
            vthread.stop()
        if vision is not None and getattr(vision, "log", None):
            try:
                vision.log.flush(); vision.log.close()
                print("视觉日志已保存")
            except Exception:
                pass
        for s in sinks:
            s._neutral()
        # ⚠ 记得关掉 HidHide 隐藏，否则其它游戏会看不到手柄
        if n_pads == 2:
            if set_hidhide_cloak(False):
                print("✓ 已关闭 HidHide 隐藏 —— 其它游戏现在能正常识别手柄")
            else:
                print("⚠ 关闭 HidHide 失败，其它游戏可能看不到手柄。")
                print("  请双击运行：恢复手柄.bat")
        print("已归零，共转发 %d 帧。" % frames)
    return 0


# --------------------------------------------------------------------------- #
def main():
    ap = argparse.ArgumentParser(description="PoE2 单手柄双开")
    ap.add_argument("--detect", action="store_true", help="只检测物理手柄")
    ap.add_argument("--dry-run", action="store_true", help="读手柄但不建虚拟手柄")
    ap.add_argument("--interval", type=float, default=0.004,
                    help="轮询间隔秒，默认 0.004（250Hz）。越小越跟手，CPU 略高")
    ap.add_argument("--swap", action="store_true",
                    help="交换布局：虚拟手柄当1P(脚本控)，物理手柄当2P(你控)。启动时需先断开手柄")
    ap.add_argument("--slot", type=int, choices=[0, 1, 2, 3], default=None,
                    help="手动指定物理手柄槽位；配合 --pads 2 时会先建虚拟手柄再等它出现")
    ap.add_argument("--pads", type=int, choices=[1, 2], default=1,
                    help="1=物理手柄对游戏可见时用(默认)；2=物理已隐藏时用")
    ap.add_argument("--focus-exe", default="pathofexile",
                    help="只有此前台进程运行时才输出手柄（默认 pathofexile，空字符串=不限制）")
    ap.add_argument("--log-vision", action="store_true",
                    help="把视觉跟随的每帧数据写成 CSV（诊断震荡用）")
    ap.add_argument("--no-cleanup", action="store_true",
                    help="启动时不清理旧的残留实例（默认会清理）")
    ap.add_argument("--mode", choices=["both", "follow", "p1", "vision"], default="both",
                    help="启动时的模式：both/follow/p1/vision(视觉跟随)")
    args = ap.parse_args()

    if not args.no_cleanup and not (args.detect or args.dry_run):
        kill_stale_instances()
        time.sleep(0.4)

    name, xi = load_xinput()

    if args.detect:
        return mode_detect(xi)
    if args.dry_run:
        return mode_dry_run(xi)
    log_path = None
    if args.log_vision:
        log_path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "vision_log_%s.csv" % time.strftime("%H%M%S"))
    return mode_mirror(xi, args.pads, args.mode, log_path, args.focus_exe, args.slot,
                       args.swap, args.interval)


if __name__ == "__main__":
    sys.exit(main())
