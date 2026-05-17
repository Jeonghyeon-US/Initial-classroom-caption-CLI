#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any


try:
    from openai import OpenAI
except ImportError:  # pragma: no cover
    OpenAI = None  # type: ignore[assignment]


SCRIPT_DIR = Path(__file__).resolve().parent
MEDIA_EXTENSIONS = {
    ".mp4",
    ".m4v",
    ".mov",
    ".webm",
    ".mp3",
    ".m4a",
    ".wav",
    ".mpeg",
    ".mpga",
}
DEFAULT_PROMPT = """Elementary English lesson material.
Transcribe only what is actually heard. Keep English short and literal.
Do not add explanations or translate the speech."""
ETHICAL_NOTICE = (
    "이 파일은 사용자가 선택한 로컬 자료에서 생성한 자막 초안입니다. "
    "원본 자료와 생성 자막의 저작권·개인정보·학교 규정상 이용 가능 여부는 사용자가 확인해야 합니다. "
    "AI 전사 결과이므로 수업 또는 공개 전 검수가 필요합니다."
)


@dataclass(frozen=True)
class AudioChunk:
    path: Path
    offset: float
    duration: float


def nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def load_env(path: Path) -> None:
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def require_command(name: str) -> None:
    if shutil.which(name) is None:
        raise RuntimeError(f"{name} is required. Install ffmpeg first, for example: brew install ffmpeg")


def run(command: list[str]) -> None:
    subprocess.run(command, check=True)


def slugify(value: str) -> str:
    value = nfc(value)
    value = re.sub(r"\.[^.]+$", "", value)
    value = re.sub(r"[^A-Za-z0-9가-힣_-]+", "_", value)
    return re.sub(r"_+", "_", value).strip("_") or "caption_project"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def ffprobe_duration(path: Path) -> float:
    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return float(result.stdout.strip())


def discover_media(input_path: Path, recursive: bool) -> list[Path]:
    if input_path.is_file():
        if input_path.suffix.lower() not in MEDIA_EXTENSIONS:
            raise RuntimeError(f"Unsupported input file: {input_path}")
        return [input_path]
    if not input_path.is_dir():
        raise RuntimeError(f"Input path does not exist: {input_path}")

    iterator = input_path.rglob("*") if recursive else input_path.iterdir()
    media_files = sorted(path for path in iterator if path.is_file() and path.suffix.lower() in MEDIA_EXTENSIONS)
    if not media_files:
        raise RuntimeError(f"No media files found in {input_path}")
    return media_files


def read_prompt(args: argparse.Namespace) -> str:
    if args.prompt_file:
        return args.prompt_file.expanduser().resolve().read_text(encoding="utf-8").strip()
    if args.prompt:
        return args.prompt.strip()
    return DEFAULT_PROMPT


def preprocess_audio(media_path: Path, output_dir: Path, args: argparse.Namespace) -> Path:
    work_dir = output_dir / "_work_audio"
    work_dir.mkdir(parents=True, exist_ok=True)
    audio_path = work_dir / f"{slugify(media_path.name)}.mp3"
    if audio_path.exists() and not args.force:
        return audio_path

    audio_filter = "highpass=f=80,lowpass=f=12000,loudnorm=I=-16:TP=-1.5:LRA=11"
    if args.denoise:
        audio_filter = f"highpass=f=80,lowpass=f=12000,afftdn=nf=-25,loudnorm=I=-16:TP=-1.5:LRA=11"

    run(
        [
            "ffmpeg",
            "-y",
            "-i",
            str(media_path),
            "-vn",
            "-af",
            audio_filter,
            "-ar",
            "16000",
            "-ac",
            "1",
            "-c:a",
            "libmp3lame",
            "-b:a",
            args.audio_bitrate,
            str(audio_path),
        ]
    )
    return audio_path


