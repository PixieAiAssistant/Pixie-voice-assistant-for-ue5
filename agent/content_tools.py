"""Content for the Unreal project: make textures, sounds, images and 3D models, then import them.

The second brain (and Pixie herself) can now produce assets, not only edit them. Everything works the same on
every supported Unreal Engine (5.5 – 5.9): files are made in Pixie's own process and brought in through the
editor's AssetImportTask API, which has not changed since UE 4.

  generate_texture  — procedural, free, offline: bricks, tiles, wood, marble, rock, grass, sand, metal, noise… as
                      a tileable PNG set (base color + optional normal / roughness maps). Pure Python, no packages.
  generate_sound    — procedural, free, offline: UI clicks, coins, jumps, lasers, hits, explosions, whooshes, wind,
                      rain, alarms… as a 16-bit WAV.
  generate_image    — a picture from a text prompt with a Google image model on the user's own Gemini key. Google
                      bills image models (no free tier), so it is OFF until the user turns it on in Settings.
  blender           — runs the user's own Blender (if installed) headless with a bpy script and exports FBX/GLB/OBJ.
  ue_import         — imports files (PNG/TGA/JPG/EXR, WAV/OGG, FBX/OBJ/GLB/GLTF) into /Game, sets texture
                      flags (normal maps, masks), and can build a material from a texture set.

Rule of thumb that goes into the prompts: simple, repeating surfaces and short game sounds → procedural (instant,
free, tileable); a specific picture (a poster, a logo, concept art, a face) → generate_image if enabled; a 3D
object → Blender (or a primitive in the editor).
"""

from __future__ import annotations

import array
import base64
import json
import math
import os
import random
import re
import shutil
import struct
import subprocess
import tempfile
import time
import wave
import zlib
from pathlib import Path
from typing import Any, Callable

import licensing

MAX_TEXTURE = 2048
DEFAULT_TEXTURE = 512
SAMPLE_RATE = 44100
MAX_SOUND_SECONDS = 20.0
BLENDER_TIMEOUT = 300
IMAGE_MODELS = ("gemini-2.5-flash-image", "gemini-3.1-flash-image-preview", "gemini-3-pro-image-preview")


# ================================================================================================ where files go
def _project_dir() -> Path | None:
    try:
        from config_loader import load_config
        import ue_versions
        up = ue_versions.find_uproject(load_config().get("ue_project_path"))
        return up.parent if up else None
    except Exception:
        return None


def output_dir() -> Path:
    """<Project>/Saved/PixieGenerated when the project is known (it stays with the project and outside Content,
    so the editor does not auto-import half-written files), else Documents/Pixie Generated."""
    proj = _project_dir()
    base = (proj / "Saved" / "PixieGenerated") if proj else Path(os.path.expanduser("~")) / "Documents" / "Pixie Generated"
    base.mkdir(parents=True, exist_ok=True)
    return base


def _safe_name(name: str, default: str) -> str:
    name = re.sub(r"[^A-Za-z0-9_]+", "_", str(name or "").strip()).strip("_")
    return (name or default)[:60]


def _out_path(name: str, default: str, ext: str, path: str = "") -> Path:
    if path:
        p = Path(os.path.expandvars(os.path.expanduser(str(path))))
        if p.suffix.lower() != ext:
            p = p.with_suffix(ext)
        p.parent.mkdir(parents=True, exist_ok=True)
        return p
    return output_dir() / (_safe_name(name, default) + ext)


# ================================================================================================ PNG / WAV writers
def write_png(path: Path, width: int, height: int, rows: list[bytes], channels: int = 3) -> None:
    """rows: one bytes object per row, `channels` bytes per pixel (3 = RGB, 1 = grey). Stdlib only."""
    color_type = {1: 0, 3: 2, 4: 6}[channels]
    raw = b"".join(b"\x00" + r for r in rows)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, color_type, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))
    path.write_bytes(png)


def write_wav(path: Path, samples: list[float], rate: int = SAMPLE_RATE) -> None:
    peak = max((abs(s) for s in samples), default=0.0) or 1.0
    gain = 0.89 / peak if peak > 0.89 else 1.0
    data = struct.pack("<%dh" % len(samples), *(int(max(-1.0, min(1.0, s * gain)) * 32767) for s in samples))
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(data)


# ================================================================================================ colors
_NAMED = {
    "white": "ffffff", "black": "000000", "grey": "808080", "gray": "808080", "red": "c62828", "green": "2e7d32",
    "blue": "1565c0", "yellow": "f9d71c", "orange": "ef6c00", "brown": "6d4c41", "purple": "6a1b9a", "pink": "ec407a",
    "cyan": "00acc1", "beige": "d7c4a3", "sand": "d8c08a", "rust": "8b3a1a", "gold": "d4a017", "silver": "c0c0c8",
}


def parse_color(text: Any, default: tuple[int, int, int]) -> tuple[int, int, int]:
    s = str(text or "").strip().lower().lstrip("#")
    s = _NAMED.get(s, s)
    if re.fullmatch(r"[0-9a-f]{6}", s):
        return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
    if re.fullmatch(r"[0-9a-f]{3}", s):
        return tuple(int(c * 2, 16) for c in s)  # type: ignore[return-value]
    parts = [p for p in re.split(r"[ ,;]+", s) if p]
    if len(parts) == 3:
        try:
            vals = [float(p) for p in parts]
            if all(v <= 1.0 for v in vals):
                vals = [v * 255 for v in vals]
            return tuple(int(max(0, min(255, v))) for v in vals)  # type: ignore[return-value]
        except ValueError:
            pass
    return default


def _mix(a: tuple, b: tuple, t: float) -> tuple[float, float, float]:
    t = 0.0 if t < 0 else 1.0 if t > 1 else t
    return a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t


# ================================================================================================ noise
class TileNoise:
    """Value noise on a wrapping lattice: every octave tiles across the image edges (seamless textures)."""

    def __init__(self, seed: int) -> None:
        rnd = random.Random(seed)
        self.table = [rnd.random() for _ in range(4096)]

    def _lattice(self, ix: int, iy: int, octave: int) -> float:
        h = (ix * 374761393 + iy * 668265263 + octave * 2147483647) & 0xFFFFFFFF
        h = ((h ^ (h >> 13)) * 1274126177) & 0xFFFFFFFF
        return self.table[h & 4095]

    def grid(self, width: int, height: int, cells: int, octaves: int = 5, persistence: float = 0.5,
             stretch_x: float = 1.0) -> list[list[float]]:
        """fBm in 0..1 for the whole image; `cells` = lattice cells across the image at the first octave."""
        out = [array.array("d", bytes(8 * width)) for _ in range(height)]
        amp, total = 1.0, 0.0
        for o in range(octaves):
            cx = max(1, int(round(cells * (2 ** o) / stretch_x)))
            cy = max(1, int(cells * (2 ** o)))
            # per-column / per-row lattice coordinates and smooth weights, computed once per octave
            xs = []
            for x in range(width):
                fx = x * cx / width
                ix = int(fx)
                t = fx - ix
                xs.append((ix % cx, (ix + 1) % cx, t * t * (3 - 2 * t)))
            lat = [[self._lattice(i, j, o) for i in range(cx)] for j in range(cy)]
            for y in range(height):
                fy = y * cy / height
                iy = int(fy)
                ty = fy - iy
                ty = ty * ty * (3 - 2 * ty)
                r0, r1 = lat[iy % cy], lat[(iy + 1) % cy]
                row = out[y]
                for x, (x0, x1, tx) in enumerate(xs):
                    a = r0[x0] + (r0[x1] - r0[x0]) * tx
                    b = r1[x0] + (r1[x1] - r1[x0]) * tx
                    row[x] += (a + (b - a) * ty) * amp
            total += amp
            amp *= persistence
        inv = 1.0 / total
        for row in out:
            for x in range(width):
                row[x] *= inv
        return out


def _normalize(grid: list[list[float]]) -> None:
    lo = min(min(r) for r in grid)
    hi = max(max(r) for r in grid)
    span = (hi - lo) or 1.0
    for row in grid:
        for x in range(len(row)):
            row[x] = (row[x] - lo) / span


# ================================================================================================ texture patterns
# Each preset: default colors and how to build the height field (0..1) and the color per pixel.
PRESETS: dict[str, dict] = {
    "noise": {"c1": "1e1e22", "c2": "d0d0d8", "rough": (0.4, 0.9)},
    "clouds": {"c1": "5b8fd6", "c2": "ffffff", "rough": (0.9, 1.0)},
    "rock": {"c1": "3d3a36", "c2": "a39e95", "rough": (0.75, 0.95)},
    "sand": {"c1": "b8975a", "c2": "ead6a6", "rough": (0.8, 0.95)},
    "dirt": {"c1": "3b2a1d", "c2": "8a6a4a", "rough": (0.85, 1.0)},
    "grass": {"c1": "24451a", "c2": "79a845", "rough": (0.8, 0.95)},
    "snow": {"c1": "c9d6e6", "c2": "ffffff", "rough": (0.5, 0.8)},
    "lava": {"c1": "1a0500", "c2": "ff7a1a", "rough": (0.3, 0.9)},
    "water": {"c1": "0b3c5d", "c2": "4fb3d9", "rough": (0.05, 0.2)},
    "rust": {"c1": "4a1d0c", "c2": "c0662c", "rough": (0.7, 1.0)},
    "metal": {"c1": "6f7178", "c2": "c9cbd2", "rough": (0.25, 0.45)},
    "marble": {"c1": "e8e6e1", "c2": "5e5a55", "rough": (0.1, 0.3)},
    "wood": {"c1": "6b3f1f", "c2": "b07a45", "rough": (0.55, 0.8)},
    "bricks": {"c1": "8e3b26", "c2": "c8c2b6", "rough": (0.75, 0.95)},
    "tiles": {"c1": "d9d4c7", "c2": "4a4640", "rough": (0.2, 0.7)},
    "planks": {"c1": "7a4a26", "c2": "2b1a0e", "rough": (0.55, 0.85)},
    "checker": {"c1": "202020", "c2": "e0e0e0", "rough": (0.5, 0.5)},
    "stripes": {"c1": "202020", "c2": "f9d71c", "rough": (0.5, 0.5)},
    "dots": {"c1": "1565c0", "c2": "ffffff", "rough": (0.5, 0.5)},
    "gradient": {"c1": "0b0b2e", "c2": "f28c38", "rough": (0.5, 0.5)},
    "hexagons": {"c1": "2b2b33", "c2": "8f8fa0", "rough": (0.3, 0.7)},
}
PATTERNS = tuple(PRESETS)


