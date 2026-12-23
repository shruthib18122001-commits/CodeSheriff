"""
The signed-in user's own account.

  GET /          who am I, and have I filled in the onboarding form?
  PUT /profile   save the onboarding form (first sign-in; also re-editable)
"""
import uuid
from datetime import datetime
from typing import Literal, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, is_admin
from app.db.session import get_db
from app.models.user import User, display_name

router = APIRouter()

Role = Literal["student", "developer", "team_lead", "maintainer", "other"]
ExperienceLevel = Literal["beginner", "intermediate", "senior"]
Goal = Literal["learn_codebase", "onboard_team", "review_code", "other"]
TeamSize = Literal["just_me", "2-10", "11-50", "51-200", "200+"]

MAX_LANGUAGES = 20
MAX_LANGUAGE_LENGTH = 40


class ProfileRequest(BaseModel):
    name: str = Field(max_length=100)
    role: Role
    experience_level: ExperienceLevel
    languages: list[str] = Field(max_length=MAX_LANGUAGES)
    goal: Goal
    team_name: Optional[str] = Field(default=None, max_length=100)
    team_size: TeamSize

    @field_validator("name")
    @classmethod
    def _name_not_blank(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("Name is required")
        return v

    @field_validator("languages")
    @classmethod
    def _clean_languages(cls, v: list[str]) -> list[str]:
        cleaned: list[str] = []
        for lang in v:
            lang = lang.strip()
            if len(lang) > MAX_LANGUAGE_LENGTH:
                raise ValueError(f"Language names can be at most {MAX_LANGUAGE_LENGTH} characters")
            if lang and lang.lower() not in {c.lower() for c in cleaned}:
                cleaned.append(lang)
        if not cleaned:
            raise ValueError("Pick at least one language")
        return cleaned

    @field_validator("team_name")
    @classmethod
    def _blank_team_is_none(cls, v: Optional[str]) -> Optional[str]:
        return (v or "").strip() or None


class MeResponse(BaseModel):
    id: uuid.UUID
    email: Optional[str]
    name: str
    avatar_url: Optional[str]
    plan: str
    role: Optional[str]
    experience_level: Optional[str]
    languages: list[str]
    goal: Optional[str]
    team_name: Optional[str]
    team_size: Optional[str]
    profile_completed: bool
    is_admin: bool = False


def _to_response(user: User) -> MeResponse:
    return MeResponse(
        id=user.id,
        email=user.email,
        name=display_name(user),
        avatar_url=user.avatar_url,
        plan=user.plan or "free",
        role=user.role,
        experience_level=user.experience_level,
        languages=user.languages or [],
        goal=user.goal,
        team_name=user.team_name,
        team_size=user.team_size,
        profile_completed=user.profile_completed_at is not None,
        is_admin=is_admin(user),
    )


@router.get("", response_model=MeResponse)
def get_me(current_user: User = Depends(get_current_user)):
    return _to_response(current_user)


@router.put("/profile", response_model=MeResponse)
def save_profile(
    payload: ProfileRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    current_user.name = payload.name
    current_user.role = payload.role
    current_user.experience_level = payload.experience_level
    current_user.languages = payload.languages
    current_user.goal = payload.goal
    current_user.team_name = payload.team_name
    current_user.team_size = payload.team_size
    if current_user.profile_completed_at is None:
        current_user.profile_completed_at = datetime.utcnow()
    db.commit()
    db.refresh(current_user)
    return _to_response(current_user)