def split_audio_if_needed(audio_path: Path, output_dir: Path, args: argparse.Namespace) -> list[AudioChunk]:
    max_bytes = int(args.max_upload_mb * 1024 * 1024)
    if audio_path.stat().st_size <= max_bytes:
        return [AudioChunk(path=audio_path, offset=0.0, duration=ffprobe_duration(audio_path))]

    chunks_dir = output_dir / "_work_audio" / f"{audio_path.stem}_chunks"
    existing = sorted(chunks_dir.glob("chunk_*.mp3"))
    if args.force or not existing:
        chunks_dir.mkdir(parents=True, exist_ok=True)
        for path in existing:
            path.unlink()
        run(
            [
                "ffmpeg",
                "-y",
                "-i",
                str(audio_path),
                "-f",
                "segment",
                "-segment_time",
                str(args.chunk_seconds),
                "-reset_timestamps",
                "1",
                "-c",
                "copy",
                str(chunks_dir / "chunk_%03d.mp3"),
            ]
        )

    chunks: list[AudioChunk] = []
    offset = 0.0
    for chunk_path in sorted(chunks_dir.glob("chunk_*.mp3")):
        if chunk_path.stat().st_size > max_bytes:
            raise RuntimeError(
                f"{chunk_path.name} is still larger than {args.max_upload_mb} MB. "
                "Lower --chunk-seconds or --audio-bitrate."
            )
        duration = ffprobe_duration(chunk_path)
        chunks.append(AudioChunk(path=chunk_path, offset=offset, duration=duration))
        offset += duration
    if not chunks:
        raise RuntimeError(f"No chunks were created in {chunks_dir}")
    return chunks


def response_to_plain_data(response: Any) -> dict[str, Any]:
    if hasattr(response, "model_dump"):
        data = response.model_dump(mode="json")
    elif isinstance(response, dict):
        data = response
    else:
        data = json.loads(str(response))
    if not isinstance(data, dict):
        raise TypeError(f"Unexpected transcription response: {type(data)!r}")
    return data


def offset_transcription(data: dict[str, Any], offset: float) -> dict[str, Any]:
    shifted = json.loads(json.dumps(data, ensure_ascii=False))
    for key in ("segments", "words"):
        value = shifted.get(key)
        if not isinstance(value, list):
            continue
        for item in value:
            if not isinstance(item, dict):
                continue
            for field in ("start", "end"):
                if isinstance(item.get(field), (int, float)):
                    item[field] = float(item[field]) + offset
    return shifted


def combine_transcriptions(parts: list[dict[str, Any]]) -> dict[str, Any]:
    combined: dict[str, Any] = {"segments": [], "words": []}
    for part in parts:
        if part.get("language") and not combined.get("language"):
            combined["language"] = part["language"]
        if part.get("duration"):
            combined["duration"] = max(float(part["duration"]), float(combined.get("duration") or 0.0))
        for key in ("segments", "words"):
            value = part.get(key)
            if isinstance(value, list):
                combined[key].extend(item for item in value if isinstance(item, dict))
    combined["text"] = clean_text(" ".join(str(item.get("text", "")) for item in combined["segments"]))
    return combined


def transcribe_openai(chunks: list[AudioChunk], media_slug: str, output_dir: Path, args: argparse.Namespace) -> dict[str, Any]:
    if OpenAI is None:
        raise RuntimeError("The openai package is not installed. Run: python -m pip install -r requirements.txt")
    if not os.environ.get("OPENAI_API_KEY"):
        raise RuntimeError("OPENAI_API_KEY is not set. Put it in .env or export it before running.")

    client = OpenAI()
    raw_dir = output_dir / "_raw_transcriptions"
    raw_dir.mkdir(parents=True, exist_ok=True)
    prompt = read_prompt(args)
    parts: list[dict[str, Any]] = []

    for index, chunk in enumerate(chunks):
        raw_path = raw_dir / f"{media_slug}.openai.chunk_{index:03d}.verbose_json"
        if raw_path.exists() and not args.force:
            data = json.loads(raw_path.read_text(encoding="utf-8"))
        else:
            print(f"OpenAI transcription: {chunk.path.name}", flush=True)
            request: dict[str, Any] = {
                "model": args.openai_model,
                "file": chunk.path.open("rb"),
                "response_format": "verbose_json",
                "timestamp_granularities": ["segment", "word"],
                "prompt": prompt,
            }
            if args.language:
                request["language"] = args.language
            try:
                response = client.audio.transcriptions.create(**request)
            finally:
                request["file"].close()
            data = response_to_plain_data(response)
            raw_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        parts.append(offset_transcription(data, chunk.offset))

    return combine_transcriptions(parts)


