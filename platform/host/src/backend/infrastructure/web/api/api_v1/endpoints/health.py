from fastapi import APIRouter, Request, status
from fastapi.responses import JSONResponse

router = APIRouter()


@router.get("/live", summary="Жив ли процесс")
async def live() -> dict[str, str]:
    return {"status": "alive"}


@router.get("/ready", summary="Готовность принимать трафик")
async def ready(request: Request) -> JSONResponse:
    runtime = getattr(request.app.state, "runtime", None)
    if runtime is not None:
        if runtime.ready:
            return JSONResponse(content={"status": "ready", "scope": "runtime"})
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"status": "not_ready", "scope": "runtime"},
        )
    if getattr(request.app.state, "ready", False):
        return JSONResponse(content={"status": "ready", "scope": "shell"})
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content={"status": "not_ready", "scope": "shell"},
    )
