# SQLAlchemy Declarative Mixin
from sqlalchemy import Column, DateTime
from sqlalchemy.orm import as_declarative, declared_attr
from datetime import datetime, timezone


# as_declarative ~ Base = declarative_base()
@as_declarative()
class Base:
    """
    Base class which provides automated table name
    and surrogate primary key column.
    """
    @declared_attr
    def __tablename__(cls):
        return cls.__name__.lower()


class TimestampMixin:
    # The default must be a callable, so it runs for every new row
    # instead of once when the module is imported
    created_at = Column(
        DateTime,
        default=lambda: datetime.now(timezone.utc),
        nullable=False
    )
    updated_at = Column(
        DateTime,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False
    )
    deleted_at = Column(
        DateTime,
        nullable=True,
    )


# A new Base class for others to inherit from
class AppBase(Base, TimestampMixin):
    __abstract__ = True
