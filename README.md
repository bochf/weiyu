# 微羽 Weiyu｜羽毛球动作分析（网页版）

用手机录制或上传一段羽毛球技术动作视频，网站用姿态估计找出每一拍，逐拍给出带具体数值的指标和改进建议。

- 支持三种技术：**高远球、杀球、正手发高远球**
- 纯网页，手机浏览器打开链接即可用；不需要注册登录（可选访问口令）
- 真实分析：MediaPipe Pose 提取人体关键点 → 检出击球 → 计算指标，没有写死的假数据
- 单容器部署到 Google Cloud Run，在免费额度内运行，带防意外扣费设置

小范围自用（作者和球友），不是公开产品。动作分析仅供训练参考。

## 目录结构

```
.
├── Dockerfile                 # 单容器：后端 API + 静态网页
├── pyproject.toml             # 依赖与版本号（唯一来源）
├── README.md
├── weiyu/                     # 后端（Python 包）
│   ├── server.py              # FastAPI：分片上传、分析接口、静态网页
│   ├── analyzer.py            # 分析流水线，组装报告
│   ├── video.py               # 解码、转正、抽帧、剪辑切换检测
│   ├── pose.py                # MediaPipe Pose 关键点提取
│   ├── body.py                # 平滑、按躯干长度归一化的身体信号
│   ├── strokes.py             # 击球检出（头顶击球 / 下手发球两套逻辑）
│   ├── metrics.py             # 逐拍指标、打分、带数值的建议
│   ├── keyframes.py           # 引拍 / 击球 / 随挥关键帧
│   ├── config.py              # 环境变量配置
│   └── cli.py                 # 命令行分析
├── web/                       # 静态网页（无构建步骤）
│   ├── index.html  styles.css  app.js  manifest.webmanifest
│   └── assets/                # Logo 与各尺寸图标
├── tests/                     # pytest：三段验收视频 + 接口
├── test-videos/               # 三段测试视频（Pexels 免费授权）
├── scripts/                   # 本地启动脚本（Mac/Linux/WSL、Windows）
├── deploy/                    # Cloud Run 部署、预算告警、紧急停用
└── .github/workflows/ci.yml   # 推送时跑测试，并构建镜像做真实视频冒烟测试
```

## 本地运行

需要安装 **uv**。uv 会自动管理 **Python 3.12**（MediaPipe 0.10.21 不支持 3.13）和项目虚拟环境。

```bash
./scripts/run_local.sh              # macOS / Linux / WSL，默认 8080 端口
.\scripts\run_local.ps1             # Windows PowerShell
```

如果 Windows PowerShell 提示禁止运行脚本，可仅对当前 PowerShell 窗口临时放行后再启动：

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\scripts\run_local.ps1
```

关闭该窗口后策略自动恢复，不会更改系统或用户级设置。

脚本会通过 uv 在 `.venv` 里创建环境、安装依赖并启动，然后打印本机和局域网地址。手机连同一个 Wi-Fi，打开局域网地址就能用。uv 安装说明见 [官方文档](https://docs.astral.sh/uv/getting-started/installation/)。

也可以手动运行：

```bash
uv venv --python 3.12
uv pip install --python .venv/bin/python -e ".[dev]"       # macOS / Linux / WSL
uv pip install --python .venv\Scripts\python.exe -e ".[dev]" # Windows PowerShell（二选一）
uv run --no-sync python -m weiyu.server                    # PORT 环境变量可改端口
```

用 Docker 运行（和线上完全一致）：

```bash
docker build -t weiyu .
docker run --rm -p 8080:8080 weiyu  # 打开 http://127.0.0.1:8080
```

不经网页直接分析一段视频：

```bash
uv run --no-sync python -m weiyu.cli test-videos/高远球测试视频.mp4 --technique clear --hand right --out report.json
# --technique：clear 高远球 / smash 杀球 / serve 正手发高远球
```

运行测试（三段验收视频 + 接口，约 25 秒）：

```bash
uv run --no-sync pytest
```

## 部署到 Google Cloud Run

前提：装好 [gcloud](https://cloud.google.com/sdk/docs/install)，`gcloud auth login`，项目已关联结算账号。

**一条命令部署：**

```bash
PROJECT_ID=你的项目ID ./deploy/cloudrun.sh
```

首次构建约 5–8 分钟，完成后打印公开链接。再次运行就是更新。

**访问口令（可选）：**

```bash
ACCESS_CODE=羽毛球 PROJECT_ID=你的项目ID ./deploy/cloudrun.sh   # 设置口令（中文也可以）
ACCESS_CODE=- PROJECT_ID=你的项目ID ./deploy/cloudrun.sh        # 取消口令
```

设了口令后，网页会先让人输入口令。也可以直接分享带口令的链接：`https://你的地址/?code=羽毛球`。打开一次后浏览器会记住，地址栏里的口令会被自动去掉。

**预算告警（强烈建议做一次）：**

