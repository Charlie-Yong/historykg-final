# HistoryKG：ItsDangerous 期末演示操作与讲稿（v2 / 复核候选 v10）

> 适用对象：复旦大学《知识图谱概念与技术》2026 秋第九组（汇报人 P4）  
> 目标仓库：`pallets/itsdangerous`（冻结于 `2026-11-16T06:31:18Z`，`672971d66a2ef9f85151e53283113f33d642dabd`）  
> 已固化在线默认问答策略：`B_v2_fast_nothink`（`cypher_subgraph` + `bailian/deepseek-v4.1-flash-1017` + `reasoning_effort="none"`，公共 6 题 `17/17` 中位 **3.40 秒**）  
> 脱敏彩排包为 `HistoryKG-ItsDangerous-期末复核候选-v10.zip`，包含评测披露修订与 v9 的引用修复。课程实名提交版另行确认。
>
> `evaluation-v2/portable-rehearsal-v7.json` 记录 v7 的冷启动、离线回放及 6 题在线实答。`evaluation-v2/bl2-closure-recheck.json` 是 v9 阶段的 Blinker 单题在线复验。教室演示机的冷启动、实时模型连通性和现场新题仍待实测。

---

## 一、从 v10 彩排包冷启动现场演示

将 `HistoryKG-ItsDangerous-期末复核候选-v10.zip` 解压到本地，以解压目录为工作目录。

### 1. 环境准备（仅首次在演示机执行）
1. 确认本机已有 Python 3.11、Neo4j 5.26（默认 Bolt 地址 `bolt://127.0.0.1:7687`，与演示配置一致）及可用大模型通道凭据。
2. 从解压根目录运行下面的安装命令。依赖清单中的 `-e .` 需要在包内 `source/` 安装，安装完成后回到解压根目录。
   ```bash
   python3.11 -m venv .venv
   (cd source && ../.venv/bin/python -m pip install -r requirements.txt)
   ```
   Windows PowerShell 下在解压根目录运行以下命令。
   ```powershell
   py -3.11 -m venv .venv
   Push-Location source
   try {
     ..\.venv\Scripts\python.exe -m pip install -r requirements.txt
   } finally {
     Pop-Location
   }
   ```
3. 启动本地 Neo4j 5.26 服务，用 `cypher-shell -a bolt://127.0.0.1:7687 "RETURN 1"` 验证 Bolt 连通。若服务启用了认证，使用演示机配置的凭据。遇到连接拒绝时检查服务和端口，再重试导入。

### 2. 一键导入冻结图谱并启动实时工作台（主演示方案）
在解压根目录运行（已自动绑定 `source/`、`frozen/`、`materials/itsdangerous.example.json` 与 `.streamlit/config.toml` 无 Deploy 极简外观）：
```bash
PYTHONPATH=source .venv/bin/python -m tools.serve_frozen frozen --config materials/itsdangerous.example.json --port 8517
```
Windows PowerShell 下对应运行以下两行。
```powershell
$env:PYTHONPATH = 'source'
.\.venv\Scripts\python.exe -m tools.serve_frozen frozen --config materials/itsdangerous.example.json --port 8517
```
浏览器打开 `http://127.0.0.1:8517` 即可见：
- 顶部已隐藏 Streamlit Deploy 干扰按钮；
- 表单外侧折叠区「查看已有时间线、依赖或版本关系」提供 **「快速实证（推荐 · 秒级）」**（默认）与 **「深度思考（慢速复杂推理）」** 切换及查询方式选择；无论是点击表单「查询」按钮还是点击下方 **4 枚一键演示按钮**（`决策原因`、`改动追溯`、`版本发布`、`假前提拒答`），都会即时采用当前选定的回答模式与查询方式；
- 每次回答后直接显示 **4 项实时遥测**（图谱子图检索 ms、模型有据问答 ms、证据路径数、核验原文数）、**五级可信度徽章**（`[官方API]` / `[Git实证]` / `[AST静态]` / `[文本声称]` / `[LLM抽取]`）及自动展开的 Top-2 冻结原文卡片。

