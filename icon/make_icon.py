"""Draws the ArcadeRhythm icon: a white note over glowing equaliser bars on a night card.

    python icon/make_icon.py      (needs pygame-ce)
"""
import os
import struct
from pathlib import Path

os.environ["SDL_VIDEODRIVER"] = "dummy"
import pygame  # noqa: E402

HERE = Path(__file__).resolve().parent
N = 1024
BARS = [(224, 80, 60), (224, 138, 60), (224, 192, 60), (60, 192, 160), (90, 138, 224), (125, 107, 214),
        (192, 80, 192)]
HEIGHTS = [0.34, 0.58, 0.44, 0.72, 0.52, 0.64, 0.38]


def draw() -> pygame.Surface:
    pygame.init()
    s = pygame.Surface((N, N), pygame.SRCALPHA)
    for y in range(N):
        t = y / N
        pygame.draw.line(s, (int(14 + 18 * t), int(16 + 14 * t), int(34 + 36 * t)), (0, y), (N, y))
    glow = pygame.Surface((N, N), pygame.SRCALPHA)
    for r in range(520, 0, -26):
        pygame.draw.circle(glow, (120, 90, 220, int(30 * (1 - r / 520) ** 1.4)), (N // 2, 560), r)
    s.blit(glow, (0, 0))
    w, gap = 96, 26
    x0 = (N - (7 * w + 6 * gap)) // 2
    for i, (c, h) in enumerate(zip(BARS, HEIGHTS)):
        bh = int(h * 620)
        r = pygame.Rect(x0 + i * (w + gap), 900 - bh, w, bh)
        pygame.draw.rect(s, (8, 10, 22), r.move(10, 12), border_radius=26)
        pygame.draw.rect(s, c, r, border_radius=26)
        pygame.draw.rect(s, tuple(min(255, v + 60) for v in c), (r.x, r.y, w, 26), border_radius=13)
    # an eighth note: two heads joined by a beam
    for hx in (370, 650):
        pygame.draw.ellipse(s, (8, 10, 22), (hx - 108 + 10, 610 + 12, 190, 140))
        pygame.draw.ellipse(s, (246, 247, 252), (hx - 108, 610, 190, 140))
        pygame.draw.rect(s, (246, 247, 252), (hx + 54, 230 + (0 if hx == 650 else 30), 40, 440 - (0 if hx == 650 else 30)))
    pygame.draw.polygon(s, (246, 247, 252), [(424, 260), (694, 200), (694, 290), (424, 350)])
    mask = pygame.Surface((N, N), pygame.SRCALPHA)
    pygame.draw.rect(mask, (255, 255, 255, 255), mask.get_rect(), border_radius=190)
    s.blit(mask, (0, 0), special_flags=pygame.BLEND_RGBA_MIN)
    return s


def main():
    big = draw()
    pygame.image.save(big, str(HERE / "ArcadeRhythm-icon.png"))
    pngs = []
    for n in (16, 24, 32, 48, 64, 128, 256):
        p = HERE / f"_{n}.png"
        pygame.image.save(pygame.transform.smoothscale(big, (n, n)), str(p))
        pngs.append((n, p.read_bytes()))
        p.unlink()
    out, at = struct.pack("<HHH", 0, 1, len(pngs)), 6 + 16 * len(pngs)
    for n, data in pngs:
        out += struct.pack("<BBBBHHII", n % 256, n % 256, 0, 0, 1, 32, len(data), at)
        at += len(data)
    (HERE / "ArcadeRhythm.ico").write_bytes(out + b"".join(d for _, d in pngs))


if __name__ == "__main__":
    main()
