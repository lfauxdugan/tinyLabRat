import os

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from tinylabrat.config import Settings
from tinylabrat.models import Base, Workspace


@pytest.fixture(autouse=True)
def block_slack_network(monkeypatch):
    def unexpected_call(*args, **kwargs):
        raise AssertionError("Mock each Slack API method used by this test.")

    monkeypatch.setattr("slack_sdk.WebClient.api_call", unexpected_call)


@pytest.fixture
def config():
    return Settings(
        database_url="sqlite://",
        slack_client_id="client",
        slack_client_secret="secret",
        slack_signing_secret="signing",
        token_encryption_key=Fernet.generate_key().decode(),
        public_base_url="https://testserver",
        _env_file=None,
    )


@pytest.fixture(params=["sqlite", "postgres"])
def db(request, config):
    url = os.getenv("TEST_DATABASE_URL") if request.param == "postgres" else "sqlite://"
    if not url:
        pytest.skip("Set TEST_DATABASE_URL to run PostgreSQL integration tests")
    engine = create_engine(
        url,
        **(
            {"connect_args": {"check_same_thread": False}, "poolclass": StaticPool}
            if request.param == "sqlite"
            else {}
        ),
    )
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    with factory.begin() as s:
        for team in ["T1", "T2"]:
            s.add(
                Workspace(
                    id=team,
                    token=Fernet(config.token_encryption_key.encode()).encrypt(b"xoxb-test").decode(),
                    bot_id="BOT",
                    owner_id="LEAD",
                )
            )
    yield factory
    Base.metadata.drop_all(engine)
    engine.dispose()
