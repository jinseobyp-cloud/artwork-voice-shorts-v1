"""9:16 Video, Subtitle, Reels Cover & Safezone Grid Renderer for artwork-voice-shorts-v1.

Uses only Pillow + fonttools + system FFmpeg subprocess (no MoviePy / ffmpeg-python).
"""
from __future__ import annotations

import gc
import math
import re
import subprocess
from pathlib import Path
from typing import Any

from fontTools.ttLib import TTFont
from PIL import Image, ImageDraw, ImageFilter, ImageFont

SKILL_ROOT = Path(__file__).resolve().parent.parent
W, H = 1080, 1920
FPS = 30
MAX_SUBTITLE_WIDTH_PX = 720
MAX_SUBTITLE_BOTTOM_Y = 1380
SUBTITLE_FONT_SIZE = 58
SERIES_BADGE_Y = 236
SERIES_BADGE_FONT_SIZE = 34
WARM_WHITE = (247, 245, 240)

_SEMANTIC_COLORS = {
    "default": (250, 248, 242),
    "gold": (255, 216, 77),
    "red": (255, 107, 99),
    "blue": (126, 200, 255),
}
_TAG_SPLIT_RE = re.compile(r"(\[/?(?:gold|red|blue)\])")
_TAG_STRIP_RE = re.compile(r"\[/?(?:gold|red|blue)\]")


def find_serif_font(lang: str = "ko") -> Path:
    """Locate bundled bold serif font (NotoSerifKR / MaruBuri) in assets/fonts."""
    font_dir = SKILL_ROOT / "assets" / "fonts"
    candidates = [
        "NotoSerifKR-Bold.otf",
        "NotoSerifKR-SemiBold.otf",
        "MaruBuri-Bold.ttf",
        "MaruBuri-SemiBold.ttf",
        "NotoSerifKR-Regular.otf",
        "MaruBuri-Regular.ttf",
    ]
    if lang.lower().startswith("ja"):
        candidates = [
            "NotoSerifKR-Bold.otf",
            "NotoSerifKR-SemiBold.otf",
            "MaruBuri-Bold.ttf",
            *candidates,
        ]
    for name in candidates:
        p = font_dir / name
        if p.is_file():
            return p
    win_fallback = Path(r"C:\Windows\Fonts\malgunbd.ttf")
    if win_fallback.is_file():
        return win_fallback
    raise FileNotFoundError(f"No serif font found in {font_dir}")


def check_glyph_coverage(font_path: Path, text: str) -> list[str]:
    """Verify via fontTools that all non-whitespace characters exist in font cmap (0 Tofu)."""
    tt = TTFont(str(font_path))
    cmap = tt.getBestCmap() or {}
    missing: list[str] = []
    for ch in text:
        if ch.isspace():
            continue
        if ord(ch) not in cmap and ch not in missing:
            missing.append(ch)
    return missing


def _strip_tags(text: str) -> str:
    return _TAG_STRIP_RE.sub("", text or "")


def _parse_semantic_chars(text: str) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    role = "default"
    for part in _TAG_SPLIT_RE.split(text or ""):
        if part in ("[gold]", "[red]", "[blue]"):
            role = part[1:-1]
        elif part in ("[/gold]", "[/red]", "[/blue]"):
            role = "default"
        else:
            for ch in part:
                out.append((ch, role))
    return out


def _wrap_semantic_lines(
    text: str,
    font: ImageFont.FreeTypeFont,
    max_width_px: int = MAX_SUBTITLE_WIDTH_PX,
) -> list[list[tuple[str, str]]]:
    """Wrap semantic-tagged text into lines within max_width_px (<= 720px)."""
    raw_lines = (text or "").strip().splitlines()
    wrapped: list[list[tuple[str, str]]] = []
    for raw_line in raw_lines:
        tokens = _parse_semantic_chars(raw_line.strip())
        if not tokens:
            continue
        cur: list[tuple[str, str]] = []
        for ch, role in tokens:
            candidate = "".join(c for c, _ in cur) + ch
            if cur and font.getlength(candidate) > max_width_px:
                # Try breaking at last space
                last_sp = -1
                for idx in range(len(cur) - 1, -1, -1):
                    if cur[idx][0] == " ":
                        last_sp = idx
                        break
                if last_sp > 0:
                    wrapped.append(cur[:last_sp])
                    cur = cur[last_sp + 1 :] + [(ch, role)]
                else:
                    wrapped.append(cur)
                    cur = [(ch, role)]
            else:
                cur.append((ch, role))
        if cur:
            wrapped.append(cur)
    return wrapped[:2]  # Max 2 concise lines


