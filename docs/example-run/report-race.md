## Add parse_duration(text) to textutil.py returning total seconds as int: accepts combined units like '1h30m', '2d', '45s', '1w2d3h4m5s' (w,d,h,m,s; each unit at most once and in descending order), optional surrounding whitespace, case-insensitive; empty, unknown units, repeated or out-of-order units, a bare number or negative values raise ValueError. Also add format_duration(seconds) as the inverse producing the shortest canonical string (0 gives '0s'), with tests in test_textutil.py.

**Result: PASS** after 1 round(s), winner `copilot/mai-code-2-flash`, oracle cost ~$0.54

Diff: 2 files changed, 153 insertions(+), 1 deletion(-)

### Spec the workers received

Add two public functions to `textutil.py`. Keep the existing module docstring. The repo's `test_textutil.py` currently only does `from textutil import *` and there is no `__all__`, so plain module-level functions get exported. Replace that test file with real tests.

Unit table, largest first: w = 604800, d = 86400, h = 3600, m = 60, s = 1.

`parse_duration(text) -> int`
1. If `text` is not a `str`, raise `TypeError`. Covers `int`, `None` and `bytes`. Decision: a wrong type is a caller bug, not a bad value.
2. Call `text.strip()`, which removes leading and trailing whitespace including `\t` and `\n`. Then call `.lower()`, which makes case not matter.
3. If the result is empty, raise `ValueError`. Covers `""` and `"   "`.
4. The whole stripped string must match the regex `(?:([0-9]+)w)?(?:([0-9]+)d)?(?:([0-9]+)h)?(?:([0-9]+)m)?(?:([0-9]+)s)?`. Use `re.fullmatch`. Any mismatch raises `ValueError`. This one regex enforces:
   - every number has a unit, so a bare number like `"0"` or `"42"` is rejected, and so is a trailing bare number like `"1h30"`
   - a unit with no number (`"h"`) is rejected
   - each unit appears at most once, in the order w, d, h, m, s. So `"1h1h"`, `"30m1h"`, `"1d1w"` and `"1m30m"` are rejected.
   - unknown units or suffixes (`"1x"`, `"5ms"`, `"1hr"`, `"1min"`) are rejected
   - signs and decimals (`"-5m"`, `"+5m"`, `"1.5h"`) are rejected, which covers negative values
   - Decision: internal whitespace (`"1h 30m"`) is rejected. Only surrounding whitespace is allowed.
   - Decision: digits must be ASCII `[0-9]`. Do not use `\d`, because it accepts Unicode digits such as `"١h"`.
5. Decision: zero values are allowed (`"0s"` → 0, `"0h0m"` → 0). Leading zeros are allowed (`"01m"` → 60). Values above a unit's normal range are allowed (`"90m"` → 5400, `"100s"` → 100). The task only bans negative values.
6. Return the sum of number × unit factor as a plain `int`.

`format_duration(seconds) -> str`
1. If `seconds` is a `bool` or is not an `int`, raise `TypeError`. Covers `1.0`, `"60"`, `None` and `True`. Decision: `bool` is rejected on purpose even though it is an `int` subclass.
2. If `seconds < 0`, raise `ValueError`.
3. `0` returns `"0s"`.
4. Otherwise, go through w, d, h, m, s and split off each amount with `divmod`. Write each non-zero amount as `<n><unit>` and join them with no separator. The result is lowercase with no zero parts, for example `5400` → `"1h30m"` and `1209600` → `"2w"`. Weeks are the largest unit and are never folded into anything bigger.
5. For every int n ≥ 0, `parse_duration(format_duration(n)) == n`.

Error message text is left open.

Exact examples:
- parse: `"45s"` → 45, `"2d"` → 172800, `"1w"` → 604800, `"3h"` → 10800, `"4m"` → 240, `"1h30m"` → 5400, `"1w2d3h4m5s"` → 788645, `"1d1s"` → 86401, `"  1H30m\t\n"` → 5400, `" 2D "` → 172800
- format: 0 → `"0s"`, 1 → `"1s"`, 59 → `"59s"`, 60 → `"1m"`, 61 → `"1m1s"`, 3600 → `"1h"`, 5400 → `"1h30m"`, 86400 → `"1d"`, 86401 → `"1d1s"`, 604800 → `"1w"`, 788645 → `"1w2d3h4m5s"`, 1209600 → `"2w"`, 10\*\*7 → `"16w3d17h46m40s"`

### What the contract does not check

