import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from dotenv import load_dotenv
import os

# Read dotenv settings
env = os.getenv("ENV", "development")
load_dotenv(f".env.{env}")

from backend.config.settings import settings
from .db import engine, get_db
from .models.umixin import Base
from backend.routers import (
    auth, profile, record, goal, history, chart, vault, stepup, setup,
    settings as settings_router, exchange,
)
from backend.config.app_config import get_config
from backend.redis_client import get_redis_client
from backend.services.idle_lock import idle_lock
from backend.services.setup_gate import setup_gate
# import .routers all
# Create the FastAPI app instance


def _store_factory():
    # Same store the routes use, including test overrides
    return app.dependency_overrides.get(get_redis_client, get_redis_client)()


@asynccontextmanager
async def lifespan(app: FastAPI):
    async def watch_idle():
        while True:
            await asyncio.sleep(30)
            await idle_lock.check(get_config(), _store_factory)

    if not get_config().setup_completed:
        setup_gate.issue()  # shown in this console for the wizard
    task = asyncio.create_task(watch_idle())
    yield
    task.cancel()


app = FastAPI(
    lifespan=lifespan,
    title="HealthTally API",
    description="Maude's FastAPI/ Health side project.",
    version="0.1.0",
)


@app.middleware("http")
async def idle_auto_lock(request: Request, call_next):
    await idle_lock.check(get_config(), _store_factory)
    if request.url.path != "/api/vault/status":
        idle_lock.touch()
    return await call_next(request)


app.include_router(
    exchange.router,
    prefix="/api/exchange",
    tags=["ExportImport"]
)

app.include_router(
    settings_router.router,
    prefix="/api/settings",
    tags=["Settings"]
)

app.include_router(
    setup.router,
    prefix="/api/setup",
    tags=["Setup"]
)

app.include_router(
    vault.router,
    prefix="/api/vault",
    tags=["Vault"]
)

app.include_router(
    stepup.router,
    prefix="/api/stepup",
    tags=["StepUp"]
)

app.include_router(
    auth.router,
    prefix="/api/auth",
    tags=["Authentication"]
)

app.include_router(
    profile.router,
    prefix="/api/profile",
    tags=["UserProfile"]
)

app.include_router(
    record.router,
    prefix="/api/record",
    tags=["DailyRecord"]
)

app.include_router(
    goal.router,
    prefix="/api/goal",
    tags=["UserGoal"]
)

app.include_router(
    history.router,
    prefix="/api/history",
    tags=["HistoryRecord"]
)

app.include_router(
    chart.router,
    prefix="/api/chart",
    tags=["PandaCharts"]
)

# app.include_router(user.router, prefix="/api", tags=["User Management"])
# 為路由組添加前綴和標籤


@app.get("/")
def health_check():
    return {"status": "ok", "message": f"FastAPI is running in {settings.env}"}


@app.get("/hello")
def say_hello(name: str = "world"):
    return {"greeting": f"Hello, {name}!"}
