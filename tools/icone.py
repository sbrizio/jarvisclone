"""Genera le icone dell'app web (anelli ciano e nucleo oro su fondo scuro) senza librerie: PNG scritto a mano.
Uso: venv/bin/python tools/icone.py  -> jarvis/web/static/icon-{180,192,512}.png"""
import math
import struct
import zlib
from pathlib import Path

BG, CYAN, GOLD = (3, 8, 14), (79, 216, 255), (242, 184, 75)
# (raggio, spessore) in frazioni del lato: come i cerchi del reattore dell'HUD
RINGS = [(0.40, 0.035), (0.30, 0.02)]
CORE = 0.15


def pixel(x: float, y: float) -> tuple:
    r = math.hypot(x - 0.5, y - 0.5)
    if r <= CORE:
        return GOLD
    for radius, width in RINGS:
        if abs(r - radius) <= width / 2:
            return CYAN
    return BG


def png(size: int) -> bytes:
    rows = b"".join(b"\0" + bytes(c for x in range(size) for c in pixel((x + .5) / size, (y + .5) / size))
                    for y in range(size))

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows, 9)) + chunk(b"IEND", b""))


if __name__ == "__main__":
    out = Path(__file__).resolve().parent.parent / "jarvis/web/static"
    for s in (180, 192, 512):
        (out / f"icon-{s}.png").write_bytes(png(s))
