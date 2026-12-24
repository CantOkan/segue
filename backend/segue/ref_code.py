"""The short code by which a playlist that Segue made is found again."""

import secrets
import string

_ALPHABET = string.ascii_lowercase + string.digits


def new_ref_code(taken: set[str]) -> str:
    """A code that is not in `taken`. It is added there."""
    while True:
        code = "".join(secrets.choice(_ALPHABET) for _ in range(8))
        if code not in taken:
            taken.add(code)
            return code


def reference(ref_code: str) -> str:
    """The text that marks a playlist as made for one list of this move."""
    return f"(ref {ref_code})"
