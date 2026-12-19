"""Master Pipeline for artwork-voice-shorts-v1.

Outputs to: E:\\유튜브 쇼츠\\완성본_음성\\{project}\\{lang}\\
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from audio_mixer import mix_three_bus_audio
from qc_validator import validate_post_render, validate_pre_render
from render_engine import render_video_and_assets
from voice_tts import generate_voice_and_timeline

DEFAULT_EXPORT_ROOT = Path(r"E:\유튜브 쇼츠\완성본_음성")


def _export_text_files(project: dict[str, Any], out_dir: Path, lang: str) -> None:
    pub = project.get("publishing") or {}
    mapping = {
        f"title_{lang}.txt": pub.get(f"title_{lang}") or project.get("title") or "",
        f"description_{lang}.txt": pub.get(f"description_{lang}") or "",
        f"pinned_comment_{lang}.txt": pub.get(f"pinned_comment_{lang}") or "",
        f"reels_caption_{lang}.txt": pub.get(f"reels_caption_{lang}") or "",
    }
    for fname, content in mapping.items():
        (out_dir / fname).write_text(str(content).strip() + "\n", encoding="utf-8")


def run_pipeline(
    project_json_path: Path,
    *,
    lang: str = "ko",
    scratch_mode: bool = False,
    export_root: Path | None = None,
) -> dict[str, Any]:
    project_root = project_json_path.resolve().parent
    project = json.loads(project_json_path.read_text(encoding="utf-8"))
    proj_slug = str(project.get("project_id") or project_root.name)

    base_out = export_root or DEFAULT_EXPORT_ROOT
    out_dir = base_out / proj_slug / lang
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. TTS + Audio-Driven Timeline
    timeline = generate_voice_and_timeline(project, project_root, lang=lang, scratch_mode=scratch_mode)
    (project_root / "build" / lang / "timeline.json").write_text(
        json.dumps(timeline, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    # 2. Pre-Render QC Gates
    pre_qc = validate_pre_render(project, timeline, project_root, lang=lang)
    if not pre_qc["ok"]:
        raise RuntimeError("Pre-render QC failed:\n" + "\n".join(pre_qc["errors"]))

    # 3. Video + Subtitle + Safezone Grid + Reels Cover
    render_res = render_video_and_assets(project, timeline, project_root, out_dir, lang=lang)

    # 4. 3-Bus Audio Mix
    mixed_m4a = project_root / "build" / lang / "mixed_audio.m4a"
    mix_three_bus_audio(project, timeline, project_root, mixed_m4a)

    # 5. Final Mux
    final_mp4 = out_dir / f"final_{lang}.mp4"
    tmp_mp4 = out_dir / f"final_{lang}.tmp.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y", "-nostdin",
            "-i", str(render_res["silent_mp4"]),
            "-i", str(mixed_m4a),
            "-c:v", "copy",
            "-c:a", "copy",
            "-movflags", "+faststart",
            "-shortest",
            str(tmp_mp4),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        timeout=120,
    )
    try:
        if final_mp4.exists():
            final_mp4.unlink()
        tmp_mp4.replace(final_mp4)
    except PermissionError:
        ver = 2
        while True:
            alt = out_dir / f"final_{lang}_v{ver}.mp4"
            try:
                if alt.exists():
                    alt.unlink()
                tmp_mp4.replace(alt)
                final_mp4 = alt
                break
            except PermissionError:
                ver += 1

    # 6. Metadata TXT files
    _export_text_files(project, out_dir, lang)

    # 7. Post-Render QC
    post_qc = validate_post_render(final_mp4, float(timeline["total_duration_sec"]))
    if not post_qc["ok"]:
        raise RuntimeError("Post-render QC failed:\n" + "\n".join(post_qc["errors"]))

    return {
        "ok": True,
        "out_dir": str(out_dir),
        "final_mp4": str(final_mp4),
        "cover": str(render_res["cover"]),
        "reels_cover": str(render_res["reels_cover"]),
        "debug_safezone_grid": str(render_res["debug_safezone_grid"]),
        "pre_warnings": pre_qc["warnings"],
        "post_qc": post_qc,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="artwork-voice-shorts-v1 pipeline")
    parser.add_argument("project_json", type=Path, help="Path to project.json")
    parser.add_argument("--lang", default="ko", help="Language code (ko, en, ja)")
    parser.add_argument("--scratch", action="store_true", help="Use offline scratch WAVs instead of API TTS")
    parser.add_argument("--export-root", type=Path, default=None, help="Override export root directory")
    args = parser.parse_args()

    res = run_pipeline(
        args.project_json,
        lang=args.lang,
        scratch_mode=args.scratch,
        export_root=args.export_root,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
