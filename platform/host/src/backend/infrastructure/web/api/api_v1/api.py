from fastapi import APIRouter

from infrastructure.web.api.api_v1.endpoints import health, metrics

api_router = APIRouter()

api_router.include_router(metrics.router, prefix="/metrics", tags=["metrics"])
api_router.include_router(health.router, prefix="/health", tags=["health"])
