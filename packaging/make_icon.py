"""Draws the app icon (a book on a green tile). Run once: python packaging/make_icon.py"""
from pathlib import Path
from PIL import Image, ImageDraw

SIZE = 1024
here = Path(__file__).parent
image = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
draw = ImageDraw.Draw(image)
draw.rounded_rectangle((40, 40, SIZE - 40, SIZE - 40), radius=210, fill=(28, 91, 79, 255))
# open book
page = (246, 244, 238, 255)
draw.polygon([(512, 330), (512, 770), (230, 700), (230, 270)], fill=page)
draw.polygon([(512, 330), (512, 770), (794, 700), (794, 270)], fill=(228, 224, 211, 255))
draw.line([(512, 330), (512, 770)], fill=(28, 91, 79, 255), width=14)
for i in range(4):
    y = 370 + i * 66
    draw.line([(290, y + 12 * 0), (462, y + 28)], fill=(28, 91, 79, 150), width=14)
    draw.line([(562, y + 28), (734, y)], fill=(28, 91, 79, 150), width=14)
image.save(here / "icon.png")
image.save(here / "icon.ico", sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
