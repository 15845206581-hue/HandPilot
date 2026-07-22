# HandPilot 2.0

把桌面上的手变成鼠标。HandPilot 2.0 是一款面向 Windows 的本地手势控制软件：普通摄像头从斜上方观察手掌，即可完成光标移动、点击、双击、右键、滚轮和桌面切换。

> A privacy-first, camera-based hand mouse for Windows with palm-stabilized cursor control, gesture actions, and a live command HUD.

![HandPilot 2.0 Motion Deck 主界面](docs/handpilot-v2.0.png)

![HandPilot 2.0 指令悬浮窗](docs/handpilot-v2.0-hud.png)

## 2.0 正式版

2.0 将此前的手势实验整合成一套稳定的桌面操作方式：掌心负责光标，单独手指负责点击，握拳后通过横纵方向锁分别控制滚轮和桌面切换。全新的 Motion Deck、智能校准、实时指令悬浮窗和系统级快捷键让它可以作为日常桌面工具使用。

## 功能

- 稳定掌心核心驱动光标，尽量隔离弯曲手指造成的关键点跳动。
- 掌心基本静止时可用手腕小幅旋转辅助左右微调，灵敏度可实时调整；掌心平移时不会叠加旋转位移。
- 根据斜拍视角补偿纵向移动，并动态补偿手掌远近变化。
- 食指独立下压触发左键，短时间内快速连按两次触发双击；整手移动时暂停按钮识别。
- 握拳进入动作模式：拳头上下移动滚动，向左横滑显示桌面，向右横滑恢复窗口；张手立即回到光标模式。
- 握拳滚轮灵敏度可在界面中实时调整。
- 握拳后会锁定本次移动的横纵方向：纵向锁定后只滚动，横向锁定后只切换桌面，两个命令不会在一次握拳中互相误触。
- 四指桌面手势已停用，避免正常移动、点按和张手过程中意外进入桌面状态。
- 指令悬浮窗会持续保持在普通窗口最上层且不抢键盘焦点；主窗口最小化或收进托盘后仍可显示光标移动、点击、滚轮与桌面手势，也可设置为始终显示。
- 三阶段智能校准会根据个人手部抖动和斜拍视角生成平滑、死区与垂直补偿参数。
- 异步手部识别优先处理最新画面，并按实时延迟自动调整识别分辨率。
- Motion Deck 驾驶舱集中展示手势图谱、当前信号、实时画面和最近动作；窄窗口会自动折叠辅助面板。
- 快速设置无需重启摄像头即可生效；高级设置可分别关闭点击、双击、右键、滚轮或桌面切换，并可调整食指连按与握拳横移距离。
- `Ctrl+Alt+Space` 是系统级开始/停止快捷键，在其他软件获得焦点或 HandPilot 收进托盘后仍可使用；`Ctrl+Alt+D` 切换桌面和返回窗口，`F8` 保存最近 8 秒的诊断轨迹。
- 诊断轨迹只含 21 点坐标、状态与延迟，不保存摄像头画面。
- 使用 Windows `SendInput` 执行点击与滚动，并支持跨多显示器移动光标。
- 系统托盘、开机启动、摄像头自动探测和本地配置保存。
- 摄像头画面仅在本机内存中处理，不上传、不录像，也不连接远程服务。

## 默认手势

| 动作 | 指令 |
| --- | --- |
| 手掌朝下，在桌面上平移 | 移动光标 |
| 掌心保持不动，手腕带动手掌小幅旋转 | 向左或向右微调光标 |
| 食指相对手掌独立快速下压 | 左键 |
| 食指在约 0.46 秒内独立快速下压两次 | 双击 |
| 中指单独下压 | 不执行动作 |
| 食指与中指快速轻点并松开 | 右键 |
| 握拳并开始移动 | 进入握拳动作模式 |
| 拳头上下移动 | 向上或向下滚动 |
| 拳头向左横滑 | 显示桌面 |
| 拳头向右横滑 | 恢复刚才的窗口 |
| 重新张开手 | 退出握拳动作，恢复光标 |

识别到点击手势时，光标会短暂冻结，避免手指下压带来的小幅漂移。无名指或小指单独下压不会执行命令。

## 下载与使用

推荐从仓库的 **Releases** 页面下载 `HandPilot_v2.0_Portable.zip`，或使用下面的正式版直链：

[下载 HandPilot 2.0 便携版](https://github.com/15845206581-hue/HandPilot/releases/latest/download/HandPilot_v2.0_Portable.zip)

免安装使用：

1. 解压下载的 ZIP。
2. 打开其中的 `HandPilot` 文件夹。
3. 双击 `HandPilot.exe`，然后点击“开始控制”。

也可以双击 `安装 HandPilot.cmd`，将程序安装到当前用户目录，并创建桌面和开始菜单快捷方式。安装与运行均不需要管理员权限。

> 当前版本没有商业代码签名证书。Windows 可能显示“未知发布者”提示，请确认文件来自本仓库的 Release。

## 环境要求

- Windows 10 或 Windows 11（64 位）
- Python 3.12（仅从源码运行或构建时需要）
- 可被 Windows 桌面应用访问的摄像头

## 从源码运行

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
$env:PYTHONPATH = "$PWD\src"
.\.venv\Scripts\python.exe .\src\handpilot_app.py
```

若首选摄像头不可用，HandPilot 会继续尝试摄像头 0–3。也可以在界面中保存常用摄像头编号。

## 测试

```powershell
$env:PYTHONPATH = "$PWD\src;$PWD\tests"
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

66 项自动化测试覆盖手掌静止防漂移、整手移动、腕转辅助横移、食指单击与快速连按隔离、斜拍纵向补偿、远近透视补偿、握拳滚轮、握拳横纵方向锁、四指桌面停用、悬浮窗状态、系统级全局快捷键、智能校准、延迟自适应和真实视频关键点回放。仓库只保留用于回归的 21 点轨迹，不包含公开视频文件。

## 构建 Windows 便携包

```powershell
.\build.ps1
```

脚本会创建 `.venv`、安装构建依赖、运行测试并使用 PyInstaller 生成：

```text
release/
├── HandPilot_v2.0/
└── HandPilot_v2.0_Portable.zip
```

依赖已经安装时可以使用 `.\build.ps1 -NoInstall` 跳过安装步骤。

## 配置与日志

- 配置：`%APPDATA%\HandPilot\config.json`
- 日志：`%LOCALAPPDATA%\HandPilot\handpilot.log`
- 隐私诊断轨迹：`%LOCALAPPDATA%\HandPilot\diagnostics\`

## 项目结构

```text
src/                     应用、手势引擎与 MediaPipe 模型
tests/                   单元测试、合成手模型和回放工具
real_video_eval/         真实视频来源说明与关键点回归轨迹
package/                 当前用户安装与卸载脚本
docs/                    README 图片
build.ps1                通用 Windows 构建脚本
```

## 许可证

HandPilot 源码采用 [MIT License](LICENSE)。程序使用的第三方组件及其许可证见 [THIRD_PARTY_NOTICES.txt](package/THIRD_PARTY_NOTICES.txt)。
