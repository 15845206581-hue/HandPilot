# HandPilot

面向 Windows 的本地桌面手势鼠标。摄像头从斜上方拍摄手掌，HandPilot 将手掌在桌面上的移动转换为光标移动，并支持点击、双击、右键、握拳滚轮和显示桌面。

> Camera-based desktop hand-gesture mouse for Windows, with palm-stabilized cursor control and fist scrolling.

![HandPilot v1.8.0 主界面](docs/handpilot-v1.8.png)

## 功能

- 稳定掌心核心驱动光标，尽量隔离弯曲手指造成的关键点跳动。
- 根据斜拍视角补偿纵向移动，并动态补偿手掌远近变化。
- 单指独立下压触发左键或双击，整手移动时暂停按钮识别。
- 握拳进入滚轮模式，拳头上下移动滚动；张手立即回到光标模式。
- 握拳滚轮灵敏度可在界面中实时调整。
- 四指同时按住约 1 秒执行 Windows“显示桌面”。
- 系统托盘、开机启动、摄像头自动探测和本地配置保存。
- 摄像头画面仅在本机内存中处理，不上传、不录像，也不连接远程服务。

## 默认手势

| 动作 | 指令 |
| --- | --- |
| 手掌朝下，在桌面上平移 | 移动光标 |
| 食指相对手掌独立快速下压 | 左键 |
| 中指相对手掌独立快速下压 | 双击 |
| 食指与中指快速轻点并松开 | 右键 |
| 四指弯曲握拳 | 进入滚轮模式 |
| 拳头上下移动 | 向上或向下滚动 |
| 重新张开手 | 退出滚轮，恢复光标 |
| 四指同时按住约 1 秒 | 显示桌面 |

识别到点击手势时，光标会短暂冻结，避免手指下压带来的小幅漂移。无名指或小指单独下压不会执行命令。

## 下载与使用

推荐从仓库的 **Releases** 页面下载 `HandPilot_v1.8.0_Portable.zip`。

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

测试覆盖手掌静止防漂移、整手移动、单指点击隔离、斜拍纵向补偿、远近透视补偿、握拳滚轮状态切换和真实视频关键点回放。仓库只保留用于回归的 21 点轨迹，不包含公开视频文件。

## 构建 Windows 便携包

```powershell
.\build.ps1
```

脚本会创建 `.venv`、安装构建依赖、运行测试并使用 PyInstaller 生成：

```text
release/
├── HandPilot_v1.8.0/
└── HandPilot_v1.8.0_Portable.zip
```

依赖已经安装时可以使用 `.\build.ps1 -NoInstall` 跳过安装步骤。

## 配置与日志

- 配置：`%APPDATA%\HandPilot\config.json`
- 日志：`%LOCALAPPDATA%\HandPilot\handpilot.log`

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
