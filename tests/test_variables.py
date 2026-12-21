import pytest

from meatreactor9000.variables import Kind, parse


@pytest.mark.parametrize(
    ("text", "kind", "expected"),
    [
        ("62,3", Kind.NUMBER, 62.3),
        (" -1.5 ", Kind.NUMBER, -1.5),
        ("-1", Kind.INTEGER, -1),
        ("True", Kind.BOOLEAN, True),
        ("False", Kind.BOOLEAN, False),
        ("null", Kind.NUMBER, None),
        ("", Kind.TEXT, None),
        ("08:00", Kind.TEXT, "08:00"),
    ],
)
def test_parse(text, kind, expected):
    assert parse(text, kind) == expected


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("1.234,5", Kind.NUMBER),
        ("1,234,567", Kind.NUMBER),
        ("NaN", Kind.NUMBER),
        ("Infinity", Kind.NUMBER),
        ("hot", Kind.NUMBER),
        ("1.5", Kind.INTEGER),
        ("1", Kind.BOOLEAN),
    ],
)
def test_parse_refuses_to_guess(text, kind):
    with pytest.raises(ValueError):
        parse(text, kind)