class _PixelRows(list):
    """Finished rows are packed to bytes at once: 2048×2048 pixels kept as tuples of floats took over 600 MB."""

    def append(self, row) -> None:
        super().append(bytes(0 if c < 0 else 255 if c > 255 else int(c) for px in row for c in px))


def _texture(pattern: str, size: int, c1, c2, scale: float, seed: int) -> tuple[list[bytes], list]:
    """Returns (RGB bytes per row, height[y][x] 0..1)."""
    n = TileNoise(seed)
    w = h = size
    s = max(0.25, min(8.0, float(scale or 1.0)))
    cells = max(1, int(round(4 * s)))
    height: list[list[float]]
    colors = _PixelRows()

    if pattern in ("noise", "clouds", "rock", "sand", "dirt", "grass", "snow", "lava", "water", "rust"):
        octaves = {"clouds": 6, "sand": 4, "water": 4}.get(pattern, 6)
        height = n.grid(w, h, cells, octaves, 0.55 if pattern != "sand" else 0.65)
        _normalize(height)
        detail = n.grid(w, h, cells * 8, 3, 0.5) if pattern in ("rock", "grass", "dirt", "rust", "sand") else None
        for y in range(h):
            row = []
            for x in range(w):
                v = height[y][x]
                if detail is not None:
                    v = 0.7 * v + 0.3 * detail[y][x]
                    height[y][x] = v
                if pattern == "clouds":
                    t = max(0.0, (v - 0.45) * 2.2)
                elif pattern == "lava":
                    t = max(0.0, 1 - abs(v - 0.5) * 6) ** 1.5
                elif pattern == "water":
                    t = (math.sin(v * 18) * 0.5 + 0.5) * 0.6 + v * 0.4
                else:
                    t = v
                row.append(_mix(c1, c2, t))
            colors.append(row)
        return colors, height

    if pattern == "metal":                       # brushed: noise stretched along X
        height = n.grid(w, h, cells * 6, 4, 0.5, stretch_x=24.0)
        _normalize(height)
        grain = n.grid(w, h, cells * 2, 3, 0.5)
        for y in range(h):
            colors.append([_mix(c1, c2, 0.35 + 0.45 * height[y][x] + 0.2 * grain[y][x]) for x in range(w)])
        return colors, height

    if pattern in ("marble", "wood"):
        turb = n.grid(w, h, max(1, cells // 2), 5, 0.55)
        height = [array.array("d", bytes(8 * w)) for _ in range(h)]
        rings = 5 * s
        for y in range(h):
            row = []
            for x in range(w):
                if pattern == "marble":
                    v = math.sin((x / w + y / h) * math.pi * 2 * max(1, round(s * 2)) + turb[y][x] * 9.0)
                    t = (1 - abs(v)) ** 6
                else:
                    # wood grain along Y: tiling stripes bent by turbulence
                    v = math.sin((x / w) * math.pi * 2 * max(2, round(rings)) + turb[y][x] * 6.0)
                    t = 0.5 + 0.5 * v
                    t = t ** 0.7
                height[y][x] = t
                row.append(_mix(c1, c2, t) if pattern == "wood" else _mix(c1, c2, t))
            colors.append(row)
        return colors, height

    if pattern in ("bricks", "tiles", "planks", "checker", "stripes", "dots", "hexagons", "gradient"):
        grain = n.grid(w, h, cells * 4, 4, 0.5)
        height = [array.array("d", bytes(8 * w)) for _ in range(h)]
        rnd = random.Random(seed)
        if pattern == "bricks":
            rows_n = 2 * max(1, int(round(4 * s)))      # even: every other row is shifted, an odd count has a seam
            cols_n = max(1, rows_n // 2)
            mortar = 0.06
            jitter = {(i, j): rnd.uniform(-0.12, 0.12) for i in range(cols_n) for j in range(rows_n)}
        elif pattern == "planks":
            cols_n = max(2, int(round(5 * s)))
            jitter = {i: rnd.uniform(-0.15, 0.15) for i in range(cols_n + 1)}
            wood = n.grid(w, h, cells, 5, 0.55, stretch_x=0.15)
        elif pattern == "tiles":
            cols_n = max(1, int(round(4 * s)))
        for y in range(h):
            row = []
            v_ = y / h
            for x in range(w):
                u = x / w
                g = grain[y][x]
                if pattern == "bricks":
                    fy = v_ * rows_n
                    j = int(fy)
                    fx = u * cols_n + (0.5 if j % 2 else 0.0)
                    i = int(fx)
                    lx, ly = fx - i, fy - j
                    edge = min(lx, 1 - lx) / cols_n * rows_n, min(ly, 1 - ly)     # both in brick heights
                    is_mortar = edge[0] < mortar or edge[1] < mortar
                    if is_mortar:
                        height[y][x] = 0.15 * g
                        row.append(_mix(c2, (60, 60, 60), 0.15 + 0.3 * g))
                    else:
                        k = jitter[i % cols_n, j]        # the brick cut by the right edge goes on at the left one
                        height[y][x] = 0.7 + 0.3 * g
                        base = _mix(c1, (20, 10, 8), 0.25 * g)
                        row.append(tuple(max(0.0, min(255.0, ch * (1 + k))) for ch in base))
                elif pattern == "planks":
                    fx = u * cols_n
                    i = int(fx)
                    lx = fx - i
                    gap = lx < 0.02 or lx > 0.98
                    if gap:
                        height[y][x] = 0.0
                        row.append(tuple(ch * 0.6 for ch in c2))
                    else:
                        t = 0.5 + 0.5 * math.sin(wood[y][x] * 40 + i * 7)
                        height[y][x] = 0.6 + 0.4 * t
                        base = _mix(c1, (c1[0] * 0.6, c1[1] * 0.6, c1[2] * 0.6), t * 0.6 + 0.2 * g)
                        k = jitter.get(i, 0.0)
                        row.append(tuple(max(0.0, min(255.0, ch * (1 + k))) for ch in base))
                elif pattern == "tiles":
                    fx, fy = u * cols_n, v_ * cols_n
                    lx, ly = fx - int(fx), fy - int(fy)
                    e = min(lx, 1 - lx, ly, 1 - ly)
                    if e < 0.035:
                        height[y][x] = 0.1 * g
                        row.append(_mix(c2, (0, 0, 0), 0.2 * g))
                    else:
                        bevel = min(1.0, (e - 0.035) / 0.05)
                        height[y][x] = 0.5 + 0.5 * bevel
                        row.append(_mix(c1, (c1[0] * 0.85, c1[1] * 0.85, c1[2] * 0.85), 0.5 * g + 0.5 * (1 - bevel)))
                elif pattern == "checker":
                    k = max(1, int(round(4 * s)))
                    on = (int(u * k * 2) + int(v_ * k * 2)) % 2
                    height[y][x] = float(on)
                    row.append(_mix(c1, c2, on * 0.95 + 0.05 * g))
                elif pattern == "stripes":
                    k = 2 * max(1, int(round(3 * s)))       # even, or the edges do not meet
                    on = int((u + v_) * k) % 2
                    height[y][x] = float(on)
                    row.append(_mix(c1, c2, on * 0.95 + 0.05 * g))
                elif pattern == "dots":
                    k = max(1, int(round(6 * s)))
                    lx, ly = u * k % 1 - 0.5, v_ * k % 1 - 0.5
                    d = math.sqrt(lx * lx + ly * ly)
                    t = 1.0 if d < 0.28 else max(0.0, 1 - (d - 0.28) * 25)
                    height[y][x] = t
                    row.append(_mix(c1, c2, t))
                elif pattern == "hexagons":
                    k = 2 * max(1, int(round(2 * s)))
                    # axial hex distance on a wrapping grid (odd columns are shifted: an even count keeps it tileable)
                    qx = u * k * 1.5
                    qy = v_ * k * math.sqrt(3)
                    best = 9.0
                    for cxk in range(int(qx / 1.5) - 1, int(qx / 1.5) + 2):
                        for cyk in range(int(qy / math.sqrt(3)) - 1, int(qy / math.sqrt(3)) + 2):
                            cxp = cxk * 1.5
                            cyp = cyk * math.sqrt(3) + (math.sqrt(3) / 2 if cxk % 2 else 0)
                            d = max(abs(qx - cxp) * 0.866 + abs(qy - cyp) * 0.5, abs(qy - cyp))
                            best = min(best, d)
                    t = 1.0 if best < 0.78 else 0.0
                    height[y][x] = t * (0.8 + 0.2 * g)
                    row.append(_mix(c2, c1, 1 - t) if t else _mix(c1, (0, 0, 0), 0.4))
                else:  # gradient
                    t = v_
                    height[y][x] = 0.5
                    row.append(_mix(c1, c2, t + (g - 0.5) * 0.04))
            colors.append(row)
        return colors, height

    raise ValueError("unknown pattern '%s'; use one of: %s" % (pattern, ", ".join(PATTERNS)))


def _normal_rows(height: list[list[float]], strength: float) -> list[bytes]:
    h = len(height)
    w = len(height[0])
    rows = []
    for y in range(h):
        up, mid, dn = height[(y - 1) % h], height[y], height[(y + 1) % h]
        buf = bytearray(w * 3)
        for x in range(w):
            xl, xr = (x - 1) % w, (x + 1) % w
            dx = (up[xr] + 2 * mid[xr] + dn[xr]) - (up[xl] + 2 * mid[xl] + dn[xl])
            dy = (dn[xl] + 2 * dn[x] + dn[xr]) - (up[xl] + 2 * up[x] + up[xr])
            nx, ny, nz = -dx * strength, -dy * strength, 1.0
            inv = 1.0 / math.sqrt(nx * nx + ny * ny + nz * nz)
            # Unreal uses DirectX normal maps: green grows DOWN the image, as y does here
            buf[x * 3] = int((nx * inv * 0.5 + 0.5) * 255)
            buf[x * 3 + 1] = int((ny * inv * 0.5 + 0.5) * 255)
            buf[x * 3 + 2] = int((nz * inv * 0.5 + 0.5) * 255)
        rows.append(bytes(buf))
    return rows


def make_texture(pattern: str, name: str = "", size: int = DEFAULT_TEXTURE, color1: str = "", color2: str = "",
                 scale: float = 1.0, seed: int | None = None, maps: str = "basecolor", normal_strength: float = 4.0,
                 folder: str = "") -> dict:
    pattern = (pattern or "noise").strip().lower().replace(" ", "_")
    aliases = {"brick": "bricks", "tile": "tiles", "plank": "planks", "floor": "planks", "stone": "rock",
               "ground": "dirt", "mud": "dirt", "ice": "snow", "steel": "metal", "iron": "metal", "concrete": "noise",
               "hex": "hexagons", "checkerboard": "checker", "polka": "dots", "sky": "clouds"}
    pattern = aliases.get(pattern, pattern)
    if pattern not in PRESETS:
        raise ValueError("unknown pattern '%s'; use one of: %s" % (pattern, ", ".join(PATTERNS)))
    size = int(size or DEFAULT_TEXTURE)
    size = max(16, min(MAX_TEXTURE, size))
    size = 1 << (size - 1).bit_length() if size & (size - 1) else size     # power of two for mips / streaming
    size = min(size, MAX_TEXTURE)
    preset = PRESETS[pattern]
    c1 = parse_color(color1, parse_color(preset["c1"], (0, 0, 0)))
    c2 = parse_color(color2, parse_color(preset["c2"], (255, 255, 255)))
    seed = int(seed) if seed not in (None, "") else random.randrange(1, 10 ** 6)
    started = time.time()
    colors, height = _texture(pattern, size, c1, c2, scale, seed)
    base = _safe_name(name, "T_%s_%d" % (pattern.capitalize(), seed))
    if not base.startswith("T_"):
        base = "T_" + base
    out_folder = Path(os.path.expandvars(os.path.expanduser(folder))) if folder else output_dir()
    out_folder.mkdir(parents=True, exist_ok=True)
    wanted = {m.strip().lower() for m in re.split(r"[ ,;]+", maps or "basecolor") if m.strip()}
    if "all" in wanted:
        wanted = {"basecolor", "normal", "roughness"}
    wanted.add("basecolor")
    files: dict[str, str] = {}
    path = out_folder / (base + "_BaseColor.png" if len(wanted) > 1 else base + ".png")
    write_png(path, size, size, colors)
    files["basecolor"] = str(path)
    if "normal" in wanted:
        p = out_folder / (base + "_Normal.png")
        write_png(p, size, size, _normal_rows(height, float(normal_strength or 4.0) * size / 512))
        files["normal"] = str(p)
    if "roughness" in wanted:
        lo, hi = preset["rough"]
        p = out_folder / (base + "_Roughness.png")
        write_png(p, size, size, [bytes(int((hi - (hi - lo) * v) * 255) for v in row) for row in height], channels=1)
        files["roughness"] = str(p)
    return {"pattern": pattern, "size": size, "seed": seed, "files": files, "seconds": round(time.time() - started, 1)}


# ================================================================================================ sounds
SOUNDS = ("beep", "click", "ui_confirm", "ui_error", "coin", "jump", "powerup", "laser", "hit", "punch",
          "explosion", "whoosh", "footstep", "door", "alarm", "engine", "wind", "rain", "fire", "magic")


def _env(i: int, n: int, attack: float, release_pow: float = 1.0) -> float:
    t = i / n
    a = min(1.0, t / attack) if attack > 0 else 1.0
    return a * (1 - t) ** release_pow


def make_sound(kind: str, name: str = "", duration: float = 0.0, pitch: float = 1.0, seed: int | None = None,
               volume: float = 0.9, folder: str = "") -> dict:
    kind = (kind or "beep").strip().lower().replace(" ", "_")
    aliases = {"pickup": "coin", "collect": "coin", "shoot": "laser", "gun": "laser", "blaster": "laser",
               "boom": "explosion", "swoosh": "whoosh", "swing": "whoosh", "step": "footstep", "button": "click",
               "confirm": "ui_confirm", "error": "ui_error", "fail": "ui_error", "level_up": "powerup",
               "siren": "alarm", "hum": "engine", "motor": "engine", "spell": "magic", "impact": "hit"}
    kind = aliases.get(kind, kind)
    if kind not in SOUNDS:
        raise ValueError("unknown sound '%s'; use one of: %s" % (kind, ", ".join(SOUNDS)))
    defaults = {"beep": .25, "click": .06, "ui_confirm": .35, "ui_error": .4, "coin": .45, "jump": .35, "powerup": .9,
                "laser": .35, "hit": .25, "punch": .3, "explosion": 1.8, "whoosh": .6, "footstep": .22, "door": .9,
                "alarm": 2.0, "engine": 3.0, "wind": 6.0, "rain": 6.0, "fire": 5.0, "magic": 1.2}
    dur = float(duration or defaults[kind])
    dur = max(0.03, min(MAX_SOUND_SECONDS, dur))
    p = max(0.25, min(4.0, float(pitch or 1.0)))
    seed = int(seed) if seed not in (None, "") else random.randrange(1, 10 ** 6)
    rnd = random.Random(seed)
    n = int(dur * SAMPLE_RATE)
    out = [0.0] * n
    two_pi = 2 * math.pi
    phase = 0.0
    lp = 0.0
    lp2 = 0.0

    def noise() -> float:
        return rnd.uniform(-1.0, 1.0)

    for i in range(n):
        t = i / SAMPLE_RATE
        k = i / n
        s = 0.0
        if kind == "beep":
            phase += two_pi * 880 * p / SAMPLE_RATE
            s = math.sin(phase) * _env(i, n, 0.02, 0.3)
        elif kind == "click":
            s = (noise() * 0.6 + math.sin(two_pi * 2000 * p * t)) * (1 - k) ** 6
        elif kind == "ui_confirm":
            f = (660 if k < 0.45 else 990) * p
            phase += two_pi * f / SAMPLE_RATE
            s = (math.sin(phase) + 0.3 * math.sin(phase * 2)) * _env(i, n, 0.02, 1.5) * 0.7
        elif kind == "ui_error":
            f = (300 if k < 0.5 else 220) * p
            phase += two_pi * f / SAMPLE_RATE
            s = (1.0 if math.sin(phase) > 0 else -1.0) * 0.35 * _env(i, n, 0.01, 0.8)
        elif kind == "coin":
            f = (988 if k < 0.18 else 1319) * p
            phase += two_pi * f / SAMPLE_RATE
            s = (1.0 if math.sin(phase) > 0 else -1.0) * 0.3 * _env(i, n, 0.005, 1.8)
        elif kind == "jump":
            f = (220 + 600 * k ** 0.6) * p
            phase += two_pi * f / SAMPLE_RATE
            s = (2 * (phase / two_pi % 1) - 1) * 0.4 * (1 - k) ** 1.2
        elif kind == "powerup":
            step = int(k * 8)
            f = 440 * (2 ** (step / 6)) * p
            phase += two_pi * f / SAMPLE_RATE
            s = (math.sin(phase) + 0.4 * math.sin(phase * 3)) * 0.5 * _env(i, n, 0.01, 0.6)
        elif kind == "laser":
            f = (1800 * (1 - k) ** 2 + 120) * p
            phase += two_pi * f / SAMPLE_RATE
            s = (1.0 if math.sin(phase) > 0 else -1.0) * 0.35 * (1 - k) ** 1.5
        elif kind in ("hit", "punch"):
            f = (140 if kind == "punch" else 220) * p * (1 - 0.6 * k)
            phase += two_pi * f / SAMPLE_RATE
            lp += (noise() - lp) * 0.3
            s = (math.sin(phase) * 0.9 + lp * 0.8) * (1 - k) ** 5
        elif kind == "explosion":
            cutoff = 0.25 * (1 - k) ** 2 + 0.01
            lp += (noise() - lp) * cutoff
            lp2 += (lp - lp2) * cutoff
            rumble = math.sin(two_pi * 45 * p * t) * (1 - k) ** 3
            s = (lp2 * 3.5 + rumble * 0.6) * min(1.0, k / 0.01) * (1 - k) ** 1.3
        elif kind == "whoosh":
            cutoff = 0.02 + 0.25 * math.sin(math.pi * k) * p
            lp += (noise() - lp) * cutoff
            lp2 += (lp - lp2) * cutoff
            s = lp2 * 3.0 * math.sin(math.pi * k) ** 2
        elif kind == "footstep":
            lp += (noise() - lp) * 0.12
            thump = math.sin(two_pi * 90 * p * t) * (1 - k) ** 8
            s = (lp * 1.5 + thump) * (1 - k) ** 4
        elif kind == "door":
            f = (90 + 40 * math.sin(two_pi * 3 * t)) * p
            phase += two_pi * f / SAMPLE_RATE
            creak = (2 * (phase / two_pi % 1) - 1) * 0.25 * (1 - abs(2 * k - 0.7)) if k < 0.85 else 0.0
            lp += (noise() - lp) * 0.08
            slam = (lp * 2 + math.sin(two_pi * 60 * t)) * max(0.0, 1 - (k - 0.85) * 12) if k >= 0.85 else 0.0
            s = creak + slam
        elif kind == "alarm":
            f = (700 + 300 * (1 if (t * 2) % 1 < 0.5 else 0)) * p
            phase += two_pi * f / SAMPLE_RATE
            s = math.sin(phase) * 0.5
        elif kind == "engine":
            f = (55 + 8 * math.sin(two_pi * 0.7 * t)) * p
            phase += two_pi * f / SAMPLE_RATE
            lp += (noise() - lp) * 0.05
            s = ((2 * (phase / two_pi % 1) - 1) * 0.4 + lp * 0.6) * min(1.0, t / 0.3)
        elif kind == "wind":
            gust = 0.5 + 0.5 * math.sin(two_pi * (0.13 + 0.07 * math.sin(t * 0.3)) * t + 1.3)
            cutoff = 0.01 + 0.04 * gust * p
            lp += (noise() - lp) * cutoff
            lp2 += (lp - lp2) * cutoff
            s = lp2 * 6.0 * (0.4 + 0.6 * gust)
        elif kind == "rain":
            lp += (noise() - lp) * 0.5
            drop = noise() * 0.9 if rnd.random() < 0.0008 * p else 0.0
            lp2 += (drop - lp2) * 0.6
            s = lp * 0.35 + lp2
        elif kind == "fire":
            lp += (noise() - lp) * 0.06
            crackle = noise() * (1.0 if rnd.random() < 0.0015 else 0.0)
            s = lp * 1.2 + crackle
        elif kind == "magic":
            f = (600 + 900 * k + 120 * math.sin(two_pi * 12 * t)) * p
            phase += two_pi * f / SAMPLE_RATE
            s = (math.sin(phase) * 0.5 + math.sin(phase * 1.5) * 0.25) * math.sin(math.pi * k)
        out[i] = s
    # gentle fades on loops so they repeat without clicks
    if kind in ("wind", "rain", "fire", "engine", "alarm"):
        fade = min(n // 4, int(0.05 * SAMPLE_RATE))
        for i in range(fade):
            g = i / fade
            out[i] *= g
            out[n - 1 - i] *= g
    vol = max(0.05, min(1.0, float(volume or 0.9)))
    peak = max(abs(v) for v in out) or 1.0
    out = [v / peak * vol for v in out]
    out_folder = Path(os.path.expandvars(os.path.expanduser(folder))) if folder else output_dir()
    out_folder.mkdir(parents=True, exist_ok=True)
    base = _safe_name(name, "S_%s_%d" % (kind.capitalize(), seed))
    path = out_folder / (base + ".wav")
    write_wav(path, out)
    looping = kind in ("wind", "rain", "fire", "engine", "alarm")
    return {"kind": kind, "seconds": round(dur, 2), "seed": seed, "file": str(path), "loop_friendly": looping}


# ================================================================================================ Google images
def image_generation_enabled(config: dict | None = None) -> bool:
    try:
        if config is None:
            from config_loader import load_config
            config = load_config()
        return bool(config.get("image_generation_enabled", False))
    except Exception:
        return False


def generate_image(prompt: str, name: str = "", aspect: str = "1:1", seamless: bool = False,
                   client_factory: Callable[[], Any] | None = None, config: dict | None = None) -> dict:
    """One picture from Google's image model on the user's key. Raises RuntimeError with a ready explanation."""
    if config is None:
        from config_loader import load_config
        config = load_config()
    if not image_generation_enabled(config):
        raise RuntimeError("image generation through Google is turned off in Pixie's Settings (Google bills image "
                           "models; the free key has no image quota). Use generate_texture for surfaces or ask the "
                           "user to turn it on in Settings → Second brain → Image generation.")
    prompt = str(prompt or "").strip()
    if not prompt:
        raise RuntimeError("give a prompt")
    if seamless:
        prompt += (". Seamless tileable texture, flat even lighting, top-down orthographic view, no perspective, "
                   "no shadows, no text, no borders, fills the whole frame.")
    if client_factory is None:
        def client_factory():
            from google import genai
            from config_loader import api_key
            key = api_key(config)
            if not key:
                raise RuntimeError("no Gemini API key in Pixie's settings")
            return genai.Client(api_key=key)
    try:
        from google.genai import types
    except ImportError:                       # tests / a build without the SDK: plain dict config
        types = None
    client = client_factory()
    models = [str(config.get("image_model") or "").strip()] if config.get("image_model") else []
    models += [m for m in IMAGE_MODELS if m not in models]
    last = ""
    for model in models:
        try:
            if types is not None:
                cfg = types.GenerateContentConfig(response_modalities=["IMAGE", "TEXT"])
                try:
                    cfg.image_config = types.ImageConfig(aspect_ratio=aspect or "1:1")
                except Exception:
                    pass
            else:
                cfg = {"response_modalities": ["IMAGE", "TEXT"], "image_config": {"aspect_ratio": aspect or "1:1"}}
            resp = client.models.generate_content(model=model, contents=prompt, config=cfg)
        except Exception as exc:
            text = str(exc)
            last = text
            low = text.lower()
            if "not found" in low or "404" in low or "not supported" in low:
                continue                                  # try the next model name
            if "429" in low or "quota" in low or "resource_exhausted" in low or "billing" in low:
                raise RuntimeError("Google refused: this key has no image quota (image models need billing on the "
                                   "Google AI Studio project). Use generate_texture instead. Details: " + text[:200])
            raise RuntimeError("Google image model error: " + text[:300])
        for cand in getattr(resp, "candidates", None) or []:
            for part in getattr(getattr(cand, "content", None), "parts", None) or []:
                data = getattr(getattr(part, "inline_data", None), "data", None)
                if data:
                    if isinstance(data, str):
                        data = base64.b64decode(data)
                    mime = getattr(part.inline_data, "mime_type", "image/png") or "image/png"
                    ext = ".jpg" if "jpeg" in mime else ".png"
                    path = _out_path(name, "T_Generated_%d" % int(time.time()), ext)
                    path.write_bytes(data)
                    return {"file": str(path), "model": model, "bytes": len(data)}
        last = "the model returned no image (it may have refused the prompt)"
    raise RuntimeError("no image: " + last[:300])


# ================================================================================================ Blender
def _blender_from_registry() -> list[Path]:
    """Where Windows says Blender is: the program that opens .blend files and the list of installed programs.
    Blender 5 registers itself as "blender.5.3" (older ones as "blendfile"), and it may be installed anywhere, also
    straight into D:\\ — a user with it there was told that Blender is not on the PC."""
    try:
        import winreg
    except ImportError:
        return []
    found: list[Path] = []

    def value(root, key: str, name: str = "") -> str:
        try:
            with winreg.OpenKey(root, key) as k:
                return str(winreg.QueryValueEx(k, name)[0] or "")
        except OSError:
            return ""

    def subkeys(root, key: str) -> list[str]:
        names: list[str] = []
        try:
            with winreg.OpenKey(root, key) as k:
                while True:
                    names.append(winreg.EnumKey(k, len(names)))
        except OSError:
            return names

    hives = (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE)
    for hive in hives:
        for prog in (value(hive, r"SOFTWARE\Classes\.blend"), "blendfile"):
            command = value(hive, rf"SOFTWARE\Classes\{prog}\shell\open\command") if prog else ""
            match = re.match(r'\s*"([^"]+\.exe)"|\s*(\S+\.exe)', command, re.IGNORECASE)
            if match:
                found.append(Path(match.group(1) or match.group(2)).with_name("blender.exe"))
    for hive in hives:
        for base in (r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
                     r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"):
            for name in subkeys(hive, base):
                if value(hive, rf"{base}\{name}", "DisplayName").lower().startswith("blender"):
                    folder = value(hive, rf"{base}\{name}", "InstallLocation").strip('" ')
                    if folder:
                        found.append(Path(folder) / "blender.exe")
    return found


def _blender_from_folders() -> list[Path]:
    """The usual folders, newest version first: Program Files, Steam, and an unpacked .zip on any local drive, on the
    Desktop or in Downloads."""
    def newest(folder: Path, pattern: str) -> list[Path]:
        def version(p: Path):
            return [int(n) for n in re.findall(r"\d+", p.parent.name)]
        try:
            return sorted(folder.glob(pattern), key=version, reverse=True)
        except OSError:
            return []

    candidates: list[Path] = []
    for root in (os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("ProgramFiles(x86)", "")):
        if root:
            candidates += newest(Path(root) / "Blender Foundation", "Blender*/blender.exe")
    steam_roots = [Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Steam"]
    drives = _local_drives()
    for drive in drives:
        steam_roots += [drive / "SteamLibrary", drive / "Steam"]
    candidates += [s / "steamapps" / "common" / "Blender" / "blender.exe" for s in steam_roots]
    for drive in drives:
        candidates.append(drive / "blender.exe")
        candidates += newest(drive, "[Bb]lender*/blender.exe") + newest(drive, "[Bb]lender*/*/blender.exe")
        for folder in ("Program Files", "Programs", "Apps", "Games"):
            candidates += newest(drive / folder, "[Bb]lender*/blender.exe")
    for folder in ("Desktop", "Downloads"):
        candidates += newest(Path.home() / folder, "[Bb]lender*/blender.exe")
    return candidates


def _local_drives() -> list[Path]:
    """Fixed disks only: a missing network drive or an empty card reader would hang the search."""
    drives = []
    try:
        import ctypes
        for letter in "CDEFGHIJKLMNOPQRSTUVWXYZ":
            if ctypes.windll.kernel32.GetDriveTypeW(f"{letter}:\\") == 3:      # DRIVE_FIXED
                drives.append(Path(f"{letter}:/"))
    except Exception:
        pass
    return drives


BLENDER_MISSING = ("Blender was not found on this PC (looked at the .blend file type, the installed programs, PATH, Program "
                   "Files, Steam and the usual folders on every local disk). If the user says it IS installed, find "
                   "blender.exe yourself and write its full path into \"blender_path\" in Pixie's config.json (next to "
                   "Pixie.exe)")


def find_blender(config: dict | None = None) -> str:
    """The user's Blender: "blender_path" from config.json (the exe or its folder), PATH, registry, usual folders."""
    try:
        if config is None:
            from config_loader import load_config
            config = load_config()
        custom = str(config.get("blender_path") or "").strip().strip('"')
        if custom:
            path = Path(custom) / "blender.exe" if Path(custom).is_dir() else Path(custom)
            if path.is_file():
                return str(path)
    except Exception:
        pass
    found = shutil.which("blender")
    if found:
        return found
    for source in (_blender_from_registry, _blender_from_folders):
        for path in source():
            try:
                if path.is_file():
                    return str(path)
            except OSError:
                continue
    return ""


BLENDER_PRELUDE = r'''
import bpy, sys, os, json
OUT = os.environ.get("PIXIE_BLENDER_OUT", "")
def pixie_clear_scene():
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    for block in (bpy.data.meshes, bpy.data.materials):
        for item in list(block):
            if item.users == 0:
                block.remove(item)
def pixie_export(path=None, selected_only=False):
    """Exports for Unreal: FBX (cm scale, -Y forward, Z up) / GLB / OBJ by extension."""
    path = path or OUT
    ext = os.path.splitext(path)[1].lower()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if ext == ".fbx":
        bpy.ops.export_scene.fbx(filepath=path, use_selection=selected_only, apply_unit_scale=True,
                                 apply_scale_options="FBX_SCALE_UNITS", axis_forward="-Y", axis_up="Z",
                                 mesh_smooth_type="FACE", add_leaf_bones=False, bake_anim=False)
    elif ext in (".glb", ".gltf"):
        bpy.ops.export_scene.gltf(filepath=path, use_selection=selected_only,
                                  export_format="GLB" if ext == ".glb" else "GLTF_SEPARATE")
    elif ext == ".obj":
        if hasattr(bpy.ops.wm, "obj_export"):
            bpy.ops.wm.obj_export(filepath=path, export_selected_objects=selected_only)
        else:
            bpy.ops.export_scene.obj(filepath=path, use_selection=selected_only)
    else:
        raise ValueError("export: .fbx, .glb, .gltf or .obj")
    print("PIXIE_EXPORTED " + path)
    return path
'''


def run_blender(script: str, output: str = "", name: str = "", blend_file: str = "", timeout: int = BLENDER_TIMEOUT,
                runner: Callable[..., Any] = subprocess.run, config: dict | None = None) -> dict:
    exe = find_blender(config)
    if not exe:
        raise RuntimeError(BLENDER_MISSING + ". Without Blender write the mesh with a Python script (OBJ/FBX) and ue_import it.")
    script = str(script or "")
    if not script.strip():
        raise RuntimeError("give a bpy script (it may call pixie_clear_scene() and pixie_export())")
    out = Path(output) if output else _out_path(name, "SM_Generated_%d" % int(time.time()), ".fbx")
    if output and not out.suffix:
        out = out.with_suffix(".fbx")
    work = Path(tempfile.mkdtemp(prefix="pixie_blender_"))
    body = BLENDER_PRELUDE + "\n" + script
    if "pixie_export(" not in script and "export_scene" not in script and "obj_export" not in script:
        body += "\npixie_export()\n"
    try:
        return _run_blender_script(exe, body, work, out, blend_file, timeout, runner)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _run_blender_script(exe: str, body: str, work: Path, out: Path, blend_file: str, timeout: int,
                        runner: Callable[..., Any]) -> dict:
    script_file = work / "pixie_script.py"
    script_file.write_text(body, encoding="utf-8")
    cmd = [exe, "--background"]
    if blend_file:
        cmd.append(str(blend_file))
    else:
        cmd.append("--factory-startup")
    cmd += ["--python-exit-code", "3", "--python", str(script_file)]
    env = dict(os.environ)
    env["PIXIE_BLENDER_OUT"] = str(out)
    for secret in ("GEMINI_API_KEY", "OPENROUTER_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY"):
        env.pop(secret, None)
    started = time.time()
    try:
        before = out.stat().st_mtime_ns
    except OSError:
        before = 0
    max_timeout = max(10, min(900, int(timeout or BLENDER_TIMEOUT)))
    cancel = None
    try:
        import tool_router
        cancel = tool_router.current_cancel.get()
    except Exception:
        cancel = None
    if cancel is not None and cancel():
        raise RuntimeError("cancelled by the user")
    if runner is subprocess.run and cancel is not None:
        # A background task owns this call: poll so Stop kills Blender instead of waiting up to 5 minutes.
        # Its output goes to a file: a pipe nobody reads fills up after a few KB and Blender then waits forever.
        log_file = work / "blender.log"
        try:
            with open(log_file, "wb") as sink:
                proc = subprocess.Popen(cmd, stdout=sink, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=env,
                                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError as exc:
            raise RuntimeError("Could not start Blender: %s" % exc)
        deadline = time.monotonic() + max_timeout
        while proc.poll() is None:
            if cancel():
                _end_process(proc)
                raise RuntimeError("cancelled by the user")
            if time.monotonic() > deadline:
                _end_process(proc)
                raise RuntimeError("Blender did not finish in %ss (the script may loop or render too long)" % timeout)
            time.sleep(0.15)
        proc = subprocess.CompletedProcess(cmd, proc.returncode,
                                           log_file.read_text(encoding="utf-8", errors="replace"), "")
    else:
        try:
            proc = runner(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=max_timeout, env=env,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired:
            raise RuntimeError("Blender did not finish in %ss (the script may loop or render too long)" % timeout)
    if cancel is not None and cancel():
        raise RuntimeError("cancelled by the user")
    log = (proc.stdout or "") + (proc.stderr or "")
    errors = [ln for ln in log.splitlines() if "Error" in ln or "Traceback" in ln or ln.startswith("  File")]
    exported = [path.strip() for path in re.findall(r"PIXIE_EXPORTED (.+)", log)]
    fresh = out.is_file() and out.stat().st_mtime_ns != before
    if not fresh and proc.returncode == 0 and exported and Path(exported[-1]).is_file():
        out, fresh = Path(exported[-1]), True              # the script chose its own file name
    if proc.returncode == 0 and not fresh and out.is_file():
        raise RuntimeError("the script ran but did not export: %s is still the file of an earlier run. End the script "
                           "with pixie_export()." % out)
    if proc.returncode != 0 or not fresh:
        tail = "\n".join((errors or log.splitlines())[-15:])
        raise RuntimeError("Blender script failed (exit %s):\n%s" % (proc.returncode, tail[-1800:]))
    return {"file": str(out), "exported": exported, "blender": exe, "seconds": round(time.time() - started, 1),
            "warnings": errors[-5:]}


def _end_process(proc) -> None:
    try:
        proc.kill()
        proc.wait(timeout=5)
    except (OSError, subprocess.SubprocessError):
        pass


# ================================================================================================ ue_import
IMPORT_SCRIPT = r'''
import os
import re
import json
if expected_project:
    actual = unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_dir())
    if not os.path.samefile(actual, expected_project):
        raise RuntimeError("Wrong Unreal project")
    if locals().get("expected_file") and not os.path.samefile(
            unreal.Paths.convert_relative_path_to_full(unreal.Paths.get_project_file_path()),expected_file):
        raise RuntimeError("Wrong Unreal project file")
at = unreal.AssetToolsHelpers.get_asset_tools()
eal = unreal.EditorAssetLibrary
dest = _normalize_game_path(destination or "/Game/Pixie/Imported").rstrip("/")
if not dest.startswith("/Game"):
    dest = "/Game/" + dest.lstrip("/")
paths = [p for p in json.loads(files_json) if p]
missing = [p for p in paths if not os.path.isfile(p)]
if missing:
    _output({"error": "files not found: " + "; ".join(missing[:5])})
else:
    tasks = []
    for p in paths:
        t = unreal.AssetImportTask()
        t.filename = p
        t.destination_path = dest
        if asset_name and len(paths) == 1:
            t.destination_name = asset_name
        t.replace_existing = bool(replace)
        t.automated = True
        t.save = True
        ext = os.path.splitext(p)[1].lower()
        if ext == ".fbx":
            try:
                ui = unreal.FbxImportUI()
                ui.import_mesh = True
                ui.import_textures = True
                ui.import_materials = True
                ui.import_as_skeletal = bool(skeletal)
                ui.import_animations = bool(skeletal)
                ui.mesh_type_to_import = unreal.FBXImportType.FBXIT_SKELETAL_MESH if skeletal else unreal.FBXImportType.FBXIT_STATIC_MESH
                try:
                    ui.static_mesh_import_data.combine_meshes = bool(combine)
                    ui.static_mesh_import_data.generate_lightmap_u_vs = True
                    ui.static_mesh_import_data.auto_generate_collision = True
                except Exception:
                    pass
                t.options = ui
            except Exception:
                pass
        tasks.append(t)
    at.import_asset_tasks(tasks)
    result = []
    textures = {}
    for t, p in zip(tasks, paths):
        objs = [str(o) for o in (t.imported_object_paths or [])]
        if not objs:
            result.append({"file": p, "error": "not imported (unsupported format or the importer refused it; see ue_output_log)"})
            continue
        stem = os.path.splitext(os.path.basename(p))[0].lower()
        for o in objs:
            asset = eal.load_asset(o.split(".")[0])
            kind = asset.get_class().get_name() if asset else "?"
            item = {"file": p, "asset": o.split(".")[0], "class": kind}
            if isinstance(asset, unreal.Texture2D):
                role = "basecolor"
                if expected_project and p.lower().endswith((".glb", ".gltf")):
                    item["srgb"] = bool(asset.get_editor_property("srgb"))
                    item["compression"] = str(asset.get_editor_property("compression_settings"))
                    if asset.get_editor_property("compression_settings") == unreal.TextureCompressionSettings.TC_NORMALMAP:
                        role = "normal"
                    elif not item["srgb"]:
                        role = "data"
                elif re.search(r"(_n|_normal|_nrm|_norm)$", stem):
                    role = "normal"
                    asset.set_editor_property("compression_settings", unreal.TextureCompressionSettings.TC_NORMALMAP)
                    asset.set_editor_property("srgb", False)
                elif re.search(r"(_r|_rough|_roughness|_ao|_m|_metal|_metallic|_mask|_orm|_height|_h)$", stem):
                    role = "mask"
                    asset.set_editor_property("compression_settings", unreal.TextureCompressionSettings.TC_MASKS)
                    asset.set_editor_property("srgb", False)
                    if stem.endswith("_metallic"):
                        role = "metallic"
                    if "rough" in stem:
                        role = "roughness"
                eal.save_asset(o.split(".")[0], only_if_is_dirty=False)
                item["role"] = role
                textures.setdefault(role, o.split(".")[0])
            if expected_project and isinstance(asset, unreal.StaticMesh):
                editor = unreal.get_editor_subsystem(unreal.StaticMeshEditorSubsystem)
                if editor.get_num_uv_channels(asset, 0) < 1 or not asset.get_material(0):
                    raise RuntimeError("Missing UVs or material")
                def collision_count():
                    convex = getattr(editor, "get_convex_collision_count", None)
                    return max(0, editor.get_simple_collision_count(asset)) + (max(0, convex(asset)) if convex else 0)
                if collision_count() == 0:
                    dims = asset.get_bounds().box_extent
                    smallest = min(dims.x,dims.y,dims.z)
                    largest = max(dims.x,dims.y,dims.z)
                    shapes = unreal.ScriptCollisionShapeType
                    shape = shapes.BOX if smallest < largest*.18 else getattr(shapes,"NDOP18",shapes.BOX)
                    editor.add_simple_collisions(asset, shape)
                if pixie_native_source:
                    try:
                        if hasattr(editor,"set_nanite_settings"):
                            n = editor.get_nanite_settings(asset)
                            n.set_editor_property("enabled",False)
                            editor.set_nanite_settings(asset,n,True)
                        if hasattr(unreal,"GeometryScript_Bake"):
                            build = editor.get_lod_build_settings(asset,0)
                            for flag in ("use_mikk_t_space","recompute_tangents","use_full_precision_u_vs",
                                         "use_high_precision_tangent_basis","remove_degenerates"):
                                if hasattr(build,flag):
                                    build.set_editor_property(flag,True)
                            editor.set_lod_build_settings(asset,0,build)
                        item["normal_bake"] = _pixie_native_normal(asset,editor,pixie_native_source,dest,asset.get_material(0))
                    except Exception as exc:
                        item["normal_bake"] = "external:"+type(exc).__name__
                        unreal.log_warning("Pixie native normal fallback: "+str(exc)[:240])
                if editor.get_lod_count(asset) == 1:
                    options = unreal.StaticMeshReductionOptions()
                    settings = []
                    for ratio in (1.0, .5, .2):
                        setting = unreal.StaticMeshReductionSettings()
                        setting.set_editor_property("percent_triangles", ratio)
                        settings.append(setting)
                    options.set_editor_property("reduction_settings", settings)
                    editor.set_lods(asset, options)
                item["nanite"]=False
                fallback=getattr(getattr(unreal,"NaniteFallbackTarget",None),"PERCENT_TRIANGLES",None)
                if (fallback is not None and hasattr(editor,"get_number_verts")
                        and editor.get_number_verts(asset,0)>100000 and hasattr(editor,"get_nanite_settings")
                        and hasattr(editor,"set_nanite_settings") and asset.get_bounds().sphere_radius>150):
                    # Scene captures and unsupported render paths can use the fallback.
                    # AUTO destroyed the silhouette of UV-split high-detail meshes.
                    original=editor.get_nanite_settings(asset)
                    count=editor.get_number_verts(asset,0)
                    applied=False
                    try:
                        settings=editor.get_nanite_settings(asset)
                        settings.set_editor_property("fallback_target",fallback)
                        settings.set_editor_property("fallback_percent_triangles",1.0)
                        settings.set_editor_property("fallback_relative_error",0.0)
                        if hasattr(settings,"explicit_tangents"):
                            settings.set_editor_property("explicit_tangents",True)
                        settings.set_editor_property("enabled",True)
                        applied=True
                        editor.set_nanite_settings(asset,settings,True)
                        item["nanite"]=editor.get_nanite_settings(asset).get_editor_property("enabled")
                        if editor.get_number_verts(asset,0)<count*.95:
                            raise ValueError("Simplified fallback")
                    except Exception:
                        if applied:
                            editor.set_nanite_settings(asset,original,True)
                        item["nanite"]=False
                item["lods"] = editor.get_lod_count(asset)
                item["collision"] = collision_count()
                if not item["collision"]:
                    editor.add_simple_collisions(asset, unreal.ScriptCollisionShapeType.BOX)
                    item["collision"] = collision_count()
                item["material"] = asset.get_material(0).get_path_name()
                if item["lods"] < 2 or not item["collision"] or not eal.save_loaded_asset(asset, False):
                    raise RuntimeError("Static mesh preparation or save failed: " + str(item))
            result.append(item)
    out = {"imported": result, "destination": dest}
    if make_material and textures.get("basecolor"):
        mel = unreal.MaterialEditingLibrary
        mname = material_name or ("M_" + textures["basecolor"].rsplit("/", 1)[-1].replace("T_", "", 1).replace("_BaseColor", ""))
        mpath = dest + "/" + mname
        mat = None
        if eal.does_asset_exist(mpath):
            if replace:
                # Rebuild the SAME material in place: deleting it emptied every slot that used it — the floor turned
                # into the grey DefaultMaterial after «помельче и посветлее» (UE 5.9 run C2.2).
                mat = eal.load_asset(mpath)
                if isinstance(mat, unreal.Material):
                    mat.modify()
                    mel.delete_all_material_expressions(mat)
                    out["material_rebuilt_in_place"] = True
                else:
                    mat = None
                    mname = mname + "_" + str(len(eal.list_assets(dest, recursive=False)))
                    mpath = dest + "/" + mname
            else:
                mname = mname + "_" + str(len(eal.list_assets(dest, recursive=False)))
                mpath = dest + "/" + mname
        if mat is None:
            mat = at.create_asset(mname, dest, unreal.Material, unreal.MaterialFactoryNew())
        def _tex(path, x, y, sampler=None):
            node = mel.create_material_expression(mat, unreal.MaterialExpressionTextureSample, x, y)
            node.set_editor_property("texture", eal.load_asset(path))
            if sampler is not None:
                node.set_editor_property("sampler_type", sampler)
            return node
        bc = _tex(textures["basecolor"], -420, -200)
        mel.connect_material_property(bc, "RGB", unreal.MaterialProperty.MP_BASE_COLOR)
        if textures.get("normal"):
            nn = _tex(textures["normal"], -420, 120, unreal.MaterialSamplerType.SAMPLERTYPE_NORMAL)
            mel.connect_material_property(nn, "RGB", unreal.MaterialProperty.MP_NORMAL)
        if textures.get("roughness"):
            rn = _tex(textures["roughness"], -420, 420, unreal.MaterialSamplerType.SAMPLERTYPE_MASKS)
            mel.connect_material_property(rn, "R", unreal.MaterialProperty.MP_ROUGHNESS)
        if textures.get("metallic"):
            mn = _tex(textures["metallic"], -420, 680, unreal.MaterialSamplerType.SAMPLERTYPE_MASKS)
            mel.connect_material_property(mn, "R", unreal.MaterialProperty.MP_METALLIC)
        mel.recompile_material(mat)
        eal.save_asset(mpath, only_if_is_dirty=False)
        out["material"] = mpath
    _output(out)
'''


@licensing.requires_pro("UE content tools")
def ue_import(args: dict, *, expected_project="", native_source="", expected_file="") -> str:
    from ue_blueprint_tools import _run, _s
    raw = args.get("files") or args.get("file") or args.get("paths") or ""
    if isinstance(raw, (list, tuple)):
        files = [str(f) for f in raw]
    else:
        text = str(raw).strip()
        try:
            parsed = json.loads(text)
            files = [str(f) for f in parsed] if isinstance(parsed, list) else [text]
        except ValueError:
            files = [f.strip().strip('"') for f in re.split(r"[;\n]|,(?=\s*[A-Za-z]:[\\/])", text) if f.strip()]
    files = [os.path.abspath(os.path.expandvars(os.path.expanduser(f))) for f in files]
    if not files:
        return "❌ ue_import: give files (absolute paths of PNG/TGA/JPG/EXR, WAV/OGG, FBX/OBJ/GLB)"
    from resource_locks import truthy
    from ue_surface_bake import NATIVE_BAKE
    import ue_versions
    native = bool(expected_project and native_source and len(files)==1 and
                  Path(files[0]).suffix.lower()==".glb" and
                  Path(files[0]).with_suffix(".pxh")==Path(native_source) and
                  Path(native_source).is_file() and not truthy(args.get("replace")))
    script = (NATIVE_BAKE if native else "") + IMPORT_SCRIPT
    return _run(script, pixie_native_source=str(native_source) if native else "",
                pixie_native_versions=ue_versions.available_versions(), expected_project=expected_project, expected_file=expected_file, _transact=False, files_json=json.dumps(files), destination=_s(args, "destination"),
                asset_name=_s(args, "asset_name"), replace=truthy(args.get("replace")),
                make_material=truthy(args.get("make_material")), material_name=_s(args, "material_name"),
                skeletal=truthy(args.get("skeletal")), combine=truthy(args.get("combine", True)))


# ================================================================================================ tool handlers
def _then_import(args: dict, files: list[str]) -> str:
    dest = str(args.get("import_to") or "").strip()
    if not dest:
        return ""
    res = ue_import({"files": files, "destination": dest, "replace": args.get("replace", True),
                     "make_material": args.get("make_material", len(files) > 1)})
    return "\n" + res


def _tool_generate_texture(args: dict) -> str:
    info = make_texture(str(args.get("pattern") or "noise"), str(args.get("name") or ""),
                        int(args.get("size") or DEFAULT_TEXTURE), str(args.get("color1") or ""),
                        str(args.get("color2") or ""), float(args.get("scale") or 1.0), args.get("seed"),
                        str(args.get("maps") or "basecolor"), float(args.get("normal_strength") or 4.0))
    text = "✅ Texture made (procedural, tileable): " + json.dumps(info, ensure_ascii=False)
    return text + _then_import(args, list(info["files"].values()))


def _tool_generate_sound(args: dict) -> str:
    info = make_sound(str(args.get("kind") or "beep"), str(args.get("name") or ""), float(args.get("duration") or 0),
                      float(args.get("pitch") or 1.0), args.get("seed"), float(args.get("volume") or 0.9))
    text = "✅ Sound made (procedural WAV): " + json.dumps(info, ensure_ascii=False)
    return text + _then_import(args, [info["file"]])


def _tool_generate_image(args: dict) -> str:
    from resource_locks import truthy
    info = generate_image(str(args.get("prompt") or ""), str(args.get("name") or ""), str(args.get("aspect") or "1:1"),
                          truthy(args.get("seamless")))
    text = "✅ Image generated: " + json.dumps(info, ensure_ascii=False)
    return text + _then_import(args, [info["file"]])


def _tool_blender(args: dict) -> str:
    action = str(args.get("action") or "run").strip().lower()
    if action == "status":
        exe = find_blender()
        return ("✅ Blender: " + exe) if exe else "❌ " + BLENDER_MISSING + "."
    info = run_blender(str(args.get("script") or ""), str(args.get("output") or ""), str(args.get("name") or ""),
                       str(args.get("blend_file") or ""), int(args.get("timeout") or BLENDER_TIMEOUT))
    text = "✅ Blender exported: " + json.dumps(info, ensure_ascii=False)
    return text + _then_import(args, [info["file"]])


def content_status(_args: dict | None = None) -> str:
    exe = find_blender()
    return "✅ " + json.dumps({
        "procedural_textures": list(PATTERNS),
        "procedural_sounds": list(SOUNDS),
        "google_image_generation": "on" if image_generation_enabled() else "off (Settings; Google bills image models)",
        "blender": exe or "not found",
        "output_folder": str(output_dir()),
    }, ensure_ascii=False)


def _guard(fn: Callable[[dict], str], label: str) -> Callable[[dict], str]:
    def run(args: dict) -> str:
        try:
            return fn(dict(args or {}))
        except (RuntimeError, ValueError) as exc:
            return f"❌ {label}: {exc}"
        except Exception as exc:
            return f"❌ {label}: Pixie internal error: {exc}"
    return run


import local_materials
import local_assets
import asset_preview

HANDLERS: dict[str, Callable[[dict], str]] = {
    "local_asset_status": local_assets.status,
    "revise_asset_preview": _guard(asset_preview.submit_voice_revision, "revise_asset_preview"),
    "generate_asset": _guard(local_assets.submit, "generate_asset"),
    "generate_material": _guard(local_materials.submit, "generate_material"),
    "ue_import": _guard(ue_import, "ue_import"),
    "generate_texture": _guard(_tool_generate_texture, "generate_texture"),
    "generate_sound": _guard(_tool_generate_sound, "generate_sound"),
    "generate_image": _guard(_tool_generate_image, "generate_image"),
    "blender": _guard(_tool_blender, "blender"),
    "content_status": _guard(content_status, "content_status"),
}
# The voice model gets the quick ones; Blender scripts and the status overview are for the second brain.
VOICE_TOOLS = ("ue_import", "generate_texture", "generate_sound", "generate_image", "revise_asset_preview")


def run_tool(name: str, args: dict | None) -> str:
    return HANDLERS[name](dict(args or {}))


def _schemas() -> dict[str, tuple[str, dict, list[str]]]:
    """name → (description, JSON-schema properties, required). One source for Gemini and MCP declarations."""
    imp = {"import_to": {"type": "string", "description": "Optional /Game folder: import the result into Unreal right "
                                                          "away (e.g. /Game/Pixie/Textures)."}}
    return {
        **local_assets.schemas(),
        "revise_asset_preview": (
            "Revise the currently displayed local FLUX reference or texture, only when the actual user explicitly asks for a visual correction. "
            "Translate the requested change into clear English and preserve all other details. The current job will edit the same image and show it again. "
            "Never use this for vague feedback, approval, cancellation, or a new object; never call generate_asset to revise the preview.",
            {"instruction":{"type":"string","description":"The specific user-requested visual correction in English, not a new image description."}},
            ["instruction"]),
        **({"generate_material": (
            "Queue a local procedural surface with base color, roughness and height-derived normal. "
            "Use directly for supported surfaces, no delegation. Imports by default. Wait for job result.",
            {"pattern": {"type": "string", "enum": list(PATTERNS)},
             "color1": {"type": "string", "description": "Dark hex RGB"},
             "color2": {"type": "string", "description": "Light hex RGB"},
             "import_to_ue": {"type": "boolean"}}, ["pattern"])} if local_materials.enabled() else {}),
        "ue_import": (
            "Import files from disk into the Unreal project: textures (PNG/TGA/JPG/EXR/BMP), sounds (WAV/OGG/FLAC → "
            "SoundWave), meshes (FBX/OBJ/GLB/GLTF → StaticMesh; skeletal=true for a rigged FBX). Normal maps "
            "(*_Normal/_N) and masks (*_Roughness/_AO/_ORM) get the right compression automatically. "
            "make_material=true builds a material from a texture set (BaseColor + Normal + Roughness). Returns the "
            "/Game asset paths; then apply with ue_set_material / place with ue_spawn_actor.",
            {"files": {"type": "string", "description": "Absolute file paths, separated by ';' (or a JSON list)"},
             "destination": {"type": "string", "description": "/Game folder, default /Game/Pixie/Imported"},
             "asset_name": {"type": "string", "description": "Optional asset name for a single file"},
             "replace": {"type": "boolean", "description": "Overwrite existing assets with the same name"},
             "make_material": {"type": "boolean", "description": "Build M_<name> from the imported texture set"},
             "material_name": {"type": "string"},
             "skeletal": {"type": "boolean", "description": "FBX with a skeleton → SkeletalMesh (+animations)"}},
            ["files"]),
        "generate_texture": (
            "Make a seamless (tileable) texture procedurally — instant, free, offline. Patterns: "
            + ", ".join(PATTERNS) + ". maps='basecolor,normal,roughness' gives a full PBR set. Use for surfaces "
            "(floor, wall, ground, metal, wood, stone, grass, water, UI backgrounds). With import_to it is imported "
            "into Unreal at once (and with 2+ maps a material is built).",
            {"pattern": {"type": "string", "enum": list(PATTERNS)},
             "name": {"type": "string", "description": "Base name, e.g. T_CastleWall"},
             "size": {"type": "integer", "description": "Pixels (power of two): 256, 512 (default), 1024, 2048"},
             "color1": {"type": "string", "description": "Main/dark color: #hex or a name (default per pattern)"},
             "color2": {"type": "string", "description": "Second/light color (mortar for bricks, grout for tiles)"},
             "scale": {"type": "number", "description": "Detail/repeat count, 0.25-8 (default 1)"},
             "seed": {"type": "integer", "description": "Same seed = same texture"},
             "maps": {"type": "string", "description": "basecolor (default) | basecolor,normal,roughness | all"},
             **imp},
            ["pattern"]),
        "generate_sound": (
            "Make a game sound effect procedurally as WAV — instant, free, offline. Kinds: " + ", ".join(SOUNDS)
            + ". Ambient kinds (wind, rain, fire, engine, alarm) are loop-friendly. With import_to it becomes a "
            "SoundWave in Unreal at once.",
            {"kind": {"type": "string", "enum": list(SOUNDS)},
             "name": {"type": "string", "description": "e.g. S_Coin"},
             "duration": {"type": "number", "description": "Seconds (default per kind, max 20)"},
             "pitch": {"type": "number", "description": "Pitch multiplier 0.25-4 (default 1)"},
             "seed": {"type": "integer"}, "volume": {"type": "number", "description": "0.05-1"},
             **imp},
            ["kind"]),
        "generate_image": (
            "Generate a picture from a text prompt with Google's image model on the user's Gemini key (posters, "
            "logos, concept art, decals, a specific painted texture). Only works when the user turned it on in "
            "Settings (Google bills image models); when it is off, say so and use generate_texture for surfaces. "
            "seamless=true asks for a tileable flat texture.",
            {"prompt": {"type": "string", "description": "What to draw, in English, specific"},
             "name": {"type": "string"}, "aspect": {"type": "string", "description": "1:1 (default), 16:9, 9:16, 4:3"},
             "seamless": {"type": "boolean"}, **imp},
            ["prompt"]),
        "blender": (
            "Run the user's Blender headless with a bpy (Blender Python) script to build a 3D model and export it "
            "(FBX for Unreal by default). The script runs after a prelude with pixie_clear_scene() and "
            "pixie_export(path=None) (exports to `output`, Unreal axes/scale). action=status tells whether Blender "
            "is installed. With import_to the model is imported into Unreal at once.",
            {"action": {"type": "string", "enum": ["run", "status"]},
             "script": {"type": "string", "description": "bpy code: build meshes/materials, then pixie_export()"},
             "output": {"type": "string", "description": "Optional .fbx/.glb/.obj path (default in the generated folder)"},
             "name": {"type": "string", "description": "e.g. SM_Barrel"},
             "blend_file": {"type": "string", "description": "Optional .blend to open first"},
             "timeout": {"type": "integer", "description": "Seconds, default 300"}, **imp},
            []),
        "content_status": (
            "What content tools work on this PC: procedural patterns and sounds, whether Google image generation is "
            "on, whether Blender is installed, where generated files go.", {}, []),
    }


def mcp_tools() -> list[dict]:
    out = []
    for name, (desc, props, req) in _schemas().items():
        if name=="revise_asset_preview":
            continue  # only Live, never a delegated model's tool
        schema: dict = {"type": "object", "properties": props}
        if req:
            schema["required"] = req
        out.append({"name": name, "description": desc, "inputSchema": schema})
    return out


def build_declarations(types: Any) -> list:
    """Gemini declarations for the voice model (VOICE_TOOLS only)."""
    S = types.Schema

    def conv(p: dict):
        t = {"string": "STRING", "integer": "INTEGER", "number": "NUMBER", "boolean": "BOOLEAN"}[p.get("type", "string")]
        kw = {"type": t}
        if p.get("description"):
            kw["description"] = p["description"]
        if p.get("enum"):
            kw["format"] = "enum"
            kw["enum"] = p["enum"]
        return S(**kw)

    out = []
    for name, (desc, props, req) in _schemas().items():
        if name not in VOICE_TOOLS and name not in ("generate_material", "generate_asset"):
            continue
        out.append(types.FunctionDeclaration(
            name=name, description=desc,
            parameters=S(type="OBJECT", properties={k: conv(v) for k, v in props.items()}, required=req or None)))
    return out


CONTENT_PROMPT = """
🎨 CONTENT: you can MAKE assets. "сделай текстуру кирпича / пол / траву" → `generate_texture` (instant, free, tileable;
import_to=/Game/Pixie/Textures; maps=all for a full material). "звук монетки / прыжка / взрыва / ветра" →
`generate_sound` (import_to=/Game/Pixie/Sounds). A file the user already has → `ue_import`. A specific picture
(poster, logo, concept art) → `generate_image` only if it is enabled, otherwise say it is off in Settings. A 3D model
(barrel, chair, house, banana, car, animal) → `claude_delegate` (the second brain builds it, with or without Blender,
imports it and puts it in the level where the user wants it). It runs ON THIS PC and uses the user's own installed Blender
in the background: Blender need not be open, and without Blender it still makes simpler models with its own script.
"""


LOCAL_ROUTE = """
For an existing matching project asset or material use it when appropriate. For a NEW static
prop (including a multi-material cabinet), first call generate_asset. Never substitute Blender,
scripted geometry, OBJ or primitives. Only use primitives when explicitly asked for a blockout
or construction from cubes. Complete every authorized simple assembly step in this turn, check
each result and continue with remaining parts without waiting for another utterance. Stop on
interruption, ambiguity or error. For functional/rigged tasks use generate_asset for static parts.
A new 3D reference or standalone FLUX texture opens a silent on-screen review card before further generation.
The existing job waits for the user's click or explicit spoken confirmation. Never simulate a confirmation/click.
When the user asks to change a specific detail of the displayed image, call revise_asset_preview with the correction
in English. It edits that exact image and shows another preview; do not call generate_asset again. If the user
just dislikes it without saying what to change, ask what they want changed. Rejection means stop, not automatic retry.
Do not proactively speak when the image appears; its review card provides the instructions.
For an uploaded object photo use reference=attached; edit_reference=true only for explicitly requested changes.
Background removal is automatic if needed, without restyling the object. For an attached standalone texture,
use generate_asset with surface_only=true and reference=attached (or the exact named file). Set edit_reference=true
only when the user requests visual changes; otherwise tile the actual attached image without generative redraw.
Use apply_to and slot for an explicitly requested material assignment. Do not ignore a supplied texture sample.
On local failure report the exact stage and ask before any alternative or paid call.
"""


def live_content_prompt():
    if not local_assets.schemas():
        return CONTENT_PROMPT
    return LOCAL_ROUTE + CONTENT_PROMPT.split(" A 3D model")[0] + """
LOCAL ASSETS override generic delegation rules. Call generate_asset directly for one static prop with
automatic multiview texturing. If a photo is mentioned use reference=attached, or the exact filename if the
user named Desktop or Downloads. Ask if ambiguous. Do not invent a reference or edit a photo unless requested.
For ordinary materials first search for and reuse a suitable project material. For a unique texture, missing
match or dissatisfaction, use generate_asset with surface_only for a FLUX tile (apply_to and slot for requested actor assignment only), never a random substitute. Preserve user style, dimensions, and relevant project
context. For a finish change supply the previous geometry ID as reuse. Do not generate a replacement shape.
Wait for the background result. Report placement only if confirmed. Never claim full PBR. Never auto-delegate a local failure or
retry it with paid tools. Explain the cause and offer another method only if connected.
For fire inside a lantern, walkable interiors, articulated parts, animation, skinning, or game logic,
delegate the whole request with project, selection and existing asset context if a second brain is connected.
Ask it to verify cavity and effect placement, use modular walls and test clearance, or rig separate parts as
appropriate. Without a connected provider explain the limitation and offer a static alternative.
"""


def brain_prompt(ue_version: str = "", engine_dir: str = "") -> str:
    """What every second brain (Claude Code, Codex, Gemini CLI, OpenRouter) is told about making assets."""
    py = ""
    if engine_dir:
        cand = Path(engine_dir) / "Engine" / "Binaries" / "ThirdParty" / "Python3" / "Win64" / "python.exe"
        if cand.is_file():
            py = str(cand)
    lines = [
        "",
        "MAKING ASSETS (textures, sounds, images, 3D models) — you can, through the `pixie` MCP tools:",
        "- Pick the cheapest way that gives a good result:",
        "  * Surfaces and tiling materials (floor, wall, ground, bricks, tiles, wood, metal, rock, grass, sand, water, "
        "lava, marble, stripes, UI backgrounds) → generate_texture (instant, free, seamless; maps='all' gives "
        "BaseColor+Normal+Roughness, import_to='/Game/...' imports and builds the material).",
        "  * Game sound effects (UI clicks, coins, jumps, lasers, hits, explosions, whooshes, footsteps, doors, alarms, "
        "wind/rain/fire/engine loops) → generate_sound (free WAV, import_to imports a SoundWave).",
        "  * Something procedural the presets do not cover (a custom pattern, a gradient ramp, a heightmap, a sprite "
        "sheet, a chiptune) → write your own Python script that writes PNG/WAV files with the standard library only "
        "(zlib+struct for PNG, the wave module for WAV), run it, then ue_import the files."
        + (f" A Python is always available here: {py}" if py else ""),
        "  * A specific picture (poster, logo, painted decal, concept art, character portrait) → generate_image. It "
        "uses Google's image model on the user's key and works only if the user enabled it (it is billed by Google); "
        "if it is off, say so in the final message and make the best procedural version instead.",
        "  * A 3D object (barrel, crate, chair, rock, house, stairs) → blender action=run with a bpy script (build "
        "the mesh with real dimensions in meters, add UVs: bpy.ops.uv.smart_project(), give it a material, then "
        "pixie_export()), import_to='/Game/Pixie/Meshes'. Check blender action=status first; without Blender, "
        "write the mesh yourself as an OBJ/FBX file with a Python script (vertices, normals, UVs) and ue_import it; editor "
        "primitives only for boxy things. The result must be recognisable: check it with a picture of the viewport.",
        "- When the user wants the object in the level, the task is done only when it stands there: spawn it at the asked "
        "place, on the floor, and delete the placeholder it replaces (only one named in the task).",
        "- Files you already have (downloads, the user's art) → ue_import (textures, WAV/OGG, FBX/OBJ/GLB). Name assets "
        "with Unreal prefixes: T_ textures, M_ materials, S_ sounds, SM_ static meshes.",
        "- After importing: apply materials with ue_set_material / ue_material_*, place meshes with ue_spawn_actor, "
        "play or attach sounds through Blueprints. Report the /Game paths you created.",
    ]
    try:
        import unreal_mcp
        if unreal_mcp.supported(ue_version):
            lines.append(unreal_mcp.UNREAL_MCP_PROMPT.strip())
        else:
            lines.append(f"Unreal {ue_version or '5.x'}: the engine's own MCP toolsets (unreal_mcp) need UE 5.9+; build "
                         "UMG, Niagara, Sequencer content with execute_unreal_python or C++ instead.")
    except Exception:
        pass
    if local_assets.schemas():
        lines=[line for line in lines if "A 3D object (" not in line]
        lines.insert(0,LOCAL_ROUTE)
        lines.append("Poll local_asset_status(job_id) until terminal before assembly. On failure stop. Reuse "
                     "geometry ID for finish changes, verify clearance and collision before assembly.")
    return "\n".join(lines)


def brain_prompt_current() -> str:
    """brain_prompt() for the version and engine selected in Pixie's settings ('' on any problem)."""
    try:
        from config_loader import load_config
        import ue_versions
        cfg = load_config()
        version = ue_versions.selected_version(cfg)
        engine = ue_versions.installed_engines().get(version) or cfg.get("ue_engine_path") or ""
        return brain_prompt(version, str(engine))
    except Exception:
        return ""
