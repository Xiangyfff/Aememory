<h1 align="center">Aemeory · 星忆</h1>

<p align="center">
  <img src="docs/assets/aemeory/icon.png" width="128" height="128" alt="星忆的粉色星羽图标">
</p>

<p align="center">
  <strong>能看见这一刻，也记得上次聊到哪儿。</strong><br>
  面向 Windows 的多模态语音 Agent，陪你边玩边聊、看画面、查资料。想换个话题，直接开口打断就好。
</p>

<p align="center">
  <a href="#项目预览">项目预览</a> ·
  <a href="#核心功能">核心功能</a> ·
  <a href="#系统架构">系统架构</a> ·
  <a href="#性能与评测">性能与评测</a> ·
  <a href="#快速开始">快速开始</a> ·
  <a href="#后续计划">后续计划</a>
</p>

<p align="center">
  <img alt="平台 Windows" src="https://img.shields.io/badge/Windows-桌面端-4979ad">
  <img alt="Electron 与 React" src="https://img.shields.io/badge/Electron-React%20%2B%20TypeScript-317f87">
  <img alt="Python 3.12 及以上" src="https://img.shields.io/badge/Python-3.12%2B-8061a0">
  <img alt="FastAPI 与 WebSocket" src="https://img.shields.io/badge/FastAPI-WebSocket-b85881">
</p>

> **公开版范围**　以下预览、架构及评测来自完整开发版。公开仓库提供通用语音、区域读屏、工具调用、记忆和检索源码。游戏专用适配、知识包、角色原始素材及内部评测数据未随源码发布。

## 项目预览

### 游戏内实测

**悬浮回复**　询问爱弥斯的武器选择时，星忆在游戏窗口上方显示回答，玩家可以继续操作。

<p align="center">
  <a href="docs/assets/aemeory/overlay.png"><img src="docs/assets/aemeory/overlay.png" width="100%" alt="爱弥斯角色详情页上方的星忆悬浮头像与武器选择回答"></a>
</p>

**配装问答与轮次诊断**　玩家补充“我是问弗洛洛”后，面板同时显示转写、配装结论、检索到的资料和各阶段耗时。本轮从结束录音到首次显示回答用时 **2,261 ms**，仅代表这一次文字回答。

<p align="center">
  <a href="docs/assets/aemeory/diagnostics.png"><img src="docs/assets/aemeory/diagnostics.png" width="100%" alt="左侧星忆面板显示弗洛洛配装问答、资料来源和轮次耗时，右侧游戏画面上显示悬浮字幕"></a>
</p>

<sub>以上为两次独立的实机问答，点击截图可放大查看。游戏画面与角色来自库洛游戏《鸣潮》。</sub>

### 桌面端界面

<table>
  <tr>
    <td width="50%" align="center">
      <a href="docs/assets/aemeory/avatar.png"><img src="docs/assets/aemeory/avatar.png" alt="桌宠设置，展示角色立绘、语音陪伴状态、音量和字幕开关"></a>
      <br><strong>桌宠与陪伴</strong><br>调整播报音量、字幕和角色动作
    </td>
    <td width="50%" align="center">
      <a href="docs/assets/aemeory/voice.png"><img src="docs/assets/aemeory/voice.png" alt="语音与游戏，展示关于上次约定去哪里看日出的问答和录音回放"></a>
      <br><strong>语音与游戏</strong><br>查看问题转写、回答和本轮诊断
    </td>
  </tr>
  <tr>
    <td width="50%" align="center">
      <a href="docs/assets/aemeory/memory.png"><img src="docs/assets/aemeory/memory.png" alt="记忆与回顾，展示探索偏好、灯塔约定和相关对话"></a>
      <br><strong>记忆与回顾</strong><br>回看对话，管理记住的偏好与约定
    </td>
    <td width="50%" align="center">
      <a href="docs/assets/aemeory/privacy.png"><img src="docs/assets/aemeory/privacy.png" alt="隐私与数据，展示采集、云端处理、本机保存说明和暂停按钮"></a>
      <br><strong>隐私与数据</strong><br>了解数据去向，随时暂停采集
    </td>
  </tr>