### 3. 断网或模型不可用时播放预设题
若教室断网、代理超时或 API 波动，立即 `Ctrl+C` 停止在线服务，改用验证通过的快问实时回放包启动同一界面：
```bash
HISTORYKG_REPLAY_FILE=materials/itsdangerous-replay.json PYTHONPATH=source .venv/bin/streamlit run source/app/main.py --server.address 127.0.0.1 --server.port 8517
```
Windows PowerShell 下在解压根目录运行以下命令，之后若恢复实时工作台，先运行 `Remove-Item Env:HISTORYKG_REPLAY_FILE`。
```powershell
$env:PYTHONPATH = 'source'
$env:HISTORYKG_REPLAY_FILE = 'materials/itsdangerous-replay.json'
.\.venv\Scripts\python.exe -m streamlit run source/app/main.py --server.address 127.0.0.1 --server.port 8517
```

回放页面展示 6 个预设问题及录制时的答案和证据。老师临时出题时，需要启动实时工作台并确认模型通道可用。

### 4. 解压包内一键复核基线统计
```bash
PYTHONPATH=source .venv/bin/python -m tools.summarize frozen --records evaluation
```

---

## 二、5 分钟现场汇报 + 实机演示标准讲稿（逐页/逐环节节奏）

### 第 1 分钟：问题与方法（对应 PPT 第 1–4 页）
> “各位老师好，我们第九组做的是选题三‘GitHub 项目考古学家’。我们关心功能为什么被弃用，PR 最后改了哪些文件，以及提交到底进入了哪个正式版。HistoryKG 先把 Git 差异、Python 静态结构和 GitHub 讨论连成图，提问后只查相关的几步，再把证据交给模型生成回答。引文逐字核对原文，结论有没有说对还要看引文的上下文。”

### 第 2 分钟：两轮关键实证与对照（对应 PPT 第 5–7 页）
> “抽取 v2 后，两个样本里观察到的机器人升级误报分别从 8 和 6 降到了 0。我们把失败块留下算总成绩，又把两版都成功的讨论拿出来对照。两套集子里精确率都更高，但共同成功的未见集上也漏了一条 v1 找到的决定。再看问答，Codex 全部 6 题得 10.5/17，正常交付的 4 题得 10.5/11，中位 262.6 秒。图谱在这 4 题得 11/11，中位 3.40 秒，因为资料事先已经连好。8 道未见题里，图谱快问得 20/22，纯文本得 14/22。快问有两题复用缓存，其余 6 题的中位耗时是 3.26 秒。”

### 第 3 分钟：工程验证与第二仓库迁移（对应 PPT 第 8–9 页）
> “我们把同一份图复制十遍来控制压测规模。按需子图的检索中位是 3.02 秒，全图快照是 23.52 秒。到了增量实验，只计 Neo4j 写入，增量 2.60 秒、全量重建 3.09 秒，写完的图指纹相同。采集、抽取和 SQLite 索引在计时前已准备。我们还复用同一套业务代码，在 Blinker 建图并得到 5 条官方关闭边。BL2 是按图里已知的关系链设计的，验证了系统能从官方关闭一路查到合并提交和改动文件。”

### 第 4–5 分钟：现场实机演示与自由提问（对应 PPT 第 10 页 & Live UI）
1. **点击一键演示 `决策原因`**（或现场演示老师提问）：
   - 指向顶部遥测栏：“图谱子图检索 ~860ms，模型问答 ~3s，共 50 条路径、47 条原文，全部有据可查。”
   - 指向右侧证据关系图与下方徽章：“请注意下面标明 `[官方API]` 和 `[Git实证]` 的强弱区分，点开原文可以直接核对 `git diff-tree` 差异和 `davidism` 的维护者评论。”
2. **演示假前提拒答**（点击 `假前提拒答` 或输入不存在特性）：
   - 展示模型如何报告证据不足，并核对答复是否引入了冻结记录里没有的编号或提交。
3. **邀请老师现场出新题**：
   - 保持默认快速档，输入老师关于冻结 ItsDangerous 记录的临时问题，等系统实时返回，再点开原文核对。证据不足时，讲清在哪一步缺资料。

---

## 三、现场紧急检查表（上台前 3 分钟确认）
1. 用 Bolt 测试确认 Neo4j 5.26 连通，再启动工作台确认冻结数据导入成功。
2. `lsof -i :8517` 确认无旧进程占用端口后启动 `tools.serve_frozen`。
3. 先点一道快捷题，再输入一道回放之外的临时题。确认模型返回了结果且能展开对应原文。若现场只能播放预设题，报清这是离线回放。
