"""096: a prompt this app shipped takes the one shape; a person's stays.

Her prompts were moved by command each time the code's changed, so their
history says edited. What tells them from a person's edit is the text: 096
knows the shipped ones by digest."""

from hashlib import sha256
from pathlib import Path

import pytest
import sqlalchemy as sa

from alembic import command
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory

HELD = {"finance-voice": "As shipped.", "finance-assistant": "As they put it."}


def test_a_shipped_prompt_moves_and_an_edited_one_stays(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.components.backend.startup import migrations
    from app.services.ai.domains.chat.prompts import SPOKEN_SECTION

    url = migrations._url_for(str(tmp_path / "agents.db"))
    config = migrations._alembic_config(url)
    command.upgrade(config, "095")
    revision = ScriptDirectory.from_config(config).get_revision("096").module
    shipped = sha256(HELD["finance-voice"].encode()).hexdigest()
    monkeypatch.setattr(revision, "SHIPPED", {shipped})

    engine = sa.create_engine(url)
    with engine.begin() as conn:
        for id_, (slug, prompt) in enumerate(HELD.items(), start=1):
            row = {"id": id_, "slug": slug, "prompt": prompt}
            conn.execute(
                sa.text(
                    "INSERT INTO agent (id, slug, name, system_prompt, temperature,"
                    " max_tokens, knowledge_base_ids, is_active, code_mode,"
                    " created_at, updated_at) VALUES (:id, :slug, :slug, :prompt,"
                    " 1.0, 800, '[]', 1, 1, '2026-12-07', '2026-12-07')"
                ),
                row,
            )
            conn.execute(
                sa.text(
                    "INSERT INTO agent_prompt_change (agent_id, system_prompt,"
                    " source, created_at) VALUES (:id, :prompt, 'cli', '2026-12-07')"
                ),
                row,
            )
        with Operations.context(MigrationContext.configure(conn)):
            revision.upgrade()
        now = dict(conn.execute(sa.text("SELECT slug, system_prompt FROM agent")).all())
    engine.dispose()

    assert now == {**HELD, "finance-voice": SPOKEN_SECTION}
