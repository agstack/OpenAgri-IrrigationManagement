"""Database operations on the service's own accounts."""

from typing import Optional

from sqlalchemy.orm import Session

from core.security import verify_password, get_password_hash
from crud.base import CRUDBase
from models import User
from schemas import UserCreate, UserUpdate


class CrudUser(CRUDBase[User, UserCreate, UserUpdate]):
    """The own accounts: look up by e-mail, check a password, create with a hashed password."""
    def get_by_email(self, db: Session, email: str) -> Optional[User]:
        """The account with this e-mail address, or None."""
        return db.query(User).filter(User.email == email).first()

    def authenticate(self, db: Session, email: str, password: str) -> Optional[User]:
        """The account when the e-mail address and password match, else None."""
        user_db = self.get_by_email(db, email=email)
        if not user_db:
            return None
        if not verify_password(password, user_db.password):
            return None
        return user_db

    def create(self, db: Session, obj_in: UserCreate) -> Optional[User]:
        """Saves a new account with its password hashed; None when the database refuses it."""
        obj_in.password = get_password_hash(obj_in.password)
        return super().create(db=db, obj_in=obj_in)


user = CrudUser(User)
