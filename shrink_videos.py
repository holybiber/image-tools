#!/usr/bin/env python3
"""
Find high-bitrate videos and re-encode them with ffmpeg.

Phone videos are often 15–20 Mbit/s. The usual manual command
(`ffmpeg -i in.mp4 -c:a copy out.mp4`) is x264 CRF 23 and only
about halves that. This tool lists files whose bitrate is still
above a resolution-scaled limit, then (with --encode) re-encodes
those with a higher CRF. Audio is copied. A file is replaced only
when the new one is meaningfully smaller, has the same duration and
neither file shows decoding errors. With --backup the originals are
kept in a separate folder.

Usage:

    python3 shrink_videos.py
    python3 shrink_videos.py --source ~/bildertodo/neu
    python3 shrink_videos.py --all
    python3 shrink_videos.py --encode --limit 3
    python3 shrink_videos.py --encode --backup ~/videos_originale
    python3 shrink_videos.py --encode --crf 30
"""

from __future__ import annotations

import argparse
import configparser
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple


VIDEO_EXTENSIONS = {'.mp4', '.mov', '.m4v', '.mkv', '.avi', '.webm'}
FULL_HD_PIXELS = 1920 * 1080
# videos_klein is the former name of this script
MARKER_RE = re.compile(
    r"(?:shrink_videos|videos_klein) crf=(\d+) max_height=(\d+) codec=(\S+)"
)
PARTIAL_MARK = ".shrink-videos-partial"
# Matches the prefixes written by ffmpeg with -loglevel level+info
FFMPEG_ERROR_RE = re.compile(r"\[(?:error|fatal|panic)\]")
MAX_DURATION_DIFF = 0.5

STATUS_CANDIDATE = "candidate"
STATUS_ALREADY = "already"
STATUS_LOW = "low"
STATUS_LOWRES = "lowres"
STATUS_SMALL = "small"
STATUS_ERROR = "error"


@dataclass
class Settings:
    sources: List[Path]
    max_mbps: float = 6.0
    crf: int = 28
    preset: str = "medium"
    codec: str = "libx264"
    max_height: int = 0
    min_height: int = 1080
    min_bytes: int = 8_000_000
    min_savings: float = 5.0
    backup: Optional[Path] = None


@dataclass
class VideoInfo:
    path: Path
    size: int
    duration: float
    video_duration: float  # 0 if the container doesn't store it (e.g. mkv)
    width: int
    height: int
    codec: str
    encoder: str
    comment: str
    mbps: float


def expand_path(path: str) -> Path:
    """Expand ~ and environment variables, return absolute Path."""
    return Path(os.path.expanduser(os.path.expandvars(path))).resolve()


def ensure_command(name: str) -> None:
    if shutil.which(name) is None:
        raise SystemExit(f"Error: '{name}' not found in PATH")


