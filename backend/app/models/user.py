import uuid
from datetime import datetime

from sqlalchemy import Column, String, DateTime, Integer, JSON
from sqlalchemy.dialects.postgresql import UUID

from app.db.session import Base


class User(Base):
    __tablename__ = "users"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # Google's stable account id (the OpenID "sub" claim). Nullable only
    # because accounts created back when sign-in was GitHub have none.
    google_id = Column(String, unique=True, nullable=True, index=True)
    email = Column(String, unique=True, nullable=True)
    avatar_url = Column(String, nullable=True)

    # Legacy GitHub sign-in identity, kept so old rows still have a name.
    github_id = Column(String, unique=True, nullable=True, index=True)
    github_username = Column(String, nullable=True)

    # Answers from the first-sign-in onboarding form (PUT /api/me/profile).
    # profile_completed_at stays NULL until the form is submitted; the
    # frontend sends the user to /welcome while it's NULL.
    name = Column(String, nullable=True)
    role = Column(String, nullable=True)  # see app/api/me.py::Role
    experience_level = Column(String, nullable=True)  # see ExperienceLevel
    languages = Column(JSON, nullable=True)  # list[str]
    goal = Column(String, nullable=True)  # see Goal
    team_name = Column(String, nullable=True)
    team_size = Column(String, nullable=True)  # see TeamSize
    profile_completed_at = Column(DateTime, nullable=True)

    # SaaS plan fields. Plan determines repo + query limits, enforced
    # in app/services/billing.py before any query is processed.
    plan = Column(String, default="free")  # free | pro | team
    stripe_customer_id = Column(String, nullable=True)
    queries_this_month = Column(Integer, default=0)

    created_at = Column(DateTime, default=datetime.utcnow)


def display_name(user) -> str:
    """The name to show other people (community posts, the Team tab)."""
    return (
        getattr(user, "name", None)
        or getattr(user, "github_username", None)
        or (getattr(user, "email", None) or "").split("@")[0]
        or "Unknown"
    )
