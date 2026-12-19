"""Quality & Compliance Validator for artwork-voice-shorts-v1."""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any

from audio_mixer import FORBIDDEN_BGM_TAGS
from render_engine import check_glyph_coverage, find_serif_font

FORBIDDEN_CLICHES: tuple[str, ...] = (
    "걸작", "충격적인", "충격적", "레전드", "미쳤다", "소름",
    "완벽한", "대박", "역대급", "무조건", "인공지능",
)
_RIGHTS_LEAK_RE = re.compile(
    r"\(\s*(?:Public\s*Domain|PD|CC0(?:\s*1\.0)?|Wikimedia\s*Commons)\s*\)",
    re.IGNORECASE,
)
_TAG_STRIP_RE = re.compile(r"\[/?(?:gold|red|blue)\]")


def _ending_suffix(text: str) -> str:
    plain = _TAG_STRIP_RE.sub("", text).strip()
    plain = re.sub(r"[.,!?\"'…\s]+$", "", plain)
    for suf in ("입니다", "습니다", "네요", "어요", "아요", "죠"):
        if plain.endswith(suf):
            return suf
    return plain[-2:] if len(plain) >= 2 else plain


def validate_pre_render(
    project: dict[str, Any],
    timeline: dict[str, Any],
    project_root: Path,
    lang: str = "ko",
) -> dict[str, Any]:
    """Run pre-render QC: copyright 4-way, clichés, endings, BGM guard, runtime, 0.2s hook, glyph coverage."""
    errors: list[str] = []
    warnings: list[str] = []

    # 1. Copyright 4-way verification (evidence/)
    artworks = project.get("artworks") or []
    if not artworks:
        errors.append("QC-Copyright: artworks 목록이 비어 있습니다.")
    for art in artworks:
        aid = art.get("id", "unknown")
        ev = art.get("evidence_path")
        if not ev or not (project_root / ev).is_file():
            errors.append(f"QC-Copyright: 작품 '{aid}'의 저작권 증빙 파일(evidence/)이 없습니다: {ev}")
        for req_k in ("copyright_status", "source_url", "license"):
            if not str(art.get(req_k) or "").strip():
                errors.append(f"QC-Copyright: 작품 '{aid}'에 '{req_k}' 항목이 누락되었습니다.")

    # 2. BGM mood guard
    audio_cfg = project.get("audio") or {}
    bgm_tags = {str(t).strip().lower() for t in (audio_cfg.get("bgm_genre_tags") or [])}
    bgm_path_str = str(audio_cfg.get("bgm_path") or "").lower()
    for tok in re.split(r"[^a-z0-9]+", bgm_path_str):
        if tok in FORBIDDEN_BGM_TAGS:
            errors.append(f"QC-BGM: 명화에 부적합한 BGM 키워드 '{tok}' 감지됨.")
    bad_tags = bgm_tags & FORBIDDEN_BGM_TAGS
    if bad_tags:
        errors.append(f"QC-BGM: 금지된 BGM 무드 태그 감지: {sorted(bad_tags)}")

    # 3. Runtime profile & 0.2s hook & gallery_linger_voice ending
    cuts = timeline.get("cuts") or []
    total_dur = float(timeline.get("total_duration_sec") or 0.0)
    profile = str(timeline.get("runtime_profile") or "tiktok_60plus")
    if profile == "tiktok_60plus" and not (60.5 <= total_dur <= 75.0):
        warnings.append(f"QC-Runtime: tiktok_60plus 권장(61~72초) 범위를 벗어남: {total_dur:.2f}초")
    elif profile == "shorts_compact" and not (32.0 <= total_dur <= 58.0):
        warnings.append(f"QC-Runtime: shorts_compact 권장(35~55초) 범위를 벗어남: {total_dur:.2f}초")

    if cuts:
        c0 = cuts[0]
        vs = c0.get("voice_start_sec")
        if vs is None or float(vs) > 0.201:
            errors.append(f"QC-Hook: Cut 1 내레이션 시작({vs}s)이 0.2초를 초과했습니다.")
        last = cuts[-1]
        if last.get("shot_type") == "gallery_linger_voice":
            tail_linger = float(last["duration_sec"]) - float(last.get("voice_duration_sec") or 0.0)
            if tail_linger < 2.3 or tail_linger > 3.8:
                warnings.append(f"QC-Ending: 엔딩 도록 여운({tail_linger:.2f}초)이 권장 2.5~3.5초를 벗어남.")

    # 4. Text checks (clichés, consecutive endings, legal leak, glyph coverage)
    all_text_parts: list[str] = []
    if project.get("series_badge"):
        all_text_parts.append(str(project["series_badge"]))
    prev_end = ""
    for cut in cuts:
        sub = str(cut.get("subtitle") or "").strip()
        nar = str(cut.get("narration") or "").strip()
        for txt in (sub, nar):
            if not txt:
                continue
            plain = _TAG_STRIP_RE.sub("", txt)
            all_text_parts.append(plain)
            for term in FORBIDDEN_CLICHES:
                if term in plain:
                    errors.append(f"QC-Text: 금지 평가어 '{term}' 포함됨 -> '{plain}'")
            if _RIGHTS_LEAK_RE.search(plain):
                errors.append(f"QC-Text: 화면 자막에 법무 표기 괄호 유출 -> '{plain}'")
        if sub:
            end = _ending_suffix(sub)
            if end and prev_end and end == prev_end and end in ("죠", "입니다", "습니다", "네요", "어요", "아요"):
                errors.append(f"QC-Text: 자막 어미 반복('{end}') 감지 -> '{sub}'")
            prev_end = end
        for pl in (cut.get("plaque_lines") or []):
            s_pl = str(pl)
            all_text_parts.append(s_pl)
            if _RIGHTS_LEAK_RE.search(s_pl):
                errors.append(f"QC-Ending: 명판(plaque_lines)에 법무 괄호 유출 -> '{s_pl}'")

    font_path = find_serif_font(lang)
    missing = check_glyph_coverage(font_path, "\n".join(all_text_parts))
    if missing:
        errors.append(f"QC-Font: 폰트({font_path.name})에 누락된 글자(두부 현상 위험): {missing[:10]}")

    return {"ok": len(errors) == 0, "errors": errors, "warnings": warnings}


