"""Dividing an edited text between its parts."""

import pytest

from lahella_cli.parts import PartEdit, split_edit

INTRO, TARGET, ACCESS = "<p>Oma teksti</p>", "<p>Kaikille aikuisille</p>", "<p>Ei esteitä</p>"


@pytest.mark.parametrize(
    "parts, own, new, expected",
    [
        # Nothing but the editor's own markup has changed.
        ([INTRO, TARGET], [1, 0], f'<p dir="ltr">{INTRO[3:]}{TARGET}', []),
        # The same, next to an edit.
        (
            [INTRO, TARGET], [1, 0], f'<p dir="ltr">Uusi teksti</p><p dir="ltr">{TARGET[3:]}',
            [PartEdit("set", 0, "<p>Uusi teksti</p>")],
        ),
        # A new paragraph goes to the neighbour that is not shared, or between them.
        ([INTRO, TARGET], [1, 0], f"{INTRO}<p>Uusi</p>{TARGET}",
         [PartEdit("set", 0, f"{INTRO}<p>Uusi</p>")]),
        ([TARGET, ACCESS], [0, 0], f"{TARGET}<p>Uusi</p>{ACCESS}",
         [PartEdit("insert", 1, "<p>Uusi</p>")]),
        # Of equal parts, the one that is not shared is the one that went away.
        (["<p></p>", "<p></p>", TARGET], [0, 1, 0], f"<p></p>{TARGET}", [PartEdit("delete", 1)]),
        # A shared empty paragraph is no place for new text.
        ([TARGET, "<p></p>"], [0, 0], f"{TARGET}<p></p><p>Uusi</p>",
         [PartEdit("insert", 2, "<p>Uusi</p>")]),
        ([TARGET, INTRO, ACCESS], [0, 1, 0], ACCESS + TARGET + INTRO,
         [PartEdit("order", order=(2, 0, 1))]),
        # One paragraph made of two parts.
        ([INTRO, TARGET, ACCESS], [1, 0, 0], f"{INTRO}<p>Kaikille, kun ei ole esteitä</p>", None),
    ],
)
def test_split(parts, own, new, expected):
    assert split_edit(parts, own, new) == expected
