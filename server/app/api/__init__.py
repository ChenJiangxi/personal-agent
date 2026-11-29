from fastapi import APIRouter

from . import activities, agentic, auth, board, chat, docs, files, goals, home, invites, library, memories, proposals, records

router = APIRouter(prefix="/api")
for module in (auth, chat, board, memories, files, records, invites, proposals, activities, goals, docs, library, home, agentic):
    router.include_router(module.router)
