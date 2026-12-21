"""Google AI Studio TTS & Audio-Driven Timeline Builder for artwork-voice-shorts-v1."""
from __future__ import annotations

import math
import os
import re
import struct
import subprocess
import time
import wave
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

SKILL_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_TTS_MODEL = "gemini-2.5-flash-preview-tts"
DEFAULT_VOICE_NAME = "Charon"  # Deep, calm documentary-friendly voice


def load_api_key(project_root: Path | None = None) -> str:
    """Load GEMINI_API_KEY from project .env or skill .env without exposing secrets."""
    candidates = []
    if project_root is not None:
        candidates.append(project_root / ".env")
    candidates.append(SKILL_ROOT / ".env")
    for env_path in candidates:
        if env_path.is_file():
            load_dotenv(dotenv_path=env_path, override=False)
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key or key.startswith("여기에_") or key == "YOUR_API_KEY_HERE":
        return ""
    return key


def probe_wav_duration_ffprobe(wav_path: Path | str) -> float:
    """Measure exact WAV duration in seconds using ffprobe (with wave fallback)."""
    p = Path(wav_path)
    try:
        out = subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(p),
            ],
            text=True,
            timeout=30,
        ).strip()
        return float(out)
    except Exception:
        with wave.open(str(p), "rb") as wf:
            return float(wf.getnframes()) / float(max(1, wf.getframerate()))


def normalize_wav_48k(src: Path | str, dst: Path | str, trim_silence: bool = True) -> Path:
    """Normalize any audio/PCM-wrapped WAV to 48kHz stereo pcm_s16le."""
    src_p, dst_p = Path(src), Path(dst)
    dst_p.parent.mkdir(parents=True, exist_ok=True)
    tmp_p = dst_p.with_suffix(".tmp.wav")
    af = (
        "silenceremove=start_periods=1:start_silence=0.03:start_threshold=-48dB,"
        "areverse,silenceremove=start_periods=1:start_silence=0.03:start_threshold=-48dB,areverse"
        if trim_silence
        else "anull"
    )
    cmd = [
        "ffmpeg",
        "-y",
        "-nostdin",
        "-i",
        str(src_p),
        "-af",
        af,
        "-ar",
        "48000",
        "-ac",
        "2",
        "-c:a",
        "pcm_s16le",
        str(tmp_p),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60)
    if dst_p.exists():
        dst_p.unlink()
    tmp_p.replace(dst_p)
    return dst_p


def _write_pcm_as_wav(pcm_bytes: bytes, dst: Path, sample_rate: int = 24000) -> Path:
    """Wrap raw 16-bit mono PCM bytes from Gemini TTS into a valid WAV file."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(dst), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)
    return dst


def _synthesize_scratch_wav(dst: Path, text: str, sample_rate: int = 48000) -> Path:
    """Generate a deterministic scratch WAV for offline testing without API calls."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    chars = max(8, len([c for c in text if not c.isspace()]))
    dur = max(2.2, min(11.0, chars * 0.145 + 0.5))
    n_samples = int(round(dur * sample_rate))
    tmp = dst.with_suffix(".tmp.wav")
    with wave.open(str(tmp), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        frames = bytearray()
        for i in range(n_samples):
            t = i / float(sample_rate)
            env = 1.0
            if t < 0.06:
                env = t / 0.06
            elif t > dur - 0.06:
                env = max(0.0, (dur - t) / 0.06)
            val = int(round(1400.0 * env * math.sin(2.0 * math.pi * 196.0 * t)))
            frames.extend(struct.pack("<hh", val, val))
        wf.writeframes(bytes(frames))
    if dst.exists():
        dst.unlink()
    tmp.replace(dst)
    return dst


def synthesize_cut_tts(
    *,
    api_key: str,
    narration: str,
    voice_direction: str,
    out_wav: Path,
    voice_name: str = DEFAULT_VOICE_NAME,
    model: str = DEFAULT_TTS_MODEL,
) -> Path:
    """Call Google AI Studio TTS (google-genai) for one cut and save normalized 48kHz WAV."""
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=api_key, http_options={"api_version": "v1alpha"})
    prompt = narration.strip()
    if voice_direction.strip():
        prompt = f"[Voice Direction: {voice_direction.strip()}]\n{prompt}"

    response = None
    for attempt in range(5):
        try:
            response = client.models.generate_content(
                model=model,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_modalities=["AUDIO"],
                    speech_config=types.SpeechConfig(
                        voice_config=types.VoiceConfig(
                            prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=voice_name)
                        )
                    ),
                ),
            )
            break
        except Exception as exc:
            msg = str(exc)
            if "429" in msg or "RESOURCE_EXHAUSTED" in msg:
                m = re.search(r"retry in (\d+(?:\.\d+)?)s", msg, re.IGNORECASE)
                wait_s = float(m.group(1)) + 2.0 if m else 25.0
                if attempt < 4:
                    print(f"[TTS] Rate limit (429) hit; waiting {wait_s:.1f}s before retry {attempt + 1}/4...", flush=True)
                    time.sleep(wait_s)
                    continue
            raise

    audio_bytes: bytes | None = None
    mime_type = ""
    for cand in getattr(response, "candidates", []) or []:
        content = getattr(cand, "content", None)
        for part in getattr(content, "parts", []) or []:
            inline = getattr(part, "inline_data", None)
            if inline and getattr(inline, "data", None):
                audio_bytes = inline.data
                mime_type = str(getattr(inline, "mime_type", "") or "")
                break
        if audio_bytes:
            break

    if not audio_bytes:
        raise RuntimeError("Google AI Studio TTS returned no audio data.")

    raw_path = out_wav.with_suffix(".raw.wav")
    if "pcm" in mime_type.lower() or not mime_type or audio_bytes[:4] != b"RIFF":
        _write_pcm_as_wav(audio_bytes, raw_path, sample_rate=24000)
    else:
        raw_path.parent.mkdir(parents=True, exist_ok=True)
        raw_path.write_bytes(audio_bytes)

    normalize_wav_48k(raw_path, out_wav, trim_silence=True)
    if raw_path.exists():
        raw_path.unlink()
    return out_wav


