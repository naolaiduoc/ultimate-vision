"""Generate a crisp, SDF-rendered studio-grade application icon for Ultimate Vision."""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
ASSETS_DIR = ROOT / "assets"
UI_DIR = ROOT / "ui"


def _sd_segment(px: np.ndarray, py: np.ndarray, ax: float, ay: float, bx: float, by: float) -> np.ndarray:
    pax, pay = px - ax, py - ay
    bax, bay = bx - ax, by - ay
    h = np.clip((pax * bax + pay * bay) / (bax * bax + bay * bay + 1e-12), 0.0, 1.0)
    return np.hypot(pax - bax * h, pay - bay * h)


def _sd_vesica(px: np.ndarray, py: np.ndarray, r: float, d: float) -> np.ndarray:
    """Exact horizontal vesica (optical almond/eye lens) Signed Distance Field."""
    ax = np.abs(px)
    ay = np.abs(py)
    b = np.sqrt(max(1e-6, r * r - d * d))
    cond = (ay - b) * d > ax * b
    dist1 = np.hypot(ax, ay - b)
    dist2 = np.hypot(ax - d, ay) - r
    # Horizontal orientation: swap x and y in standard vertical vesica
    # Let's compute directly with centers at (0, +d) and (0, -d) of radius r:
    dist_top = np.hypot(ax, ay + d) - r
    return np.where((ax - b) * d > ay * b, np.hypot(ax - b, ay), dist_top)


def build_ultimate_vision_icon(size: int = 1024) -> Image.Image:
    s = size
    cx = cy = s / 2.0
    aa = 1.6 / s  # subpixel anti-aliasing width in normalized [-1, 1] space

    y, x = np.mgrid[0:s, 0:s].astype(np.float32)
    u = (x - cx) / (s * 0.5)  # [-1, 1]
    v = (y - cy) / (s * 0.5)  # [-1, 1]

    # 1. Rounded Squircle Backdrop
    nx, ny = u / 0.88, v / 0.88
    p = 4.6
    dist_sq = (np.abs(nx) ** p + np.abs(ny) ** p) ** (1.0 / p)
    bg_alpha = np.clip((1.0 - dist_sq) * 95.0, 0.0, 1.0)

    # Rich light-to-deep sapphire gradient (Apple/Fluent studio aesthetic)
    t = np.clip((u * 0.55 + v * 0.65 + 1.15) / 2.3, 0.0, 1.0)
    sheen = np.exp(-((u + 0.35) ** 2 + (v + 0.45) ** 2) * 2.4)
    br = 18.0 + 36.0 * (1.0 - t) + 45.0 * sheen
    bg = 108.0 + 96.0 * (1.0 - t) + 52.0 * sheen
    bb = 228.0 + 26.0 * (1.0 - t) + 25.0 * sheen

    # Crisp glass inner rim
    rim = np.exp(-((dist_sq - 0.965) / 0.022) ** 2) * 0.45
    br = np.clip(br + rim * 160, 0, 255)
    bg = np.clip(bg + rim * 190, 0, 255)
    bb = np.clip(bb + rim * 220, 0, 255)

    base = np.zeros((s, s, 4), dtype=np.uint8)
    base[:, :, 0] = br.astype(np.uint8)
    base[:, :, 1] = bg.astype(np.uint8)
    base[:, :, 2] = bb.astype(np.uint8)
    base[:, :, 3] = (bg_alpha * 255).astype(np.uint8)
    img = Image.fromarray(base, mode="RGBA")

    # 2. Pure Mathematical SDF Emblem Layer (zero jagged seams!)
    # Corner viewport framing brackets (rounded caps via segment SDF)
    bp = 0.56
    ba = 0.21
    bw = 0.030
    segs = [
        (-bp, -bp + ba, -bp, -bp), (-bp, -bp, -bp + ba, -bp),  # TL
        (bp - ba, -bp, bp, -bp), (bp, -bp, bp, -bp + ba),      # TR
        (-bp, bp - ba, -bp, bp), (-bp, bp, -bp + ba, bp),      # BL
        (bp - ba, bp, bp, bp), (bp, bp, bp, bp - ba),          # BR
    ]
    d_brackets = np.full_like(u, 10.0)
    for ax, ay, bx, by in segs:
        d_brackets = np.minimum(d_brackets, _sd_segment(u, v, ax, ay, bx, by) - bw)
    brackets_a = np.clip((0.0 - d_brackets) / (aa * 1.4) + 0.5, 0.0, 1.0) * 0.80

    # Optical Vesica (Eye) SDF: outer contour ring + subtle translucent lens interior
    d_eye = _sd_vesica(u, v, r=0.80, d=0.47)
    eye_ring_sd = np.abs(d_eye) - 0.038
    eye_ring_a = np.clip((0.0 - eye_ring_sd) / (aa * 1.4) + 0.5, 0.0, 1.0)
    eye_fill_a = np.clip((0.0 - d_eye) / (aa * 1.4) + 0.5, 0.0, 1.0) * 0.16

    # Iris white disc, sapphire ring, luminous cyan core, specular glint
    dist_center = np.hypot(u, v)
    iris_white_a = np.clip((0.235 - dist_center) / (aa * 1.4) + 0.5, 0.0, 1.0)
    iris_blue_a = np.clip((0.145 - dist_center) / (aa * 1.4) + 0.5, 0.0, 1.0)
    core_cyan_a = np.clip((0.072 - dist_center) / (aa * 1.4) + 0.5, 0.0, 1.0)
    glint_a = np.clip((0.044 - np.hypot(u + 0.078, v + 0.078)) / (aa * 1.4) + 0.5, 0.0, 1.0)

    # Compose crisp white shapes onto emblem RGBA
    white_a = np.clip(np.maximum.reduce([brackets_a, eye_fill_a, eye_ring_a, iris_white_a]), 0.0, 1.0)
    er = np.full_like(u, 255.0)
    eg = np.full_like(u, 255.0)
    eb = np.full_like(u, 255.0)

    # Blend deep sapphire iris over white disc
    er = er * (1.0 - iris_blue_a) + 22.0 * iris_blue_a
    eg = eg * (1.0 - iris_blue_a) + 104.0 * iris_blue_a
    eb = eb * (1.0 - iris_blue_a) + 235.0 * iris_blue_a

    # Blend luminous cyan core
    er = er * (1.0 - core_cyan_a) + 56.0 * core_cyan_a
    eg = eg * (1.0 - core_cyan_a) + 204.0 * core_cyan_a
    eb = eb * (1.0 - core_cyan_a) + 255.0 * core_cyan_a

    # Blend pure white specular glint
    er = er * (1.0 - glint_a) + 255.0 * glint_a
    eg = eg * (1.0 - glint_a) + 255.0 * glint_a
    eb = eb * (1.0 - glint_a) + 255.0 * glint_a

    emblem_arr = np.zeros((s, s, 4), dtype=np.uint8)
    emblem_arr[:, :, 0] = np.clip(er, 0, 255).astype(np.uint8)
    emblem_arr[:, :, 1] = np.clip(eg, 0, 255).astype(np.uint8)
    emblem_arr[:, :, 2] = np.clip(eb, 0, 255).astype(np.uint8)
    emblem_arr[:, :, 3] = (white_a * 255).astype(np.uint8)
    emblem_img = Image.fromarray(emblem_arr, mode="RGBA")

    # Soft studio elevation shadow underneath emblem
    shadow = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    sh_alpha = emblem_img.split()[3].point(lambda val: int(val * 0.30))
    shadow.paste((6, 24, 68, 255), (0, int(s * 0.016)), sh_alpha)
    shadow = shadow.filter(ImageFilter.GaussianBlur(radius=s * 0.018))

    img = Image.alpha_composite(img, shadow)
    img = Image.alpha_composite(img, emblem_img)
    return img


