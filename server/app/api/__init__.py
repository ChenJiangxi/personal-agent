from fastapi import APIRouter

from . import activities, agentic, auth, automations, daily, focus, life, member, referral, search, skill, board, chat, docs, files, goals, home, invites, library, memories, proposals, records

router = APIRouter(prefix="/api")
for module in (auth, chat, board, memories, files, records, invites, proposals, activities, goals, docs, library, home,
               agentic, automations, daily, life, skill, member, focus, referral, search):
    router.include_router(module.router)