def transcribe_local_whisper(audio_path: Path, media_slug: str, output_dir: Path, args: argparse.Namespace) -> dict[str, Any]:
    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError(
            "faster-whisper is not installed. Run: python -m pip install -r requirements-local.txt"
        ) from exc

    raw_dir = output_dir / "_raw_transcriptions"
    raw_dir.mkdir(parents=True, exist_ok=True)
    raw_path = raw_dir / f"{media_slug}.local-{slugify(args.local_model)}.verbose_json"
    if raw_path.exists() and not args.force:
        return json.loads(raw_path.read_text(encoding="utf-8"))

    print(f"Loading local Whisper model: {args.local_model}", flush=True)
    model = WhisperModel(args.local_model, device=args.device, compute_type=args.compute_type)
    segments_iter, info = model.transcribe(
        str(audio_path),
        language=args.language or None,
        beam_size=args.beam_size,
        word_timestamps=True,
        vad_filter=args.vad_filter,
    )

    segments: list[dict[str, Any]] = []
    words: list[dict[str, Any]] = []
    for item in segments_iter:
        segment = {
            "id": item.id,
            "start": float(item.start),
            "end": float(item.end),
            "text": clean_text(item.text),
        }
        segments.append(segment)
        if item.words:
            for word in item.words:
                words.append({"start": float(word.start), "end": float(word.end), "word": word.word})

    data = {
        "language": getattr(info, "language", args.language or None),
        "duration": getattr(info, "duration", None),
        "segments": segments,
        "words": words,
        "text": clean_text(" ".join(segment["text"] for segment in segments)),
    }
    raw_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return data


def clean_text(value: str) -> str:
    text = re.sub(r"\s+", " ", value).strip()
    for mark in [",", ".", "!", "?", ":", ";"]:
        text = text.replace(f" {mark}", mark)
    return text


def segment_type_for(media_path: Path, args: argparse.Namespace) -> str:
    if args.segment_type != "auto":
        return args.segment_type
    return "lyric" if re.search(args.lyric_name_regex, media_path.name, re.IGNORECASE) else "caption"


def split_words_into_segments(media_type: str, words: list[dict[str, Any]], args: argparse.Namespace) -> list[dict[str, Any]]:
    max_words = args.lyric_max_words if media_type == "lyric" else args.caption_max_words
    max_duration = args.lyric_max_duration if media_type == "lyric" else args.caption_max_duration
    segments: list[dict[str, Any]] = []
    current: list[dict[str, Any]] = []

    def flush() -> None:
        if not current:
            return
        start = float(current[0].get("start", 0.0))
        end = float(current[-1].get("end", start + 1.0))
        text = clean_text(" ".join(str(item.get("word", "")).strip() for item in current))
        current.clear()
        if text:
            segments.append({"start": start, "end": max(end, start + 0.8), "text": text})

    for index, word in enumerate(words):
        if not isinstance(word, dict):
            continue
        token = str(word.get("word", "")).strip()
        if not token:
            continue
        current.append(word)
        start = float(current[0].get("start", 0.0))
        end = float(word.get("end", start))
        duration = end - start
        next_word = words[index + 1] if index + 1 < len(words) and isinstance(words[index + 1], dict) else None
        next_gap = float(next_word.get("start", end)) - end if next_word else 0.0
        ends_sentence = token.endswith((".", "!", "?"))
        if len(current) >= max_words or duration >= max_duration or next_gap > args.gap_seconds or (ends_sentence and duration >= 1.2):
            flush()
    flush()
    return segments


def build_segments(media_path: Path, transcription: dict[str, Any], source_label: str, args: argparse.Namespace) -> list[dict[str, Any]]:
    media_slug = slugify(media_path.name)
    media_type = segment_type_for(media_path, args)
    raw_segments = split_words_into_segments(media_type, transcription.get("words") or [], args)
    if not raw_segments:
        raw_segments = [
            {
                "start": float(item.get("start", 0.0)),
                "end": float(item.get("end", float(item.get("start", 0.0)) + 1.5)),
                "text": clean_text(str(item.get("text", ""))),
            }
            for item in transcription.get("segments") or []
            if isinstance(item, dict)
        ]

    segments: list[dict[str, Any]] = []
    for index, item in enumerate(raw_segments, start=1):
        text = clean_text(str(item.get("text", "")))
        if not text:
            continue
        start = float(item.get("start", 0.0))
        end = float(item.get("end", start + 1.5))
        if end <= start:
            end = start + 1.5
        segments.append(
            {
                "id": f"{media_slug}-seg-{index:03d}",
                "start": round(start, 3),
                "end": round(end, 3),
                "text": text,
                "koHint": "",
                "type": media_type,
                "repeatable": media_type == "lyric",
                "review": {
                    "textReviewed": False,
                    "timingReviewed": False,
                    "needsReview": True,
                },
                "source": source_label,
            }
        )
    return segments


