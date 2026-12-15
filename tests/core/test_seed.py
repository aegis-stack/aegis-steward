"""seed_rows: insert what is missing by key, never touch what is there."""

import pytest
from sqlmodel import Session, col, select

from app.core.seed import missing_rows, seed_rows
from app.services.ai.models.agents import ContextModule


def _module(slug: str, text: str = "static") -> dict[str, object]:
    return {"slug": slug, "name": slug, "prompt_content": text, "context_key": slug}


@pytest.mark.queryspy(threshold=3)  # seeds, then reads the rows back
def test_inserts_only_the_missing_rows(db_session: Session) -> None:
    db_session.add(ContextModule(**_module("present")))
    db_session.commit()

    added = seed_rows(
        db_session, ContextModule, "slug", [_module("present"), _module("new")]
    )
    db_session.commit()

    assert [row["slug"] for row in added] == ["new"]
    slugs = sorted(db_session.exec(select(ContextModule.slug)).all())
    assert slugs == ["new", "present"]


@pytest.mark.queryspy(threshold=3)  # seeds, then reads the rows back
def test_an_edited_row_survives_reseeding(db_session: Session) -> None:
    seed_rows(db_session, ContextModule, "slug", [_module("kept", "seeded")])
    db_session.commit()
    row = db_session.exec(select(ContextModule)).one()
    row.prompt_content = "edited"
    db_session.add(row)
    db_session.commit()

    assert seed_rows(db_session, ContextModule, "slug", [_module("kept")]) == []
    assert db_session.exec(select(ContextModule)).one().prompt_content == "edited"


def test_where_scopes_what_counts_as_present(db_session: Session) -> None:
    db_session.add(ContextModule(**_module("inactive"), is_active=False))
    db_session.commit()

    scoped = missing_rows(
        db_session,
        ContextModule,
        "slug",
        [_module("inactive")],
        col(ContextModule.is_active).is_(True),
    )

    assert [row["slug"] for row in scoped] == ["inactive"]


def test_a_key_of_several_columns_is_matched_whole(db_session: Session) -> None:
    """A link row's pair: present only as the pair, and a pair asked for
    twice is one row."""
    db_session.add(ContextModule(**_module("a")))
    db_session.commit()
    rows = [_module("a"), {**_module("a"), "name": "b"}, {**_module("a"), "name": "b"}]

    missing = missing_rows(db_session, ContextModule, ("slug", "name"), rows)

    assert [(row["slug"], row["name"]) for row in missing] == [("a", "b")]
