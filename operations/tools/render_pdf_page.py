from __future__ import annotations

import argparse
from pathlib import Path

import pypdfium2


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--page", type=int, default=1)
    parser.add_argument("--dpi", type=float, default=144.0)
    args = parser.parse_args()
    if args.page < 1:
        raise ValueError("page must be one-based")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    document = pypdfium2.PdfDocument(str(args.input.resolve()))
    try:
        page = document[args.page - 1]
        try:
            image = page.render(
                scale=args.dpi / 72.0,
                may_draw_forms=True,
            ).to_pil()
            image.save(args.output, format="PNG")
        finally:
            page.close()
    finally:
        document.close()
    print(args.output.resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
