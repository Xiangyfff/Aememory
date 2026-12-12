# Desktop Voice Assistant

面向 Windows 的多模态语音助手。Electron 管理窗口授权、麦克风和播放，Python 引擎通过本机 WebSocket 处理实时对话。公开版不含特定游戏的知识包、角色设定、媒体或场景识别器。

## 核心代码

- [实时轮次](engine/src/companion_engine/runtime/voice_session.py)处理语音帧、流式识别、取消与断线。
- [回答编排](engine/src/companion_engine/runtime/turn_service.py)组织对话、区域读屏和模型工具调用。
- [会话上下文](engine/src/companion_engine/context/builder.py)按预算选择证据，区分当前画面和历史。
- [本地检索](engine/src/companion_engine/rag/search.py)组合 SQLite 全文索引和向量召回。
- [桌面端](apps/desktop/src/renderer/companion/)管理收音、打断、字幕和设置。

## 本地启动

需要 Windows、Python 3.12 和 Node.js。用 PowerShell 在项目根目录执行。

```powershell
py -3.12 -m venv engine/.venv
engine/.venv/Scripts/python.exe -m pip install -e ./engine
npm.cmd --prefix apps/desktop ci
Copy-Item .env.example .env -NoClobber
```

在本机 .env 中配置语音识别、对话、识图和语音合成服务。请使用自己有权使用的音色和内容。模型服务可能计费。启用云端对话后，窗口截图、语音、对话和相关记忆可能发给已配置的服务。不要提交密钥。首次使用本地向量索引可能需要下载模型。

启动前在同一 PowerShell 会话中指定目标窗口的完整标题。请检查标题是否唯一，并在应用内确认窗口授权。未配置标题时不匹配任何窗口。可通过进程环境变量 COMPANION_SOURCE_HOSTS 设置允许打开的来源域名，多个域名用逗号隔开，默认禁止外链。

```powershell
$env:COMPANION_WINDOW_TITLE = '替换为目标窗口的完整标题'
npm.cmd --prefix apps/desktop start
```

## 构建与检查

```powershell
npm.cmd --prefix apps/desktop run build
Get-ChildItem tests -Filter '*_smoke.py' | ForEach-Object {
    engine/.venv/Scripts/python.exe -B $_.FullName
    if ($LASTEXITCODE) { throw $_.Name }
}
```

测试使用临时存储及模拟服务。真实麦克风、授权窗口和云端模型需要另行验证。
