# AI Game Companion

**面向游戏陪伴的实时多模态语音 Agent。** 在 Windows 桌面上直接开口，就能询问画面细节、查阅游戏资料、接着上次的话题聊。播报时可以随时插话。

> **公开版范围**　仓库保留通用语音、窗口问答、工具调用、记忆和检索源码。下文的场景 OCR、游戏专名纠错、配装规则和相关评测来自完整开发版。公开版未附带特定游戏适配、知识包、媒体素材或内部评测数据。

[项目概览](#项目概览) · [项目演示](#项目演示) · [核心功能](#核心功能) · [系统架构](#系统架构) · [工程实践](#工程实践) · [性能与评测](#性能与评测)<br>
[技术栈](#技术栈) · [目录结构](#目录结构) · [快速开始](#快速开始) · [后续计划](#后续计划) · [使用与版权声明](#使用与版权声明)

## 项目概览

游戏画面不断变化，玩家说的“刚才”和“现在”可能只差几秒。AI Game Companion 将语音、当前画面和近期场景事件放进同一轮对话，让玩家不用切出游戏，也能连续提问。

> **玩家**　刚才打开的是什么界面？<br>
> **追问**　那现在右上角有哪些图标？<br>
> **插话**　等一下，只说最右边那个。

开启本机画面采样后，第一问可以查近期场景记录。第二问需要当前画面，引擎会裁剪本轮截图的右上角交给视觉模型。玩家插话时，桌面先停止播报，引擎取消上一轮任务，再处理新问题。

不连接游戏时也能使用纯语音陪伴。对话模型可按需查询本地知识库或个人记忆，结合近期对话回答问题。

## 项目演示

实机演示视频待补充。可按[快速开始](#快速开始)体验语音打断和区域读屏。

## 核心功能

| 功能 | 使用方式 |
| --- | --- |
| 实时语音 | 直接开口提问，查看转写和回复。听到首段语音后可插话，也可手动中断。 |
| 画面问答 | 问“右上角有哪些图标？”时读取本轮截图对应区域。开启本机采样后，还能追问“刚才打开了什么界面？” |
| 知识检索 | 按问题查询玩法或剧情资料。检索到带链接的资料时，可从回答面板打开来源。 |
| 跨会话记忆 | 回顾本机保存的对话、偏好和共同经历，查看或删除记忆。 |
| 主动交流 | 开启后，伴侣可在空闲时根据近期场景或待回顾的话题开口。玩家说话时优先让路。 |

## 系统架构

Electron 管理窗口授权、采集和播放，Python 引擎管理轮次、上下文和工具。两者通过本机 WebSocket 交换音频、画面与轮次事件。知识检索和记忆存储在本机完成，语音识别、对话生成、视觉理解和语音合成调用云端服务。

会话与工具编排位于 [Runtime](engine/src/companion_engine/runtime/)。完整开发版另外通过游戏适配模块处理专名纠错和玩法规则，并从知识包读取图鉴与攻略。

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

## 工程实践

### 哪些问题交给模型选工具

玩法规则能明确识别的问题先查本地资料，同轮相同查询复用结果。指明屏幕位置的读图问题先[裁剪对应区域](engine/src/companion_engine/runtime/vision_region.py)。其余请求由主模型根据已有证据和本轮可用工具决定是否继续查询。

| 工具 | 获取的证据 |
| --- | --- |
| `look_screen` | 当前截图的概览或细节。复用描述前检查画面变化、场景、时效和请求的细节级别。 |
| `search_gameplay` | 角色配装、养成和游戏机制。明确的单角色选套问题只保留该角色攻略中的推荐段落。 |
| `search_game_lore` | 世界观、地点、剧情和人物关系。 |
| `search_personal_memory` | 玩家过去的偏好、经历和约定，主要依靠全文检索。 |

### 怎样避免把工具调用前的文字念出来

模型可能先输出一句话，随后才请求工具。开放工具时，[生成循环](engine/src/companion_engine/providers/chat.py)会等该次响应结束，确认没有工具调用后再发布正文。这会推迟首次出字。连续三轮仍请求工具时，引擎带上全部结果，禁用工具再请求一次回答。无工具路径保留增量输出。

### 玩家打断后，迟到的结果怎么办

桌面先停止播放，引擎按 `turn_id` 取消识别流和在途任务。提交最终回答前，[轮次执行器](engine/src/companion_engine/runtime/turn_execution.py)再次检查当前轮次，过期结果不再发给桌面。语音合成失败时，玩家仍可阅读已生成的文字。[状态机与取消测试](tests/runtime_core_smoke.py)

### 游戏知识和个人记忆如何分开管理

- [游戏知识库](engine/src/companion_engine/rag/search.py)使用 `knowledge.sqlite3`，通过 RRF 融合 SQLite 全文检索和本地 BGE 向量检索的排名，再按领域规则重排。向量不可用时保留关键词检索。
- [个人记忆库](engine/src/companion_engine/rag/formation/)使用 `rag.sqlite3`。后台抽取候选、核对原文、评分并处理冲突。[上下文构建器](engine/src/companion_engine/context/builder.py)按预算组织会话状态、近期问答和本轮证据，剔除重复或过期内容。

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
