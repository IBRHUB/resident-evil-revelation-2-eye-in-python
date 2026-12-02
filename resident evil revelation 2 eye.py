import atexit
import ctypes
import io
import math as m
import os
import random
import threading
import time
import tkinter as tk
import tkinter.font as tkf
import wave
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageTk

SIZE = 7
FPS = 60

rng = random.Random()


def clamp(v, lo=0.0, hi=1.0):
    return lo if v < lo else hi if v > hi else v


try:
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
except Exception:
    pass

try:
    ctypes.windll.winmm.timeBeginPeriod(1)
except Exception:
    pass


def _restore_timer():
    try:
        ctypes.windll.winmm.timeEndPeriod(1)
    except Exception:
        pass


atexit.register(_restore_timer)


# ==============================================================================
# AUDIO ENGINE: Loops any .mp3 in the folder, or plays a dark ambient horror synth
# ==============================================================================
def _mci_cmd(cmd):
    buf = ctypes.create_unicode_buffer(256)
    rc = ctypes.windll.winmm.mciSendStringW(cmd, buf, 255, 0)
    return rc, buf.value


def _find_mp3_in_own_folder():
    own_dir = os.path.dirname(os.path.abspath(__file__))
    mp3s = []
    try:
        for fname in os.listdir(own_dir):
            if not fname.startswith("_") and fname.lower().endswith(".mp3"):
                full_path = os.path.join(own_dir, fname)
                if os.path.isfile(full_path):
                    mp3s.append(full_path)
    except OSError:
        return None
    if mp3s:
        mp3s.sort(key=lambda p: os.path.getsize(p), reverse=True)
        return mp3s[0]
    return None


def _build_horror_drone_wav():
    sr = 22050
    dur = 8.0
    n = int(sr * dur)
    t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float32)

    drone = (
        0.34 * np.sin(2.0 * np.pi * 36.71 * t)
        + 0.24 * np.sin(2.0 * np.pi * 37.21 * t + 0.7)
        + 0.16 * np.sin(2.0 * np.pi * 55.00 * t + np.sin(2.0 * np.pi * 0.25 * t) * 1.4)
        + 0.08 * np.sin(2.0 * np.pi * 103.83 * t) * (0.5 + 0.5 * np.sin(2.0 * np.pi * 0.125 * t))
    )

    beat_phase = t % 2.0
    hb1 = np.exp(-((beat_phase - 0.12) / 0.045) ** 2) * np.sin(2.0 * np.pi * 52.0 * beat_phase)
    hb2 = np.exp(-((beat_phase - 0.34) / 0.055) ** 2) * np.sin(2.0 * np.pi * 44.0 * beat_phase)
    heartbeat = 0.55 * hb1 + 0.42 * hb2

    rng_np = np.random.default_rng(7)
    noise = rng_np.normal(0.0, 0.015, n).astype(np.float32)
    swell = 0.75 + 0.25 * np.sin(2.0 * np.pi * 0.125 * t)

    mix_sig = (drone * swell + heartbeat + noise) * 0.7
    pcm = np.clip(mix_sig * 26000.0, -32767, 32767).astype(np.int16)

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return buf.getvalue()


def audio_worker(stop_evt):
    if os.name != "nt":
        return

    mp3_path = _find_mp3_in_own_folder()
    if mp3_path:
        alias = "re_eye_loop"
        _mci_cmd(f"close {alias}")
        rc, _ = _mci_cmd(f'open "{mp3_path}" type mpegvideo alias {alias}')
        if rc == 0:
            _mci_cmd(f"set {alias} time format milliseconds")
            _, len_str = _mci_cmd(f"status {alias} length")
            try:
                total_ms = int(len_str.strip())
            except ValueError:
                total_ms = 0

            while not stop_evt.is_set():
                _mci_cmd(f"play {alias} from 0")
                t0 = time.perf_counter()
                while not stop_evt.is_set():
                    _, pos_str = _mci_cmd(f"status {alias} position")
                    try:
                        pos_ms = int(pos_str.strip())
                    except ValueError:
                        pos_ms = 0
                    if total_ms > 0 and pos_ms >= (total_ms - 180) and (time.perf_counter() - t0) > 1.0:
                        break
                    time.sleep(0.04)
            _mci_cmd(f"close {alias}")
            return

    try:
        import winsound

        wav_bytes = _build_horror_drone_wav()
        winsound.PlaySound(
            wav_bytes,
            winsound.SND_MEMORY | winsound.SND_ASYNC | winsound.SND_LOOP,
        )
        while not stop_evt.is_set():
            time.sleep(0.1)
        winsound.PlaySound(None, 0)
    except Exception:
        pass


# ==============================================================================
# VECTORIZED 2D NOISE & PROCEDURAL HIGH-RES TEXTURES (Pre-baked once at startup)
# ==============================================================================
_rng_noise = np.random.default_rng(1337)
_PERM = _rng_noise.permutation(256).astype(np.int32)
_VALS = _rng_noise.uniform(-1.0, 1.0, 256).astype(np.float32)


def _vnoise2d(x, y):
    xi = np.floor(x).astype(np.int32)
    yi = np.floor(y).astype(np.int32)
    xf = x - xi
    yf = y - yi
    xi &= 255
    yi &= 255
    x1 = (xi + 1) & 255
    y1 = (yi + 1) & 255
    u = xf * xf * (3.0 - 2.0 * xf)
    v = yf * yf * (3.0 - 2.0 * yf)
    aa = _VALS[_PERM[(_PERM[xi] + yi) & 255]]
    ba = _VALS[_PERM[(_PERM[x1] + yi) & 255]]
    ab = _VALS[_PERM[(_PERM[xi] + y1) & 255]]
    bb = _VALS[_PERM[(_PERM[x1] + y1) & 255]]
    return aa + (ba - aa) * u + (ab - aa) * v + (aa - ba - ab + bb) * u * v