def make_bottom_gradient_overlay(
    y_start: int = 940,
    y_end: int = 1540,
    max_alpha: int = 155,
) -> Image.Image:
    """Create a borderless, ultra-smooth bottom gradient scrim for subtitle legibility."""
    strip = Image.new("RGBA", (1, H), (0, 0, 0, 0))
    px = strip.load()
    span = max(1, y_end - y_start)
    for y in range(y_start, H):
        if y <= y_end:
            t = (y - y_start) / float(span)
            eased = t * t * (3.0 - 2.0 * t)
            alpha = int(round(max_alpha * eased))
        else:
            t_tail = (y - y_end) / float(max(1, H - y_end))
            alpha = int(round(max_alpha + 15 * t_tail))
        px[0, y] = (8, 8, 12, min(255, max(0, alpha)))
    return strip.resize((W, H), Image.Resampling.NEAREST)


def render_series_badge_overlay(
    badge_text: str,
    font_path: Path,
    *,
    y: int = SERIES_BADGE_Y,
    font_size: int = SERIES_BADGE_FONT_SIZE,
    tracking: float = 2.0,
) -> Image.Image:
    """Render museum exhibition pill badge inside top safe zone (y >= 220)."""
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    text = (badge_text or "").strip()
    if not text:
        return overlay

    font = ImageFont.truetype(str(font_path), font_size)
    if "·" in text:
        idx_dot = text.index("·")
        gold_part = text[:idx_dot].rstrip()
        white_part = " " + text[idx_dot:].lstrip()
        chars_roles = [(ch, "gold") for ch in gold_part] + [(ch, "default") for ch in white_part]
    else:
        chars_roles = [(ch, "gold") for ch in text]

    total_tw = sum(font.getlength(ch) for ch, _ in chars_roles) + tracking * max(0, len(chars_roles) - 1)
    bbox = font.getbbox(text)
    glyph_h = max(font_size, bbox[3] - bbox[1])

    pad_x = 30
    pad_y = 14
    pill_w = total_tw + pad_x * 2
    pill_h = glyph_h + pad_y * 2
    x0 = (W - pill_w) / 2.0
    y0 = float(y)
    x1 = x0 + pill_w
    y1 = y0 + pill_h
    radius = pill_h / 2.0

    draw = ImageDraw.Draw(overlay)
    draw.rounded_rectangle(
        [(x0, y0), (x1, y1)],
        radius=radius,
        fill=(10, 10, 14, 145),
        outline=(255, 208, 64, 125),
        width=2,
    )

    cx = (W - total_tw) / 2.0
    cy = y0 + (pill_h - glyph_h) / 2.0 - bbox[1]
    for ch, role in chars_roles:
        color = _SEMANTIC_COLORS.get(role, _SEMANTIC_COLORS["default"]) + (255,)
        draw.text(
            (cx, cy),
            ch,
            font=font,
            fill=color,
            stroke_width=1,
            stroke_fill=(10, 10, 14, 170),
        )
        cx += font.getlength(ch) + tracking
    return overlay


