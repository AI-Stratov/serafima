import os

import uvicorn

APP_TARGET = "infrastructure.web.app:create_app"


def build_config() -> uvicorn.Config:
    host = os.environ.get("WEB_HOST", "127.0.0.1")
    workers = int(os.environ.get("WEB_WORKERS", "1"))
    reload_requested = os.environ.get("WEB_RELOAD", "").strip().lower() in {
        "1",
        "true",
        "yes",
    }
    if workers != 1:
        raise RuntimeError(
            f"WEB_WORKERS={workers} не поддерживается: оболочка запускается с одним worker"
        )
    if reload_requested:
        raise RuntimeError("WEB_RELOAD не поддерживается: запуск без reload")
    return uvicorn.Config(
        APP_TARGET,
        host=host,
        port=5000,
        workers=1,
        reload=False,
        factory=True,
    )


def main() -> None:
    server = uvicorn.Server(build_config())
    server.run()
    if not server.started:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
