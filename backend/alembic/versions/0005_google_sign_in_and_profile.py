"""Google sign-in and the first-sign-in profile form

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-20

Sign-in moved from GitHub to Google:
  - users.google_id: Google's account id, the new login key
  - users.github_id / github_username: now nullable (kept for old rows)
  - name, role, experience_level, languages, goal, team_name, team_size,
    profile_completed_at: answers from the onboarding form

Existing users keep their rows. When they first sign in with Google, the
callback links the Google account to the existing row if the verified
Google email matches users.email (see app/api/auth.py).

Idempotent like 0003: Base.metadata.create_all() on startup may already
have created a fresh users table with these columns.
"""
from alembic import op
import sqlalchemy as sa

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

PROFILE_COLUMNS = [
    sa.Column("name", sa.String(), nullable=True),
    sa.Column("role", sa.String(), nullable=True),
    sa.Column("experience_level", sa.String(), nullable=True),
    sa.Column("languages", sa.JSON(), nullable=True),
    sa.Column("goal", sa.String(), nullable=True),
    sa.Column("team_name", sa.String(), nullable=True),
    sa.Column("team_size", sa.String(), nullable=True),
    sa.Column("profile_completed_at", sa.DateTime(), nullable=True),
]


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    columns = {c["name"] for c in inspector.get_columns("users")}

    if "google_id" not in columns:
        op.add_column("users", sa.Column("google_id", sa.String(), nullable=True))
        op.create_index("ix_users_google_id", "users", ["google_id"], unique=True)

    op.alter_column("users", "github_id", existing_type=sa.String(), nullable=True)
    op.alter_column("users", "github_username", existing_type=sa.String(), nullable=True)

    for column in PROFILE_COLUMNS:
        if column.name not in columns:
            op.add_column("users", column.copy())


def downgrade() -> None:
    for column in reversed(PROFILE_COLUMNS):
        op.drop_column("users", column.name)
    op.drop_index("ix_users_google_id", table_name="users")
    op.drop_column("users", "google_id")
    # github_id / github_username stay nullable: Google-only users have no
    # GitHub identity, so NOT NULL could not be restored without deleting them.