def _fbm2d(x, y, octaves=4):
    total = np.zeros_like(x, dtype=np.float32)
    amp = 0.5
    freq = 1.0
    norm = 0.0
    for _ in range(octaves):
        total += amp * _vnoise2d(x * freq, y * freq)
        norm += amp
        freq *= 2.04
        amp *= 0.5
    return total / norm


def ramp_lut_u8(stops, n=256):
    out = np.zeros((n, 3), dtype=np.uint8)
    for i in range(n):
        v = i / (n - 1)
        for k in range(len(stops) - 1):
            a, ca = stops[k]
            b, cb = stops[k + 1]
            if v <= b:
                t = (v - a) / (b - a)
                c = (
                    ca[0] + (cb[0] - ca[0]) * t,
                    ca[1] + (cb[1] - ca[1]) * t,
                    ca[2] + (cb[2] - ca[2]) * t,
                )
                out[i] = (
                    int(clamp(c[0]) * 255),
                    int(clamp(c[1]) * 255),
                    int(clamp(c[2]) * 255),
                )
                break
    return out


FLESH_LUT = ramp_lut_u8(
    [
        (0.00, (0.02, 0.005, 0.01)),
        (0.18, (0.11, 0.02, 0.04)),
        (0.38, (0.26, 0.05, 0.08)),
        (0.58, (0.44, 0.11, 0.13)),
        (0.76, (0.62, 0.21, 0.20)),
        (0.90, (0.80, 0.38, 0.34)),
        (1.00, (0.98, 0.72, 0.66)),
    ]
)

SCLERA_LUT = ramp_lut_u8(
    [
        (0.00, (0.28, 0.01, 0.02)),
        (0.22, (0.58, 0.06, 0.07)),
        (0.48, (0.80, 0.28, 0.26)),
        (0.72, (0.88, 0.66, 0.60)),
        (0.90, (0.95, 0.85, 0.80)),
        (1.00, (1.00, 0.96, 0.93)),
    ]
)


def _build_bloodshot_vein_texture(size=320):
    im_sharp = Image.new("L", (size, size), 0)
    d_sharp = ImageDraw.Draw(im_sharp)
    im_glow = Image.new("L", (size, size), 0)
    d_glow = ImageDraw.Draw(im_glow)

    r_gen = random.Random(2026)
    cx = cy = size * 0.5
    max_r = size * 0.49

    def draw_branch(x, y, ang, length, width, depth, intensity):
        steps = max(4, int(length / 5.0))
        seg_len = length / steps
        cur_x, cur_y, cur_a = x, y, ang
        for s in range(steps):
            cur_a += r_gen.uniform(-0.34, 0.34)
            nx = cur_x + m.cos(cur_a) * seg_len
            ny = cur_y + m.sin(cur_a) * seg_len
            w_now = max(1, int(round(width * (1.0 - 0.55 * (s / steps)))))
            val = int(intensity * (1.0 - 0.35 * (s / steps)))
            d_sharp.line([(cur_x, cur_y), (nx, ny)], fill=val, width=w_now)
            d_glow.line([(cur_x, cur_y), (nx, ny)], fill=int(val * 0.65), width=w_now + 3)

            if depth > 0 and s > 1 and r_gen.random() < 0.38:
                fork_dir = 1.0 if r_gen.random() < 0.5 else -1.0
                draw_branch(
                    nx,
                    ny,
                    cur_a + fork_dir * r_gen.uniform(0.32, 0.72),
                    length * r_gen.uniform(0.35, 0.62),
                    max(1.0, width * 0.62),
                    depth - 1,
                    int(val * 0.85),
                )
            cur_x, cur_y = nx, ny

    for i in range(30):
        base_a = (i / 30.0) * 2.0 * m.pi + r_gen.uniform(-0.08, 0.08)
        sx = cx + m.cos(base_a) * max_r
        sy = cy + m.sin(base_a) * max_r
        inward_a = base_a + m.pi + r_gen.uniform(-0.28, 0.28)
        draw_branch(
            sx,
            sy,
            inward_a,
            r_gen.uniform(size * 0.24, size * 0.38),
            r_gen.uniform(2.2, 3.6),
            2,
            r_gen.randint(185, 255),
        )

    sharp_arr = np.array(im_sharp.filter(ImageFilter.GaussianBlur(0.6)), dtype=np.float32) / 255.0
    glow_arr = np.array(im_glow.filter(ImageFilter.GaussianBlur(4.0)), dtype=np.float32) / 255.0
    return np.clip(sharp_arr * 0.85 + glow_arr * 0.45, 0.0, 1.0)


def _build_iris_texture(size=256):
    lin = np.linspace(-1.0, 1.0, size, dtype=np.float32)
    gx, gy = np.meshgrid(lin, lin)
    r = np.hypot(gx, gy) + 1e-6
    ang = np.arctan2(gy, gx)

    ca, sa = np.cos(ang), np.sin(ang)
    fib1 = _fbm2d(ca * 8.5 + gx * 1.4, sa * 8.5 + gy * 1.4, octaves=3)
    fib2 = _vnoise2d(ca * 24.0 + r * 2.5, sa * 24.0 + r * 2.5)
    crypts = _fbm2d(ca * 5.2 + gx * 2.8 + 7.1, sa * 5.2 + gy * 2.8 - 3.4, octaves=3)

    fibers = np.clip(0.55 + 0.35 * fib1 + 0.22 * fib2, 0.0, 1.0)
    crypt_dark = np.where(crypts < -0.22, 0.42, 1.0)

    collar_r = 0.54 + 0.07 * fib1
    collar_band = np.exp(-((r - collar_r) / 0.13) ** 2)
    inner_gold = np.clip(1.0 - (r - 0.30) / 0.34, 0.0, 1.0)
    gold_mix = np.clip(collar_band * 0.85 + inner_gold * 0.65, 0.0, 1.0)

    limbal = np.clip(1.0 - np.maximum(0.0, (r - 0.84) / 0.16) ** 1.6, 0.08, 1.0)

    emerald = np.stack(
        [
            0.05 + 0.14 * fibers,
            0.34 + 0.48 * fibers,
            0.22 + 0.28 * fibers,
        ],
        axis=-1,
    )
    amber = np.stack(
        [
            0.78 + 0.22 * fibers,
            0.62 + 0.34 * fibers,
            0.08 + 0.18 * fibers,
        ],
        axis=-1,
    )

    col = emerald * (1.0 - gold_mix[..., None]) + amber * gold_mix[..., None]
    col += (collar_band * fibers * 0.25)[..., None] * np.array([1.0, 0.92, 0.45], dtype=np.float32)
    col *= (crypt_dark * limbal)[..., None]
    return np.clip(col * 255.0, 0, 255).astype(np.uint8)


