from typing import get_args

from app import rules
from app.domain import Lang, Note, NoteCode, Reply, ReplyKind
from app.replies import render
from tests.helpers import NOW, at


def test_all_messages() -> None:
    for lang in get_args(Lang):
        for kind in get_args(ReplyKind):
            r = Reply(lang=lang, kind=kind, notes=[Note(code=c, word="лук", amount=500) for c in get_args(NoteCode)])
            old = r.model_copy(deep=True)
            assert render(r) and r == old


def test_midnight() -> None:
    r = Reply(
        kind="time",
        lang="kk",
        slots=[rules.find_slot(None, "delivery", at(23, 30), None)],
        data={"now": NOW.isoformat()},
    )
    assert "ертең, 29 желтоқсан, сағат 10:00-де" in render(r)
