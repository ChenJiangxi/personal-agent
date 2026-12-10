"""multiturn.py 用的假模型服务：返回 200 以后只发保活行、永远不出字（DeepSeek 出过这种故障），测首字超时。"""
import asyncio

from fastapi import FastAPI
from fastapi.responses import StreamingResponse

app = FastAPI()


@app.post("/chat/completions")
async def completions():
    async def gen():
        while True:
            yield ": keep-alive\n\n"
            await asyncio.sleep(1)
    return StreamingResponse(gen(), media_type="text/event-stream")
