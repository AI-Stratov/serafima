from fastapi import APIRouter, Request
from prometheus_client import CollectorRegistry, CONTENT_TYPE_LATEST, generate_latest
from starlette.responses import PlainTextResponse

router = APIRouter()


@router.get("/", summary="Метрики проекта")
async def metrics(request: Request) -> PlainTextResponse:
    registry: CollectorRegistry = request.app.state.prometheus_registry
    return PlainTextResponse(generate_latest(registry), media_type=CONTENT_TYPE_LATEST)
