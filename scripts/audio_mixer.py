"""3-Bus One-Pass FFmpeg Audio Mixer for artwork-voice-shorts-v1.

Bus 1: Voice (Google AI Studio TTS WAVs, highpass + gentle compression)
Bus 2: BGM (sidechain ducking ~ -14dB during narration, swells in pauses)
Bus 3: SFX (subtle paper_turn.wav etc. at cut boundaries)
Master: -16.0 LUFS loudnorm -> AAC 192k 48kHz (.m4a)
"""
from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

SKILL_ROOT = Path(__file__).resolve().parent.parent

FORBIDDEN_BGM_TAGS: frozenset[str] = frozenset({
    "trap", "drill", "dubstep", "horror", "scary", "creepy",
    "drone", "dark_ambient", "phonk", "metal", "hardcore", "edm",
})


def _resolve_asset_path(raw_path: str, project_root: Path) -> Path:
    p = Path(raw_path)
    if p.is_absolute() and p.is_file():
        return p
    if (project_root / p).is_file():
        return project_root / p
    if (SKILL_ROOT / p).is_file():
        return SKILL_ROOT / p
    if (SKILL_ROOT / "assets" / "sfx" / p.name).is_file():
        return SKILL_ROOT / "assets" / "sfx" / p.name
    return project_root / p


def mix_three_bus_audio(
    project: dict[str, Any],
    timeline: dict[str, Any],
    project_root: Path,
    out_m4a: Path | str,
) -> Path:
    """Mix Voice + BGM (sidechain ducked) + SFX into a -16.0 LUFS AAC 192k 48kHz file."""
    total_dur = float(timeline["total_duration_sec"])
    out_p = Path(out_m4a)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    tmp_p = out_p.with_suffix(".tmp.m4a")

    audio_cfg = project.get("audio") or {}
    bgm_rel = audio_cfg.get("bgm_path")
    bgm_start_sec = float(audio_cfg.get("bgm_start_sec", 0.0))
    bgm_gain_db = float(audio_cfg.get("bgm_base_gain_db", -6.0))

    inputs: list[str] = []
    filters: list[str] = []
    idx = 0

    # Base silent bed of exact total_dur
    inputs.extend(["-f", "lavfi", "-t", f"{total_dur:.4f}", "-i", "anullsrc=r=48000:cl=stereo"])
    silence_idx = idx
    idx += 1

    # Bus 1: Voice tracks
    voice_labels: list[str] = []
    for cidx, cut in enumerate(timeline.get("cuts", [])):
        wp = cut.get("wav_path")
        vstart = cut.get("voice_start_sec")
        if not wp or vstart is None or not Path(wp).is_file():
            continue
        inputs.extend(["-i", str(wp)])
        delay_ms = max(0, int(round(float(vstart) * 1000.0)))
        lbl = f"v{cidx}"
        filters.append(
            f"[{idx}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
            f"adelay={delay_ms}|{delay_ms},"
            f"highpass=f=80,acompressor=threshold=-20dB:ratio=2.2:attack=15:release=180[{lbl}]"
        )
        voice_labels.append(f"[{lbl}]")
        idx += 1

    if voice_labels:
        filters.append(
            f"[{silence_idx}:a]{''.join(voice_labels)}amix=inputs={len(voice_labels) + 1}:"
            f"duration=first:dropout_transition=0:normalize=0,"
            f"loudnorm=I=-16:TP=-1.5:LRA=11[bus1]"
        )
    else:
        filters.append(f"[{silence_idx}:a]anull[bus1]")

    # Bus 2: BGM with -14dB sidechain ducking when voice is active
    has_bgm = False
    if bgm_rel:
        bgm_path = _resolve_asset_path(str(bgm_rel), project_root)
        if bgm_path.is_file():
            has_bgm = True
            inputs.extend(["-stream_loop", "-1", "-i", str(bgm_path)])
            fade_out_st = max(0.0, total_dur - 2.2)
            filters.append(
                f"[{idx}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
                f"atrim={bgm_start_sec:.4f}:{bgm_start_sec + total_dur:.4f},asetpts=PTS-STARTPTS,"
                f"loudnorm=I=-22:TP=-2.0:LRA=9,"
                f"volume={bgm_gain_db:+.2f}dB,"
                f"afade=t=in:st=0:d=0.5,afade=t=out:st={fade_out_st:.4f}:d=2.2:curve=exp[bgm_bed]"
            )
            idx += 1

            if voice_labels:
                filters.append("[bus1]asplit=2[bus1_mix][bus1_sc]")
                # Duck BGM smoothly (~ -14dB) during speech, swell back in pauses
                filters.append(
                    "[bgm_bed][bus1_sc]sidechaincompress="
                    "threshold=0.012:ratio=6:attack=150:release=850:knee=6:makeup=1[bus2]"
                )
                bus1_ref = "[bus1_mix]"
            else:
                filters.append("[bgm_bed]anull[bus2]")
                bus1_ref = "[bus1]"
        else:
            bus1_ref = "[bus1]"
    else:
        bus1_ref = "[bus1]"

    # Bus 3: Subtle SFX (e.g., paper_turn.wav)
    sfx_labels: list[str] = []
    for sidx, cut in enumerate(timeline.get("cuts", [])):
        sfx_spec = cut.get("sfx")
        if not sfx_spec:
            continue
        sfx_name = sfx_spec.get("path") if isinstance(sfx_spec, dict) else str(sfx_spec)
        sfx_gain = float(sfx_spec.get("gain_db", -12.0)) if isinstance(sfx_spec, dict) else -12.0
        sfx_path = _resolve_asset_path(sfx_name, project_root)
        if not sfx_path.is_file():
            continue
        inputs.extend(["-i", str(sfx_path)])
        delay_ms = max(0, int(round(float(cut["start_sec"]) * 1000.0)))
        lbl = f"s{sidx}"
        filters.append(
            f"[{idx}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
            f"volume={sfx_gain:+.2f}dB,adelay={delay_ms}|{delay_ms}[{lbl}]"
        )
        sfx_labels.append(f"[{lbl}]")
        idx += 1

    mix_inputs = [bus1_ref]
    if has_bgm:
        mix_inputs.append("[bus2]")
    if sfx_labels:
        filters.append(
            f"[{silence_idx}:a]{''.join(sfx_labels)}amix=inputs={len(sfx_labels) + 1}:"
            f"duration=first:dropout_transition=0:normalize=0[bus3]"
        )
        mix_inputs.append("[bus3]")

    filters.append(
        f"{''.join(mix_inputs)}amix=inputs={len(mix_inputs)}:duration=first:dropout_transition=0:normalize=0,"
        f"loudnorm=I=-16.0:TP=-1.5:LRA=9[master]"
    )

    cmd = [
        "ffmpeg",
        "-y",
        "-nostdin",
        *inputs,
        "-filter_complex",
        ";".join(filters),
        "-map",
        "[master]",
        "-t",
        f"{total_dur:.4f}",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-ar",
        "48000",
        str(tmp_p),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=180)
    if out_p.exists():
        out_p.unlink()
    tmp_p.replace(out_p)
    return out_p
