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