</table>

<sub>点击截图可放大。上方四张 Electron 界面截图中的设备状态、问答与记忆使用演示数据。</sub>

## 核心功能

### 🎙️ 可以打断的实时语音

> “等一下，只说最重要的那一点。”

- **免按键对话**　开口检测在本机运行，流式 ASR 返回临时转写，停顿后用最终文本发起问答。语音按句合成并顺序播放，合成失败仍保留文字。
- **插话与取消**　首段语音播放后可以插话。桌面先停播，[会话引擎](engine/src/companion_engine/runtime/voice_session.py)按 `turn_id` 取消识别流和在途任务。[提交结果前](engine/src/companion_engine/runtime/turn_execution.py)再检查一次轮次，丢弃迟到的旧回答。

### 👁️ 区分当前画面和刚才的场景

> “刚才打开的是什么界面？” “那现在右上角有哪些图标？”

- **近期场景**　开启本机画面采样后，在已连接的游戏窗口位于前台时低频取帧。画面变化稳定后才执行 OCR，将可确认的界面变化记入会话。
- **按需识图**　明确指定位置时，先[裁剪本轮截图](engine/src/companion_engine/runtime/vision_region.py)再交给视觉模型。其他画面问题可以通过 `look_screen` 查看概览或细节。复用[视觉缓存](engine/src/companion_engine/runtime/vision_cache.py)前检查场景、画面变化、时效和细节级别。

### 🧭 Agent 工具调用与回答控制

> 能用当前证据回答时直接回答，缺少信息时再查询画面、游戏知识或个人记忆。

- **规则与模型协作**　完整开发版的玩法规则能确定意图时先查资料，同轮相同查询复用结果。主模型根据已有证据和可用工具决定是否继续查证。
- **有限次工具调用**　[生成循环](engine/src/companion_engine/providers/chat.py)将工具结果回填给同一模型。连续三轮都请求工具时，最后一次生成关闭工具，只基于已有结果回答。
- **避免误播**　模型可能先输出一句话再请求工具。开放工具时，等本次响应结束、确认没有工具调用再发布正文。代价是首次出字更晚。无工具时仍可增量输出。

### 📚 带来源的知识检索

- **按资料类型查询**　`search_gameplay` 查询玩法和养成，`search_game_lore` 查询剧情与世界观。工具返回带链接的资料时，可在回答面板打开原始来源。
- **混合召回**　[检索模块](engine/src/companion_engine/rag/search.py)通过 RRF 融合 SQLite 全文检索与本地 BGE 向量检索的排名，再按领域规则重排。向量不可用时仍可走关键词检索。
- **核对证据归属**　对明确的单角色配装问题，只保留目标角色攻略里的推荐段落。缺少可靠资料时，[工具](engine/src/companion_engine/providers/rag_tools.py)向模型报告资料不足，减少误用其他角色攻略的风险。

### ✨ 跨会话记忆与主动陪伴

> “上次说好要去哪里看日出？”

- **短期上下文**　[上下文构建器](engine/src/companion_engine/context/builder.py)按预算组合近期问答、会话状态和本轮证据，过滤重复或过期内容。
- **长期记忆**　个人记录和游戏知识分库存储。后台[抽取候选记忆](engine/src/companion_engine/rag/formation/)、核对原文、评分并处理冲突。`search_personal_memory` 通过全文检索找回偏好、经历和约定。用户可查看或删除记忆。
- **主动交流**　开启后，[桌面端](apps/desktop/src/renderer/companion/proactive.ts)在空闲至少 5 秒后检查近期场景和待回顾话题，两次触发间隔至少 90 秒。也可以断开游戏画面，继续纯语音对话。

## 系统架构

Electron 管理窗口授权、采集和播放，Python 引擎管理轮次、上下文和工具。两者通过本机 WebSocket 交换音频、画面与轮次事件。知识检索和记忆存储在本机完成，语音识别、对话生成、视觉理解和语音合成调用云端服务。

