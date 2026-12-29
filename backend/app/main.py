from contextlib import asynccontextmanager
import logging

from fastapi import FastAPI
from starlette.concurrency import run_in_threadpool

from app.execution.execution_manager import ExecutionManager

from app.routers import (
    health,
    sources,
    source_configs,
    target_configs,
    mapping_configs,
    transformations,
    artifacts,
    executions,
)


logger = logging.getLogger(__name__)


# ============================================================
# Application lifecycle
# ============================================================

@asynccontextmanager
async def lifespan(app: FastAPI):

    logger.info(
        "Initializing execution manager."
    )

    execution_manager = ExecutionManager()

    app.state.execution_manager = execution_manager

    recovered_executions = await run_in_threadpool(
        execution_manager.recover_interrupted_executions
    )

    logger.info(
        "Execution startup recovery completed. "
        "Recovered executions: %s",
        len(recovered_executions),
    )

    if execution_manager.is_blocked:

        logger.warning(
            "Execution runtime is blocked: %s",
            execution_manager.get_blocked_reason(),
        )

    else:

        logger.info(
            "Execution manager is ready."
        )

    try:

        yield

    finally:

        logger.info(
            "Application shutdown. Active execution: %s",
            execution_manager.get_active_execution_id(),
        )


# ============================================================
# FastAPI application
# ============================================================

app = FastAPI(
    title="Data Transformation POC",
    version="0.1.0",
    lifespan=lifespan,
)


# ============================================================
# Router registration
# ============================================================

app.include_router(health.router)

app.include_router(sources.router)

app.include_router(source_configs.router)

app.include_router(target_configs.router)

app.include_router(mapping_configs.router)

app.include_router(transformations.router)

app.include_router(artifacts.router)

app.include_router(executions.router)

# ============================================================
# Development commands
# ============================================================

# .venv\Scripts\activate.bat
# python -m uvicorn app.main:app --workers 1