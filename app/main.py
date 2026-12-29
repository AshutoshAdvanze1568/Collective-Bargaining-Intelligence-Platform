"""FastAPI application entry point."""
import logging

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.api import documents, extraction
from app.config import get_settings
from app.exceptions import AppError
from app.schemas import API_PREFIX, ErrorResponse

settings = get_settings()
logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

logging.getLogger("adobe").setLevel(logging.WARNING)

app = FastAPI(title=settings.app_name, version=settings.app_version)
app.include_router(extraction.router, prefix=API_PREFIX)
app.include_router(documents.router, prefix=API_PREFIX)


@app.exception_handler(AppError)
async def handle_app_error(_: Request, exc: AppError) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content=ErrorResponse.from_error(exc).model_dump(mode="json"))


@app.get("/health", tags=["health"])
def health() -> dict[str, object]:
    return {"status": "ok", "app": settings.app_name, "version": settings.app_version,
            "adobe_credentials_configured": settings.credentials_configured}


if __name__ == "__main__":
    uvicorn.run("app.main:app", host=settings.app_host, port=settings.app_port)
