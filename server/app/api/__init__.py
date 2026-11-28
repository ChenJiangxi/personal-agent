from fastapi import APIRouter

from . import auth, board, chat, memories

router = APIRouter(prefix="/api")
router.include_router(auth.router)
router.include_router(chat.router)
router.include_router(board.router)
router.include_router(memories.router)
