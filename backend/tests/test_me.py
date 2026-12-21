import pytest
from pydantic import ValidationError

from app.api.me import ProfileRequest, get_me, save_profile

VALID = dict(
    name="  Ada Lovelace ",
    role="developer",
    experience_level="senior",
    languages=["Python", " TypeScript ", "python", ""],
    goal="onboard_team",
    team_name="  ",
    team_size="2-10",
)


def test_get_me_reports_incomplete_profile_for_new_user(make_user):
    me = get_me(current_user=make_user())

    assert me.profile_completed is False
    assert me.name == "Octo Cat"
    assert me.languages == []


def test_get_me_falls_back_to_email_when_no_name(make_user):
    me = get_me(current_user=make_user(name=None, email="ada@example.com"))

    assert me.name == "ada"


def test_save_profile_stores_cleaned_answers_and_marks_complete(make_user, fake_db):
    user = make_user()

    me = save_profile(ProfileRequest(**VALID), current_user=user, db=fake_db)

    assert user.name == "Ada Lovelace"
    assert user.languages == ["Python", "TypeScript"]  # trimmed, de-duplicated, blanks dropped
    assert user.team_name is None
    assert (user.role, user.experience_level, user.goal, user.team_size) == ("developer", "senior", "onboard_team", "2-10")
    assert user.profile_completed_at is not None
    assert me.profile_completed is True
    fake_db.commit.assert_called_once()


def test_editing_profile_keeps_original_completion_time(make_user, fake_db):
    user = make_user(profile_completed_at="2026-01-01T00:00:00")

    save_profile(ProfileRequest(**VALID), current_user=user, db=fake_db)

    assert user.profile_completed_at == "2026-01-01T00:00:00"


@pytest.mark.parametrize(
    "override",
    [
        dict(name="   "),
        dict(role="ceo"),
        dict(experience_level="expert"),
        dict(languages=[]),
        dict(languages=["  "]),
        dict(languages=["x" * 41]),
        dict(goal="anything"),
        dict(team_size="1000"),
        dict(name="x" * 101),
    ],
)
def test_profile_request_rejects_invalid_answers(override):
    with pytest.raises(ValidationError):
        ProfileRequest(**{**VALID, **override})