```bash
BILLING_ACCOUNT=XXXXXX-XXXXXX-XXXXXX PROJECT_ID=你的项目ID ./deploy/budget.sh   # 默认每月 1 美元
```

**紧急停用 / 恢复：**

```bash
PROJECT_ID=你的项目ID ./deploy/pause.sh            # 停用：外网访问全部被拒
PROJECT_ID=你的项目ID ./deploy/pause.sh resume     # 恢复
```

### 防意外扣费措施

| 措施 | 在哪里 | 作用 |
|---|---|---|
| 最大实例数 1 | `deploy/cloudrun.sh` | 链接被刷也只有 1 个实例在跑，费用有上限 |
| 最小实例数 0 | `deploy/cloudrun.sh` | 没人用时不产生任何计算费用 |
| 只在请求期间分配 CPU | `deploy/cloudrun.sh` | 按请求计费模式 |
| 每 IP 每小时最多 30 次分析 | 应用内（`WEIYU_RATE_LIMIT_PER_HOUR`） | 防止有人反复提交 |
| 同时只跑 1 个分析，排队超时返回“忙” | 应用内 | CPU 不会被并发请求撑爆 |
| 只分析前 30 秒、上传上限 200 MB | 应用内 | 单次请求的耗时和内存有上限 |
| 镜像只保留最近 2 个 | `deploy/artifact-cleanup-policy.json` | 镜像仓库不超过免费存储 |
| 预算告警 | `deploy/budget.sh` | 花到 50% / 90% / 100% 时发邮件 |
| 紧急停用 | `deploy/pause.sh` | 一条命令切断外网访问 |

### 免费额度估算

