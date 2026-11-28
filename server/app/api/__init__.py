from fastapi import APIRouter

from . import activities, auth, board, chat, docs, files, goals, invites, library, memories, proposals, records

router = APIRouter(prefix="/api")
for module in (auth, chat, board, memories, files, records, invites, proposals, activities, goals, docs, library):
    router.include_router(module.router)
