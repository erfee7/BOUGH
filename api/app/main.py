import os
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Depends

from app.db.connection import init_pool, close_pool
from app.routers import conversations, messages, prompts, generation_presets, models, auth, attachments, tools
from app.security import get_current_user_id
from app.tools import register_all_tools

BOUGH_VERSION = os.getenv("BOUGH_VERSION", "unknown")

# Configure root logger for radical transparency
logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] [%(name)s]: %(message)s",
)
logger = logging.getLogger(__name__)

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Runs before the server starts accepting requests
    logger.info(f"BOUGH {BOUGH_VERSION} starting up...")
    await init_pool()
    register_all_tools()
    yield
    # Runs after the server stops accepting requests
    logger.info("Application shutting down...")
    await close_pool()

app = FastAPI(lifespan=lifespan)

# Register the auth router (public, no guard)
app.include_router(auth.router)

# Register the chat routers and apply the auth guard globally
app.include_router(conversations.router, dependencies=[Depends(get_current_user_id)])
app.include_router(messages.router, dependencies=[Depends(get_current_user_id)])
app.include_router(prompts.router, dependencies=[Depends(get_current_user_id)])
app.include_router(generation_presets.router, dependencies=[Depends(get_current_user_id)])
app.include_router(models.router, dependencies=[Depends(get_current_user_id)])
app.include_router(attachments.router, dependencies=[Depends(get_current_user_id)])
app.include_router(tools.router, dependencies=[Depends(get_current_user_id)])

@app.get("/api/health")
async def health_check():
    return {"status": "healthy", "version": BOUGH_VERSION}