"""Pictures made with Pillow: captions, the AI label and demo placeholders."""
import hashlib
import textwrap
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

W, H = 1080, 1920
INK = (27, 20, 38)
FONT = Path(__file__).parent / "static" / "fonts" / "bricolage.woff2"
GROUNDS = [(255, 194, 220), (255, 178, 28), (89, 184, 255), (197, 236, 212), (242, 69, 47)]


def font(size: int, weight: int = 800, width: int = 80):
    f = ImageFont.truetype(str(FONT), size)
    values = {"Weight": weight, "Width": width}
    f.set_variation_by_axes([values.get(_name(a), a["default"]) for a in f.get_variation_axes()])
    return f


def _name(axis) -> str:
    name = axis["name"]
    return name.decode() if isinstance(name, bytes) else name


def caption(text: str, out: Path) -> None:
    """One caption chunk as a full-frame transparent picture."""
    img = Image.new("RGBA", (W, H))
    d = ImageDraw.Draw(img)
    size = 104
    while size > 48 and d.textlength(text, font(size)) > W - 140:
        size -= 6
    d.text((W / 2, H * 0.71), text, font=font(size), fill="white", anchor="mm", stroke_width=9, stroke_fill=INK)
    img.save(out)


def ai_label(name: str, demo: bool, out: Path) -> None:
    img = Image.new("RGBA", (W, H))
    d = ImageDraw.Draw(img)
    text = f"AI-generated. {name} isn't a real person." + (" Demo clip." if demo else "")
    size = 38
    while size > 22 and d.textlength(text, font(size, 650, 90)) > W - 160:
        size -= 2
    f = font(size, 650, 90)
    d.rounded_rectangle((48, 64, 48 + d.textlength(text, f) + 48, 64 + 70), 18, fill=(*INK, 215))
    d.text((72, 99), text, font=f, fill="white", anchor="lm")
    img.save(out)


def demo_frame(prompt: str, out: Path, person: bool) -> None:
    ground = GROUNDS[hashlib.sha256(prompt.encode()).digest()[0] % len(GROUNDS)]
    img = Image.new("RGB", (720, 1280), ground)
    d = ImageDraw.Draw(img)
    if person:
        d.rounded_rectangle((110, 900, 610, 1400), 190, fill=INK)
        d.rounded_rectangle((185, 330, 535, 850), 170, fill="white", outline=INK, width=8)
        for x in (290, 430):
            d.ellipse((x - 30, 520, x + 30, 580), fill=INK)
        d.line((310, 715, 410, 715), fill=INK, width=12)
    else:
        d.ellipse((430, 260, 610, 440), fill="white")
        d.polygon([(0, 900), (250, 520), (470, 900)], fill=INK)
        d.polygon([(300, 900), (530, 620), (720, 900)], fill=(90, 74, 110))
        d.rectangle((0, 900, 720, 1280), fill="white")
    scene = textwrap.shorten(prompt.split("Scene:")[-1].strip(), 90, placeholder="...")
    d.multiline_text((360, 1150 if person else 1090), textwrap.fill(scene, 30), font=font(34, 650, 90),
                     fill="white" if person else INK, anchor="mm", align="center")
    img.save(out, quality=90)


def open_mouth(frame: Path, out: Path) -> None:
    img = Image.open(frame).convert("RGB")
    ImageDraw.Draw(img).ellipse((315, 680, 405, 765), fill=INK)
    img.save(out)
