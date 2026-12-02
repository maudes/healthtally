# Model defaults, checked on a private in-memory database
import time

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.models.umixin import Base
from backend.models.user import User


@pytest.fixture()
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()
    engine.dispose()


def test_timestamps_are_set_per_row(db):
    first = User(email="first@example.com")
    db.add(first)
    db.commit()

    time.sleep(0.05)

    second = User(email="second@example.com")
    db.add(second)
    db.commit()

    # Used to be one value shared by every row, fixed at import time
    assert second.created_at > first.created_at
    assert second.updated_at > first.updated_at


def test_updated_at_moves_on_update(db):
    user = User(email="update@example.com")
    db.add(user)
    db.commit()
    created = user.updated_at

    time.sleep(0.05)
    user.is_verified = True
    db.commit()

    assert user.updated_at > created
