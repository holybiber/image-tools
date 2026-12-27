#!/usr/bin/env python3
"""
Maintain a reduced-resolution mirror of selected video folders
for smartphone sync.

Counterpart of mirror_images.py. Both can use the same target, so that
images and videos of a year are next to each other: each script only
touches its own file types there.

Usage:

    # Ensure [mirror_videos] is set in config.ini
    python3 mirror_videos.py [--target DIR] [--limit N] [--no-delete]
                             [--dry-run]
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path
from typing import Dict, Iterable, List, Tuple

from mirror_images import (
    MirrorImages, check_overlap, expand_path, load_config,
)
from shrink_videos import (
    VIDEO_EXTENSIONS as COMMON_VIDEO_EXTENSIONS,
    VideoInfo, ensure_command, ffmpeg_errors, probe, run_ffmpeg,
)


VIDEO_EXTENSIONS = COMMON_VIDEO_EXTENSIONS | {
    '.mpg', '.mpeg', '.mts', '.wmv', '.flv', '.3gp',
}
MAX_HEIGHT = 720  # Applies to the shorter side
CRF = 32
AUDIO_BITRATE = '96k'
MAX_DURATION_DIFF = 1.0


def build_ffmpeg_cmd(src: Path, dest: Path) -> List[str]:
    # Limit the shorter side, so that portrait videos are treated like
    # landscape ones. The encoder needs even numbers.
    width = f"if(gte(iw,ih),-2,trunc(min({MAX_HEIGHT},iw)/2)*2)"
    height = f"if(gte(iw,ih),trunc(min({MAX_HEIGHT},ih)/2)*2,-2)"
    return [
        'ffmpeg', '-y', '-hide_banner', '-nostats',
        '-loglevel', 'level+info',
        '-i', str(src),
        '-map', '0:v:0', '-map', '0:a:0?',
        '-map_metadata', '0',
        '-vf', f"scale='{width}':'{height}'",
        '-c:v', 'libx265', '-crf', str(CRF), '-preset', 'medium',
        '-pix_fmt', 'yuv420p',
        # Apple devices don't play the default tag hev1
        '-tag:v', 'hvc1',
        '-c:a', 'aac', '-b:a', AUDIO_BITRATE,
        # use_metadata_tags keeps the Apple and Android specific tags
        '-movflags', '+faststart+use_metadata_tags',
        '-progress', 'pipe:1',
        str(dest),
    ]


def plays_on_phone(info: VideoInfo) -> bool:
    return (
        info.path.suffix.lower() == '.mp4' and info.codec in {'h264', 'hevc'}
    )


class MirrorVideos(MirrorImages):
    """Sync reduced-resolution videos into a smartphone-friendly mirror."""

    kind = 'videos'

    def __init__(self, *args, limit: int = 0, **kwargs):
        super().__init__(*args, **kwargs)
        self.limit = limit

    def is_media(self, path: Path) -> bool:
        return path.suffix.lower() in VIDEO_EXTENSIONS

    def iter_source_files(
        self, roots: Iterable[Tuple[Path, Path]]
    ) -> Dict[Path, Path]:
        """Like the base class, but every target file is an .mp4."""
        files = super().iter_source_files(roots)
        # Files that keep their name come first, so they never lose it
        # to e.g. an .avi with the same name
        ordered = sorted(files, key=lambda rel: (rel.suffix != '.mp4', rel))
        mapping: Dict[Path, Path] = {}
        for rel in ordered:
            dest = rel.with_suffix('.mp4')
            while dest in mapping:
                dest = dest.with_name(f"{dest.stem}_{rel.suffix[1:]}.mp4")
            mapping[dest] = files[rel]
        return mapping

    def sync_create(self, source_files: Dict[Path, Path]) -> None:
        todo = []
        # Newest first, as the first run takes many hours
        for rel, src in sorted(source_files.items(), reverse=True):
            dest = self.target / rel
            if (
                dest.exists()
                and src.stat().st_mtime <= dest.stat().st_mtime
            ):
                self.stats['skipped'] += 1
            else:
                todo.append((src, dest))
        print(f"To convert: {len(todo)}")
        if self.limit > 0:
            todo = todo[:self.limit]

        for number, (src, dest) in enumerate(todo, start=1):
            update = dest.exists()
            if self.dry_run:
                print(f"Would {'update' if update else 'create'}: {dest}")
                ok = True
            else:
                print(f"[{number}/{len(todo)}] {src}")
                ok = self.convert_video(src, dest)
            if ok:
                self.stats['updated' if update else 'created'] += 1
            else:
                self.stats['errors'] += 1

    def convert_video(self, src: Path, dest: Path) -> bool:
        """
        Create or update the reduced copy.

        Writes to a temporary file first, so an interrupted run never
        leaves an incomplete video that later runs would skip.
        """
        info = probe(src)
        if info is None:
            print(f"Error: unreadable video {src}")
            return False
        tmp = dest.with_name('.mirror_videos_tmp.mp4')
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            rc, log = run_ffmpeg(build_ffmpeg_cmd(src, tmp), info.duration)
            result = probe(tmp) if rc == 0 else None
            if result is None:
                tail = '\n'.join(log.strip().splitlines()[-8:])
                print(f"Error converting {src}:\n{tail}")
                return False

            # Damaged originals still get a copy, it is only a mirror
            errors = ffmpeg_errors(log)
            if errors:
                print(f"  Warning: ffmpeg reported errors: {errors[0]}")
            if abs(result.duration - info.duration) > MAX_DURATION_DIFF:
                print(
                    f"  Warning: duration changed from {info.duration:.1f} s "
                    f"to {result.duration:.1f} s"
                )

            size = result.size
            note = ''
            if size >= info.size and plays_on_phone(info):
                shutil.copyfile(src, tmp)
                size = info.size
                note = ', copied the original, it is smaller'
            # Same time as the original, for the timeline in gallery apps
            shutil.copystat(src, tmp)
            os.replace(tmp, dest)
            print(
                f"  {info.size / 1_000_000:.1f} MB -> "
                f"{size / 1_000_000:.1f} MB{note}"
            )
            return True
        except OSError as e:
            print(f"Error writing {dest}: {e}")
            return False
        finally:
            tmp.unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Mirror selected video folders into a reduced-resolution "
            "copy for smartphone sync."
        )
    )
    parser.add_argument(
        '--config',
        default='config.ini',
        help='Path to configuration file (default: config.ini)',
    )
    parser.add_argument(
        '--target',
        help=(
            'Override target folder from config. Videos in it are '
            'overwritten and deleted, never use a folder with originals'
        ),
    )
    parser.add_argument(
        '--limit',
        type=int,
        default=0,
        help='Convert at most this many videos, newest first',
    )
    parser.add_argument(
        '--no-delete',
        action='store_true',
        help=(
            'Do not delete orphan files in the target that '
            'are missing from the source'
        ),
    )
    parser.add_argument(
        '--dry-run',
        action='store_true',
        help='Print actions without creating or deleting files',
    )
    args = parser.parse_args()

    source, target, includes, wir_year_from = load_config(
        args.config, 'mirror_videos'
    )
    if args.target:
        target = expand_path(args.target)
    check_overlap(source, target)
    ensure_command('ffmpeg')
    ensure_command('ffprobe')

    try:
        MirrorVideos(
            source=source,
            target=target,
            includes=includes,
            wir_year_from=wir_year_from,
            delete_orphans=not args.no_delete,
            dry_run=args.dry_run,
            limit=args.limit,
        ).run()
    except KeyboardInterrupt:
        print("\nStopped. The next run continues with the missing videos.")
        sys.exit(130)
    except Exception as e:
        print(f"Error during execution: {e}")
        sys.exit(1)


if __name__ == '__main__':
    main()
