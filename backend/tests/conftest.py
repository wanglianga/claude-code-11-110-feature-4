import os

# 必须在应用导入前指定测试库与调试开关
os.environ["AUCTION_DATABASE_URL"] = (
    "postgresql+psycopg2://ccdev:ccdev@127.0.0.1:5432/auction_test"
)
os.environ["AUCTION_DEBUG"] = "true"

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app import clock as clock_svc
from app import debug_hooks
from app.db import SessionLocal, engine
from app.main import app
from app.models import Base
from app.seed import seed_all


@pytest.fixture()
def db():
    # 拍卖表之间存在回指外键，直接 schema 级重置最稳；
    # 先终止其他残留连接，防止 idle-in-transaction 会话阻塞 DROP
    with engine.begin() as conn:
        conn.execute(
            text("SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                 "WHERE datname = current_database() AND pid <> pg_backend_pid()")
        )
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
        conn.execute(text("CREATE SEQUENCE accept_seq_seq START 1"))
    Base.metadata.create_all(bind=engine)
    session = SessionLocal()
    clock_svc.init_clock(session)
    session.commit()
    seed_all(session)
    session.close()
    debug_hooks.PAUSE_EVENTS.clear()
    debug_hooks.reset_fired()
    yield
    debug_hooks.PAUSE_EVENTS.clear()
    debug_hooks.reset_fired()


@pytest.fixture()
def client(db):
    # 不使用 with，避免触发 lifespan 后台扫描线程，结算由用例显式驱动
    # raise_server_exceptions=False 以便断言崩溃注入产生的 500
    return TestClient(app, raise_server_exceptions=False)


def login(client: TestClient, username: str, password: str) -> dict:
    resp = client.post("/api/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    return {"Authorization": f"Bearer {body['access_token']}"}


@pytest.fixture()
def auth(client):
    class Auth:
        host = login(client, "host", "host123")
        alice = login(client, "alice", "alice123")
        bob = login(client, "bob", "bob123")
        carol = login(client, "carol", "carol123")
        dave = login(client, "dave", "dave123")

    return Auth


def make_item(client, headers, *, start_price=100, increment=10, duration_seconds=600,
              title="测试拍品", idem_key=None):
    import uuid

    payload = {
        "title": title,
        "description": "测试用虚构拍品",
        "start_price": start_price,
        "increment": increment,
        "duration_seconds": duration_seconds,
        "idem_key": idem_key or f"item-{uuid.uuid4().hex[:12]}",
    }
    resp = client.post("/api/items", json=payload, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()
