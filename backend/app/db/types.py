"""Reusable column helpers for ORM models.

Money precision is a *schema* property (it defines the column type), not a
runtime tunable, so it is a named constant in ``app.domain.money`` rather than
a Setting. NUMERIC(18, 4) holds amounts up to 99,999,999,999,999.9999 exactly.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Annotated

from sqlalchemy import DateTime, Enum, Numeric, func, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import mapped_column

from app.domain.money import MONEY_PRECISION, MONEY_SCALE

MoneyType = Numeric(MONEY_PRECISION, MONEY_SCALE, asdecimal=True)

UUIDPrimaryKey = Annotated[
    uuid.UUID,
    mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    ),
]

CreatedAt = Annotated[
    datetime,
    mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now()),
]


def enum_column(enum_cls: type[StrEnum], length: int = 32) -> Enum:
    """Store a StrEnum as VARCHAR of its *values*.

    Native PostgreSQL ENUM types are avoided because adding/removing values needs
    awkward migrations; explicit CHECK constraints (declared on each table) give the
    same integrity guarantee and are trivially inspectable.
    """
    return Enum(
        enum_cls,
        native_enum=False,
        create_constraint=False,
        length=length,
        values_callable=lambda members: [m.value for m in members],
        validate_strings=True,
    )