def format_vtt_time(seconds: float) -> str:
    safe = max(0.0, seconds)
    hours = int(safe // 3600)
    minutes = int((safe % 3600) // 60)
    secs = int(safe % 60)
    millis = int(round((safe - int(safe)) * 1000))
    if millis == 1000:
        secs += 1
        millis = 0
    return f"{hours:02d}:{minutes:02d}:{secs:02d}.{millis:03d}"


def write_vtt(path: Path, segments: list[dict[str, Any]]) -> None:
    lines = ["WEBVTT", ""]
    for index, segment in enumerate(segments, start=1):
        lines.append(str(index))
        lines.append(f"{format_vtt_time(segment['start'])} --> {format_vtt_time(segment['end'])}")
        lines.append(segment["text"])
        lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")


def build_project(media_path: Path, segments: list[dict[str, Any]], transcription: dict[str, Any], source_label: str, args: argparse.Namespace) -> dict[str, Any]:
    media_slug = slugify(media_path.name)
    now = datetime.now().isoformat(timespec="seconds")
    source: dict[str, Any] = {
        "origin": "user-local-transcription",
        "activity": media_path.stem,
    }
    if args.lesson:
        source["lesson"] = args.lesson
    if args.grade:
        source["grade"] = args.grade

    return {
        "schemaVersion": "classroom-caption-project/1.0",
        "projectId": f"local-{media_slug}",
        "createdAt": now,
        "updatedAt": now,
        "source": source,
        "file": {
            "names": [media_path.name],
            "sizeBytes": media_path.stat().st_size,
            "durationSeconds": ffprobe_duration(media_path),
            "sha256": sha256_file(media_path),
        },
        "transcription": {
            "backend": args.backend,
            "model": args.openai_model if args.backend == "openai" else args.local_model,
            "source": source_label,
            "language": transcription.get("language"),
            "needsTeacherReview": True,
        },
        "segments": segments,
        "exportNotice": ETHICAL_NOTICE,
    }


def cleanup_work_audio(output_dir: Path, keep_audio: bool) -> None:
    if keep_audio:
        return
    shutil.rmtree(output_dir / "_work_audio", ignore_errors=True)


def process_media(media_path: Path, output_dir: Path, args: argparse.Namespace) -> dict[str, Any]:
    media_slug = slugify(media_path.name)
    project_path = output_dir / f"{media_slug}.project.json"
    vtt_path = output_dir / f"{media_slug}.vtt"
    if project_path.exists() and vtt_path.exists() and not args.force:
        print(f"Skipping existing outputs: {media_path.name}", flush=True)
        project = json.loads(project_path.read_text(encoding="utf-8"))
        return {
            "media": str(media_path),
            "project": str(project_path),
            "vtt": str(vtt_path),
            "segments": len(project.get("segments") or []),
            "durationSeconds": project.get("file", {}).get("durationSeconds"),
            "needsTeacherReview": True,
            "skipped": True,
        }

    print(f"Processing: {media_path.name}", flush=True)
    audio_path = preprocess_audio(media_path, output_dir, args)
    if args.preprocess_only:
        chunks = split_audio_if_needed(audio_path, output_dir, args)
        return {
            "media": str(media_path),
            "processedAudio": str(audio_path),
            "chunks": [str(chunk.path) for chunk in chunks],
            "preprocessOnly": True,
        }

    if args.backend == "openai":
        chunks = split_audio_if_needed(audio_path, output_dir, args)
        transcription = transcribe_openai(chunks, media_slug, output_dir, args)
        source_label = f"ai-openai-{args.openai_model}"
    else:
        transcription = transcribe_local_whisper(audio_path, media_slug, output_dir, args)
        source_label = f"local-whisper-{args.local_model}"

    segments = build_segments(media_path, transcription, source_label, args)
    project = build_project(media_path, segments, transcription, source_label, args)
    project_path.write_text(json.dumps(project, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    write_vtt(vtt_path, segments)
    return {
        "media": str(media_path),
        "project": str(project_path),
        "vtt": str(vtt_path),
        "segments": len(segments),
        "durationSeconds": project["file"]["durationSeconds"],
        "needsTeacherReview": True,
        "skipped": False,
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Create classroom-player project.json and VTT files from local media."
    )
    parser.add_argument("--input", type=Path, required=True, help="Media file or folder.")
    parser.add_argument("--output-dir", type=Path, default=None, help="Output folder. Defaults to <input>/caption_projects.")
    parser.add_argument("--recursive", action="store_true", help="Search media files recursively when --input is a folder.")
    parser.add_argument("--backend", choices=["openai", "local-whisper"], default="openai", help="Transcription backend.")
    parser.add_argument("--openai-model", default="whisper-1", help="OpenAI model for timestamped transcription.")
    parser.add_argument("--local-model", default="large-v3", help="faster-whisper model name for local transcription.")
    parser.add_argument("--device", default="cpu", help="faster-whisper device, for example cpu or cuda.")
    parser.add_argument("--compute-type", default="int8", help="faster-whisper compute type, for example int8 or float16.")
    parser.add_argument("--beam-size", type=int, default=5, help="Beam size for local Whisper.")
    parser.add_argument("--vad-filter", action="store_true", help="Enable faster-whisper VAD filtering.")
    parser.add_argument("--language", default="en", help="Language code. Use an empty string for auto-detect.")
    parser.add_argument("--prompt", default=None, help="Transcription prompt for OpenAI mode.")
    parser.add_argument("--prompt-file", type=Path, default=None, help="Text file containing the OpenAI transcription prompt.")
    parser.add_argument("--lesson", default=None, help="Optional lesson label written into project metadata.")
    parser.add_argument("--grade", default=None, help="Optional grade label written into project metadata.")
    parser.add_argument("--segment-type", choices=["auto", "caption", "lyric"], default="auto", help="Segment behavior.")
    parser.add_argument("--lyric-name-regex", default=r"(song|parade|chant|lyric)", help="Filename regex used by --segment-type auto.")
    parser.add_argument("--caption-max-words", type=int, default=8, help="Max words per normal caption segment.")
    parser.add_argument("--lyric-max-words", type=int, default=7, help="Max words per lyric segment.")
    parser.add_argument("--caption-max-duration", type=float, default=4.5, help="Max seconds per normal caption segment.")
    parser.add_argument("--lyric-max-duration", type=float, default=5.5, help="Max seconds per lyric segment.")
    parser.add_argument("--gap-seconds", type=float, default=0.75, help="Split when adjacent words are separated by this many seconds.")
    parser.add_argument("--audio-bitrate", default="64k", help="Temporary MP3 bitrate.")
    parser.add_argument("--max-upload-mb", type=float, default=24.0, help="OpenAI upload safety limit per chunk.")
    parser.add_argument("--chunk-seconds", type=int, default=600, help="Chunk length when temporary audio exceeds --max-upload-mb.")
    parser.add_argument("--denoise", action="store_true", help="Apply light denoise before transcription.")
    parser.add_argument("--preprocess-only", action="store_true", help="Create temporary audio/chunks and stop before transcription.")
    parser.add_argument("--keep-audio", action="store_true", help="Keep temporary preprocessed audio under _work_audio.")
    parser.add_argument("--force", action="store_true", help="Regenerate existing outputs and raw transcription cache.")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    load_env(SCRIPT_DIR / ".env")
    load_env(Path.cwd() / ".env")
    require_command("ffmpeg")
    require_command("ffprobe")

    input_path = args.input.expanduser().resolve()
    media_files = discover_media(input_path, args.recursive)
    output_dir = args.output_dir.expanduser().resolve() if args.output_dir else (
        input_path if input_path.is_dir() else input_path.parent
    ) / "caption_projects"
    output_dir.mkdir(parents=True, exist_ok=True)

    records: list[dict[str, Any]] = []
    try:
        for media_path in media_files:
            records.append(process_media(media_path.resolve(), output_dir, args))
    finally:
        cleanup_work_audio(output_dir, args.keep_audio or args.preprocess_only)

    index_path = output_dir / "index.json"
    index_path.write_text(json.dumps(records, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Done: {output_dir}", flush=True)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit(130)