VEIN_TEX_N = 320
VEIN_TEX = _build_bloodshot_vein_texture(VEIN_TEX_N)
IRIS_TEX_N = 256
IRIS_TEX = _build_iris_texture(IRIS_TEX_N)


# ==============================================================================
# WINDOW, FONT & VECTORIZED GLYPH ATLAS SETUP
# ==============================================================================
root = tk.Tk()
root.title("Resident Evil: Revelations 2  |  60 FPS  |  F11: Fullscreen  |  R: Blink  |  Esc: Quit")
root.resizable(True, True)
root.minsize(560, 380)

stop_event = threading.Event()
is_fullscreen = [False]


def cleanup():
    stop_event.set()
    _restore_timer()
    try:
        root.destroy()
    except Exception:
        pass


def toggle_fullscreen(_=None):
    is_fullscreen[0] = not is_fullscreen[0]
    root.attributes("-fullscreen", is_fullscreen[0])


root.bind("<Escape>", lambda e: cleanup())
root.bind("<F11>", toggle_fullscreen)
root.protocol("WM_DELETE_WINDOW", cleanup)

fams = set(tkf.families())
MONO = next(
    (
        f
        for f in (
            "Cascadia Mono",
            "Consolas",
            "Courier New",
            "DejaVu Sans Mono",
            "Courier",
        )
        if f in fams
    ),
    "Courier",
)
scr_w = root.winfo_screenwidth()
scr_h = root.winfo_screenheight()
fnt = tkf.Font(root=root, family=MONO, size=SIZE, weight="bold")
CH = fnt.metrics("linespace")
CW = fnt.measure("M")

INIT_ROWS = 46
INIT_COLS = 104
INIT_W, INIT_H = INIT_COLS * CW, INIT_ROWS * CH
root.geometry(
    f"{INIT_W}x{INIT_H}+{(scr_w - INIT_W) // 2}+{max(0, (scr_h - INIT_H) // 2 - 30)}"
)

RAMP_STR = " .,-~:;=+/1379#%@8W"
N_RAMP = len(RAMP_STR)
ALL_CHARS = RAMP_STR + "*"
IDX_GLINT = N_RAMP
IDX_VEIN = RAMP_STR.index("~")

pil_font = None
for fname in ("consolab.ttf", "consola.ttf", "courbd.ttf", "cour.ttf"):
    try:
        pil_font = ImageFont.truetype(fname, int(CH * 0.95))
        break
    except Exception:
        continue
if pil_font is None:
    try:
        pil_font = ImageFont.truetype(MONO, int(CH * 0.95))
    except Exception:
        pil_font = ImageFont.load_default()

GLYPH_ATLAS = np.zeros((len(ALL_CHARS), CH, CW), dtype=np.uint8)
for idx_c, ch in enumerate(ALL_CHARS):
    im = Image.new("L", (CW, CH), 0)
    d = ImageDraw.Draw(im)
    d.text((CW / 2, CH / 2), ch, font=pil_font, anchor="mm", fill=255)
    GLYPH_ATLAS[idx_c] = (np.array(im) > 95).astype(np.uint8)

cv = tk.Canvas(
    root,
    width=INIT_W,
    height=INIT_H,
    bg="#000000",
    highlightthickness=0,
)
cv.pack(fill="both", expand=True)

