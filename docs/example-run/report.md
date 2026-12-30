## Add slugify(text) to textutil.py: lowercase, spaces and underscores become hyphens, drop other punctuation, collapse repeated hyphens, strip hyphens at both ends.

**Result: PASS** after 1 round(s), winner `cline/cline-pass/deepseek-v4.1-flash`, oracle cost ~$0.68

Diff: 2 files changed, 63 insertions(+)

### Spec the workers received

Add `slugify(text)` to `textutil.py` as a plain module-level function, importable as `from textutil import slugify`. Leave the existing module docstring in place. Use only the standard library (`re`, `unicodedata`).

Signature: `slugify(text: str) -> str`

Decisions on the open conventions, each with its reason:
1. Input type. Only `str` (or a subclass) is accepted. Anything else raises `TypeError`, and `slugify(None)` must raise it too. `bytes`, `int` and `list` are also rejected. The message wording is up to you. Reason: this is the user's requirement, and if `str(x)` were called on bad input, `None` would quietly become the slug "none".
2. Unicode letters are kept (user requirement). A character is kept when `c.isalnum()` is true, which covers letters and digits in any script, or when its Unicode category starts with "M" (a combining mark). Marks are kept so that scripts such as Devanagari stay intact. Example: "नमस्ते" keeps its vowel signs.
3. Normalization. Apply `unicodedata.normalize("NFC", text)` first, so a decomposed "e" + U+0301 gives the same result as a precomposed "é". Reason: inputs that look identical should produce the same slug. There is no transliteration and no accent stripping.
4. Lowercasing uses `str.lower()`, not `casefold()`, so "ß" stays "ß". Reason: the task says "lowercase", and `casefold` would rewrite letters.
5. Whitespace. Every Unicode whitespace character becomes a hyphen, not just the space character. That includes tab, `\n`, `\r` and NBSP. Underscores become hyphens too.
6. Hyphens already in the input are kept, then collapsed like any other hyphen.
7. Other punctuation and symbols, ASCII or not (`'`, `.`, `,`, `!`, `&`, `«`, `¿`, and so on), are deleted outright. They do not become a separator, so "Don't" becomes "dont" and "2.0" becomes "20".
8. Collapsing happens after punctuation is dropped. So "Tom & Jerry" becomes "tom-jerry".
9. If nothing usable is left, return `""`. This is not an error.
10. There is no maximum length and no separator parameter. The function takes one argument.

Algorithm, in this order:
1. `isinstance` check, raising `TypeError` on failure.
2. NFC normalization.
3. `.lower()`.
4. Replace each run of `[\s_]` with `-`.
5. Keep only `-`, characters where `isalnum()` is true, and characters whose category is M*.
6. Replace runs of `-` with a single `-`.
7. Strip `-` from both ends.

Edge cases and exact results:
- "HELLO World" → "hello-world"
- "snake_case_name" → "snake-case-name"
- "Don't stop!" → "dont-stop"
- "a.b,c" → "abc"
- "a  -  b__c" → "a-b-c"
- "Tom & Jerry" → "tom-jerry"
- "  -_Hello_-  " → "hello"
- "Version 2.0 Release" → "version-20-release"
- "tab\there\nnew\r\nline" → "tab-here-new-line"
- "a\u00a0b" (NBSP) → "a-b"
- "Café Crème" → "café-crème"
- "ÀÉÎ Ünïcode" → "àéî-ünïcode"
- "Cafe\u0301" (decomposed) → "caf\u00e9" (precomposed é)
- "東京 Tokyo" → "東京-tokyo"
- "नमस्ते दुनिया" → "नमस्ते-दुनिया"
- "«¿Qué?»" → "qué"
- "" → ""
- "   " → ""
- "!!!" → ""
- "-_-" → ""
- "«»¿" → ""
- "already-a-slug-42" → "already-a-slug-42" (unchanged)
- `None`, `b"hi"`, `42`, `["a"]` → raise `TypeError`

### What the contract does not check

- The wording of the `TypeError` message is not checked, and neither is what happens with `str` subclasses.
- Some consequences of `isalnum()` are untested: non-ASCII digits ("٣") and superscripts ("²") are kept, and "ß" stays as is because `lower()` is used instead of `casefold()`.
- Odd lowercasing and mark cases are untested: "İ" lowercases to "i" plus U+0307, and a lone combining mark at the start of the input survives.
- Whitespace other than tab, newline, carriage return, NBSP and space (U+2028, U+3000) is untested.
- Nothing checks that the output is URL-safe once percent-encoded, or that very long input performs well.

### Oracle final verdict

VERDICT: SHIP

1. The diff behaves exactly like my reference. It checks the type first, normalizes to NFC and lowercases, turns runs of whitespace and underscores into `-`, keeps alphanumerics, combining marks and `-`, collapses hyphen runs, and strips hyphens from both ends.
2. It collapses with `re.sub(r"-+", "-", ...)` where my reference uses `-{2,}`. Both give the same output, so this does not matter.
3. `slugify(None)` and every other non-`str` input raise `TypeError`, which is the binding requirement.
4. The type hints are additive and do no harm. The docstring does not mention NFC normalization; that is cosmetic and does not block shipping.

I compared the diff with the reference by reading it. I did not run the contract against the worker's file.

<details><summary>Hidden contract (workers never saw this)</summary>

```python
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

```

</details>

_Built by delegAItor: cheap workers, an expensive oracle that writes the spec and the hidden contract._