def render_subtitle_overlay(
    text: str,
    font: ImageFont.FreeTypeFont,
    *,
    bottom_y: int = MAX_SUBTITLE_BOTTOM_Y,
    font_size: int = SUBTITLE_FONT_SIZE,
    max_width_px: int = MAX_SUBTITLE_WIDTH_PX,
    stroke_width: int = 4,
) -> Image.Image:
    """Render bold cinema_lyric serif subtitle (58px, <= 720px width, y <= 1380px, soft shadow)."""
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    if not text.strip():
        return overlay

    lines = _wrap_semantic_lines(text, font, max_width_px)
    if not lines:
        return overlay

    line_h = int(round(font_size * 1.38))
    total_h = line_h * len(lines)
    top_y = max(240, min(bottom_y, MAX_SUBTITLE_BOTTOM_Y) - total_h)

    # Soft shadow layer (no dark band / no hard box)
    shadow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    s_draw = ImageDraw.Draw(shadow)
    for l_idx, line_tokens in enumerate(lines):
        plain_line = "".join(c for c, _ in line_tokens)
        lw = font.getlength(plain_line)
        x = (W - lw) / 2.0
        y = top_y + l_idx * line_h
        s_draw.text((x + 2, y + 3), plain_line, font=font, fill=(0, 0, 0, 220))
    shadow = shadow.filter(ImageFilter.GaussianBlur(radius=4))
    overlay = Image.alpha_composite(overlay, shadow)

    # Crisp foreground text with dark outline + semantic gold/accent colors
    t_draw = ImageDraw.Draw(overlay)
    for l_idx, line_tokens in enumerate(lines):
        plain_line = "".join(c for c, _ in line_tokens)
        lw = font.getlength(plain_line)
        cx = (W - lw) / 2.0
        cy = top_y + l_idx * line_h
        for ch, role in line_tokens:
            color = _SEMANTIC_COLORS.get(role, _SEMANTIC_COLORS["default"]) + (255,)
            t_draw.text(
                (cx, cy),
                ch,
                font=font,
                fill=color,
                stroke_width=stroke_width,
                stroke_fill=(10, 10, 14, 240),
            )
            cx += font.getlength(ch)
    return overlay


