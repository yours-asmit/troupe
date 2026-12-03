"""Flat mask avatars drawn from a persona's name. Plainly not photos of people."""
import hashlib

from markupsafe import Markup

INK = "#1B1426"
COLORS = {"cobalt": "#2B4BEE", "tomato": "#F2452F", "marigold": "#FFB21C", "ink": INK,
          "leaf": "#1E8A50", "sky": "#59B8FF", "wine": "#8E1D45"}
HEADS = {
    "pill": '<rect x="18" y="4" width="64" height="94" rx="32"/>',
    "squircle": '<rect x="8" y="8" width="84" height="86" rx="28"/>',
    "flower": "".join(f'<circle cx="{x}" cy="{y}" r="19"/>' for x, y in
                      [(50, 22), (71, 31), (79, 52), (71, 73), (50, 81), (29, 73), (21, 52), (29, 31)])
              + '<circle cx="50" cy="52" r="30"/>',
    "box": '<rect x="12" y="14" width="76" height="76" rx="9"/><rect x="46" y="2" width="8" height="14" rx="4"/>',
    "leaf": '<path d="M50 2C80 18 92 40 88 62 84 86 68 97 50 97S16 86 12 62C8 40 20 18 50 2Z"/>',
    "dome": '<path d="M8 96V50a42 42 0 0 1 84 0v46Z"/>',
}
CAST = {  # head, colour, eyes, mouth
    "Odo": ("pill", "cobalt", "lid", "flat"), "Tully": ("squircle", "tomato", "wide", "smile"),
    "Crumb": ("flower", "marigold", "wide", "open"), "Brisk": ("box", "ink", "square", "flat"),
    "Fernly": ("leaf", "leaf", "lid", "smile"),
}


def traits(name: str) -> tuple:
    if name in CAST:
        return CAST[name]
    h = hashlib.sha256((name or "?").encode()).digest()
    pick = lambda options, i: list(options)[h[i] % len(options)]
    return (pick(HEADS, 0), pick(COLORS, 1), pick(("wide", "lid", "square"), 2),
            pick(("smile", "flat", "open"), 3))


def color(name: str) -> str:
    return COLORS[traits(name)[1]]


def _eye(x: int, kind: str, fill: str) -> str:
    white = (f'<rect x="{x-10}" y="37" width="20" height="18" rx="4" fill="#fff"/>' if kind == "square"
             else f'<circle cx="{x}" cy="46" r="11" fill="#fff"/>')
    lid = (f'<path d="M{x-12} 46a12 12 0 0 1 24 0Z" fill="{fill}"/><path d="M{x-11} 46h22" stroke="{INK}" '
           'stroke-width="2.5" stroke-linecap="round"/>') if kind == "lid" else ""
    y = 50 if kind == "lid" else 46
    return f'{white}<circle class="pupil" cx="{x}" cy="{y}" r="5" fill="{INK}"/>{lid}'


def svg(name: str, size: int | None = None) -> Markup:
    head, shade, eyes, mouth = traits(name)
    fill = COLORS[shade]
    line = "#fff" if shade in ("ink", "wine", "cobalt") else INK
    mouths = {
        "smile": f'<path d="M38 67q12 12 24 0" fill="none" stroke="{line}" stroke-width="4" stroke-linecap="round"/>',
        "flat": f'<path d="M40 70h20" stroke="{line}" stroke-width="4" stroke-linecap="round"/>',
        "open": f'<path d="M37 64h26a13 13 0 0 1-26 0Z" fill="{line}"/>',
    }
    dims = f' width="{size}" height="{size}"' if size else ""
    return Markup(f'<svg class="mask" viewBox="0 0 100 100"{dims} aria-hidden="true">'
                  f'<g fill="{fill}">{HEADS[head]}</g><g class="eyes">{_eye(36, eyes, fill)}{_eye(64, eyes, fill)}</g>'
                  f'{mouths[mouth]}</svg>')
