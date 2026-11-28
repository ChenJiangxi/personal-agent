from fastapi import APIRouter

from . import auth, board, chat, files, invites, memories, records

router = APIRouter(prefix="/api")
for module in (auth, chat, board, memories, files, records, invites):
    router.include_router(module.router)