会话与工具编排位于 [Runtime](engine/src/companion_engine/runtime/)。游戏专名纠错和玩法规则集中在游戏适配目录，图鉴与攻略由知识包提供。

```mermaid
flowchart TD
    U["桌面端 · 麦克风与游戏窗口"] -->|音频、截图与场景事件| S["VoiceSession · 轮次与取消"]
    S --> Q["流式 ASR 与游戏专名纠错"]
    Q --> R{"本轮需要哪些信息？"}
    R -->|已确认的界面事实| O["字幕与分句播报"]
    R -->|明确的玩法或区域问题| P["预检索或区域识图"]
    R -->|其他问题| C["Context Builder · 历史、状态与证据"]
    P --> C
    C --> A["主对话模型"]
    A -->|请求工具| T["看图 · 玩法 · 剧情 · 个人记忆"]
    T -->|结果回填| A
    A -->|最终回答| O
    O --> V["豆包 TTS 与桌面播放"]
    S -->|完成的问答| M["本机记录与后台记忆提炼"]
    M -.->|个人记忆| T
```

**源码阅读顺序**　[接收语音与画面](engine/src/companion_engine/runtime/voice_session.py) → [编排单轮问答](engine/src/companion_engine/runtime/turn_service.py) → [构建上下文](engine/src/companion_engine/context/builder.py) → [执行模型与工具循环](engine/src/companion_engine/providers/chat.py) → [播报及提交结果](engine/src/companion_engine/runtime/turn_execution.py)

## 性能与评测

### 语音首声延迟

2026 年 12 月 7–11 日的 Windows 桌面日志中，94 轮可追踪问答有 83 轮开始播放，10 轮报错，1 轮在首声前取消。按**结束录音到播放器首次播放**计时，83 轮的 P50 为 **2.19 秒**，P95 为 **5.44 秒**。这些历史样本包含不同版本与问答路径，当前版本仍需在固定设备上复测首声、CPU 和内存占用。

### 混合检索与重排

三组实验使用同一份游戏知识快照（28 份文档、480 个切片）和 60 道固定题。46 道有答案的题统计命中与证据覆盖，14 道负例统计是否仍返回候选。测试在 Windows 11 上使用 CPU 运行，向量模型为 BGE-small-zh-v1.5。每组预热后逐题运行 3 次，P95 来自每组 180 次检索入口到返回的计时，不含建库、主模型与语音播放。

| 检索方式 | Hit@3 | Recall@5 | 负例返回候选 | 检索 P95 |
| --- | ---: | ---: | ---: | ---: |
| 关键词与领域规则 | 33/46 | 70.7% | 7/14 | 59.1 ms |
| BGE 纯向量 | 36/46 | 80.4% | 10/14 | 48.8 ms |
| 混合检索与重排 | 37/46 | 83.7% | 10/14 | 253.6 ms |

混合检索比关键词基线多命中 4 题，代价是尾延迟上升、负例多返回 3 题候选。纯向量在需要同时找齐两条事实的组合题上表现最好，10 题中有 8 题找齐。数据来自首轮检索基准，衡量的是检索质量，最终回答另行评分。


### 查不到攻略时，如何避免推荐错角色

首轮内部留出测试发现，询问没有独立攻略的角色时，向量相近的其他角色攻略会进入工具输出。加入角色和推荐段落过滤后，用同一组 60 道合成转写题回归，下面列出其中两组。

| 自动检索路径 | 首轮 | 过滤后 |
| --- | ---: | ---: |
| 有攻略，工具输出含目标角色及指定证据 | 17/24 | 19/24 |
| 缺攻略，工具输出混入其他角色首选推荐 | 11/12 | 0/12 |

修复时已看过首轮错题。回归只检查从转写文本到工具输出的链路，未测麦克风识别率、模型补调或最终拒答率。仍有 5 道有攻略的问题未在生成前取得目标证据。


## 技术栈

