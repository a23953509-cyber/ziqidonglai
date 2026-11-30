# poe2-dual-pad

用一个手柄同时控制两个角色 —— 把物理手柄的输入镜像到虚拟手柄，让支持同屏双人的游戏以为有两个玩家。

**One controller, two characters.** Mirrors a physical gamepad onto a virtual one so a local co-op game thinks two players are connected. Built and tested with **Path of Exile 2** on Windows 11.

> 中文说明为主，末尾有 English summary。

---

## 它解决什么问题

支持同屏双人的游戏需要**两个手柄**才能开出两个玩家。如果你想一个人双开（带个小号跟跑），就得让系统"看见"两个手柄。

本工具不读游戏内存、不注入键鼠、不修改游戏文件 —— 它只是**创建一个系统级虚拟手柄设备**（通过 [ViGEmBus](https://github.com/nefarius/ViGEmBus)），然后把物理手柄的状态抄送过去。游戏无法分辨虚拟手柄和真手柄。

```
物理手柄 ──读一次──┬──→ 虚拟手柄 ──→ 游戏（玩家 2）
                  └──→ 游戏（玩家 1，游戏直接读物理手柄）
```

## 功能

| 热键 | 模式 | 玩家 1 | 玩家 2 |
|---|---|---|---|
| **Ctrl+Alt+1** | 完全同步 | 全部操作 | 全部操作 |
| **Ctrl+Alt+2** | 2P 跟随 | 全部操作 | 只转发左摇杆（跟着走，不放技能、不喝药） |
| **Ctrl+Alt+3** | 仅操作 1P | 全部操作 | 完全静止 |
| **Ctrl+Alt+4** | 仅操作 2P | 完全静止 | 全部操作（**需要交换布局**，见下） |
| **Ctrl+Alt+5** | 视觉跟随 | 全部操作 | **读小地图自动追 1P** |

> 用组合键而不是 F 键：F8 是《流放之路 2》自带的截图键，F12 是 Steam 截图，F5 常被浏览器占用。

**视觉跟随**：周期性截取右上角小地图，按颜色找出两个玩家光标，算出「2P → 1P」的方向向量，转成左摇杆输出。实测 20 Hz 刷新、单帧 ~14 ms、端到端延迟约 60 ms。

两条安全设计：

- **只找到一个光标 → 不输出**（宁可不走，也不瞎跑）
- **游戏不在前台 → 全部归零**（切出去之后角色不会继续跑）

## 交换布局：单独操作 2P

物理手柄永远绑定一个玩家，所以「只操作另一个」原则上做不到 —— 除非**把两个玩家的身份对调**：

```
常规布局    虚拟手柄 = 2P（脚本控）    物理手柄 = 1P（你控，拦不住）
交换布局    虚拟手柄 = 1P（脚本控）    物理手柄 = 2P（你控）
```

交换之后，「只操作 2P」变成「把虚拟 1P 输出零」，不需要任何隐藏驱动。

### 步骤

```
1. 先把物理手柄关掉（长按 Xbox 键）
2. python poe2_dual_pad.py --swap
   → 虚拟手柄抢下 1P 的位置
   → 提示后再打开物理手柄，它成为 2P
3. 【重启游戏】 ← 关键：PoE2 只在会话开始时分配 1P/2P
4. 之后 Ctrl+Alt+4 就只动 2P（移动 / 换装备 / 点天赋都行）
```

**不重启游戏的话，1P/2P 身份不会重新分配，测出来的结果是错的。**

### 代价

交换布局下 `Ctrl+Alt+2`（2P 跟随）和 `Ctrl+Alt+3`（仅操作 1P）不再可用 —— 物理手柄那一侧永远拦不住。两种布局按需二选一：

| 你更需要 | 用哪种布局 |
|---|---|
| 2P 跟着跑但不乱放技能 / 偶尔冻结 2P | 常规布局（默认） |
| 单独操作 2P（移动、换装备、点天赋） | 交换布局（`--swap`） |
## 全功能布局：HidHide + 两个虚拟手柄

交换布局能用「只操作 2P」，但失去了「只操作 1P」。想要**两个方向随时切换**，就得让游戏完全看不到物理手柄 —— 这样两个虚拟手柄都归脚本控制。

需要额外安装 [HidHide](https://github.com/nefarius/HidHide/releases)（同样是 Nefarius 出品，HID 过滤驱动）。

```
物理手柄 ──HidHide 隐藏──→ 游戏看不到
         └─白名单放行──→ 脚本仍能读

虚拟手柄 A = 1P   虚拟手柄 B = 2P
→ 两个都在脚本手里，五个模式随便切
```

### 配置（一次性）

1. 安装 HidHide，重启
2. **Devices** 页：只勾物理手柄（**不要勾虚拟手柄**）
   - `HID compliant game controller`（带 `VID_045E&PID_0B13`）← 勾这个
   - 显示 `Virtual Gamepad Emulation Bus` 的都是虚拟的，别勾
3. **Applications** 页：加上运行本工具的 `python.exe` 完整路径
4. 打开 `Enable device hiding`
5. **关掉 HidHide 配置客户端**（它会独占驱动，导致脚本的自动检查失败）

配置持久化在驱动里，重启后自动生效，**不需要每次手动打开 GUI**。

### 运行

```bash
python poe2_dual_pad.py --pads 2
```

脚本启动时会自动调用 `HidHideCLI --cloak-on`，退出时会自动 `--cloak-off`（CLI 不需要管理员权限）。看到这行就说明准备好了：

```
✓ HidHide 隐藏已确保开启（不用手动开 GUI）
✓ 虚拟手柄已创建，XInput 现有槽位: [0, 1, 2]（共 3 个）
```

### ⚠️ 隐藏是全局的

HidHide 的隐藏对**所有程序**生效（白名单除外）。所以：

- 本工具运行期间 → 其它游戏看不到手柄（这是预期的）
- 本工具退出时 → **自动关闭隐藏**，别的游戏恢复正常
- 万一被强杀 → 运行 `HidHideCLI --cloak-off` 手动恢复

按 **Ctrl+Alt+0** 干净退出（会关隐藏 + 手柄归零），比 Ctrl+C 更好，不会弹 `Terminate batch job?` 提示。

### 三种布局对比

| | 常规布局 | 交换布局 `--swap` | HidHide 布局 `--pads 2` |
|---|---|---|---|
| 需要额外驱动 | 否 | 否 | **HidHide** |
| 只操作 1P | ✅ | ❌ | ✅ |
| 只操作 2P | ❌ | ✅ | ✅ |
| 2P 跟随 | ✅ | ❌ | ✅ |
| 视觉跟随 | ✅ | 反向可用 | ✅ |
| 切换模式要重开游戏 | 否 | **是**（改布局时） | 否 |
| 延迟 | 最低 | 中 | 中（多一层过滤） |

HidHide 布局功能最全，代价是多一个内核驱动、多 1~5ms 延迟。
## 环境要求

| 组件 | 说明 |
|---|---|
| Windows 10/11 | 开发与测试环境：Windows 11 26300 |
| Python 3.10+ | 需要 tkinter 之外的常规包即可 |
| **ViGEmBus 驱动** | 必须安装，虚拟手柄靠它。从 [releases](https://github.com/nefarius/ViGEmBus/releases) 下载，**需要管理员权限安装并重启** |
| 手柄 | 任何 XInput 设备（Xbox 360 / Xbox One / Series / 兼容第三方） |

## 安装

```bash
# 1) 装 ViGEmBus 驱动（管理员运行安装包，然后重启）
#    https://github.com/nefarius/ViGEmBus/releases

# 2) 装 Python 依赖
pip install vgamepad mss numpy scipy pynput pillow
```

`scipy` 用于连通域标记。没装也能跑（会退化成纯 Python 的洪水填充，慢一些）。

## 使用

```
双击 start_windows.bat
```

或者手动：

```bash
python -u poe2_dual_pad.py                # 默认：完全同步模式
python -u poe2_dual_pad.py --mode vision  # 直接视觉跟随
python -u poe2_dual_pad.py --dry-run      # 只看手柄输入，不建虚拟手柄
python -u poe2_dual_pad.py --detect       # 只检测手柄有没有连上
python -u poe2_dual_pad.py --log-vision   # 记录视觉跟随每帧数据到 CSV
```

### ⚠️ 启动顺序很重要

```
1. 启动本工具（默认 F5 完全同步）
2. 在游戏里按 A，让玩家 2 加入      ← 视觉跟随模式不按任何键，加不进来
3. 按 F9 切到视觉跟随
```

如果一启动就是 `--mode vision`，玩家 2 会卡在「按下 A 加入」进不来。

### 参数

| 参数 | 说明 |
|---|---|
| `--mode {both,follow,p1,vision}` | 启动时的模式，默认 `both` |
| `--pads {1,2}` | 建几个虚拟手柄。物理手柄对游戏可见时用 1（默认）；物理手柄已隐藏时用 2 |
| `--slot {0..3}` | 手动指定物理手柄的 XInput 槽位（防自镜像死循环） |
| `--focus-exe NAME` | 只有此前台进程运行时才输出手柄，默认 `pathofexile`，传空字符串关闭 |
| `--log-vision` | 视觉跟随的每帧数据写成 CSV，调参和排查用 |
| `--no-cleanup` | 启动时不清理旧的残留实例 |

## 小地图识别怎么工作

```
① 抓图      mss 只抓小地图那块矩形（约 512×432）      ~6.5 ms
② 转 RGB    np.frombuffer(bgra).reshape[:,:,2::-1]     0.3 ms   零拷贝
③ 颜色阈值  纯通道比较，一次算出橙 + 蓝两个掩码           2.2 ms
④ 连通域    「橙∪蓝」合并做一次标记，再按平均色分类       5.3 ms
⑤ 求向量    dx,dy → 归一化 → 摇杆                      0.1 ms
─────────────────────────────────────────────
                                          单帧 ≈ 13.7 ms
```

**没有用模板匹配、机器学习或 OCR。** 游戏 UI 画的光标颜色是固定的，所以纯颜色阈值就够 —— 但前提是**先从截图里量准 RGB**，不能猜。

默认值是 PoE2 在 2560×1440 下的实测结果：

```python
P1_COLOR = (185, 75, 24)    # 橙，玩家 1
P2_COLOR = (  1, 60, 145)   # 蓝，玩家 2
```

**换游戏或换分辨率必须重新量。** 详细方法见 [docs/IMPLEMENTATION.md](docs/IMPLEMENTATION.md) 第 4 节。

离线验证识别是否准确：

```bash
python minimap_follow.py 你的截图.png
```

## 踩过的坑（都已处理，写下来方便别人）

| 现象 | 根因 | 处理 |
|---|---|---|
| 按键疯狂抖动、松手还在动 | 脚本扫「第一个连上的手柄」时读到了自己创建的虚拟手柄，形成自镜像死循环 | 在创建虚拟手柄**之前**锁定物理槽位；支持 `--slot` |
| 刚创建虚拟手柄就检测，报「没有新设备」 | ViGEm 创建设备后需要时间才进 XInput 枚举 | 创建后 `sleep(0.8)` 再枚举 |
| 强杀脚本后下次变 3 个手柄、游戏认错玩家 | 强杀只杀外层进程，Python 子进程存活，虚拟手柄一直挂着 | 启动时自动清理旧实例 |
| 2P 乱跑 / 方向乱指 | 颜色阈值太松，抓到了小地图上的其它橙色元素（火把、图标、红色敌人点） | 收紧 B 通道（`B<55`）+ 限制块大小 + **跳变门限**（70 px/帧） |
| 2P 抽搐、来回抖 | 比例控制增益过高 + 60 ms 延迟 → 极限环震荡 | 滞回（14 px 进 / 7 px 出）+ 力度上限 0.85 + 加速度限幅 |
| 切出游戏后角色还在动 | 没有前台检测 | 前台不是目标进程时，所有虚拟手柄输出零 |
| 看不到实时输出 | stdout 缓冲 | 启动加 `-u`，脚本内也设 `line_buffering=True` |

## 已知限制

- **障碍物**：视觉跟随是直线朝 1P 走，撞墙后要等 1P 走开、方向变了才会自己绕。开阔地没问题。
- **2P 跑出小地图视野**：检测不到 → 停止输出（不打方向乱跑，但会卡在原地）。
- **小地图刷新率**：如果游戏的小地图本身刷新得慢，那就是瓶颈，提采样率也没用。
- **只支持 XInput 手柄**。DS4/DualSense 需要先用 DS4Windows 之类转成 XInput，或用 HidHide 方案。

## 免责声明

- 本工具**不读游戏内存、不注入键鼠、不修改游戏文件**，只创建一个虚拟 HID 设备。
- 但**任何自动化或多开行为都可能违反游戏的服务条款**。使用前请自行确认你玩的游戏是否允许。
- 作者不对因使用本工具导致的账号处罚、数据丢失或其它后果负责。

## 致谢

- [ViGEmBus](https://github.com/nefarius/ViGEmBus) by Nefarius Software Solutions —— 虚拟手柄驱动
- [vgamepad](https://github.com/yannbouteiller/vgamepad) —— ViGEmBus 的 Python 绑定
- [mss](https://github.com/BoboTiG/python-mss) —— 快速屏幕抓取

## License

MIT —— 见 [LICENSE](LICENSE)

---

## English summary

A Windows tool that mirrors one physical XInput gamepad onto a virtual one (via ViGEmBus) so a local co-op game sees two players. Built for Path of Exile 2.

**Features:** five modes (full sync / follow / player-1 only / player-2 only / vision-follow), hot-switchable at runtime with `Ctrl+Alt+1`–`Ctrl+Alt+5`. Vision-follow locates both players on the minimap by colour, computes the direction vector, and drives the virtual stick — about 60 ms end-to-end latency.

**Requires:** Windows 10/11, Python 3.10+, the ViGEmBus driver (admin install + reboot), `pip install vgamepad mss numpy scipy pynput pillow`.

**Safety:** no memory reading, no input injection, no game modification. Outputs zero when the game is not focused, and refuses to steer when only one cursor is found.

**Disclaimer:** automation and multiboxing may violate a game's Terms of Service — check before use.
