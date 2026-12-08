# AlphaGuard · A 股量化复盘、纪律风控与 AI 排雷工作台

面向个人及 3~5 人小圈子使用的 **A 股量化复盘、上班族盘中风控哨兵与 AI 舆情排雷系统**。  
采用 **「Python 量化核心 (`core/`) + FastAPI 薄后端 (`api/`) + React/Capacitor 独立安卓手机 App (`mobile/`) + GitHub Actions 云端自动打包 APK」** 全解耦架构。

---

## 一、核心特性一览

1. **多源防封禁行情底座 (`core/data/`)**：
   - 主源 `AKShare`（腾讯源 + 东财 10 分钟限流熔断保护）+ 备源 `Baostock` 自动无缝降级。
   - 本地 `SQLite`（WAL 模式）增量缓存：内置**前复权除权一致性检测**（分红除权自动重刷）与**盘中 15:05 前防脏数据固化保护**。
2. **上班族纪律执行官与盘中哨兵 (`core/discipline/`)**：
   - 内置 3 套一键纪律模板：**趋势回踩低吸**、**底部放量启动**、**热门主线 5 日线防守**。
   - 全局防坑护栏：交易时段 3 分钟轻量巡检；**硬止损红线全天即时触发**；**均线破位 14:45 尾盘确认**（防盘中假破位洗盘）；**+6.5% 入场涨幅防追高锁**；代码级**严禁“补仓/摊低成本”反人性禁词卫士**；同日同股同级别告警去重。
3. **可插拔策略与 A 股原生回测 (`core/strategy/` & `core/backtest/`)**：
   - 往 `core/strategy/` 放入新 `.py` 策略文件即可自动发现注册，手机 App 端自动渲染策略下拉框与调参面板。
   - 严格还原 **T+1 交收冻结**、**100 股整数倍**、**主板 10% / 创业板科创板 20% 涨跌停封板拒单与跌停顺延**、**万 2.5（最低 5 元）双向佣金 + 万 5 卖出印花税**。
4. **硬指标漏斗初筛 + AI 舆情排雷 (`core/ai_radar/`)**：
   - 先剔除 `ST/*ST`、退市风险、北交所及日成交额 `<5000 万` 的低流动性股，再拉取 Top N 候选股的 **巨潮法定公告 + 近 7 天新闻 + 最新一期财报摘要**，调用 OpenAI 兼容大模型（DeepSeek / Gemini / OpenAI）输出红/黄/绿排雷风险灯 JSON 并缓存入库。
5. **独立安卓手机 App (`mobile/`)**：
   - 深色护眼 A 股**红涨绿跌**主题、单手底部 4 Tab 导航、手势捏合缩放 K 线图。
   - **后端地址与访问密码可在 App【连接设置】页随时修改保存**，以后从家里局域网切换到云服务器，**无需重新打包安装 APK**。

---

## 二、快速启动后端服务（电脑本地或云服务器）

### 1. 配置 `.env` 环境变量
将根目录下的 `.env.example` 复制为 `.env` 并按需填写：

```powershell
copy .env.example .env
```

重点配置项（均在 `.env` 中）：
- `APP_API_TOKEN=设一个你的专属访问密码`（用于保护后端接口，小圈子分享时把该密码告诉朋友即可；本地自用留空则免密）
- `LLM_BASE_URL` / `LLM_API_KEY` / `LLM_MODEL`（如 DeepSeek `https://api.deepseek.com/v1` + `deepseek-chat`；未填时自动优雅降级为本地公告财报规则排雷）
- `FEISHU_WEBHOOK_URL` / `WECOM_WEBHOOK_URL` / `SERVERCHAN_SENDKEY`（填入任意一个即可自动启用手机消息推送；留空自动走 Dry-Run 预览）

### 2. 启动 FastAPI 后端（监听 `0.0.0.0:8000`）

```powershell
# Windows PowerShell（使用项目已配好的虚拟环境）
.\.venv\Scripts\uvicorn.exe api.main:app --host 0.0.0.0 --port 8000
```

```bash
# Linux 云服务器部署（Ubuntu / Debian 示例）
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn api.main:app --host 0.0.0.0 --port 8000
```

> 浏览器打开 `http://127.0.0.1:8000/api/health` 看到 `{"status":"ok", ...}` 即代表后端已就绪。

---

## 三、如何云端自动打包并下载 `AlphaGuard-android.apk` 到手机（无需本地装 Android Studio）

本项目已配置好 GitHub Actions 自动打包工作流（`.github/workflows/build_apk.yml`，内置 Node 20 + Java 21 + Android SDK），**你电脑上不需要安装几 GB 的 Android Studio**，只需 3 步即可拿到安装包：