| 层次 | 技术 | 职责 |
| --- | --- | --- |
| 桌面端 | Electron、React、TypeScript、Windows OCR | 窗口采集、开口检测、字幕与音频播放 |
| 会话引擎 | Python 3.12、FastAPI、asyncio、WebSocket | 管理会话与轮次、传输实时音频、取消任务 |
| 模型接入 | 火山流式 ASR、Chat Completions、Function Calling、豆包 TTS | 转写、对话与视觉推理、工具调用、语音合成 |
| 本地检索 | SQLite FTS、sqlite-vec、FastEmbed、BGE-small-zh-v1.5 | 全文及向量召回、排名融合、资料更新 |
| 测试与观测 | pytest、模拟服务、JSONL 诊断日志 | 回归测试、逐题评测、按轮次分析耗时 |

## 目录结构

```text
apps/desktop/src/              Electron 桌面端
├── main/                      引擎进程、窗口授权与 IPC
├── renderer/                  桌宠、语音交互、画面采样与设置
└── transport/                 实时通信协议与客户端
engine/src/companion_engine/   Python 引擎
├── runtime/                   会话、轮次、播报与取消
├── context/                   上下文预算和证据组装
├── memory/                    会话记忆与历史压缩
├── rag/                       持久化、检索索引与记忆形成
└── providers/                 模型服务与工具适配
tests/                         通用功能回归测试
```

## 快速开始

纯语音模式无需启动游戏。读屏前在启动应用的 PowerShell 中设置目标窗口的完整标题，确保标题唯一。未配置时不匹配任何窗口。

### 1. 安装依赖

开发环境使用 Python 3.12、Node.js 24 和 npm。Electron 启动时会查找 `engine/.venv/Scripts/python.exe`。以下 PowerShell 命令均从仓库根目录运行。

```powershell
py -3.12 -m venv engine/.venv
.\engine\.venv\Scripts\python.exe -m pip install -e ./engine
npm.cmd --prefix apps/desktop ci
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

### 2. 配置服务

在仓库根目录的 `.env` 中填写[配置模板](.env.example)里的变量，启用示例行时去掉开头的 `#`。下表以主对话和识图分别配置为例。真实服务可能计费，请勿提交密钥。

| 功能 | 配置 |
| --- | --- |
| 流式语音识别 | 填写 `VOLCENGINE_STREAMING_ASR_API_KEY`。模式默认 `doubao-voice`，使用方舟语音专用密钥时设 `VOLCENGINE_STREAMING_ASR_MODE=ark-plan`。资源 ID 按服务配置填写。 |
| 主对话模型 | 使用 DeepSeek 时填 `DEEPSEEK_API_KEY`，并启用模板中的 `COMPANION_CHAT_BASE_URL`、`COMPANION_CHAT_MODEL`。未设置主模型名时，主对话复用视觉配置。 |
| 画面理解 | 分别设置 `COMPANION_VISION_BASE_URL`、`COMPANION_VISION_API_KEY` 和支持图像输入的 `COMPANION_VISION_MODEL`。 |
| 语音播报 | 豆包 WebSocket TTS 需要 `COMPANION_TTS_API_KEY` 和 `COMPANION_TTS_VOICE_ID`。合成失败时保留文字。 |

<details>
<summary>可选配置 · 准备本地向量模型和索引</summary>

可选的本地向量检索使用 BGE-small-zh-v1.5。首次准备会下载模型。在同一个 PowerShell 窗口设置共享模型缓存，再准备索引并启动桌面端。桌面有独立的数据库，启动后会在后台建立自己的索引。后续启动要沿用此缓存，可将 `COMPANION_EMBED_DIR` 的绝对路径写入 `.env`。

```powershell
$env:COMPANION_EMBED_DIR = Join-Path $HOME '.ai-game-companion\models'
.\engine\.venv\Scripts\python.exe -m companion_engine --prepare-rag
```

</details>

### 3. 启动与试用

