"""Build the slide deck: deck.template.html with deck-data.json and images/ inlined.

Writes presentation/deck.html and a copy at docs/slides.html for GitHub Pages.
Standard library only. Re-run scripts/export_deck_data.py first if results change.

    python presentation/build_deck.py
"""

import base64
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA_PLACEHOLDER = "__DATA__"
IMAGES_PLACEHOLDER = "__IMAGES__"
OUTPUTS = (HERE / "deck.html", HERE.parent / "docs" / "slides.html")


def load_images() -> dict[str, str]:
    """Every picture as a data URI, keyed "folder/file", e.g. "champions/xayah"."""
    return {
        f"{path.parent.name}/{path.stem}": "data:image/png;base64,"
        + base64.b64encode(path.read_bytes()).decode("ascii")
        for path in sorted((HERE / "images").glob("*/*.png"))
    }


def main() -> None:
    template = (HERE / "deck.template.html").read_text(encoding="utf-8")
    data = (HERE / "deck-data.json").read_text(encoding="utf-8")
    for placeholder in (DATA_PLACEHOLDER, IMAGES_PLACEHOLDER):
        if template.count(placeholder) != 1:
            raise SystemExit(
                f"deck.template.html must contain {placeholder} exactly once"
            )
    if "</script" in data:
        raise SystemExit(
            "deck-data.json contains '</script', which would end the inlined data block early"
        )
    page = template.replace(DATA_PLACEHOLDER, data)
    page = page.replace(IMAGES_PLACEHOLDER, json.dumps(load_images(), indent=0))
    for out in OUTPUTS:
        out.write_text(page, encoding="utf-8")
        print(
            f"wrote {out.relative_to(HERE.parent)} ({out.stat().st_size // 1024} KiB)"
        )


if __name__ == "__main__":
    main()
