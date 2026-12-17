from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .api import router
from .config import settings
from .countries import seed_countries
from .database import SessionLocal
from .seed import init_db, seed_database


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if settings.auto_create_tables:
        await init_db()
    async with SessionLocal() as session:
        if settings.auto_create_tables or settings.auto_seed:
            await seed_countries(session)
        if settings.auto_seed:
            await seed_database(session)
    yield


app = FastAPI(
    title=settings.app_name,
    version=settings.api_version,
    description="美欧青年政治行动、组织、政策回应与传导证据数据接口",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=False,
    allow_methods=["GET"],
    allow_headers=["*"],
)
app.include_router(router)


@app.get("/", include_in_schema=False)
async def root():
    return {
        "name": settings.app_name,
        "version": settings.api_version,
        "documentation": "/docs",
        "api": "/api/v1",
    }
