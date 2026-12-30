import pytest

from textutil import slugify


def test_lowercases_and_space_becomes_hyphen():
    assert slugify("HELLO World") == "hello-world"


def test_underscores_become_hyphens():
    assert slugify("snake_case_name") == "snake-case-name"


@pytest.mark.parametrize(
    "text, expected",
    [
        ("Don't stop!", "dont-stop"),
        ("a.b,c", "abc"),
        ("«¿Qué?»", "qué"),
    ],
)
def test_punctuation_dropped_without_separator(text, expected):
    assert slugify(text) == expected


@pytest.mark.parametrize(
    "text, expected",
    [
        ("a  -  b__c", "a-b-c"),
        ("Tom & Jerry", "tom-jerry"),
    ],
)
def test_repeated_hyphens_collapse(text, expected):
    assert slugify(text) == expected


def test_hyphens_stripped_at_both_ends():
    assert slugify("  -_Hello_-  ") == "hello"


def test_digits_kept():
    assert slugify("Version 2.0 Release") == "version-20-release"


@pytest.mark.parametrize(
    "text, expected",
    [
        ("tab\there\nnew\r\nline", "tab-here-new-line"),
        ("a\u00a0b", "a-b"),
    ],
)
def test_any_whitespace_becomes_hyphen(text, expected):
    assert slugify(text) == expected


@pytest.mark.parametrize(
    "text, expected",
    [
        ("Café Crème", "café-crème"),
        ("ÀÉÎ Ünïcode", "àéî-ünïcode"),
    ],
)
def test_accented_letters_kept_and_lowercased(text, expected):
    assert slugify(text) == expected


def test_decomposed_input_normalized_to_nfc():
    assert slugify("Cafe\u0301") == "caf\u00e9"


@pytest.mark.parametrize(
    "text, expected",
    [
        ("東京 Tokyo", "東京-tokyo"),
        ("नमस्ते दुनिया", "नमस्ते-दुनिया"),
    ],
)
def test_non_latin_letters_and_marks_kept(text, expected):
    assert slugify(text) == expected


@pytest.mark.parametrize("text", ["", "   ", "!!!", "-_-", "«»¿"])
def test_nothing_usable_returns_empty_string(text):
    assert slugify(text) == ""


def test_existing_slug_unchanged():
    assert slugify("already-a-slug-42") == "already-a-slug-42"


@pytest.mark.parametrize("bad", [None, b"hi", 42, ["a"]])
def test_non_str_raises_type_error(bad):
    with pytest.raises(TypeError):
        slugify(bad)
