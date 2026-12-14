"""
建设工程前期咨询智能分析与报告编制系统 — 数据库引擎与会话管理（SQLAlchemy 同步）。
"""
import sqlite3
from datetime import datetime, timezone

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from sqlalchemy.pool import StaticPool

from .config import settings


def utcnow() -> datetime:
    """返回 naive UTC 当前时间。"""
    return datetime.now(timezone.utc).replace(tzinfo=None)


@event.listens_for(Engine, "connect")
def set_sqlite_pragma(dbapi_connection, connection_record):
    """为 SQLite 连接开启外键级联、busy_timeout 与文件库 WAL 并发优化。"""
    if isinstance(dbapi_connection, sqlite3.Connection):
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON;")
            cursor.execute("PRAGMA busy_timeout=5000;")
            # 仅对落盘数据库开启 WAL（内存库与只读场景自动忽略）
            row = cursor.execute("PRAGMA database_list;").fetchone()
            if row and len(row) >= 3 and row[2]:
                try:
                    cursor.execute("PRAGMA journal_mode=WAL;")
                    cursor.execute("PRAGMA synchronous=NORMAL;")
                except sqlite3.OperationalError:
                    pass
        finally:
            cursor.close()


def make_engine(url: str):
    """按给定 URL 创建引擎；SQLite 追加线程/超时/内存库所需连接参数。"""
    kwargs = {}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False, "timeout": 30}
        if url in ("sqlite://", "sqlite:///:memory:"):
            kwargs["poolclass"] = StaticPool
    return create_engine(url, **kwargs)


class Base(DeclarativeBase):
    """全部 ORM 模型的声明基类。"""


engine = make_engine(settings.database_url)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def create_tables() -> None:
    """创建全部数据表（先导入 models 确保表已注册）。"""
    from . import models  # noqa: F401

    Base.metadata.create_all(bind=engine)


def get_db():
    """FastAPI 依赖：提供请求级数据库会话。"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
