"""Build the slide deck: deck.template.html with deck-data.json inlined.

Writes presentation/deck.html and a copy at docs/slides.html for GitHub Pages.
Standard library only. Re-run scripts/export_deck_data.py first if results change.

    python presentation/build_deck.py
"""

from pathlib import Path

HERE = Path(__file__).resolve().parent
PLACEHOLDER = "__DATA__"
OUTPUTS = (HERE / "deck.html", HERE.parent / "docs" / "slides.html")


def main() -> None:
    template = (HERE / "deck.template.html").read_text(encoding="utf-8")
    data = (HERE / "deck-data.json").read_text(encoding="utf-8")
    if template.count(PLACEHOLDER) != 1:
        raise SystemExit(f"deck.template.html must contain {PLACEHOLDER} exactly once")
    if "</script" in data:
        raise SystemExit(
            "deck-data.json contains '</script', which would end the inlined data block early"
        )
    page = template.replace(PLACEHOLDER, data)
    for out in OUTPUTS:
        out.write_text(page, encoding="utf-8")
        print(
            f"wrote {out.relative_to(HERE.parent)} ({out.stat().st_size // 1024} KiB)"
        )


if __name__ == "__main__":
    main()
