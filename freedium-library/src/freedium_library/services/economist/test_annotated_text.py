"""Economist annotation renderer tests — overlapping spans (bold+italic)."""
from __future__ import annotations

import pytest

from freedium_library.services.economist.economist import EconomistService


@pytest.mark.parametrize(
    "text, annotations, expected",
    [
        # Podcast headings: bold+italic same span, length 17 on 16-char text.
        (
            "Guests and hosts:",
            [
                {"type": "bold", "index": 0, "length": 17},
                {"type": "italic", "index": 0, "length": 17},
            ],
            "**_Guests and hosts:_**",
        ),
        (
            "Topics covered:",
            [
                {"type": "bold", "index": 0, "length": 15},
                {"type": "italic", "index": 0, "length": 15},
            ],
            "**_Topics covered:_**",
        ),
        # Single annotations.
        ("hello", [{"type": "bold", "index": 0, "length": 5}], "**hello**"),
        ("hello", [{"type": "italic", "index": 1, "length": 3}], "h_ell_o"),
        # Link with href.
        (
            "see here",
            [
                {
                    "type": "link",
                    "index": 4,
                    "length": 4,
                    "attributes": [{"name": "href", "value": "https://x.example"}],
                }
            ],
            "see [here](https://x.example)",
        ),
        # Nested: bold outer + link inner.
        (
            "click now",
            [
                {"type": "bold", "index": 0, "length": 9},
                {
                    "type": "link",
                    "index": 0,
                    "length": 5,
                    "attributes": [{"name": "href", "value": "https://x.example"}],
                },
            ],
            "**[click](https://x.example) now**",
        ),
        # Unknown types (drop_caps/scaps) skipped, text unchanged.
        (
            "Some text",
            [
                {"type": "drop_caps", "index": 0, "length": 1},
                {"type": "scaps", "index": 5, "length": 4},
            ],
            "Some text",
        ),
        # Overlong span clamped to text end.
        ("ab", [{"type": "bold", "index": 0, "length": 99}], "**ab**"),
    ],
)
def test_annotated_text(text: str, annotations: list[dict], expected: str) -> None:
    comp = {"text": text, "annotations": annotations}
    assert EconomistService._annotated_text(comp) == expected
