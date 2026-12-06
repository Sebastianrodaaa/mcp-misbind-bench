"""1280×400 pixel-blackletter banner, using bundled public-domain Doré art."""
from pathlib import Path

from matplotlib import font_manager
import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / 'docs/assets'
WIDTH, HEIGHT = 1280, 400
PANEL_WIDTH = 320
TITLE_MARGIN = 32


def engraving(box, fade_right):
    art = Image.open(ASSETS / 'wolf-shepherd.jpg').convert('L').crop(box)
    width = PANEL_WIDTH
    art = art.resize((width, round(art.height * width / art.width)), Image.Resampling.LANCZOS)
    art = art.crop((0, 0, width, HEIGHT))
    values = np.asarray(art, dtype=float) / 255
    ramp = np.linspace(1, 0, width) if fade_right else np.linspace(0, 1, width)
    values *= np.clip(ramp * 1.6, 0, 1)[None, :] ** 1.3
    dithered = Image.fromarray((values * 255).astype('uint8')).convert('1', dither=Image.Dither.FLOYDSTEINBERG)
    return dithered.convert('L')


def pixel_text(text, font, size, scale, ink=232):
    face = ImageFont.truetype(str(font), size)
    left, top, right, bottom = face.getbbox(text)
    plate = Image.new('L', (right - left + 2, bottom - top + 2), 0)
    ImageDraw.Draw(plate).text((1-left, 1-top), text, font=face, fill=255)
    plate = plate.point(lambda v: ink if v > 110 else 0)
    return plate.resize((plate.width * scale, plate.height * scale), Image.Resampling.NEAREST)


def title():
    available = WIDTH - 2 * (PANEL_WIDTH + TITLE_MARGIN)
    for size in range(46, 0, -1):
        name = pixel_text('mcp-misbind-bench', ASSETS / 'PirataOne-Regular.ttf', size, 3)
        if name.width <= available:
            return name
    raise ValueError('title does not fit the black center')


def render():
    out = Image.new('L', (WIDTH, HEIGHT), 0)
    out.paste(engraving((0, 70, 340, 510), True), (0, 0))
    out.paste(engraving((245, 130, 500, 480), False), (WIDTH - PANEL_WIDTH, 0))
    name = title()
    out.paste(name, ((WIDTH - name.width) // 2, 113), name.point(lambda v: 255 if v else 0))
    mono = font_manager.findfont('DejaVu Sans Mono', fallback_to_default=False)
    for i, line in enumerate(('same tool name.', 'different provider.')):
        text = pixel_text(line, mono, 11, 2, ink=175)
        out.paste(text, ((WIDTH-text.width) // 2, 249 + i*32), text.point(lambda v: 255 if v else 0))
    return out.convert('RGB')


def main():
    destination = ROOT / 'docs/screenshots/banner.png'
    destination.parent.mkdir(parents=True, exist_ok=True)
    render().save(destination)
    print(f'Wrote {destination.relative_to(ROOT)} ({WIDTH}x{HEIGHT})')


if __name__ == '__main__':
    main()