def main() -> None:
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    UI_DIR.mkdir(parents=True, exist_ok=True)

    master = build_ultimate_vision_icon(1024)

    png_512 = master.resize((512, 512), Image.Resampling.LANCZOS)
    png_512.save(ASSETS_DIR / "ultimate_vision.png", format="PNG")

    fav_64 = master.resize((64, 64), Image.Resampling.LANCZOS)
    fav_64.save(UI_DIR / "favicon.png", format="PNG")

    # Mobile PWA & Capacitor APK / IPA icons
    mobile_dir = UI_DIR / "mobile"
    mobile_dir.mkdir(parents=True, exist_ok=True)
    master.resize((192, 192), Image.Resampling.LANCZOS).save(mobile_dir / "icon-192.png", format="PNG")
    png_512.save(mobile_dir / "icon-512.png", format="PNG")

    res_dir = ROOT / "mobile_app" / "resources"
    res_dir.mkdir(parents=True, exist_ok=True)
    master.save(res_dir / "icon.png", format="PNG")
    ios_bg = Image.new("RGB", (1024, 1024), (243, 246, 251))
    ios_bg.paste(master, (0, 0), master)
    ios_bg.save(res_dir / "icon-ios-1024.png", format="PNG")
    # Clean Light Studio Splash Screen (2732x2732) for Capacitor Android & iOS
    splash = Image.new("RGB", (2732, 2732), (243, 246, 251))
    logo_sp = master.resize((680, 680), Image.Resampling.LANCZOS)
    splash.paste(logo_sp, ((2732 - 680) // 2, (2732 - 680) // 2), logo_sp)
    splash.save(res_dir / "splash.png", format="PNG")

    # Sync mobile web bundle into mobile_app/www for Capacitor
    import shutil
    www_dir = ROOT / "mobile_app" / "www"
    if www_dir.exists():
        shutil.rmtree(www_dir, ignore_errors=True)
    shutil.copytree(mobile_dir, www_dir)

    ico_sizes = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    master.save(ASSETS_DIR / "ultimate_vision.ico", format="ICO", sizes=ico_sizes)
    print(f"Generated crisp SDF icon: {ASSETS_DIR / 'ultimate_vision.ico'}")


if __name__ == "__main__":
    main()