- Error message text and any exception subclass details. The contract only checks the exception type.
- Input that is a `str` subclass, very long digit strings (Python's int-conversion limit raises `ValueError` anyway), and non-ASCII whitespace other than `\t` and `\n`.
- `format_duration` on `int` subclasses other than `bool`, or on numpy integers.
- Canonical round trip in the other direction: no test checks that `format_duration(parse_duration("90m")) == "1h30m"`.
- Whether `__all__` is defined and how the `test_textutil.py` the workers write is structured.
- I did not run this pytest contract: I'm read-only here, so I wrote no files. I only ran the reference logic in memory. It returned 788645 for `"1w2d3h4m5s"` and `"16w3d17h46m40s"` for 10\*\*7, and it rejected all 19 bad strings I tried.

### Oracle final verdict

VERDICT: SHIP

1. The diff does the same thing as my reference at every step of the spec. It checks the input type, strips and lowercases, rejects empty input, matches the whole string against an ASCII-only `[0-9]` regex, sums the units, rejects `bool` and other non-`int` values in `format_duration`, rejects negatives, returns `"0s"` for zero, and builds the output with `divmod` from weeks down to seconds. I found no difference in behaviour, so all 13 contract tests should pass.
2. The diff you sent covers only `textutil.py`. The task also requires real tests in `test_textutil.py`, so confirm the worker changed that file too. Right now it only contains `from textutil import *`.
3. A small style point, not a blocker: the two new functions have no docstrings, while the module has one. The spec doesn't ask for them.

<details><summary>Hidden contract (workers never saw this)</summary>

```python
import pytest

from textutil import format_duration, parse_duration


@pytest.mark.parametrize(
    "text, expected",
    [("45s", 45), ("2d", 172800), ("1w", 604800), ("3h", 10800), ("4m", 240)],
)
def test_parse_single_units(text, expected):
    assert parse_duration(text) == expected


@pytest.mark.parametrize(
    "text, expected",
    [("1h30m", 5400), ("1w2d3h4m5s", 788645), ("1d1s", 86401)],
)
def test_parse_combined_units_returns_int(text, expected):
    result = parse_duration(text)
    assert result == expected
    assert type(result) is int


@pytest.mark.parametrize(
    "text, expected",
    [("  1H30m\t\n", 5400), (" 2D ", 172800), ("1W2D3H4M5S", 788645)],
)
def test_parse_surrounding_whitespace_and_case(text, expected):
    assert parse_duration(text) == expected


@pytest.mark.parametrize(
    "text, expected",
    [("0s", 0), ("0h0m", 0), ("90m", 5400), ("01m", 60), ("100s", 100)],
)
def test_parse_zero_leading_zero_and_unnormalised(text, expected):
    assert parse_duration(text) == expected


@pytest.mark.parametrize("text", ["", "   ", "\t\n"])
def test_parse_rejects_empty(text):
    with pytest.raises(ValueError):
        parse_duration(text)


@pytest.mark.parametrize("text", ["1x", "5ms", "1hr", "1min", "3y"])
def test_parse_rejects_unknown_units(text):
    with pytest.raises(ValueError):
        parse_duration(text)


@pytest.mark.parametrize("text", ["1h1h", "30m1h", "1s1m", "1d1w", "1m30m"])
def test_parse_rejects_repeated_or_out_of_order_units(text):
    with pytest.raises(ValueError):
        parse_duration(text)


@pytest.mark.parametrize(
    "text",
    ["0", "42", "-5m", "-1h30m", "+5m", "1.5h", "h", "1h30", "1h 30m", "\u0661h"],
)
def test_parse_rejects_malformed_numbers(text):
    with pytest.raises(ValueError):
        parse_duration(text)


@pytest.mark.parametrize("value", [90, None, b"1h"])
def test_parse_rejects_non_str(value):
    with pytest.raises(TypeError):
        parse_duration(value)


@pytest.mark.parametrize(
    "seconds, expected",
    [
        (0, "0s"),
        (1, "1s"),
        (59, "59s"),
        (60, "1m"),
        (61, "1m1s"),
        (3600, "1h"),
        (5400, "1h30m"),
        (86400, "1d"),
        (86401, "1d1s"),
        (604800, "1w"),
        (788645, "1w2d3h4m5s"),
        (1209600, "2w"),
        (10**7, "16w3d17h46m40s"),
    ],
)
def test_format_canonical(seconds, expected):
    assert format_duration(seconds) == expected


def test_format_rejects_negative():
    with pytest.raises(ValueError):
        format_duration(-1)


@pytest.mark.parametrize("value", [1.0, "60", None, True])
def test_format_rejects_non_int(value):
    with pytest.raises(TypeError):
        format_duration(value)


def test_roundtrip():
    values = list(range(0, 2_000_000, 997)) + [59, 60, 3599, 3600, 86399, 604799, 604800]
    for n in values:
        assert parse_duration(format_duration(n)) == n

```

</details>

_Built by delegAItor: cheap workers, an expensive oracle that writes the spec and the hidden contract._