### 第 1 步：把本项目推送到你的 GitHub 仓库（建议设为 Private 私有仓库）

在 GitHub 新建一个空仓库（例如 `alphaguard`），然后在项目根目录终端执行：

```bash
git init
git branch -M main
git add .
git commit -m "feat: init AlphaGuard quant & mobile app"
git remote add origin https://github.com/<你的GitHub用户名>/<你的仓库名>.git
git push -u origin main
```

### 第 2 步：在 GitHub Actions 页面触发/等待打包完成

1. 打开你的 GitHub 仓库网页，点击顶部菜单栏的 **`Actions`** 标签页。
2. 代码推送到 `main` 分支后，**`Build AlphaGuard Android APK`** 工作流会自动开始运行（你也可以随时点击左侧 `Build AlphaGuard Android APK` -> 右侧 **`Run workflow`** 按钮手动触发打包）。
3. 等待约 **2~3 分钟**，直到构建任务变成绿色对勾 ✅。

### 第 3 步：下载 APK 并安装到安卓手机

1. 点进刚才变绿 ✅ 的那次运行记录，滑到页面最底部的 **`Artifacts`（构建产物）** 区域。
2. 点击下载 **`AlphaGuard-android.apk`**（下载下来是一个 `.zip` 压缩包，解压即可得到 `app-debug.apk` 安装包）。
3. 通过微信文件传输助手、数据线或网盘发到你的安卓手机上，点击安装（若手机提示“未知来源应用”，授权允许安装即可）。

---

## 四、手机首次打开 App 后的连接配置指南

安装完成后，打开手机上的 **AlphaGuard** App，点击底部导航栏最右侧第 4 个标签 **【连接设置】**：

### 场景 A：手机与电脑连在同一个 Wi-Fi 下（本地零成本使用）
1. 在运行后端的电脑上打开终端敲 `ipconfig`（Mac/Linux 敲 `ifconfig`），查看电脑的局域网 IP（例如 `192.168.1.108`）。
2. 确保电脑防火墙放行了 `8000` 端口，且后端启动命令带了 `--host 0.0.0.0`。
3. 在手机 App【连接设置】页填入：
   - **`Server URL`**：`http://192.168.1.108:8000`（注意不要漏掉 `http://` 和 `:8000`）
   - **`Access Password`**：填入你电脑 `.env` 里设置的 `APP_API_TOKEN`（若 `.env` 留空未设密码，这里也留空）
4. 点击 **【保存并测试连接】** -> 看到绿色提示 **`连接成功 (alphaguard-api v1.0.0)`** 且右上角状态圆点变绿，即大功告成！

### 场景 B：后端部署在公网云服务器（随时随地 5G 外网与小圈子共享）
1. 在云服务器启动 FastAPI（并确保云厂商安全组放行 `8000` 端口，或用 Nginx 反代 HTTPS 域名，强烈建议在服务器 `.env` 设置强密码 `APP_API_TOKEN`）。
2. 在你和朋友的手机 App【连接设置】页直接填入：
   - **`Server URL`**：`http://<云服务器公网IP>:8000` 或 `https://你的域名`
   - **`Access Password`**：填入服务器 `.env` 中的 `APP_API_TOKEN`
3. 点击 **【保存并测试连接】** 验证在线后，再点击旁边的 **【测试手机推送】** 按钮，即可验证飞书/企微/Server酱手机告警通道是否畅通！

---

## 五、命令行无界面独立运行 & 策略扩展

即使不打开手机 App 或网页，所有功能均可通过 `main_cli.py` 独立执行（适合放入 `crontab` 或 `.github/workflows/daily_scan.yml` 定时跑）：

```powershell
# 1. 增量同步行情与全市场代码池
.\.venv\Scripts\python.exe main_cli.py sync --symbols 600519 300750 --universe

# 2. 一键执行持仓风控巡检与手机推送（加 --dry-run 可在终端预览排版）
.\.venv\Scripts\python.exe main_cli.py patrol --dry-run

# 3. 盘后硬指标漏斗初筛 + AI 舆情排雷
.\.venv\Scripts\python.exe main_cli.py scan --strategy volume_breakout --top-n 5 --dry-run

# 4. 运行全套 17 项自动化单元测试
.\.venv\Scripts\pytest.exe tests\ -v
```

### 如何新增自定义策略插件？
只需在 `core/strategy/` 目录下新建任意一个 `.py` 文件，继承 `BaseStrategy` 并声明 `strategy_id`、`name`、`params_schema` 和 `generate_signals(df)` 方法。重启 FastAPI 后，手机 App 的【初筛排雷】与【K线回测】页面会自动识别并渲染你的新策略与调参输入框，无需修改一行前端代码。
