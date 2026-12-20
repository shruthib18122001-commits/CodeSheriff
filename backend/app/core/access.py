"""
Repo access rules shared by every router.

- The repo's owner (who connected it) is its mentor/admin: full access,
  including delete, re-index, invites, onboarding notes and the team view.
- A learner (a RepoMember, joined via invite code) can read everything --
  chat, architecture, learning path, community -- but not manage the repo.

Anyone else gets a 404 (not 403), so repo ids don't leak.
"""
from __future__ import annotations

import uuid

from fastapi import HTTPException
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models.onboarding import RepoMember
from app.models.repo import Repo
from app.models.user import User


def member_repo_ids(user: User):
    return select(RepoMember.repo_id).where(RepoMember.user_id == user.id)


def accessible_repos_filter(user: User):
    return or_(Repo.owner_id == user.id, Repo.id.in_(member_repo_ids(user)))


def get_accessible_repo(repo_id: uuid.UUID, user: User, db: Session) -> Repo:
    repo = db.query(Repo).filter(Repo.id == repo_id, accessible_repos_filter(user)).first()
    if repo is None:
        raise HTTPException(status_code=404, detail="Repo not found")
    return repo


def get_owned_repo(repo_id: uuid.UUID, user: User, db: Session) -> Repo:
    repo = db.query(Repo).filter(Repo.id == repo_id, Repo.owner_id == user.id).first()
    if repo is None:
        raise HTTPException(status_code=404, detail="Repo not found")
    return repo


def repo_role(repo: Repo, user: User) -> str:
    return "owner" if repo.owner_id == user.id else "learner"
