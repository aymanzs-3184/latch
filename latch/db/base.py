"""Declarative base, naming convention and helpers shared by every model partition."""

from datetime import datetime
from enum import Enum
from typing import Any

import sqlalchemy as sa
from sqlalchemy import MetaData
from sqlalchemy.dialects.postgresql import JSONB, TIMESTAMP
from sqlalchemy.orm import DeclarativeBase

NAMING = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}  # deterministic names -> autogenerate diffs are stable across machines

PARTITIONS = ("core", "legal", "clauses", "evaluation")


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING)
    type_annotation_map = {  # noqa: RUF012 — SQLAlchemy reads this class attribute
        dict[str, Any]: JSONB,
        datetime: TIMESTAMP(timezone=True),
    }


def partition(name: str, *args: object) -> tuple[object, ...]:
    """__table_args__ helper: tags a table with its migration branch."""
    assert name in PARTITIONS, name
    return (*args, {"info": {"partition": name}})


def pg_enum(enum_cls: type[Enum], name: str) -> sa.Enum:
    """Native PG ENUM storing .value strings.

    create_type=False: migrations create types explicitly (autogenerate handles them badly).
    """
    return sa.Enum(
        enum_cls,
        name=name,
        values_callable=lambda e: [m.value for m in e],
        native_enum=True,
        create_type=False,
        validate_strings=True,
    )