def _detect_silences(wav_path: Path, noise_db: str = "-38dB", min_dur: float = 0.35) -> list[tuple[float, float, float]]:
    """Run ffmpeg silencedetect and return list of (start, end, duration) in seconds."""
    proc = subprocess.run(
        [
            "ffmpeg", "-nostdin", "-i", str(wav_path),
            "-af", f"silencedetect=noise={noise_db}:d={min_dur:.2f}",
            "-f", "null", "-",
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    starts: list[float] = []
    silences: list[tuple[float, float, float]] = []
    for line in proc.stderr.splitlines():
        ms = re.search(r"silence_start:\s*([0-9.]+)", line)
        if ms:
            starts.append(float(ms.group(1)))
            continue
        me = re.search(r"silence_end:\s*([0-9.]+)\s*\|\s*silence_duration:\s*([0-9.]+)", line)
        if me and starts:
            s0 = starts.pop(0)
            s1 = float(me.group(1))
            sd = float(me.group(2))
            silences.append((s0, s1, sd))
    return silences


def _choose_split_points_dp(
    silences: list[tuple[float, float, float]],
    targets: list[float],
    total_dur: float,
) -> list[float]:
    """Select K=len(targets) ordered silence midpoints matching expected proportional boundaries."""
    k_cnt = len(targets)
    if k_cnt == 0:
        return []
    m_cnt = len(silences)
    if m_cnt < k_cnt:
        return targets

    mids = [(s0 + s1) * 0.5 for s0, s1, _ in silences]
    durs = [sd for _, _, sd in silences]

    # DP[i][j] = min cost to assign first i targets to silence j as the i-th split
    inf = 1e18
    dp = [[inf] * m_cnt for _ in range(k_cnt)]
    parent = [[-1] * m_cnt for _ in range(k_cnt)]

    for j in range(m_cnt):
        cost = abs(mids[j] - targets[0]) - min(1.2, durs[j]) * 1.5
        dp[0][j] = cost

    for i in range(1, k_cnt):
        for j in range(i, m_cnt):
            step_cost = abs(mids[j] - targets[i]) - min(1.2, durs[j]) * 1.5
            best_prev = inf
            best_p = -1
            for p in range(i - 1, j):
                if mids[j] - mids[p] < 0.45:
                    continue
                if dp[i - 1][p] < best_prev:
                    best_prev = dp[i - 1][p]
                    best_p = p
            if best_p != -1:
                dp[i][j] = best_prev + step_cost
                parent[i][j] = best_p

    best_last = min(range(k_cnt - 1, m_cnt), key=lambda j: dp[k_cnt - 1][j])
    if dp[k_cnt - 1][best_last] >= inf * 0.5:
        return targets

    chosen_idx = [0] * k_cnt
    cur = best_last
    for i in range(k_cnt - 1, -1, -1):
        chosen_idx[i] = cur
        cur = parent[i][cur]
    return [max(0.05, min(total_dur - 0.05, mids[idx])) for idx in chosen_idx]


def _split_full_wav_by_silences(
    full_wav: Path,
    voiced_narrations: list[str],
    out_wavs: list[Path],
) -> None:
    """Split a single full-narration WAV into per-cut normalized WAVs using silence detection."""
    n = len(voiced_narrations)
    if n == 0:
        return
    if n == 1:
        normalize_wav_48k(full_wav, out_wavs[0], trim_silence=True)
        return

    total_dur = probe_wav_duration_ffprobe(full_wav)
    char_counts = [max(1, len(re.sub(r"\s+", "", txt))) for txt in voiced_narrations]
    total_chars = float(sum(char_counts))
    targets: list[float] = []
    acc = 0
    for c in char_counts[:-1]:
        acc += c
        targets.append(total_dur * (acc / total_chars))

    silences: list[tuple[float, float, float]] = []
    for noise_db, min_d in (("-38dB", 0.35), ("-36dB", 0.25), ("-34dB", 0.16), ("-32dB", 0.10)):
        cand = _detect_silences(full_wav, noise_db=noise_db, min_dur=min_d)
        # Exclude leading/trailing silence near 0 or total_dur
        cand = [(s0, s1, sd) for s0, s1, sd in cand if s0 > 0.35 and s1 < total_dur - 0.35]
        if len(cand) >= n - 1:
            silences = cand
            break
        if len(cand) > len(silences):
            silences = cand

    splits = _choose_split_points_dp(silences, targets, total_dur)
    bounds = [0.0, *splits, total_dur]

    for i, out_wav in enumerate(out_wavs):
        t0, t1 = bounds[i], bounds[i + 1]
        seg_tmp = out_wav.with_suffix(".seg.wav")
        subprocess.run(
            [
                "ffmpeg", "-y", "-nostdin",
                "-i", str(full_wav),
                "-ss", f"{t0:.4f}",
                "-to", f"{t1:.4f}",
                "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le",
                str(seg_tmp),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=60,
        )
        normalize_wav_48k(seg_tmp, out_wav, trim_silence=True)
        if seg_tmp.exists():
            seg_tmp.unlink()


def generate_voice_and_timeline(
    project: dict[str, Any],
    project_root: Path,
    lang: str = "ko",
    *,
    scratch_mode: bool = False,
) -> dict[str, Any]:
    """Generate cut_01.wav..cut_NN.wav via Google AI Studio TTS and build audio-driven timeline."""
    voice_dir = project_root / "build" / lang / "voice"
    voice_dir.mkdir(parents=True, exist_ok=True)

    api_key = "" if scratch_mode else load_api_key(project_root)
    if not scratch_mode and not api_key:
        raise RuntimeError(
            "GEMINI_API_KEY가 설정되지 않았습니다. "
            f"{SKILL_ROOT / '.env'} 파일에 Google AI Studio API 키를 붙여넣어 주세요."
        )

    tts_cfg = project.get("tts") or {}
    model = str(tts_cfg.get("model") or DEFAULT_TTS_MODEL)
    voice_name = str(tts_cfg.get(f"voice_name_{lang}") or tts_cfg.get("voice_name") or DEFAULT_VOICE_NAME)
    runtime_profile = str(project.get("runtime_profile") or "tiktok_60plus")

    cuts = list(project.get("cuts") or [])
    if not cuts:
        raise ValueError("project.json에 'cuts' 항목이 비어 있습니다.")

    # Permanent default: ALWAYS force single-call full-script TTS + silence-based automatic cut splitting,
    # ignoring "single_call_tts": false in project.json unless ALLOW_PER_CUT_TTS=1 is explicitly set.
    allow_per_cut = os.environ.get("ALLOW_PER_CUT_TTS", "").strip() == "1"
    single_call_tts = not allow_per_cut
    if single_call_tts and not scratch_mode:
        voiced_items: list[tuple[int, str, str, Path]] = []
        for idx, cut in enumerate(cuts, start=1):
            narration = str(cut.get(f"narration_{lang}") or cut.get("narration") or "").strip()
            if not narration:
                continue
            existing_wav = cut.get(f"audio_{lang}") or cut.get("audio")
            wav_path = voice_dir / f"cut_{idx:02d}.wav"
            if existing_wav and (project_root / existing_wav).is_file():
                continue
            direction = str(cut.get(f"voice_direction_{lang}") or cut.get("voice_direction") or "").strip()
            voiced_items.append((idx, narration, direction, wav_path))

        need_tts = any(not item[3].is_file() for item in voiced_items) or bool(project.get("force_tts", False))
        if voiced_items and need_tts:
            base_dir = str(tts_cfg.get(f"voice_direction_{lang}") or voiced_items[0][2] or "낮고 차분한 다큐멘터리 톤, 1.0배속의 자연스러운 호흡").strip()
            full_direction = (
                f"{base_dir}. Read each of the following {len(voiced_items)} paragraphs in order, "
                "pausing clearly for about 1.0 second between paragraphs. Do not read any brackets or labels."
            )
            full_narration = "\n\n".join(item[1] for item in voiced_items)
            full_wav = voice_dir / "full_narration.wav"
            print("[TTS 1회 일괄 호출 모드 적용됨]", flush=True)
            synthesize_cut_tts(
                api_key=api_key,
                narration=full_narration,
                voice_direction=full_direction,
                out_wav=full_wav,
                voice_name=voice_name,
                model=model,
            )
            _split_full_wav_by_silences(
                full_wav,
                [item[1] for item in voiced_items],
                [item[3] for item in voiced_items],
            )

    timeline_cuts: list[dict[str, Any]] = []
    cursor = 0.0

    for idx, cut in enumerate(cuts, start=1):
        cid = str(cut.get("id") or f"cut_{idx:02d}")
        narration = str(cut.get(f"narration_{lang}") or cut.get("narration") or "").strip()
        subtitle = str(cut.get(f"subtitle_{lang}") or cut.get("subtitle") or "").strip()
        direction = str(cut.get(f"voice_direction_{lang}") or cut.get("voice_direction") or "").strip()

        wav_path = voice_dir / f"cut_{idx:02d}.wav"
        has_voice = bool(narration)

        if has_voice:
            existing_wav = cut.get(f"audio_{lang}") or cut.get("audio")
            if existing_wav and (project_root / existing_wav).is_file():
                normalize_wav_48k(project_root / existing_wav, wav_path, trim_silence=True)
            elif wav_path.is_file() and not project.get("force_tts", False):
                pass  # Reuse already-generated cut_XX.wav to preserve TTS quota
            elif scratch_mode:
                _synthesize_scratch_wav(wav_path, narration)
            else:
                if not allow_per_cut:
                    raise RuntimeError(
                        f"컷별 다중 TTS 호출이 영구 차단되어 있습니다 (cut_{idx:02d}). "
                        "1회 일괄 호출 모드에서 WAV 분할이 누락되지 않았는지 확인하세요."
                    )
                synthesize_cut_tts(
                    api_key=api_key,
                    narration=narration,
                    voice_direction=direction,
                    out_wav=wav_path,
                    voice_name=voice_name,
                    model=model,
                )
            speech_dur = probe_wav_duration_ffprobe(wav_path)
        else:
            speech_dur = 0.0

        # Cut 1: 0.2s immediate voice hook (lead_pad <= 0.18s)
        if idx == 1:
            lead_pad = float(cut.get("lead_pad_sec", 0.15))
            lead_pad = max(0.05, min(0.18, lead_pad))
            tail_pad = float(cut.get("tail_pad_sec", cut.get("padding_sec", 0.22)))
            tail_pad = max(0.10, min(1.50, tail_pad))
        elif "tail_pad_sec" in cut:
            lead_pad = max(0.05, min(0.50, float(cut.get("lead_pad_sec", 0.08))))
            tail_pad = max(0.10, min(1.50, float(cut["tail_pad_sec"])))
        else:
            pad = float(cut.get("padding_sec", 0.24))
            pad = max(0.15, min(1.20, pad))
            lead_pad = pad * 0.5
            tail_pad = pad * 0.5

        is_ending = str(cut.get("shot_type") or "") == "gallery_linger_voice"
        if is_ending:
            linger_sec = float(cut.get("linger_sec", 3.0))
            linger_sec = max(2.5, min(3.5, linger_sec))
            cut_dur = (lead_pad + speech_dur + linger_sec) if has_voice else linger_sec
        else:
            cut_dur = (lead_pad + speech_dur + tail_pad) if has_voice else float(cut.get("duration_sec", 3.0))

        voice_start_sec = cursor + lead_pad if has_voice else None
        timeline_cuts.append(
            {
                "id": cid,
                "index": idx,
                "start_sec": round(cursor, 3),
                "end_sec": round(cursor + cut_dur, 3),
                "duration_sec": round(cut_dur, 3),
                "shot_type": cut.get("shot_type") or ("cold_open_macro" if idx == 1 else "push_in"),
                "artwork_id": cut.get("artwork_id"),
                "start_roi": cut.get("start_roi"),
                "end_roi": cut.get("end_roi"),
                "narration": narration,
                "subtitle": subtitle,
                "voice_direction": direction,
                "wav_path": str(wav_path) if has_voice else None,
                "voice_start_sec": round(voice_start_sec, 3) if voice_start_sec is not None else None,
                "voice_duration_sec": round(speech_dur, 3),
                "sfx": cut.get("sfx"),
                "plaque_lines": cut.get("plaque_lines"),
                "censor_regions": cut.get("censor_regions"),
            }
        )
        cursor += cut_dur

    return {
        "project_id": project.get("project_id", "artwork_project"),
        "lang": lang,
        "runtime_profile": runtime_profile,
        "total_duration_sec": round(cursor, 3),
        "cuts": timeline_cuts,
    }
