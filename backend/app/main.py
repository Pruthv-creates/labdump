from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.config import get_settings
from app.routers import bundles, files, health, workspaces
from app.schemas.common import err

settings = get_settings()

app = FastAPI(
    title="LabDump API",
    description="Zero-trace file & note sharing backend for LabDump.",
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(Exception)
async def unhandled_exception_handler(_request: Request, _exc: Exception):
    return JSONResponse(status_code=500, content=err("INTERNAL_ERROR"))


app.include_router(health.router)
app.include_router(files.router)
app.include_router(bundles.router)
app.include_router(workspaces.router)
