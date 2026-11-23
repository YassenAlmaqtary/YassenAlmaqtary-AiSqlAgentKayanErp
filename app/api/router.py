"""Central API router assembling endpoint routers."""

from fastapi import APIRouter

from app.api.endpoints import chat, health

api_router = APIRouter()

# Health is exposed at /health (no version prefix).
api_router.include_router(health.router)

# Versioned endpoints: POST /api/v1/chat
v1_router = APIRouter(prefix="/api/v1")
v1_router.include_router(chat.router)

api_router.include_router(v1_router)