mouse_pos = [INIT_W // 2, INIT_H // 2]


# ==============================================================================
# TWO-LAYER VIEWPORT BUILDER:
#   Layer 1 (bg_pil): Wrinkled skin + 3D corroded riveted steel bulkhead frame
#   Layer 2 (eye_buf): Compact, rounder eye bounding box updated at 60 FPS
# ==============================================================================
view_lock = threading.Lock()
pending_size = [None]
vp_gen = [0]
VP = {}


def _build_detailed_metal_frame(scr_x, scr_y, w, h, border_x, border_y):
    """
    Generates a detailed 3D-lit corroded gunmetal steel bulkhead frame with:
    - Chamfered inner/outer bevels & corner miter welds
    - Sculpted 3D hemispherical rivets with recessed collars & specular glints
    - Multi-tone brushed dark steel, rust patches, verdigris grime & dried blood drips
    """
    dx_left = scr_x
    dx_right = w - scr_x
    dy_top = scr_y
    dy_bot = h - scr_y

    # Normalized signed distance inside the frame strip (0 at outer edge, 1 at inner lip)
    fx = np.minimum(dx_left, dx_right) / border_x
    fy = np.minimum(dy_top, dy_bot) / border_y
    is_frame = (fx <= 1.0) | (fy <= 1.0)
    # Closest edge coordinate in [0, 1] along the frame cross-section
    f_edge = np.minimum(fx, fy)

    # 1. Procedural 3D metal heightmap: beveled profile + pitted scratches + miter welds
    bevel_outer = np.clip(f_edge / 0.16, 0.0, 1.0)
    bevel_inner = np.clip((1.0 - f_edge) / 0.14, 0.0, 1.0)
    plate_z = np.minimum(bevel_outer, bevel_inner) * 0.55

    # Recessed groove right next to the inner edge + diagonal corner miter seam
    inner_groove = np.exp(-((f_edge - 0.86) / 0.045) ** 2) * 0.25
    miter_dist = np.abs(fx - fy)
    corner_seam = np.exp(-(miter_dist / 0.055) ** 2) * ((fx < 1.05) & (fy < 1.05)) * 0.35

    # Brushed metal scratches & pitted corrosion bumps
    pit1 = _fbm2d(scr_x * 0.032 + 4.1, scr_y * 0.032 - 2.7, octaves=4)
    pit2 = _fbm2d(scr_x * 0.095 - 6.3, scr_y * 0.095 + 1.9, octaves=3)
    brush_h = _vnoise2d(scr_x * 0.015, scr_y * 0.28)
    brush_v = _vnoise2d(scr_x * 0.28, scr_y * 0.015)
    brush = np.where(fy <= fx, brush_h, brush_v) * 0.08

    z_metal = plate_z - inner_groove - corner_seam + 0.16 * pit1 + 0.09 * pit2 + brush

    # 2. Sculpted 3D Hemispherical Bolts / Rivets placed evenly along all 4 sides
    riv_r = max(8.0, min(border_x, border_y) * 0.34)
    n_x_riv = max(4, int(round(w / max(135.0, border_x * 3.8))))
    n_y_riv = max(3, int(round(h / max(135.0, border_y * 3.8))))
    riv_xs = np.linspace(border_x * 0.52, w - border_x * 0.52, n_x_riv)
    riv_ys = np.linspace(border_y * 0.52, h - border_y * 0.52, n_y_riv)

    rivet_centers = []
    for rx in riv_xs:
        rivet_centers.append((rx, border_y * 0.52))
        rivet_centers.append((rx, h - border_y * 0.52))
    for ry in riv_ys[1:-1]:
        rivet_centers.append((border_x * 0.52, ry))
        rivet_centers.append((w - border_x * 0.52, ry))

    rivet_dome = np.zeros_like(scr_x, dtype=np.float32)
    rivet_collar = np.zeros_like(scr_x, dtype=np.float32)
    rivet_rust_halo = np.zeros_like(scr_x, dtype=np.float32)
    for rx, ry in rivet_centers:
        d_r = np.hypot(scr_x - rx, scr_y - ry)
        in_dome = d_r < riv_r
        if np.any(in_dome):
            dome_h = np.sqrt(np.maximum(0.0, 1.0 - (d_r / riv_r) ** 2))
            rivet_dome = np.maximum(rivet_dome, np.where(in_dome, dome_h, 0.0))
        # Dark recessed washer ring around each bolt + rust bleeding downward
        rivet_collar = np.maximum(rivet_collar, np.exp(-((d_r - riv_r * 1.15) / (riv_r * 0.22)) ** 2))
        drip_d = np.hypot((scr_x - rx) * 1.6, np.maximum(0.0, scr_y - ry) * 0.42 + np.maximum(0.0, ry - scr_y) * 1.6)
        rivet_rust_halo = np.maximum(rivet_rust_halo, np.exp(-(drip_d / (riv_r * 1.85)) ** 2))

    z_total = z_metal + 0.65 * rivet_dome - 0.24 * rivet_collar

    # 3. 3D Surface Normals + Studio Rim Lighting
    gy, gx = np.gradient(z_total)
    nx_m = -gx * 3.8
    ny_m = -gy * 3.8
    nz_m = np.ones_like(z_total)
    inv_l = 1.0 / np.sqrt(nx_m * nx_m + ny_m * ny_m + nz_m * nz_m)
    nx_m *= inv_l
    ny_m *= inv_l
    nz_m *= inv_l

    diff = np.clip(nx_m * (-0.38) + ny_m * (-0.54) + nz_m * 0.75, 0.0, 1.0)
    spec = np.clip(nx_m * (-0.25) + ny_m * (-0.36) + nz_m * 0.90, 0.0, 1.0) ** 18.0
    # Crisp specular highlight along inner chamfered steel edge
    inner_glint = np.exp(-((f_edge - 0.94) / 0.04) ** 2) * (0.35 + 0.65 * diff)

    # 4. Multi-Material Coloring: Cold Gunmetal Steel + Burnt Rust + Verdigris + Dried Blood
    rust_mask = np.clip((pit1 * 0.75 + pit2 * 0.55 + 0.35 * rivet_rust_halo - 0.02) * 1.85, 0.0, 1.0)
    verdigris = np.clip((-pit1 - 0.12) * 2.1, 0.0, 1.0) * 0.45

    # Vertical blood stains & drips along the top and bottom iron bars
    drip_wave = _fbm2d(scr_x * 0.055 + 8.2, scr_y * 0.012 - 1.4, octaves=3)
    blood_noise = _fbm2d(scr_x * 0.022 - 3.5, scr_y * 0.022 + 5.1, octaves=3)
    blood_mask = np.clip((blood_noise + 0.35 * drip_wave - 0.18) * 2.6, 0.0, 1.0)
    blood_mask *= np.clip(0.55 + 0.45 * np.exp(-((f_edge - 0.78) / 0.35) ** 2), 0.0, 1.0)

    # Cold weathered iron base RGB
    steel_r = 0.24 + 0.34 * diff
    steel_g = 0.25 + 0.35 * diff
    steel_b = 0.27 + 0.37 * diff

    # Burnt oxidized rust RGB (rougher, less shiny)
    rust_r = 0.46 + 0.44 * diff
    rust_g = 0.17 + 0.20 * diff
    rust_b = 0.06 + 0.08 * diff

    # Blend steel -> rust -> faint oxidized green grime -> dried crimson blood
    col_r = steel_r * (1.0 - rust_mask) + rust_r * rust_mask - verdigris * 0.08
    col_g = steel_g * (1.0 - rust_mask) + rust_g * rust_mask + verdigris * 0.12
    col_b = steel_b * (1.0 - rust_mask) + rust_b * rust_mask + verdigris * 0.09

    col_r = col_r * (1.0 - blood_mask * 0.78) + (0.38 + 0.22 * diff) * (blood_mask * 0.78)
    col_g = col_g * (1.0 - blood_mask * 0.88) + (0.03 + 0.03 * diff) * (blood_mask * 0.88)
    col_b = col_b * (1.0 - blood_mask * 0.88) + (0.03 + 0.03 * diff) * (blood_mask * 0.88)

    # Add metallic specular sheen (strongest on steel & rivet domes, muted on rust)
    metal_spec = spec * (1.0 - 0.65 * rust_mask) * (0.45 + 0.75 * (rivet_dome > 0.05))
    col_r += metal_spec * 0.65 + inner_glint * 0.28
    col_g += metal_spec * 0.64 + inner_glint * 0.27
    col_b += metal_spec * 0.68 + inner_glint * 0.30

    # Deep dark crevice ambient occlusion inside bolt collars, seams, and outer edge
    ao = np.clip(
        (0.28 + 0.72 * bevel_outer)
        * (1.0 - 0.65 * rivet_collar)
        * (1.0 - 0.60 * corner_seam)
        * (1.0 - 0.45 * inner_groove),
        0.08,
        1.0,
    )
    frame_rgb = np.clip(np.stack([col_r * ao, col_g * ao, col_b * ao], axis=-1) * 255.0, 0, 255).astype(np.uint8)
    return is_frame, frame_rgb


def rebuild_viewport(new_w, new_h):
    vp_gen[0] += 1
    cols = max(44, new_w // CW)
    rows = max(22, new_h // CH)
    w, h = cols * CW, rows * CH

    grid_r, grid_c = np.meshgrid(
        np.arange(rows, dtype=np.float32),
        np.arange(cols, dtype=np.float32),
        indexing="ij",
    )
    scr_x = (grid_c + 0.5) * CW
    scr_y = (grid_r + 0.5) * CH

    cx, cy = w * 0.50, h * 0.50

    # Tighter, rounder eye proportions (not stretched horizontally!)
    base_r = min(w * 0.26, h * 0.38)
    eye_rx = base_r * 1.06
    eye_ry = base_r * 0.86
    eye_r = base_r * 1.02
    iris_r = base_r * 0.45
    pup_r = iris_r * 0.36

    nx = (scr_x - cx) / eye_rx
    ny = (scr_y - cy) / eye_ry
    ang = np.arctan2(ny, nx)

    # 1. Sculpted 3D Wrinkled Skin Heightfield (Concentric folds, crow's feet, veins)
    warp1 = _fbm2d(nx * 2.0 + 3.2, ny * 2.0 - 1.7, octaves=3)
    warp2 = _fbm2d(nx * 4.4 - 5.1, ny * 4.4 + 2.9, octaves=3)
    pores = _fbm2d(nx * 13.5 + 1.3, ny * 13.5 + 6.7, octaves=2)

    d_orb = np.hypot(nx * 0.96, ny * 1.04) - 0.82 + 0.14 * warp1
    fold_wave = np.sin(np.maximum(0.0, d_orb) * 14.0 + warp2 * 2.2)
    concentric_folds = np.abs(fold_wave) ** 0.72
    upper_crease = np.exp(-((d_orb - 0.16) / 0.055) ** 2) * (ny < 0.0)
    lower_bag = np.exp(-((d_orb - 0.24) / 0.08) ** 2) * (ny > 0.0)

    corner_weight = np.clip((np.abs(nx) - 0.58) / 0.55, 0.0, 1.0) * np.exp(-(ny * ny) / 0.65)
    crows_feet = (np.abs(np.sin(ang * 13.0 + d_orb * 5.0 + warp2 * 1.8)) ** 0.65) * corner_weight

    vein_field = _fbm2d(nx * 3.6 + warp1 * 1.5 + 9.4, ny * 3.6 - warp2 * 1.2 - 4.1, octaves=3)
    skin_veins = np.clip(1.0 - np.abs(vein_field) * 9.0, 0.0, 1.0) ** 1.8

    z_skin = (
        0.52 * concentric_folds
        - 0.36 * upper_crease
        + 0.24 * lower_bag
        - 0.28 * (1.0 - crows_feet) * corner_weight
        + 0.24 * skin_veins
        + 0.12 * pores
    )

    gy, gx = np.gradient(z_skin)
    bump_strength = 4.6
    n_x = -gx * bump_strength
    n_y = -gy * bump_strength
    n_z = np.ones_like(z_skin)
    inv_len = 1.0 / np.sqrt(n_x * n_x + n_y * n_y + n_z * n_z)
    n_x *= inv_len
    n_y *= inv_len
    n_z *= inv_len

    lx, ly, lz = -0.25, -0.58, 0.77
    diff = np.clip(n_x * lx + n_y * ly + n_z * lz, 0.0, 1.0)
    hx, hy, hz = -0.14, -0.32, 0.94
    spec = np.clip(n_x * hx + n_y * hy + n_z * hz, 0.0, 1.0) ** 16.0

    crevice_ao = np.clip(0.35 + 0.65 * concentric_folds, 0.20, 1.0)
    crevice_ao *= (1.0 - 0.52 * upper_crease)
    vignette = np.clip(1.14 - 0.20 * np.hypot(nx * 0.55, ny * 0.62), 0.32, 1.0)

    skin_lum = np.clip((0.12 + 0.68 * diff) * crevice_ao * vignette + 0.42 * spec, 0.0, 1.0)
    skin_lum = np.clip(skin_lum - 0.16 * skin_veins, 0.0, 1.0)
    static_rgb = FLESH_LUT[(skin_lum * 255.0).astype(np.int32)].copy()

    # 2. Detailed 3D Corroded Steel Frame with Rivets, Welds, Rust & Blood Drips
    border_x = max(28.0, min(w, h) * 0.068)
    border_y = max(26.0, min(w, h) * 0.068)
    is_frame, frame_rgb = _build_detailed_metal_frame(scr_x, scr_y, w, h, border_x, border_y)

    # Deep ambient occlusion shadow cast by the thick metal frame onto the flesh
    dist_inner_frame = np.minimum(
        np.minimum(scr_x - border_x, (w - border_x) - scr_x),
        np.minimum(scr_y - border_y, (h - border_y) - scr_y),
    )
    frame_shadow = np.clip(dist_inner_frame / (border_x * 1.35), 0.12, 1.0)
    static_rgb = (static_rgb.astype(np.float32) * frame_shadow[..., None]).astype(np.uint8)
    static_rgb = np.where(is_frame[..., None], frame_rgb, static_rgb)

    static_int = (
        static_rgb[:, :, 0].astype(np.float32) * 0.30
        + static_rgb[:, :, 1].astype(np.float32) * 0.50
        + static_rgb[:, :, 2].astype(np.float32) * 0.20
    )
    static_ch = np.clip((static_int * (N_RAMP - 1) / 255.0).astype(np.int32), 0, N_RAMP - 1)

    # Pre-render the full-screen static ASCII background ONCE into a PIL Image
    bg_buf = np.empty((h, w, 3), dtype=np.uint8)
    np.multiply(
        GLYPH_ATLAS[static_ch].swapaxes(1, 2)[..., None],
        static_rgb[:, None, :, None, :],
        out=bg_buf.reshape(rows, CH, cols, CW, 3),
    )
    bg_pil = Image.fromarray(bg_buf)

    # 3. Tight Dynamic Eye Bounding Box (Only this compact rectangle updates at 60 FPS!)
    pad_x = eye_rx * 1.04
    pad_y = eye_ry * 0.94
    c0 = max(0, int((cx - pad_x) // CW))
    c1 = min(cols, int((cx + pad_x) // CW) + 2)
    r0 = max(0, int((cy - pad_y) // CH))
    r1 = min(rows, int((cy + pad_y) // CH) + 2)

    b_rows = r1 - r0
    b_cols = c1 - c0
    eye_x = c0 * CW
    eye_y = r0 * CH
    eye_w = b_cols * CW
    eye_h = b_rows * CH

    ex_sub = scr_x[r0:r1, c0:c1] - cx
    ey_sub = scr_y[r0:r1, c0:c1] - cy
    nx_sub = ex_sub / eye_rx

    # Rounder, more intense wide-open eyelid arch
    x_clamped = np.clip(nx_sub, -1.0, 1.0)
    top_arch = np.maximum(0.0, 1.0 - x_clamped * x_clamped) ** 0.58
    bot_arch = np.maximum(0.0, 1.0 - x_clamped * x_clamped) ** 0.68
    y_top_open = -eye_ry * (0.84 * top_arch + 0.04 * x_clamped * top_arch)
    y_bot_open = eye_ry * (0.76 * bot_arch - 0.04 * x_clamped * bot_arch)

    caruncle_dist = np.hypot((nx_sub + 0.87) * 1.45, (ey_sub / eye_ry - 0.05) * 2.1)
    caruncle_mask = (caruncle_dist < 0.25) & (ey_sub >= y_top_open) & (ey_sub <= y_bot_open)

    lid_w_noise = _fbm2d(ex_sub * 0.025 + 1.1, ey_sub * 0.045 - 2.3, octaves=3)
    lid_creases = np.abs(np.sin(ey_sub * 0.14 + lid_w_noise * 2.4)) ** 0.7
    lid_lum = np.clip(0.24 + 0.42 * lid_creases + 0.12 * lid_w_noise, 0.0, 1.0)
    lid_rgb_base = FLESH_LUT[(lid_lum * 255.0).astype(np.int32)]

    r_sphere_sq = (ex_sub / eye_r) ** 2 + (ey_sub / eye_r) ** 2
    nz_eye = np.sqrt(np.maximum(0.0, 1.0 - r_sphere_sq))
    base_sphere_light = 0.36 * nz_eye + 0.64 * np.maximum(
        0.0, 0.90 * nz_eye - (ey_sub / eye_r) * 0.22 - (ex_sub / eye_r) * 0.10
    )

    sub_static_rgb = static_rgb[r0:r1, c0:c1].copy()
    sub_static_ch = static_ch[r0:r1, c0:c1].copy()

    eye_buf = np.empty((eye_h, eye_w, 3), dtype=np.uint8)
    b0 = Image.core.new_block("RGB", (eye_w, eye_h))
    b1 = Image.core.new_block("RGB", (eye_w, eye_h))

    return {
        "GEN": vp_gen[0],
        "W": w,
        "H": h,
        "CX": cx,
        "CY": cy,
        "EYE_RX": eye_rx,
        "EYE_RY": eye_ry,
        "EYE_R": eye_r,
        "IRIS_R": iris_r,
        "PUP_R": pup_r,
        "BG_PIL": bg_pil,
        "EYE_X": eye_x,
        "EYE_Y": eye_y,
        "EYE_W": eye_w,
        "EYE_H": eye_h,
        "SUB_STATIC_RGB": sub_static_rgb,
        "SUB_STATIC_CH": sub_static_ch,
        "SUB_WORK_RGB": sub_static_rgb.copy(),
        "SUB_WORK_CH": sub_static_ch.copy(),
        "EX_SUB": ex_sub,
        "EY_SUB": ey_sub,
        "Y_TOP_OPEN": y_top_open,
        "Y_BOT_OPEN": y_bot_open,
        "CARUNCLE_MASK": caruncle_mask,
        "LID_RGB": lid_rgb_base,
        "SPHERE_LIGHT": base_sphere_light,
        "eye_buf": eye_buf,
        "eye_5d": eye_buf.reshape(b_rows, CH, b_cols, CW, 3),
        "blocks": [b0, b1],
        "wrapped": [Image.Image()._new(b0), Image.Image()._new(b1)],
        "buf_idx": 0,
    }


VP.update(rebuild_viewport(INIT_W, INIT_H))
bg_photo = ImageTk.PhotoImage(VP["BG_PIL"])
bg_img_id = cv.create_image(0, 0, image=bg_photo, anchor="nw")

eye_photo = ImageTk.PhotoImage(Image.new("RGB", (VP["EYE_W"], VP["EYE_H"])))
eye_img_id = cv.create_image(VP["EYE_X"], VP["EYE_Y"], image=eye_photo, anchor="nw")

last_disp_gen = [VP["GEN"]]
ready_frame = [None]
frame_lock = threading.Lock()


def on_configure(event):
    if event.widget is cv:
        if abs(event.width - VP["W"]) >= CW or abs(event.height - VP["H"]) >= CH:
            pending_size[0] = (event.width, event.height)


cv.bind("<Configure>", on_configure)

state = {
    "t0": time.perf_counter(),
    "last": 0.0,
    "look_x": 0.0,
    "look_y": 0.0,
    "blink": 0.0,
    "blink_timer": 3.0,
    "frame_count": 0,
}


def render(t, dt):
    state["frame_count"] += 1

    CX = VP["CX"]
    CY = VP["CY"]
    EYE_RX = VP["EYE_RX"]
    EYE_RY = VP["EYE_RY"]
    EYE_R = VP["EYE_R"]
    IRIS_R = VP["IRIS_R"]
    PUP_R = VP["PUP_R"]
    ex = VP["EX_SUB"]
    ey = VP["EY_SUB"]
    y_top_open = VP["Y_TOP_OPEN"]
    y_bot_open = VP["Y_BOT_OPEN"]

    # 1. Smooth damped eye tracking
    tgt_dx = mouse_pos[0] - CX
    tgt_dy = mouse_pos[1] - CY
    tgt_dist = m.hypot(tgt_dx, tgt_dy) + 1e-6

    max_def_x = EYE_RX * 0.38
    max_def_y = EYE_RY * 0.34
    reach = min(1.0, tgt_dist / (EYE_RX * 2.2))
    tlx = (tgt_dx / tgt_dist) * max_def_x * reach
    tly = (tgt_dy / tgt_dist) * max_def_y * reach

    if state["frame_count"] % 105 == 0 and rng.random() < 0.40:
        tlx += rng.uniform(-6.0, 6.0)
        tly += rng.uniform(-3.5, 3.5)

    lerp = min(1.0, dt * 11.5)
    state["look_x"] += (tlx - state["look_x"]) * lerp
    state["look_y"] += (tly - state["look_y"]) * lerp
    lx, ly = state["look_x"], state["look_y"]

    prox = min(tgt_dist / EYE_RX, 2.5)
    pupil_scale = clamp(0.68 + 0.25 * prox, 0.65, 1.32)
    cur_pup_r = PUP_R * pupil_scale
    pup_norm = cur_pup_r / IRIS_R

    # 2. Procedural Blinking
    state["blink_timer"] -= dt
    if state["blink_timer"] <= 0.0 and state["blink"] == 0.0:
        state["blink"] = 0.01

    if state["blink"] > 0.0:
        state["blink"] += dt * 8.2
        if state["blink"] >= m.pi:
            state["blink"] = 0.0
            state["blink_timer"] = rng.uniform(2.4, 6.2)

    blink_open = 1.0 if state["blink"] == 0.0 else max(0.0, 1.0 - m.sin(state["blink"]))

    # 3. Copy ONLY the small eye bbox static cells
    sub_rgb = VP["SUB_WORK_RGB"]
    sub_ch = VP["SUB_WORK_CH"]
    np.copyto(sub_rgb, VP["SUB_STATIC_RGB"])
    np.copyto(sub_ch, VP["SUB_STATIC_CH"])

    y_mid = (y_top_open + y_bot_open) * 0.5 + EYE_RY * 0.10
    y_top_cur = y_mid + (y_top_open - y_mid) * blink_open
    y_bot_cur = y_mid + (y_bot_open - y_mid) * blink_open

    in_open_socket = (ey >= y_top_open) & (ey <= y_bot_open)
    in_visible_eye = (ey >= y_top_cur) & (ey <= y_bot_cur)
    in_closing_lid = in_open_socket & (~in_visible_eye)

    # 4. Bloodshot Sclera rotating with gaze
    s_u = (((ex - lx * 0.72) / (EYE_R * 2.0) + 0.5) * VEIN_TEX_N).astype(np.int32)
    s_v = (((ey - ly * 0.72) / (EYE_R * 2.0) + 0.5) * VEIN_TEX_N).astype(np.int32)
    np.clip(s_u, 0, VEIN_TEX_N - 1, out=s_u)
    np.clip(s_v, 0, VEIN_TEX_N - 1, out=s_v)
    veins = VEIN_TEX[s_v, s_u]

    dist_top = ey - y_top_cur
    dist_bot = y_bot_cur - ey
    lid_cast = np.clip(dist_top / (EYE_RY * 0.34), 0.24, 1.0) * np.clip(
        dist_bot / (EYE_RY * 0.20), 0.45, 1.0
    )

    sclera_lum = np.clip(VP["SPHERE_LIGHT"] * lid_cast - veins * 0.58, 0.0, 1.0)
    eye_rgb = SCLERA_LUT[(sclera_lum * 255.0).astype(np.int32)]

    car_mask = VP["CARUNCLE_MASK"] & in_visible_eye
    if np.any(car_mask):
        eye_rgb[car_mask] = (150, 38, 42)

    # 5. Reactive Emerald-Gold Fibrous Iris
    idx_x = ex - lx
    idx_y = ey - ly
    iris_dist = np.hypot(idx_x, idx_y)
    in_iris = in_visible_eye & (iris_dist < IRIS_R)

    if np.any(in_iris):
        r_norm = iris_dist / IRIS_R
        r_tex = np.where(
            r_norm > pup_norm,
            0.34 + (r_norm - pup_norm) / max(0.1, 1.0 - pup_norm) * 0.66,
            0.34,
        )
        scale_r = r_tex / (r_norm + 1e-6)
        iu = ((idx_x * scale_r / IRIS_R * 0.5 + 0.5) * IRIS_TEX_N).astype(np.int32)
        iv = ((idx_y * scale_r / IRIS_R * 0.5 + 0.5) * IRIS_TEX_N).astype(np.int32)
        np.clip(iu, 0, IRIS_TEX_N - 1, out=iu)
        np.clip(iv, 0, IRIS_TEX_N - 1, out=iv)

        iris_col = (IRIS_TEX[iv, iu].astype(np.float32) * lid_cast[..., None]).astype(np.uint8)
        eye_rgb = np.where(in_iris[..., None], iris_col, eye_rgb)

    in_pupil = in_visible_eye & (iris_dist < cur_pup_r)
    eye_rgb[in_pupil] = (4, 2, 2)

    g1_d = np.hypot(idx_x + cur_pup_r * 0.58, idx_y + cur_pup_r * 0.62)
    g2_d = np.hypot(idx_x - IRIS_R * 0.36, idx_y - IRIS_R * 0.28)
    is_glint = in_visible_eye & ((g1_d < cur_pup_r * 0.44) | (g2_d < cur_pup_r * 0.22))
    eye_rgb[is_glint] = (242, 252, 246)

    # 6. Composite dynamic eye + dark lash rim into the small eye bbox
    lash_rim = (
        (np.abs(ey - y_top_cur) < max(3.0, EYE_RY * 0.045))
        | (np.abs(ey - y_bot_cur) < max(2.5, EYE_RY * 0.032))
    ) & (np.abs(ex) < EYE_RX * 0.98)

    if np.any(in_closing_lid):
        sub_rgb[in_closing_lid] = VP["LID_RGB"][in_closing_lid]

    sub_rgb[in_visible_eye] = eye_rgb[in_visible_eye]
    sub_rgb[lash_rim] = (sub_rgb[lash_rim].astype(np.uint16) * 35 // 100).astype(np.uint8)

    sub_int = (
        sub_rgb[:, :, 0].astype(np.float32) * 0.30
        + sub_rgb[:, :, 1].astype(np.float32) * 0.50
        + sub_rgb[:, :, 2].astype(np.float32) * 0.20
    )
    eye_ch = np.clip((sub_int * (N_RAMP - 1) / 255.0).astype(np.int32), 0, N_RAMP - 1)
    eye_ch = np.where(in_visible_eye & (~in_iris) & (veins > 0.48), IDX_VEIN, eye_ch)
    eye_ch = np.where(in_pupil, 0, eye_ch)
    eye_ch = np.where(is_glint, IDX_GLINT, eye_ch)

    active_mask = in_open_socket | lash_rim
    sub_ch[active_mask] = eye_ch[active_mask]

    # 7. Vectorized glyph blit ONLY on the small eye bounding box
    np.multiply(
        GLYPH_ATLAS[sub_ch].swapaxes(1, 2)[..., None],
        sub_rgb[:, None, :, None, :],
        out=VP["eye_5d"],
    )

    idx = VP["buf_idx"]
    ew, eh = VP["EYE_W"], VP["EYE_H"]
    img_update = Image.frombuffer("RGB", (ew, eh), VP["eye_buf"], "raw", "RGB", 0, 1)
    img_update.im.convert_into(VP["blocks"][idx])
    with frame_lock:
        ready_frame[0] = (
            VP["wrapped"][idx],
            VP["GEN"],
            VP["EYE_X"],
            VP["EYE_Y"],
            ew,
            eh,
            VP["BG_PIL"],
        )
    VP["buf_idx"] = 1 - idx


def force_blink(_=None):
    if state["blink"] == 0.0:
        state["blink"] = 0.01


root.bind("r", force_blink)
root.bind("R", force_blink)


def animation_worker():
    state["t0"] = time.perf_counter()
    state["last"] = 0.0
    target_dt = 1.0 / FPS
    next_tick = time.perf_counter()

    while not stop_event.is_set():
        if pending_size[0] is not None:
            nw, nh = pending_size[0]
            pending_size[0] = None
            with view_lock:
                VP.update(rebuild_viewport(nw, nh))
            next_tick = time.perf_counter()

        now = time.perf_counter()
        t = now - state["t0"]
        dt = clamp(t - state["last"], 0.0, 0.1)
        state["last"] = t

        try:
            with view_lock:
                render(t, dt)
        except Exception:
            if stop_event.is_set():
                break
            raise

        next_tick += target_dt
        rem = next_tick - time.perf_counter()
        if rem > 0.001:
            time.sleep(rem)
        elif rem < -0.05:
            next_tick = time.perf_counter()


worker_thread = threading.Thread(target=animation_worker, daemon=True)
worker_thread.start()

aud_thread = threading.Thread(target=audio_worker, args=(stop_event,), daemon=True)
aud_thread.start()

disp_fps_t0 = [time.perf_counter()]
disp_fps_frames = [0]


def tick():
    global bg_photo, eye_photo
    if stop_event.is_set():
        return
    try:
        mouse_pos[0] = cv.winfo_pointerx() - cv.winfo_rootx()
        mouse_pos[1] = cv.winfo_pointery() - cv.winfo_rooty()

        item = None
        with frame_lock:
            if ready_frame[0] is not None:
                item = ready_frame[0]
                ready_frame[0] = None

        if item is not None:
            frm, gen, ex, ey, ew, eh, bg_pil = item
            if gen != last_disp_gen[0]:
                last_disp_gen[0] = gen
                bg_photo = ImageTk.PhotoImage(bg_pil)
                cv.itemconfig(bg_img_id, image=bg_photo)
                eye_photo = ImageTk.PhotoImage(Image.new("RGB", (ew, eh)))
                cv.itemconfig(eye_img_id, image=eye_photo)
                cv.coords(eye_img_id, ex, ey)
            eye_photo.paste(frm)
            disp_fps_frames[0] += 1

        now = time.perf_counter()
        if now - disp_fps_t0[0] >= 0.5:
            fps_now = disp_fps_frames[0] / (now - disp_fps_t0[0])
            disp_fps_t0[0] = now
            disp_fps_frames[0] = 0
            root.title(
                f"Resident Evil: Revelations 2  |  {fps_now:.0f} FPS  |  F11: Fullscreen  |  R: Blink  |  Esc: Quit"
            )

        root.after(2, tick)
    except tk.TclError:
        pass


root.after(2, tick)
root.mainloop()
stop_event.set()