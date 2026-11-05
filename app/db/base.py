"""Declarative base shared by all models (spec.md §5)."""

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Base class for every model. Models declare their own columns."""
