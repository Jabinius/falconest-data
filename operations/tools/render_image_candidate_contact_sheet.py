from __future__ import annotations

import argparse
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


ROOT = Path(__file__).resolve().parents[2]


def render(manifest_path: Path, output: Path, columns: int = 4) -> Path:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    cell_width, image_height, label_height = 420, 280, 58
    rows = (len(manifest["items"]) + columns - 1) // columns
    sheet = Image.new("RGB", (cell_width * columns, (image_height + label_height) * rows), "white")
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.load_default()
    for index, item in enumerate(manifest["items"]):
        row, column = divmod(index, columns)
        x, y = column * cell_width, row * (image_height + label_height)
        with Image.open(ROOT / item["visual"]["path"]) as opened:
            image = opened.convert("RGB")
            image.thumbnail((cell_width - 16, image_height - 16), Image.Resampling.LANCZOS)
            image_x = x + (cell_width - image.width) // 2
            image_y = y + (image_height - image.height) // 2
            sheet.paste(image, (image_x, image_y))
        label = f"{index + 1:02d} {item['attributes'].get('data_source')} | {item['attributes'].get('language')}"
        draw.text((x + 8, y + image_height + 5), label, fill="#172033", font=font)
        draw.text((x + 8, y + image_height + 25), item["page_id"][:58], fill="#667085", font=font)
        draw.rectangle((x, y, x + cell_width - 1, y + image_height + label_height - 1), outline="#d9e0ea")
    output.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(output, "PNG", optimize=True)
    return output


def main() -> None:
    parser = argparse.ArgumentParser(description="Render a visual QA sheet for image candidates.")
    parser.add_argument("manifest", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--columns", type=int, default=4)
    args = parser.parse_args()
    result = render(args.manifest.resolve(), args.output.resolve(), args.columns)
    print(json.dumps({"output": str(result), "bytes": result.stat().st_size}))


if __name__ == "__main__":
    main()
