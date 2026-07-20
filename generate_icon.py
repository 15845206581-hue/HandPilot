from pathlib import Path

from PIL import Image, ImageDraw


def rounded(draw, box, radius, fill):
    draw.rounded_rectangle(box, radius=radius, fill=fill)


def main() -> None:
    out = Path(__file__).resolve().parent / "src"
    out.mkdir(parents=True, exist_ok=True)
    size = 512
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)

    rounded(draw, (14, 14, 498, 498), 112, (10, 20, 37, 255))
    rounded(draw, (28, 28, 484, 484), 96, (18, 39, 68, 255))

    # Palm and fingers.
    hand = (69, 205, 255, 255)
    rounded(draw, (150, 215, 340, 405), 70, hand)
    rounded(draw, (157, 92, 205, 280), 24, hand)
    rounded(draw, (211, 66, 261, 275), 25, hand)
    rounded(draw, (267, 83, 315, 282), 24, hand)
    rounded(draw, (321, 126, 366, 303), 23, hand)
    draw.polygon([(157, 263), (103, 215), (78, 244), (156, 353)], fill=hand)

    # Cursor arrow.
    arrow = [(302, 264), (421, 329), (366, 348), (401, 414), (366, 433), (330, 365), (286, 408)]
    draw.polygon(arrow, fill=(255, 255, 255, 255))
    draw.line(arrow + [arrow[0]], fill=(18, 39, 68, 255), width=9, joint="curve")

    # Small live indicator.
    draw.ellipse((78, 76, 123, 121), fill=(52, 215, 157, 255))
    draw.ellipse((87, 85, 114, 112), fill=(160, 255, 220, 255))

    png = out / "handpilot.png"
    ico = out / "handpilot.ico"
    image.save(png)
    image.save(ico, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print(png)
    print(ico)


if __name__ == "__main__":
    main()