以下是 2027 年 1 月查到的数字，Google 可能调整，以 [Cloud Run 价格页](https://cloud.google.com/run/pricing)为准。

- **Cloud Run（按请求计费）**：每月 18 万 vCPU 秒、36 万 GiB 秒、200 万次请求免费。本服务 1 vCPU、2 GiB，一段 10 秒左右的视频分析约 10 秒。按 20 秒/次保守估计，每月约可免费分析 9000 次。
- **Artifact Registry（镜像存储）**：每个结算账号 0.5 GB 免费。镜像已删掉用不到的 jax/scipy（约 500 MB），并设了清理策略。
- **Cloud Build（构建镜像）**：每个结算账号每月 2,500 构建分钟免费（官方标注为促销额度，可能调整），每次部署约 5–8 分钟。

## 接口

所有错误都返回 `{"error": "中文说明"}`。

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | 健康检查 |
| GET | `/api/config` | 是否需要口令、分片大小、上传上限、版本 |
| POST | `/api/uploads` | 开始上传，返回 `upload_id` |
| PUT | `/api/uploads/{id}?offset=N` | 追加一个分片（原始字节，≤ 8 MB）；offset 不符时返回 409 和已收到的字节数，用于续传 |
| POST | `/api/analyze` | `{"upload_id", "technique", "hand"}` → 分析报告 JSON |

为什么要分片上传：Cloud Run 单个请求上限是 32 MiB，而手机录 15 秒 1080p 视频就可能超过。设了口令时，请求头带 `X-Access-Code`（值为 `encodeURIComponent` 编码后的口令）。

配置（环境变量）：`WEIYU_ACCESS_CODE`、`WEIYU_RATE_LIMIT_PER_HOUR`（默认 30）、`WEIYU_MAX_UPLOAD_MB`（默认 200）、`WEIYU_CHUNK_MB`（默认 8）、`WEIYU_QUEUE_WAIT_SECONDS`（默认 90）、`PORT`（默认 8080）。

## 分析方法

1. **解码**：按手机旋转元数据转正；长边缩到 960 像素；60fps 以上抽到约 30fps；只取前 30 秒；检测剪辑切换，不跨切换计算。
2. **关键点**：MediaPipe Pose（0.10.21，模型随包安装），每个镜头单独跟踪。
3. **信号**：中值滤波去掉遮挡造成的跳点。所有位置和速度都按**躯干长度**（肩中点到髋中点）归一化，与拍摄距离、分辨率、帧率无关。
4. **击球检出**：
   - **头顶击球（高远球、杀球）**：持拍手腕高于肩的局部最高点是候选，必须同时满足：
     - 手腕高出肩线至少 0.35 个躯干长；
     - 击球前 0.4 秒内手腕峰值速度 ≥ 6 个躯干长/秒；
     - 击球后 1 秒内手腕下放 ≥ 1 个躯干长；
     - 手腕和肘在画面内；
     - 姿态可靠（关键关节可见度 ≥ 0.6，躯干长度在全片中位数的 0.6–1.4 倍）。
     
     两拍至少间隔 0.8 秒。
   - **正手发高远球（下手）**：手腕在髋部附近的局部最低点是候选，之后 0.8 秒内要上升 ≥ 1.2 个躯干长并到达肩部以上。击球瞬间取上送加速到峰值速度 70% 的那一帧（拍头滞后于手腕）。两拍至少间隔 1.2 秒。

   这些条件专门用来排除随挥、引拍、举拍指向、走近镜头时的误检。例如杀球测试视频末尾，球员走向镜头又举了一次拍，手臂出画、躯干长度暴涨到 1.46 倍，不会计为第二拍。
5. **持拍手**：按所选的手检出不到击球、但另一只手能检出时，自动改用另一只手，并在报告里说明。

### 指标

每项指标 0–100 分，按分段线性打分；低于 75 分给出建议。每拍得分是各指标平均分，综合评分是各拍平均分。

| 技术 | 指标 | 计算方式 | 满分区间 |
|---|---|---|---|
| 高远球 / 杀球 | 击球点高度 | 击球瞬间手腕高出持拍侧肩部的距离 ÷ 臂长 | ≥ 85% |
| 高远球 | 击球瞬间肘角 | 肩–肘–腕夹角 | ≥ 170° |
| 高远球 | 击球瞬间膝角 | 持拍侧髋–膝–踝夹角 | ≥ 160° |
| 高远球 / 杀球 | 随挥完整度 | 击球后 1 秒内手腕下放幅度 ÷ 击球点到髋部的距离 | ≥ 100%（过髋） |
| 杀球 | 击球点前后位置 | 手腕相对肩中点在身体前方的水平距离 | 肩前 ≥ 30 cm |
| 杀球 | 挥拍速度 | 击球前后手腕峰值速度 | ≥ 10 m/s |
| 杀球 | 躯干前倾角度 | 髋→肩连线偏离竖直方向的角度（向前为正） | 前倾 15–35° |
| 正手发高远球 | 击球点高度 | 手腕相对髋线的高度 | 髋下 12 cm 到髋上 17 cm |
| 正手发高远球 | 击球瞬间肘角 | 肩–肘–腕夹角 | ≥ 150° |
| 正手发高远球 | 挥拍速度 | 同上 | ≥ 6 m/s |
| 正手发高远球 | 随挥上送 | 击球后手腕最高点相对肩部的高度 | 肩上 ≥ 25 cm |

厘米和 m/s 都按“躯干长约 0.5 m”换算，是估算值。

## 已知局限

- **击球瞬间是推断的**：头顶击球取手腕最高点，发球取上送加速段，可能与真实触球差 1–2 帧。
- **没有检测球拍和羽毛球**：击球点用持拍手腕代替，实际拍面位置更高、更靠前。
- **二维测量**：角度和位置都在画面内测量，受机位影响。请用侧后方约 45°、与腰同高、固定不动的机位，全身入镜。
- **前后方向靠推断**：“击球点前后位置”和“躯干前倾”用引拍→击球的挥拍方向判断身体朝向。正对或背对镜头、机位很低时偏差较大；挥拍方向与镜头几乎平行时这两项不计分，报告里会说明。杀球测试视频是正面低机位，这两项结果仅供参考。
- **挥拍速度偏低**：速度按躯干长 0.5 m 换算；30fps 及以下会低估峰值，用手机 60fps 录制更准。
- **持拍手选错可能误检**：例如杀球视频选“左手”时，快速上举的非持拍手可能被当成一拍。
- **只分析单人**：画面里有多人时，MediaPipe 只跟踪其中一个。
- **不给医疗或伤病结论**。

## 测试视频与验收

`test-videos/` 下三段竖屏视频来自 Pexels（SHVETS production，免费授权），来源见 `test-videos/README.md`。

| 文件 | 技术 | 期望检出 | 实际检出 | 综合评分 | 姿态覆盖率 |
|---|---|---|---|---|---|
| 高远球测试视频.mp4 | 高远球 | 2 拍 | 2 拍（2.24 秒、5.04 秒） | 90 | 100% |
| 杀球测试视频.mp4 | 杀球 | 1 拍 | 1 拍（1.2 秒） | 53 | 100% |
| 正手发高远球测试视频.mp4 | 正手发高远球 | 1 拍 | 1 拍（1.28 秒） | 96 | 98% |

高远球测试视频由两段素材拼接而成（3.0 秒处切换），系统会检出切换并分段分析。`pytest` 会自动检查拍数、覆盖率、每条说明和建议是否带数值、关键帧是否齐全。

## 版本

版本号写在 `pyproject.toml`（`weiyu/__init__.py` 保持一致）。重要里程碑打标签，例如：

```bash
git tag -a v2.0.0 -m "微羽 v2.0.0：FastAPI 重写，分片上传，逐拍指标与关键帧"
git push origin v2.0.0
```

- **v2.0.0**：FastAPI 重写；新的击球检出（剪辑切换、出画、近镜头过滤）；分片上传；访问口令；限流；移动端新界面。
- **v1.0.0**：Flask 版初版。

Logo（3D 金属质感击球人物，深蓝底）沿用 v1.0.0 的原图，并生成了透明圆角版和各尺寸图标。