def validate_post_render(final_mp4: Path, expected_dur: float) -> dict[str, Any]:
    """Check final MP4 streams, duration sync, and -16.0 LUFS integrated loudness."""
    errors: list[str] = []
    warnings: list[str] = []

    if not final_mp4.is_file() or final_mp4.stat().st_size < 10_000:
        return {"ok": False, "errors": [f"QC-Post: 최종 영상 파일이 없거나 손상됨: {final_mp4}"], "warnings": []}

    probe_raw = subprocess.check_output(
        ["ffprobe", "-v", "quiet", "-print_format", "json", "-show_format", "-show_streams", str(final_mp4)],
        text=True,
        timeout=30,
    )
    info = json.loads(probe_raw)
    streams = info.get("streams") or []
    has_v = any(s.get("codec_type") == "video" for s in streams)
    has_a = any(s.get("codec_type") == "audio" for s in streams)
    if not has_v or not has_a:
        errors.append(f"QC-Post: 스트림 누락 (video={has_v}, audio={has_a})")

    dur = float((info.get("format") or {}).get("duration") or 0.0)
    if abs(dur - expected_dur) > 0.8:
        warnings.append(f"QC-Post: 영상 길이({dur:.2f}s)와 타임라인({expected_dur:.2f}s) 차이 > 0.8s")

    # Measure integrated loudness (LUFS) via ebur128
    proc = subprocess.run(
        ["ffmpeg", "-nostdin", "-i", str(final_mp4), "-af", "ebur128=framelog=quiet", "-f", "null", "-"],
        capture_output=True,
        text=True,
        timeout=60,
    )
    m = re.search(r"I:\s*(-?\d+(?:\.\d+)?)\s*LUFS", proc.stderr)
    lufs = float(m.group(1)) if m else None
    if lufs is not None and not (-18.0 <= lufs <= -14.0):
        warnings.append(f"QC-Audio: 최종 음압({lufs:.1f} LUFS)이 -16.0 LUFS 기준과 차이 남")

    return {"ok": len(errors) == 0, "errors": errors, "warnings": warnings, "duration_sec": dur, "lufs": lufs}