启动前请阅读[数据处理说明](#数据去向)。首次授权后，应用在后续启动时会自动恢复语音陪伴，除非已暂停。

```powershell
$env:COMPANION_WINDOW_TITLE = '替换为目标窗口的完整标题'
npm.cmd --prefix apps/desktop start
```

1. 右键桌宠打开「设置」，确认显示「本地引擎就绪」。在「隐私与数据」阅读说明，选择「允许并开始语音陪伴」。
2. 在「语音与游戏」先试一句纯语音问题。要看图时选择「连接游戏画面并启用云端问答」，切回游戏前台。可另外开启本机画面采样，约每两秒一帧，用于变化检测。
3. 自动语音模式下，等首段语音开始播放再开口插话。也可点「中断本轮」。在「最近一轮诊断」查看轮次 ID、识别、回答和首声耗时。
4. 需要停止监听时右键桌宠选择「暂停交互」。要完全关闭桌面和引擎，选择「退出程序」。

<details>
<summary>离线验证与故障排查</summary>

以下检查使用模拟服务或本地数据，无需真实 API 密钥。先在虚拟环境安装测试依赖。

```powershell
.\engine\.venv\Scripts\python.exe -m pip install pytest
$env:PYTHONPATH = 'engine/src;tests/evaluation'
$env:PYTHONUTF8 = '1'
.\engine\.venv\Scripts\python.exe -B tests/vision_tool_smoke.py
.\engine\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider tests/evaluation
```

- 在项目根目录运行 `npm.cmd --prefix apps/desktop run build` 检查桌面构建。运行 `.\engine\.venv\Scripts\python.exe -B tests/runtime_core_smoke.py` 验证轮次状态和取消逻辑。
- 按「最近一轮诊断」中的 ID 对照 `logs/engine.jsonl` 与 `logs/desktop.jsonl`。开发版可在启动前设置 `$env:COMPANION_ENABLE_FAULTS = '1'` 来模拟阶段失败。完成后执行 `Remove-Item Env:COMPANION_ENABLE_FAULTS` 并重启。

</details>

## 后续计划

- [ ] **改善跨会话回忆。** 在记忆评测中，保留关键词时命中 12/12，大幅换词后为 0/12。对比全文检索与语义召回，同时检查无答案问题的误召回。
- [ ] **定位混合检索的尾延迟。** 分别计时查询向量生成、SQLite 召回、融合和重排，复测 P95 与多证据覆盖率。
- [ ] **补齐实机对照。** 固定设备、模型和问题，对比闲聊、知识检索和看图问答的首声、插话停播时间以及 CPU 和内存占用。
- [ ] **完善 Windows 发布流程。** 验证安装、首次配置、异常恢复和退出清理。

## 使用与版权声明

本项目为个人开发的非官方应用，与游戏官方无隶属关系。游戏接入限于读取已连接窗口的画面，不读取游戏内存、不注入输入、不执行自动操作。

游戏名称、角色、图像及引用资料的权利归各自权利人所有。仓库尚未指定开源许可证。使用云端模型服务可能产生费用，配置密钥请仅保留在本机。

### 数据去向

- **麦克风与画面**　首次授权后，后续启动会自动恢复语音陪伴，切换应用也可继续监听。暂停状态会保留。本地检测到开口后发送本轮音频到识别服务。连接游戏后，识图请求可发送本轮截图或裁剪区域。原始音频和截图在内存中处理。
- **问答与记忆**　转写、相关上下文与工具证据可发送给回答模型，回复交给语音合成服务。问答文字保存在 Electron 用户数据目录的 `rag` 子目录，可在「记忆与回顾」查看。结束会话会清空短期上下文，持久记录仍在。
- **后台提炼**　默认同一会话积累 8 条未整理消息后，会把该批文字发给云端模型提炼记忆。设置 `COMPANION_MEMORY_DIGEST=0` 并重启可关闭后台提炼，本机对话记录仍会保存。详见[授权界面](apps/desktop/src/renderer/companion/privacy.tsx)与[提炼任务](engine/src/companion_engine/rag/ingest/digest.py)。
