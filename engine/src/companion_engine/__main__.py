import argparse
import json
import os
import secrets
import socket
import threading
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import uvicorn
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, Header, HTTPException, Request

from .api.realtime import install_realtime
from .api.memory import router as memory_router
from .api.rag_memory import history_router as rag_history_router, router as rag_memory_router
from .memory.retrieval import Rag
from .speech.contracts import PlainSpeech, SpeechAdapter


def create_app(token: str, rag: Rag | None = None, rag_store=None, knowledge_store=None,
               asr_lexicon=None, character_vision=None, speech_adapter: SpeechAdapter | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        async with httpx.AsyncClient(timeout=25) as client:
            app.state.http_client = client
            threading.Thread(target=app.state.speech_adapter.warm, name="speech-intent", daemon=True).start()
            if character_vision is not None:
                character_vision.warm()
            yield

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.conversation = None
    app.state.speech_adapter = speech_adapter if speech_adapter is not None else PlainSpeech()
    app.state.rag = rag
    app.state.rag_store = rag_store
    app.state.knowledge_store = knowledge_store
    app.state.asr_lexicon = asr_lexicon
    app.state.character_vision = character_vision

    @app.middleware("http")
    async def attach_diagnostics(request: Request, call_next):
        response = await call_next(request)
        trace = getattr(request.state, "trace", None)
        if trace:
            response.headers["X-Companion-Diagnostics"] = json.dumps(trace.metrics, separators=(",", ":"))
        return response

    def authorize(authorization: str = Header(default="")) -> None:
        if not secrets.compare_digest(
            authorization.encode("utf-8"), f"Bearer {token}".encode("utf-8")
        ):
            raise HTTPException(status_code=401, detail="Invalid access token")

    @app.get("/health", dependencies=[Depends(authorize)])
    async def health() -> dict[str, str]:
        return {"status": "ready", "protocol_version": "1"}

    if rag is not None:
        app.include_router(memory_router, dependencies=[Depends(authorize)])
    if rag_store is not None:
        app.include_router(rag_memory_router, dependencies=[Depends(authorize)])
        app.include_router(rag_history_router, dependencies=[Depends(authorize)])
    install_realtime(app, token)
    return app


def start_index_worker(stores, cache) -> None:
    """后台消费索引任务：进程内一个线程，失败不影响主链路。"""
    if os.environ.get("COMPANION_INDEX_WORKER", "1").strip() == "0":
        return
    from .providers.embeddings import Embedder
    from .rag.index import worker

    embedder = Embedder(cache)
    for store in stores:
        store.embedder = embedder

    def loop():
        import time

        time.sleep(8)
        while True:
            stats = []
            for store in stores:
                try:
                    stats.append(worker.drain(store, embedder))
                except Exception:  # noqa: BLE001 - 一个库失败不影响另一个库
                    stats.append({"unavailable": 0, "left": 0})
            if any(item.get("unavailable") for item in stats):
                time.sleep(60)
            elif any(item.get("left") for item in stats):
                time.sleep(1)
            else:
                time.sleep(10)

    threading.Thread(target=loop, name="rag-index", daemon=True).start()
    print(f"COMPANION_INDEX_WORKER=on embed_dir={cache}", flush=True)


def main() -> None:
    load_dotenv(Path(__file__).resolve().parents[3] / ".env")
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--rag-dir", type=Path, default=Path.home() / ".ai-game-companion")
    parser.add_argument("--knowledge-pack", type=Path, default=None,
                        help="本地知识包目录；默认使用仓库内 knowledge/generic")
    parser.add_argument("--prepare-rag", action="store_true")
    parser.add_argument("--rag", action="store_true", help="启用旧版本地记忆检索；接入前默认关闭")
    args = parser.parse_args()
    rag = (Rag(args.rag_dir, Path(__file__).resolve().parents[2] / "knowledge" / "generic.md")
           if args.rag else None)
    # 个人记忆不依赖知识库，始终可用；--rag 只决定要不要加载旧版记忆索引。
    from .rag import RagStore
    from .rag.knowledge import default_pack_dir, open_store as open_knowledge_store, sync as sync_knowledge
    from .rag.index.vector import index_pending
    from .providers.embeddings import Embedder

    rag_dir = args.rag_dir
    store = RagStore(rag_dir / "rag.sqlite3")
    store.migrate()
    knowledge_store = open_knowledge_store(rag_dir)
    pack_dir = args.knowledge_pack or default_pack_dir()
    try:
        synced = sync_knowledge(knowledge_store, pack_dir)
        print(
            "COMPANION_KNOWLEDGE_SYNC=ok"
            f" added={synced['added']} updated={synced['updated']}"
            f" skipped={synced['skipped']} removed={synced['removed']} chunks={synced['chunks']}",
            flush=True,
        )
    except (OSError, ValueError) as exc:
        # 知识包缺失或格式错误时保留个人记忆与空知识库，问答仍可正常降级。
        print(f"COMPANION_KNOWLEDGE_SYNC=failed error={type(exc).__name__}", flush=True)

    embed_dir = Path(os.environ.get("COMPANION_EMBED_DIR") or (rag_dir / "models"))
    if args.prepare_rag:
        embedder = Embedder(embed_dir)
        embedder.prepare()
        knowledge_store.embedder = embedder
        indexed = index_pending(knowledge_store, embedder)
        print(f"Local RAG model and knowledge index ready: {indexed}", flush=True)
        return
    start_index_worker([store, knowledge_store], embed_dir)
    from .rag.maintenance import start_sweep
    start_sweep(store)
    token = os.environ.pop("COMPANION_ENGINE_TOKEN", "")
    if not token:
        parser.error("COMPANION_ENGINE_TOKEN must be set")

    with socket.socket() as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        listener.bind(("127.0.0.1", args.port))
        listener.listen()
        print(f"COMPANION_ENGINE_PORT={listener.getsockname()[1]}", flush=True)
        config = uvicorn.Config(create_app(token, rag, store, knowledge_store),
                                access_log=False, ws_max_size=1_050_000, ws_max_queue=32)
        uvicorn.Server(config).run(sockets=[listener])


if __name__ == "__main__":
    main()
