"""
Draws the Money Bot icon (the robot's head) and saves:
    assets/icon.png  (512x512, used by the tray and the dashboard)
    assets/icon.ico  (Windows icon with every size Windows needs)

Run it once before building:   py assets\\make_icon.py
Needs Pillow:                  py -m pip install pillow
"""
import os

from PIL import Image, ImageDraw, ImageFilter

HERE = os.path.dirname(os.path.abspath(__file__))
EMERALD = (16, 185, 129)
CYAN = (34, 211, 238)
NAVY = (7, 11, 20)
VISOR = (8, 22, 32)


def lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def draw(size=512):
    s = size / 512
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))

    # Rounded-square background with a soft diagonal gradient.
    bg = Image.new("RGBA", (size, size))
    px = bg.load()
    for y in range(size):
        for x in range(size):
            t = (x + y) / (2 * size)
            px[x, y] = lerp((14, 22, 40), NAVY, t) + (255,)
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, size - 1, size - 1], radius=int(110 * s), fill=255)
    img.paste(bg, (0, 0), mask)

    # Glow behind the head.
    glow = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    ImageDraw.Draw(glow).ellipse([90 * s, 110 * s, 422 * s, 420 * s], fill=EMERALD + (110,))
    glow = glow.filter(ImageFilter.GaussianBlur(40 * s))
    img = Image.alpha_composite(img, glow)
    d = ImageDraw.Draw(img)

    # Antenna.
    d.line([256 * s, 120 * s, 256 * s, 70 * s], fill=(138, 151, 180), width=max(2, int(12 * s)))
    d.ellipse([232 * s, 46 * s, 280 * s, 94 * s], fill=CYAN)
    # Ears.
    d.rounded_rectangle([70 * s, 230 * s, 110 * s, 320 * s], radius=int(16 * s), fill=EMERALD)
    d.rounded_rectangle([402 * s, 230 * s, 442 * s, 320 * s], radius=int(16 * s), fill=EMERALD)
    # Head and visor.
    d.rounded_rectangle([96 * s, 120 * s, 416 * s, 420 * s], radius=int(80 * s), fill=EMERALD)
    d.rounded_rectangle([126 * s, 152 * s, 386 * s, 388 * s], radius=int(58 * s), fill=VISOR)
    # Eyes.
    d.ellipse([170 * s, 200 * s, 230 * s, 272 * s], fill=CYAN)
    d.ellipse([282 * s, 200 * s, 342 * s, 272 * s], fill=CYAN)
    # Smile.
    d.arc([186 * s, 250 * s, 326 * s, 350 * s], start=25, end=155, fill=CYAN, width=max(2, int(14 * s)))
    return img


def main():
    big = draw(512)
    big.save(os.path.join(HERE, "icon.png"))
    big.save(os.path.join(HERE, "icon.ico"), sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print("Saved assets/icon.png and assets/icon.ico")


if __name__ == "__main__":
    main()
