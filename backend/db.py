# Initiate DB
from fastapi import HTTPException
from sqlalchemy.orm import sessionmaker

from backend.config.app_config import get_config
from backend.config.settings import settings
from backend.db_engine import (
    DatabaseLocked,
    build_engine,
    needs_key,
)

DATABASE_URL = settings.DATABASE_URL

# An encrypted database stays closed until unlock() gets its key
# (the passphrase login, Phase 2 step 5). Otherwise open it right away.
engine = None
SessionLocal = sessionmaker(autocommit=False, autoflush=False)


def unlock(key: bytes = None, config=None) -> None:
    """Open the database and attach it to SessionLocal. `config` is for
    setup, which opens the database before the new settings are saved."""
    global engine
    new_engine = build_engine(config or get_config(), settings.DATABASE_URL, key)
    if engine is not None:
        engine.dispose()
    engine = new_engine
    SessionLocal.configure(bind=engine)


def lock() -> None:
    """Close an encrypted database again (auto-lock, logout)."""
    global engine
    if engine is not None:
        engine.dispose()
        engine = None
    SessionLocal.configure(bind=None)


def is_locked() -> bool:
    return engine is None


if not needs_key(get_config()):
    unlock()


def get_session_factory():
    """For routes that must open a session themselves, because the
    database may still be locked when the request arrives."""
    return SessionLocal


def get_db():
    if is_locked():
        raise HTTPException(status_code=423, detail="Database is locked.")
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

# 每次 API 被呼叫時，FastAPI 會執行 get_db()，開啟一個 DB session
# 路由中的參數 db: Session = Depends(get_db) 就會拿到這個 session
# 執行完後自動關閉，確保資源釋放