def format_duration(seconds: float) -> str:
    total = int(round(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def short_encoder(encoder: str) -> str:
    """Compact encoder label for the report."""
    lower = encoder.lower()
    for token in ("libx265", "libx264", "hevc", "h264"):
        if token in lower:
            return token
    if not encoder.strip():
        return "-"
    return encoder.split()[-1][:16]


def bitrate_limit(info: VideoInfo, max_mbps: float) -> float:
    """Mbit/s limit for this frame size. max_mbps applies at 1920x1080."""
    pixels = info.width * info.height
    if pixels <= 0:
        return max_mbps
    return max_mbps * pixels / FULL_HD_PIXELS


def marker_text(settings: Settings) -> str:
    return (
        f"shrink_videos crf={settings.crf} "
        f"max_height={settings.max_height} codec={settings.codec}"
    )


def already_encoded(info: VideoInfo, settings: Settings) -> bool:
    """True when this tool already encoded the file with these settings."""
    match = MARKER_RE.search(info.comment)
    if not match:
        return False
    crf, max_height, codec = match.group(1), match.group(2), match.group(3)
    return (
        int(crf) == settings.crf
        and int(max_height) == settings.max_height
        and codec == settings.codec
    )


def classify(info: Optional[VideoInfo], settings: Settings) -> str:
    if info is None:
        return STATUS_ERROR
    if already_encoded(info, settings):
        return STATUS_ALREADY
    if info.mbps <= bitrate_limit(info, settings.max_mbps):
        return STATUS_LOW
    # Shorter side, so that portrait videos are treated like landscape ones
    if min(info.width, info.height) < settings.min_height:
        return STATUS_LOWRES
    if info.size < settings.min_bytes:
        return STATUS_SMALL
    return STATUS_CANDIDATE


def probe(path: Path) -> Optional[VideoInfo]:
    """Read size, duration, codec and bitrate. None if the file is unusable."""
    result = subprocess.run(
        [
            "ffprobe", "-v", "error",
            "-print_format", "json",
            "-show_format", "-show_streams",
            str(path),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0 or not result.stdout.strip():
        return None
    try:
        data = json.loads(result.stdout)
    except json.JSONDecodeError:
        return None

    video = next(
        (
            stream for stream in data.get("streams") or []
            if stream.get("codec_type") == "video"
        ),
        None,
    )
    if not video:
        return None

    fmt = data.get("format") or {}
    try:
        duration = float(fmt.get("duration") or video.get("duration") or 0)
    except (TypeError, ValueError):
        duration = 0.0
    if duration <= 0:
        return None
    try:
        video_duration = float(video.get("duration") or 0)
    except (TypeError, ValueError):
        video_duration = 0.0

    try:
        size = path.stat().st_size
    except OSError:
        return None

    stream_tags = video.get("tags") or {}
    format_tags = fmt.get("tags") or {}
    return VideoInfo(
        path=path,
        size=size,
        duration=duration,
        video_duration=video_duration,
        width=int(video.get("width") or 0),
        height=int(video.get("height") or 0),
        codec=video.get("codec_name") or "?",
        encoder=stream_tags.get("encoder") or format_tags.get("encoder") or "",
        comment=format_tags.get("comment") or stream_tags.get("comment") or "",
        mbps=(size * 8) / duration / 1_000_000,
    )


def format_line(status: str, info: VideoInfo, limit: float) -> str:
    return (
        f"{status:<10} {info.size / 1_000_000:8.1f} MB  "
        f"{format_duration(info.duration):>8}  "
        f"{info.width}x{info.height:<6} "
        f"{info.mbps:6.1f} Mbit/s  "
        f"{info.codec:<5} {short_encoder(info.encoder):<8} "
        f"limit {limit:4.1f}  {info.path}"
    )


def iter_videos(sources: Iterable[Path]) -> Iterable[Path]:
    seen = set()
    for source in sources:
        if not source.is_dir():
            print(f"Warning: not a directory, skipping: {source}")
            continue
        for dirpath, dirnames, filenames in os.walk(source):
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]
            for name in filenames:
                if name.startswith(".") or PARTIAL_MARK in name:
                    continue
                path = Path(dirpath) / name
                if path.suffix.lower() not in VIDEO_EXTENSIONS:
                    continue
                if not path.is_file():
                    continue
                resolved = path.resolve()
                if resolved in seen:
                    continue
                seen.add(resolved)
                yield path


def build_ffmpeg_cmd(
    src: Path,
    dest: Path,
    settings: Settings,
    audio_mode: str,
) -> List[str]:
    comment = marker_text(settings)
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-nostats",
        "-loglevel", "level+info",
        "-i", str(src),
        "-map", "0",
        # Explicit, because ffmpeg drops creation_time otherwise
        "-map_metadata", "0",
        "-c", "copy",
        "-c:v", settings.codec,
        "-crf", str(settings.crf),
        "-preset", settings.preset,
        "-pix_fmt", "yuv420p",
        "-metadata", f"comment={comment}",
    ]
    if audio_mode == "copy":
        cmd.extend(["-c:a", "copy"])
    else:
        cmd.extend(["-c:a", "aac", "-b:a", "128k"])
    if settings.max_height > 0:
        # Limit the shorter side, so that portrait videos are treated like
        # landscape ones. -2 keeps the aspect ratio with an even number.
        limit = settings.max_height
        cmd.extend([
            "-vf",
            f"scale=if(gte(iw\\,ih)\\,-2\\,min({limit}\\,iw))"
            f":if(gte(iw\\,ih)\\,min({limit}\\,ih)\\,-2)",
        ])
    if dest.suffix.lower() in {".mp4", ".mov", ".m4v"}:
        if settings.codec == "libx265":
            # Apple devices don't play the default tag hev1
            cmd.extend(["-tag:v", "hvc1"])
        # use_metadata_tags keeps the Apple and Android specific tags
        cmd.extend(["-movflags", "+faststart+use_metadata_tags"])
    cmd.extend(["-progress", "pipe:1", str(dest)])
    return cmd


def run_ffmpeg(cmd: List[str], duration: float) -> Tuple[int, str]:
    """Run ffmpeg, printing encode progress. Returns (rc, stderr)."""
    log = tempfile.NamedTemporaryFile(
        mode="w+",
        prefix="shrink-videos-",
        suffix=".log",
        delete=False,
    )
    log_path = Path(log.name)
    log.close()
    err_handle = open(log_path, "w")
    proc = subprocess.Popen(
        cmd,
        # Otherwise pressing q in the terminal ends the encode early
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=err_handle,
        text=True,
    )
    printed = False
    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            # out_time_us is microseconds (so is out_time_ms, despite its name)
            if not line.startswith("out_time_us="):
                continue
            raw = line.split("=", 1)[1].strip()
            if not raw.isdigit() or duration <= 0:
                continue
            shown = int(raw) / 1_000_000
            pct = min(100.0, shown / duration * 100.0)
            print(
                f"\r  {pct:5.1f}%  {format_duration(shown)} / "
                f"{format_duration(duration)}",
                end="",
                flush=True,
            )
            printed = True
        rc = proc.wait()
    except KeyboardInterrupt:
        proc.kill()
        proc.wait()
        raise
    finally:
        if printed:
            print()
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        err_handle.close()
    err_text = log_path.read_text(errors="replace")
    log_path.unlink(missing_ok=True)
    return rc, err_text


def audio_mux_failed(stderr: str) -> bool:
    lowered = stderr.lower()
    return (
        "codec not currently supported" in lowered
        or "could not find tag for codec" in lowered
    )


def ffmpeg_errors(stderr: str) -> List[str]:
    """Error lines of an ffmpeg run, e.g. for damaged frames in the source."""
    return [
        line for line in stderr.splitlines() if FFMPEG_ERROR_RE.search(line)
    ]


def decode_errors(path: Path) -> List[str]:
    """Decode the whole file (first video and audio stream), return errors."""
    result = subprocess.run(
        [
            "ffmpeg", "-nostdin", "-hide_banner", "-nostats",
            "-loglevel", "level+error",
            "-i", str(path),
            "-map", "0:v:0", "-map", "0:a:0?",
            "-fps_mode", "passthrough",
            "-f", "null", "-",
        ],
        check=False,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        errors="replace",
    )
    errors = ffmpeg_errors(result.stderr)
    if result.returncode != 0 and not errors:
        errors.append(f"ffmpeg exited with code {result.returncode}")
    return errors


def backup_original(src: Path, backup: Path) -> Path:
    """
    Keep the original below the backup folder, with its full path.

    src itself stays in place until it is replaced. Existing backups are
    never overwritten. Returns the path of the backup.
    """
    base = backup / src.absolute().relative_to("/")
    base.parent.mkdir(parents=True, exist_ok=True)
    dest = base
    counter = 2
    while os.path.lexists(dest):
        dest = base.with_name(f"{base.stem}_{counter}{base.suffix}")
        counter += 1
    try:
        # Same file system: no copy needed, src gets replaced afterwards
        os.link(src, dest)
    except OSError:
        tmp = dest.with_name(f".{dest.stem}{PARTIAL_MARK}{dest.suffix}")
        try:
            shutil.copy2(src, tmp)
            if tmp.stat().st_size != src.stat().st_size:
                raise OSError(f"Incomplete backup of {src}")
            os.replace(tmp, dest)
        finally:
            tmp.unlink(missing_ok=True)
    return dest


class ShrinkVideos:
    """Report high-bitrate videos and optionally re-encode them."""

    def __init__(
        self,
        settings: Settings,
        encode: bool = False,
        show_all: bool = False,
        limit: int = 0,
    ):
        self.settings = settings
        self.encode = encode
        self.show_all = show_all
        self.limit = limit
        self.counts: Dict[str, int] = {
            STATUS_CANDIDATE: 0,
            STATUS_ALREADY: 0,
            STATUS_LOW: 0,
            STATUS_LOWRES: 0,
            STATUS_SMALL: 0,
            STATUS_ERROR: 0,
        }
        self.bytes: Dict[str, int] = {key: 0 for key in self.counts}

    def partial_path(self, path: Path) -> Path:
        return path.parent / (
            f".{path.stem}{PARTIAL_MARK}{path.suffix}"
        )

    def collect(self) -> List[Tuple[str, Optional[VideoInfo], Path]]:
        rows: List[Tuple[str, Optional[VideoInfo], Path]] = []
        scanned = 0
        for path in iter_videos(self.settings.sources):
            scanned += 1
            if scanned % 200 == 0:
                print(f"  probed {scanned} ...", flush=True)
            info = probe(path)
            status = classify(info, self.settings)
            self.counts[status] += 1
            size = info.size if info else path.stat().st_size
            self.bytes[status] += size
            rows.append((status, info, path))
        print(f"Probed {scanned} videos.")
        return rows

    def print_report(
        self,
        rows: List[Tuple[str, Optional[VideoInfo], Path]],
    ) -> None:
        settings = self.settings
        print(
            f"Bitrate is file size ÷ duration. "
            f"Limit is {settings.max_mbps:g} Mbit/s at 1920x1080, "
            f"scaled with the pixel count."
        )
        print(
            "encoder libx264 = ffmpeg already touched the file "
            "(including `ffmpeg -i in -c:a copy out`). "
            "encoder - or hevc = camera original."
        )
        print(
            f"Encode settings: {settings.codec} CRF {settings.crf} "
            f"preset {settings.preset}"
            + (
                f", max height {settings.max_height}"
                if settings.max_height
                else ""
            )
        )

        visible = []
        for status, info, path in rows:
            if info is None:
                if self.show_all:
                    print(f"{STATUS_ERROR:<10} {path}")
                continue
            if status != STATUS_CANDIDATE and not self.show_all:
                continue
            visible.append((status, info))

        visible.sort(key=lambda item: item[1].size, reverse=True)
        for status, info in visible:
            print(format_line(
                status, info, bitrate_limit(info, settings.max_mbps),
            ))

        if not any(status == STATUS_CANDIDATE for status, _, _ in rows):
            print("No candidates.")

        def gb(status: str) -> str:
            return f"{self.bytes[status] / 1_000_000_000:.2f} GB"

        print(
            f"Candidates: {self.counts[STATUS_CANDIDATE]} "
            f"({gb(STATUS_CANDIDATE)})  "
            f"already: {self.counts[STATUS_ALREADY]} "
            f"({gb(STATUS_ALREADY)})  "
            f"below limit: {self.counts[STATUS_LOW]} "
            f"({gb(STATUS_LOW)})  "
            f"above limit but under {settings.min_height}p: "
            f"{self.counts[STATUS_LOWRES]} ({gb(STATUS_LOWRES)})  "
            f"above limit but under {settings.min_bytes / 1_000_000:g} MB: "
            f"{self.counts[STATUS_SMALL]} ({gb(STATUS_SMALL)})  "
            f"unreadable: {self.counts[STATUS_ERROR]}"
        )

    def encode_file(self, info: VideoInfo) -> str:
        """Re-encode one video. Returns 'encoded', 'kept', or 'error'."""
        src = info.path
        partial = self.partial_path(src)
        print(f"Encoding: {src}")
        try:
            ok = self.run_encode(src, partial, info, "copy")
            if ok is None:
                # Audio codec does not fit the container; encode it.
                print("  audio copy failed, encoding audio as AAC")
                ok = self.run_encode(src, partial, info, "aac")
            if not ok:
                print(f"Error encoding {src}")
                return "error"
            new_size = partial.stat().st_size
            shrink = 1 - (new_size / info.size)
            if shrink * 100 < self.settings.min_savings:
                print(
                    f"Kept original ({info.size / 1_000_000:.1f} MB -> "
                    f"{new_size / 1_000_000:.1f} MB, "
                    f"under {self.settings.min_savings:g}% saved): {src}"
                )
                return "kept"
            problem = self.output_problem(partial, info)
            if problem:
                print(f"Error: {problem}, keeping {src}")
                return "error"
            shutil.copystat(src, partial)
            try:
                self.replace_original(partial, src)
            except OSError as exc:
                print(f"Error replacing {src}: {exc}")
                return "error"
            print(
                f"Replaced: {info.size / 1_000_000:.1f} MB -> "
                f"{new_size / 1_000_000:.1f} MB "
                f"({shrink * 100:.0f}% smaller) {src}"
            )
            return "encoded"
        except KeyboardInterrupt:
            partial.unlink(missing_ok=True)
            raise
        finally:
            partial.unlink(missing_ok=True)

    def run_encode(
        self,
        src: Path,
        dest: Path,
        info: VideoInfo,
        audio_mode: str,
    ) -> Optional[bool]:
        """Encode to dest. None means retry with encoded audio."""
        dest.unlink(missing_ok=True)
        cmd = build_ffmpeg_cmd(src, dest, self.settings, audio_mode)
        rc, err = run_ffmpeg(cmd, info.duration)
        if rc == 0 and dest.is_file():
            errors = ffmpeg_errors(err)
            if not errors:
                return True
            dest.unlink(missing_ok=True)
            print("  ffmpeg reported errors, the video may be damaged:")
            print("\n".join(f"  {line}" for line in errors[:3]))
            return False
        dest.unlink(missing_ok=True)
        if audio_mode == "copy" and audio_mux_failed(err):
            return None
        tail = "\n".join(err.strip().splitlines()[-8:])
        if tail:
            print(tail)
        return False

    def output_problem(self, path: Path, original: VideoInfo) -> str:
        """Compare the new file with the original. Empty if it is fine."""
        info = probe(path)
        if info is None:
            return "output is unreadable"
        pairs = [(original.duration, info.duration)]
        if original.video_duration and info.video_duration:
            pairs.append((original.video_duration, info.video_duration))
        for old, new in pairs:
            if abs(new - old) > MAX_DURATION_DIFF:
                return f"duration changed from {old:.1f} s to {new:.1f} s"
        errors = decode_errors(path)
        if errors:
            return f"output has decoding errors ({errors[0]})"
        return ""

    def replace_original(self, partial: Path, src: Path) -> None:
        """Put the new file in place, after backing up the original."""
        saved = None
        if self.settings.backup:
            saved = backup_original(src, self.settings.backup)
        try:
            os.replace(partial, src)
        except OSError:
            if saved:
                saved.unlink(missing_ok=True)
            raise
        if saved:
            print(f"Backup: {saved}")

    def encode_candidates(
        self,
        rows: List[Tuple[str, Optional[VideoInfo], Path]],
    ) -> None:
        candidates = [
            info for status, info, _ in rows
            if status == STATUS_CANDIDATE and info is not None
        ]
        candidates.sort(key=lambda info: info.size, reverse=True)
        if self.limit > 0:
            candidates = candidates[:self.limit]
        if not candidates:
            print("Nothing to encode.")
            return
        print(f"Encoding {len(candidates)} video(s).")
        if self.settings.backup:
            print(f"Originals are kept in: {self.settings.backup}")
        else:
            print("No backup folder set: originals are overwritten.")
        done = kept = errors = 0
        saved = 0
        for info in candidates:
            before = info.size
            try:
                result = self.encode_file(info)
            except KeyboardInterrupt:
                print("\nStopped. Originals of unfinished files are intact.")
                raise SystemExit(130)
            if result == "encoded":
                done += 1
                saved += before - info.path.stat().st_size
            elif result == "kept":
                kept += 1
            else:
                errors += 1
        print(
            f"Encode done. replaced={done} kept={kept} errors={errors} "
            f"saved={saved / 1_000_000_000:.2f} GB"
        )

    def run(self) -> None:
        if not self.settings.sources:
            raise SystemExit("No source directories configured.")
        print("Sources:")
        for source in self.settings.sources:
            print(f"  {source}")
        rows = self.collect()
        self.print_report(rows)
        if self.encode:
            self.encode_candidates(rows)
        else:
            print("Report only. Pass --encode to re-encode candidates.")


def _number(
    section: configparser.SectionProxy, key: str, default: float
) -> float:
    raw = section.get(key, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        raise SystemExit(
            f"Error: [shrink_videos] {key} is not a number: {raw}"
        )


def sources_from_section(section: configparser.SectionProxy) -> List[str]:
    found: List[str] = []
    single = section.get("source", "").strip()
    if single:
        found.append(single)
    numbered = []
    for key in section:
        if key.startswith("source") and key[6:].isdigit():
            numbered.append((int(key[6:]), section[key].strip()))
    for _, value in sorted(numbered):
        if value:
            found.append(value)
    return found


def load_settings(config_path: str, args: argparse.Namespace) -> Settings:
    """Defaults, then [shrink_videos], then explicit CLI flags."""
    settings = Settings(sources=[])
    if os.path.exists(config_path):
        config = configparser.ConfigParser()
        config.read(config_path)
        if config.has_section("shrink_videos"):
            section = config["shrink_videos"]
            settings.sources = [
                expand_path(value)
                for value in sources_from_section(section)
            ]
            settings.max_mbps = _number(
                section, "max_mbps", settings.max_mbps,
            )
            settings.crf = int(_number(section, "crf", settings.crf))
            settings.max_height = int(_number(
                section, "max_height", settings.max_height,
            ))
            settings.min_height = int(_number(
                section, "min_height", settings.min_height,
            ))
            settings.min_bytes = int(
                _number(section, "min_mbytes", settings.min_bytes / 1_000_000)
                * 1_000_000
            )
            settings.min_savings = _number(
                section, "min_savings", settings.min_savings,
            )
            if section.get("preset", "").strip():
                settings.preset = section["preset"].strip()
            if section.get("codec", "").strip():
                settings.codec = section["codec"].strip()
            if section.get("backup", "").strip():
                settings.backup = expand_path(section["backup"].strip())

    if args.source:
        settings.sources = [expand_path(value) for value in args.source]
    if args.max_mbps is not None:
        settings.max_mbps = args.max_mbps
    if args.crf is not None:
        settings.crf = args.crf
    if args.preset:
        settings.preset = args.preset
    if args.codec:
        settings.codec = args.codec
    if args.max_height is not None:
        settings.max_height = args.max_height
    if args.min_height is not None:
        settings.min_height = args.min_height
    if args.min_mbytes is not None:
        settings.min_bytes = int(args.min_mbytes * 1_000_000)
    if args.backup:
        settings.backup = expand_path(args.backup)

    if not settings.sources:
        raise SystemExit(
            "Error: no video folders configured.\n"
            "Pass --source DIR, or add a [shrink_videos] section "
            "with source1 = ... to config.ini.\n"
            "See config.ini.example."
        )
    if settings.crf < 0 or settings.crf > 51:
        raise SystemExit("Error: --crf must be between 0 and 51")
    if settings.max_height < 0:
        raise SystemExit("Error: --max-height must be >= 0")
    if settings.min_height < 0:
        raise SystemExit("Error: --min-height must be >= 0")
    if settings.max_mbps <= 0:
        raise SystemExit("Error: --max-mbps must be > 0")
    if settings.codec not in {"libx264", "libx265"}:
        raise SystemExit("Error: codec must be libx264 or libx265")
    if settings.backup:
        for source in settings.sources:
            if (
                settings.backup == source
                or source in settings.backup.parents
                or settings.backup in source.parents
            ):
                raise SystemExit(
                    f"Error: backup folder and source must not overlap: "
                    f"{settings.backup}, {source}"
                )
    return settings


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "List videos above a bitrate limit and, with --encode, "
            "re-encode them smaller with ffmpeg."
        )
    )
    parser.add_argument(
        "--config",
        default="config.ini",
        help="Path to configuration file (default: config.ini)",
    )
    parser.add_argument(
        "--source",
        action="append",
        help="Directory to scan (repeatable). Replaces config sources.",
    )
    parser.add_argument(
        "--encode",
        action="store_true",
        help="Re-encode candidates in place. Default is a report only.",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="List every video, not only candidates",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=0,
        help="Encode at most this many candidates, largest first",
    )
    parser.add_argument(
        "--max-mbps",
        type=float,
        help="Bitrate limit at 1920x1080 (default: 6). Scales with pixels.",
    )
    parser.add_argument(
        "--crf",
        type=int,
        help="x264/x265 quality. Higher is smaller (default: 28).",
    )
    parser.add_argument(
        "--preset",
        help="Encoder preset (default: medium). slower = smaller files.",
    )
    parser.add_argument(
        "--codec",
        choices=["libx264", "libx265"],
        help="Video codec (default: libx264)",
    )
    parser.add_argument(
        "--max-height",
        type=int,
        help=(
            "Scale videos down whose shorter side has more pixels. "
            "0 keeps the resolution (default)."
        ),
    )
    parser.add_argument(
        "--min-height",
        type=int,
        help=(
            "Skip videos whose shorter side has fewer pixels "
            "(default: 1080). 0 includes all resolutions."
        ),
    )
    parser.add_argument(
        "--min-mbytes",
        type=float,
        help="Skip encoding files smaller than this (default: 8)",
    )
    parser.add_argument(
        "--backup",
        metavar="DIR",
        help=(
            "Keep replaced originals below this folder. "
            "Must not overlap with the sources."
        ),
    )
    args = parser.parse_args()

    settings = load_settings(args.config, args)
    ensure_command("ffprobe")
    if args.encode:
        ensure_command("ffmpeg")

    try:
        ShrinkVideos(
            settings=settings,
            encode=args.encode,
            show_all=args.all,
            limit=args.limit,
        ).run()
    except KeyboardInterrupt:
        print("\nStopped.")
        sys.exit(130)
    except Exception as exc:
        print(f"Error during execution: {exc}")
        sys.exit(1)


if __name__ == "__main__":
    main()
