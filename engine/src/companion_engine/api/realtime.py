import asyncio
from uuid import UUID

from fastapi import FastAPI, WebSocket

from ..protocol import PROTOCOL, authorized
from ..providers.streaming_asr import StreamingAsrConfig
from ..runtime.conversation import Conversation, conversation_for
from ..runtime.voice_session import VoiceSession


def install_realtime(app: FastAPI, token: str):
    """WebSocket 是唯一入口：客户端自己生成 session_id 后直接连接。"""

    @app.websocket("/api/v1/realtime/{session_id}")
    async def realtime(socket: WebSocket, session_id: UUID):
        if not authorized(list(socket.scope.get("subprotocols", [])), token):
            await socket.close(code=1008)
            return
        conversation = conversation_for(app.state, session_id)
        if conversation is None:
            busy = app.state.conversation
            if busy is not None and busy.realtime_connected:
                await socket.close(code=1008)
                return
            if busy is not None:
                busy.close()
            conversation = Conversation(
                id=session_id,
                speech_adapter=app.state.speech_adapter,
                rag_store=getattr(app.state, "rag_store", None),
                knowledge_store=getattr(app.state, "knowledge_store", None),
                asr_lexicon=getattr(app.state, "asr_lexicon", None),
            )
            app.state.conversation = conversation
        if conversation.realtime_connected:
            await socket.close(code=1008)
            return
        conversation.realtime_connected = True
        reader = None
        closed = None
        try:
            await socket.accept(subprotocol=PROTOCOL)
            asr_config = StreamingAsrConfig.from_environment()
            await socket.send_json({
                "type": "ready", "asr_available": asr_config is not None, "reply_stream": True,
            })
            reader = asyncio.create_task(VoiceSession(socket, conversation, asr_config).run())
            closed = asyncio.create_task(conversation.closed.wait())
            try:
                done, _ = await asyncio.wait((reader, closed), return_when=asyncio.FIRST_COMPLETED)
            except asyncio.CancelledError:
                # 客户端关闭连接时星形服务会取消端点任务；连接已断开，按正常收尾处理。
                reader.cancel()
                await asyncio.gather(reader, return_exceptions=True)
                return
            if closed in done and not reader.done():
                reader.cancel()
                await asyncio.gather(reader, return_exceptions=True)
                await socket.close(code=1000)
            else:
                try:
                    await reader
                except asyncio.CancelledError:
                    # 连接在服务端收尾阶段被取消（客户端关闭 / 进程退出）时不再向上抛。
                    pass
        finally:
            conversation.realtime_connected = False
            remaining = [task for task in (reader, closed) if task is not None and not task.done()]
            for task in remaining:
                task.cancel()
            await asyncio.gather(*remaining, return_exceptions=True)
