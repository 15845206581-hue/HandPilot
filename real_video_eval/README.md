# HandPilot 真实视频关键点回放

本目录用于把公开授权的真实手部视频转成 MediaPipe 21 点轨迹，再交给虚拟鼠标引擎离线回放。回放不会操作系统真实光标。

仓库仅保留三段主回归样本的关键点 JSON，不分发原视频：

| 轨迹文件 | 场景 | 用途 |
| --- | --- | --- |
| `desk_finger_tapping_landmarks.json` | 掌心向下，手指连续敲击并有小幅手掌调整 | 检查手指动作与整手移动的隔离 |
| `table_finger_tapping_landmarks.json` | 掌心向下，在桌面轮流敲击手指 | 检查静止防漂移与按钮误触 |
| `touching_tablecloth_landmarks.json` | 俯视桌布，手掌贴桌并抬落手指 | 检查多指联动与稳定掌心核心 |

## v1.8.0 回归目标

- 比较手腕位移与四个掌指关节的中位共识位移。
- 两组位移方向一致时合并为真实掌移；明显冲突时采用更安静的一组。
- 整手持续平移或上下移动时暂停点击识别。
- 多根手指共同变化时不触发单指点击。
- 弯曲四指进入滚轮模式，重新张手立即退出。
- 远端手掌缩小时提高移动增益，同时限制静止噪声的放大。

运行回归测试：

```powershell
$env:PYTHONPATH = "$PWD\src;$PWD\tests"
.\.venv\Scripts\python.exe -m unittest tests.test_real_video_replay -v
```

重新从本地视频生成轨迹：

```powershell
.\.venv\Scripts\python.exe tests/analyze_real_videos.py `
  --input real_video_eval/sources `
  --output real_video_eval/results_30fps `
  --model src/hand_landmarker.task
```

## 视频来源

- Pexels 8439721，*A Businesswoman Tapping Her Fingers on a Desk*，Pexels free-to-use
- Pexels 5743127，*Tapping Fingers On a Table*，Pexels free-to-use
- Pexels 8055350，*Hand Touching a Tablecloth*，Pexels free-to-use

视频仅用于本地开发和回归分析，不包含在源码仓库或安装包中。