def _make_ambient_blur_bg(img: Image.Image) -> Image.Image:
    """Create full-bleed 1080x1920 ambient blurred artwork background without huge intermediate buffers."""
    iw, ih = img.size
    target_aspect = W / float(H)
    if (iw / float(ih)) > target_aspect:
        ch = ih
        cw = max(1, int(round(ch * target_aspect)))
    else:
        cw = iw
        ch = max(1, int(round(cw / target_aspect)))
    x0 = max(0, (iw - cw) // 2)
    y0 = max(0, (ih - ch) // 2)
    bg = img.crop((x0, y0, x0 + cw, y0 + ch)).resize((W, H), Image.Resampling.BILINEAR)
    bg = bg.filter(ImageFilter.GaussianBlur(radius=28))
    # Subtle dark vignette so artwork & subtitle pop cleanly
    dark = Image.new("RGBA", (W, H), (8, 8, 12, 125))
    return Image.alpha_composite(bg.convert("RGBA"), dark).convert("RGB")


def _ease_in_out(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return t * t * (3.0 - 2.0 * t)


def _compute_roi_box(roi: dict[str, Any] | None, iw: int, ih: int, default_zoom: float = 1.0) -> tuple[float, float, float, float]:
    """Return (cx, cy, crop_w, crop_h) in source image coordinates with 9:16 aspect."""
    if roi and all(k in roi for k in ("cx", "cy", "zoom")):
        cx = float(roi["cx"]) * iw
        cy = float(roi["cy"]) * ih
        zoom = max(1.0, min(3.6, float(roi["zoom"])))
    else:
        cx, cy = iw * 0.5, ih * 0.5
        zoom = max(1.0, min(3.6, default_zoom))

    target_aspect = W / float(H)
    src_aspect = iw / float(ih)
    if src_aspect > target_aspect:
        base_h = float(ih)
        base_w = base_h * target_aspect
    else:
        base_w = float(iw)
        base_h = base_w / target_aspect

    cw = base_w / zoom
    ch = base_h / zoom
    cx = max(cw * 0.5, min(iw - cw * 0.5, cx))
    cy = max(ch * 0.5, min(ih - ch * 0.5, cy))
    return cx, cy, cw, ch


def _render_affine_frame(
    src_img: Image.Image,
    bg_img: Image.Image,
    start_box: tuple[float, float, float, float],
    end_box: tuple[float, float, float, float],
    progress: float,
    full_bleed: bool = True,
) -> Image.Image:
    """Render a jitter-free subpixel AFFINE camera frame."""
    p = _ease_in_out(progress)
    cx = start_box[0] + (end_box[0] - start_box[0]) * p
    cy = start_box[1] + (end_box[1] - start_box[1]) * p
    cw = start_box[2] + (end_box[2] - start_box[2]) * p
    ch = start_box[3] + (end_box[3] - start_box[3]) * p

    if full_bleed:
        sx = cw / float(W)
        sy = ch / float(H)
        x0 = cx - cw * 0.5
        y0 = cy - ch * 0.5
        return src_img.transform(
            (W, H),
            Image.Transform.AFFINE,
            (sx, 0.0, x0, 0.0, sy, y0),
            resample=Image.Resampling.BICUBIC,
        )

    # Framed artwork centered optically over ambient_blur_bg
    frame = bg_img.copy()
    iw, ih = src_img.size
    fit_w = int(W * 0.90)
    fit_h = int(round(fit_w * (ih / float(iw))))
    if fit_h > int(H * 0.54):
        fit_h = int(H * 0.54)
        fit_w = int(round(fit_h * (iw / float(ih))))
    art_resized = src_img.resize((fit_w, fit_h), Image.Resampling.LANCZOS)
    px = (W - fit_w) // 2
    py = max(220, (H - fit_h) // 2 - 140)
    frame.paste(art_resized, (px, py))
    return frame


def render_gallery_linger_frame(
    plaque_lines: list[str],
    font_path: Path,
    artwork_img: Image.Image | None = None,
) -> Image.Image:
    """Render framed full artwork + 3-line serif nameplate on Warm White (#F7F5F0) background."""
    img = Image.new("RGB", (W, H), WARM_WHITE)
    draw = ImageDraw.Draw(img)

    title_font = ImageFont.truetype(str(font_path), 46)
    meta_font = ImageFont.truetype(str(font_path), 32)
    lines = [str(x).strip() for x in (plaque_lines or []) if str(x).strip()][:3]

    if artwork_img is not None:
        iw, ih = artwork_img.size
        max_fw, max_fh = int(W * 0.72), 920
        scale = min(max_fw / float(iw), max_fh / float(ih))
        fw, fh = int(round(iw * scale)), int(round(ih * scale))
        art_fit = artwork_img.resize((fw, fh), Image.Resampling.LANCZOS)
        ax = (W - fw) // 2
        ay = 250 + (max_fh - fh) // 2
        # Subtle museum mat border
        draw.rectangle([(ax - 12, ay - 12), (ax + fw + 12, ay + fh + 12)], fill=(252, 250, 246), outline=(215, 210, 200), width=2)
        img.paste(art_fit, (ax, ay))
        cy = ay + fh + 95
    else:
        cy = H // 2 - 90

    draw.line([(W // 2 - 55, cy - 36), (W // 2 + 55, cy - 36)], fill=(175, 165, 150), width=2)

    for idx, line in enumerate(lines):
        fnt = title_font if idx == 0 else meta_font
        color = (26, 26, 30) if idx == 0 else (88, 84, 78)
        lw = fnt.getlength(line)
        draw.text(((W - lw) / 2.0, cy + idx * 60), line, font=fnt, fill=color)
    return img


def generate_safezone_debug_grid(
    frame_img: Image.Image,
    out_path: Path,
) -> Path:
    """Save debug_safezone_grid.jpg visualizing 720px box, y<=1380px limit, and UI margins."""
    dbg = frame_img.convert("RGBA")
    ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)

    # Subtitle safe box: x in [180, 900] (720px wide), y <= 1380
    d.rectangle([(180, 1180), (900, MAX_SUBTITLE_BOTTOM_Y)], outline=(0, 255, 140, 220), width=3)
    # Danger bottom UI zone (y > 1380)
    d.rectangle([(0, MAX_SUBTITLE_BOTTOM_Y + 1), (W, H)], fill=(255, 50, 50, 65))
    # Right-side platform icons zone (x > 920, y > 900)
    d.rectangle([(920, 900), (W, MAX_SUBTITLE_BOTTOM_Y)], fill=(255, 180, 0, 55))
    # Top UI zone (y < 220)
    d.rectangle([(0, 0), (W, 220)], fill=(255, 50, 50, 45))

    merged = Image.alpha_composite(dbg, ov).convert("RGB")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    merged.save(out_path, quality=92)
    return out_path


def generate_exhibition_cover(
    artwork_img: Image.Image,
    hook_text: str,
    subtitle_meta: str,
    font_path: Path,
    out_path: Path,
    *,
    series_badge: str = "",
    roi: dict[str, Any] | None = None,
) -> Path:
    """Generate unified 1080x1920 cover (cover_{lang}.jpg) inside IG 3:4 / TikTok / Shorts safezone (y:340..1440, x:90..990)."""
    iw, ih = artwork_img.size
    box = _compute_roi_box(roi, iw, ih, default_zoom=1.18)
    bg = _make_ambient_blur_bg(artwork_img)
    frame = _render_affine_frame(artwork_img, bg, box, box, 0.0, full_bleed=True)

    # Borderless smooth dark gradient behind central-to-bottom text area (works on bright paintings too)
    grad = make_bottom_gradient_overlay(y_start=780, y_end=1580, max_alpha=180)
    frame.paste(grad, (0, 0), grad)

    # Top museum pill badge at y=380 (42px, inside y>=340 safezone)
    if series_badge.strip():
        badge_ov = render_series_badge_overlay(
            series_badge,
            font_path,
            y=380,
            font_size=42,
            tracking=2.5,
        )
        frame.paste(badge_ov, (0, 0), badge_ov)

    # Main 2-line hook (80px bold serif, <=900px wide for >=90px side margins, y: ~1100..1310)
    if hook_text.strip():
        hook_font = ImageFont.truetype(str(font_path), 80)
        hook_ov = render_subtitle_overlay(
            hook_text,
            hook_font,
            bottom_y=1315,
            font_size=80,
            max_width_px=900,
            stroke_width=5,
        )
        frame.paste(hook_ov, (0, 0), hook_ov)

    # Thin gold divider + artwork title (year) at y=1380 (inside y<=1440 safezone)
    if subtitle_meta.strip():
        ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(ov)
        d.line([(W // 2 - 48, 1348), (W // 2 + 48, 1348)], fill=(255, 216, 77, 195), width=2)
        meta_font = ImageFont.truetype(str(font_path), 30)
        mw = meta_font.getlength(subtitle_meta.strip())
        mx = (W - mw) / 2.0
        my = 1368
        d.text(
            (mx, my),
            subtitle_meta.strip(),
            font=meta_font,
            fill=(245, 242, 235, 240),
            stroke_width=2,
            stroke_fill=(10, 10, 14, 190),
        )
        frame.paste(ov, (0, 0), ov)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    frame.save(out_path, quality=95)
    return out_path


def generate_reels_cover(
    artwork_img: Image.Image,
    hook_text: str,
    font_path: Path,
    out_path: Path,
    *,
    series_badge: str = "",
) -> Path:
    """Generate 1080x1920 Reels cover respecting 3:4 profile grid safezone (1080x1440 centered)."""
    bg = _make_ambient_blur_bg(artwork_img)
    iw, ih = artwork_img.size
    # Fit artwork cleanly inside 3:4 center zone (y: 240..1680)
    target_w = int(W * 0.86)
    target_h = int(round(target_w * (ih / float(iw))))
    if target_h > 920:
        target_h = 920
        target_w = int(round(target_h * (iw / float(ih))))
    art = artwork_img.resize((target_w, target_h), Image.Resampling.LANCZOS)
    bg.paste(art, ((W - target_w) // 2, 340))

    if series_badge.strip():
        badge_ov = render_series_badge_overlay(series_badge, font_path, y=250)
        bg = Image.alpha_composite(bg.convert("RGBA"), badge_ov).convert("RGB")

    if hook_text.strip():
        bottom_grad = make_bottom_gradient_overlay()
        bg = Image.alpha_composite(bg.convert("RGBA"), bottom_grad).convert("RGB")
        fnt = ImageFont.truetype(str(font_path), SUBTITLE_FONT_SIZE)
        sub_ov = render_subtitle_overlay(hook_text, fnt, bottom_y=1480, font_size=SUBTITLE_FONT_SIZE)
        bg = Image.alpha_composite(bg.convert("RGBA"), sub_ov).convert("RGB")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    bg.save(out_path, quality=95)
    return out_path


def render_video_and_assets(
    project: dict[str, Any],
    timeline: dict[str, Any],
    project_root: Path,
    out_dir: Path,
    lang: str = "ko",
) -> dict[str, Path]:
    """Render silent 9:16 MP4 via FFmpeg rawvideo pipe + debug_safezone_grid.jpg + reels_cover_{lang}.jpg."""
    out_dir.mkdir(parents=True, exist_ok=True)
    build_dir = project_root / "build" / lang
    build_dir.mkdir(parents=True, exist_ok=True)

    font_path = find_serif_font(lang)
    sub_font_size = int(project.get("subtitle_font_size") or SUBTITLE_FONT_SIZE)
    sub_font = ImageFont.truetype(str(font_path), sub_font_size)
    series_badge_text = str(project.get("series_badge") or "").strip()
    series_badge_overlay = (
        render_series_badge_overlay(series_badge_text, font_path)
        if series_badge_text
        else None
    )
    bottom_grad_overlay = make_bottom_gradient_overlay()

    artworks_map: dict[str, Image.Image] = {}
    bg_map: dict[str, Image.Image] = {}
    for art in project.get("artworks", []):
        aid = str(art.get("id"))
        ap = Path(art["path"])
        if not ap.is_absolute():
            ap = project_root / ap
        img = Image.open(ap).convert("RGB")
        if max(img.size) > 3200:
            img.thumbnail((3200, 3200), Image.Resampling.LANCZOS)
        artworks_map[aid] = img
        bg_map[aid] = _make_ambient_blur_bg(img)
        gc.collect()

    silent_mp4 = build_dir / "silent_video.mp4"
    ffmpeg_cmd = [
        "ffmpeg",
        "-y",
        "-nostdin",
        "-f",
        "image2pipe",
        "-vcodec",
        "ppm",
        "-r",
        str(FPS),
        "-i",
        "-",
        "-c:v",
        "libx264",
        "-preset",
        "faster",
        "-threads",
        "2",
        "-crf",
        "18",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        str(silent_mp4),
    ]

    render_log = build_dir / "ffmpeg_render.log"
    log_fh = render_log.open("wb")
    proc = subprocess.Popen(
        ffmpeg_cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=log_fh,
    )
    assert proc.stdin is not None

    sample_debug_frame: Image.Image | None = None
    cuts = timeline["cuts"]

    first_art = next(iter(artworks_map.values()))
    pub = project.get("publishing") or {}
    cover_cfg = project.get("cover") or {}
    cover_hook = str(
        cover_cfg.get(f"hook_{lang}")
        or pub.get(f"reels_hook_{lang}")
        or cuts[0].get("subtitle")
        or project.get("title", "")
    ).strip()
    cover_sub = str(cover_cfg.get(f"subtitle_{lang}") or "").strip()
    if not cover_sub:
        for cut in cuts:
            pl = cut.get("plaque_lines") or []
            if pl:
                cover_sub = str(pl[0]).strip()
                break
    cover_roi = cover_cfg.get("roi") or cuts[0].get("start_roi")
    cover_path = generate_exhibition_cover(
        first_art,
        cover_hook,
        cover_sub,
        font_path,
        out_dir / f"cover_{lang}.jpg",
        series_badge=series_badge_text,
        roi=cover_roi,
    )

    try:
        if bool(project.get("include_cover_intro", False)):
            intro_frames = max(1, int(project.get("intro_cover_frames") or 3))
            cover_img = Image.open(cover_path).convert("RGB")
            import io
            cbuf = io.BytesIO()
            cover_img.save(cbuf, format="PPM")
            cbytes = cbuf.getvalue()
            cbuf.close()
            for _ in range(intro_frames):
                proc.stdin.write(cbytes)
            cover_img.close()
        for c_idx, cut in enumerate(cuts):
            dur = float(cut["duration_sec"])
            n_frames = max(1, int(round(dur * FPS)))
            shot_type = str(cut.get("shot_type") or "push_in")
            sub_text = str(cut.get("subtitle") or "").strip()
            sub_overlay = (
                render_subtitle_overlay(sub_text, sub_font, font_size=sub_font_size)
                if sub_text
                else None
            )

            if shot_type == "gallery_linger_voice":
                end_aid = str(cut.get("artwork_id") or (next(iter(artworks_map.keys()))))
                linger_frame = render_gallery_linger_frame(
                    cut.get("plaque_lines") or [],
                    font_path,
                    artwork_img=artworks_map.get(end_aid),
                )
                if sub_overlay is not None:
                    linger_frame.paste(sub_overlay, (0, 0), sub_overlay)
                import io
                ppm_buf = io.BytesIO()
                linger_frame.save(ppm_buf, format="PPM")
                linger_bytes = ppm_buf.getvalue()
                ppm_buf.close()
                for _ in range(n_frames):
                    proc.stdin.write(linger_bytes)
                del linger_bytes
                linger_frame.close()
                gc.collect()
                continue

            aid = str(cut.get("artwork_id") or (next(iter(artworks_map.keys()))))
            src_img = artworks_map[aid]
            bg_img = bg_map[aid]
            iw, ih = src_img.size

            if shot_type == "cold_open_macro":
                s_box = _compute_roi_box(cut.get("start_roi"), iw, ih, default_zoom=1.85)
                e_box = _compute_roi_box(cut.get("end_roi"), iw, ih, default_zoom=1.45)
            elif shot_type == "pull_out":
                s_box = _compute_roi_box(cut.get("start_roi"), iw, ih, default_zoom=1.55)
                e_box = _compute_roi_box(cut.get("end_roi"), iw, ih, default_zoom=1.05)
            else:
                s_box = _compute_roi_box(cut.get("start_roi"), iw, ih, default_zoom=1.05)
                e_box = _compute_roi_box(cut.get("end_roi"), iw, ih, default_zoom=1.35)

            full_bleed = shot_type != "framed"
            for f_idx in range(n_frames):
                prog = f_idx / float(max(1, n_frames - 1))
                frame = _render_affine_frame(src_img, bg_img, s_box, e_box, prog, full_bleed=full_bleed)
                if sub_overlay is not None:
                    frame.paste(bottom_grad_overlay, (0, 0), bottom_grad_overlay)
                if series_badge_overlay is not None:
                    frame.paste(series_badge_overlay, (0, 0), series_badge_overlay)
                if sub_overlay is not None:
                    frame.paste(sub_overlay, (0, 0), sub_overlay)
                if sample_debug_frame is None and sub_overlay is not None:
                    sample_debug_frame = frame.copy()
                frame.save(proc.stdin, format="PPM")
                frame.close()
                if f_idx % 30 == 0:
                    gc.collect()
            gc.collect()

        proc.stdin.close()
        ret = proc.wait(timeout=300)
        log_fh.close()
        if ret != 0:
            err_msg = render_log.read_text(encoding="utf-8", errors="ignore")
            raise RuntimeError(f"FFmpeg video encoding failed ({ret}): {err_msg[-1500:]}")
    finally:
        if proc.stdin and not proc.stdin.closed:
            proc.stdin.close()
        if not log_fh.closed:
            log_fh.close()

    if sample_debug_frame is None:
        first_art = next(iter(artworks_map.values()))
        sample_debug_frame = _make_ambient_blur_bg(first_art)

    debug_grid_path = generate_safezone_debug_grid(sample_debug_frame, out_dir / "debug_safezone_grid.jpg")

    reels_cover_path = generate_reels_cover(
        first_art,
        cover_hook,
        font_path,
        out_dir / f"reels_cover_{lang}.jpg",
        series_badge=series_badge_text,
    )

    return {
        "silent_mp4": silent_mp4,
        "debug_safezone_grid": debug_grid_path,
        "cover": cover_path,
        "reels_cover": reels_cover_path,
    }
