"""Database model of the service's own accounts (used without GateKeeper)."""

from sqlalchemy import Column, Integer, String

from db.base_class import Base


class User(Base):
    """An own account: an e-mail address and a password hash."""
    __tablename__ = 'user'
    id = Column(Integer, primary_key=True, unique=True, nullable=False)
    email = Column(String,  index=True, unique=True, nullable=False)
    password = Column(String, nullable=False)
