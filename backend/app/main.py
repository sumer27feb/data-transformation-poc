
from fastapi import FastAPI

from app.routers import (
    health,
    sources,
    source_configs,
    target_configs,
    mapping_configs,
    transformations,
    artifacts,
)


app = FastAPI(
    title="Data Transformation POC",
    version="0.1.0",
)


app.include_router(health.router)
app.include_router(sources.router)
app.include_router(source_configs.router)
app.include_router(target_configs.router)
app.include_router(mapping_configs.router)
app.include_router(transformations.router)
app.include_router(artifacts.router)


# .venv\Scripts\activate.bat
# python -m uvicorn app.main:app --reload
