#!/usr/bin/env python3
"""
Move old images and videos out of the synced smartphone folders.

Run this after sorting: everything up to --to-date is moved from the folders in
[cleanup_folders] to a new folder below the cleanup target. As the source folders
are synced, the files disappear from the phones as well.

Usage:

    # Ensure [cleanup], [cleanup_folders] and [cleanup_keep] are set in config.ini
    python3 cleanup.py --to-date YYYY-MM-DD [--dry-run]
"""

from __future__ import annotations

import argparse
import calendar
import configparser
import os
import sys
from datetime import date
from pathlib import Path
from typing import List, NamedTuple, Tuple

from gather_images import GatherImages, parse_date


GATHER_SECTIONS = ('whatsapp_images', 'whatsapp_videos', 'image_folders')


class MediaFile(NamedTuple):
    path: Path
    date: date
    size: int


class FolderResult(NamedTuple):
    folder: Path
    files: List[MediaFile]
    undated: List[Path]


def expand_path(path: str) -> Path:
    """Expand ~ and environment variables, return absolute Path."""
    return Path(os.path.expanduser(os.path.expandvars(path))).resolve()


def read_folders(config: configparser.ConfigParser, section: str) -> List[Path]:
    """All folders listed in a config section (empty if there is no such section)."""
    if not config.has_section(section):
        return []
    return [expand_path(value) for value in config[section].values() if value.strip()]


def is_inside(path: Path, folder: Path) -> bool:
    return path == folder or folder in path.parents


def months_before(day: date, months: int) -> date:
    """The same day some months earlier (or the last day of that month)."""
    year, month0 = divmod(day.year * 12 + day.month - 1 - months, 12)
    last_day = calendar.monthrange(year, month0 + 1)[1]
    return date(year, month0 + 1, min(day.day, last_day))


def check_folders(
    gathered: List[Path], cleanup: List[Path], keep: List[Path], target: Path
) -> List[str]:
    """
    Compare the folder lists with the configuration of gather_images.py.

    Every gathered folder must be in exactly one of the two lists, and the
    lists must not contain anything else. Returns all problems found.
    """
    errors = []
    listed = cleanup + keep
    for folder in dict.fromkeys(gathered):
        if folder not in listed:
            errors.append(f"Neither in [cleanup_folders] nor in [cleanup_keep]: {folder}")
    for folder in dict.fromkeys(listed):
        if folder not in gathered:
            errors.append(f"Unknown folder, not used by gather_images.py: {folder}")
        if folder in cleanup and folder in keep:
            errors.append(f"In both [cleanup_folders] and [cleanup_keep]: {folder}")
        elif listed.count(folder) > 1:
            errors.append(f"Listed more than once: {folder}")
        if is_inside(target, folder) or is_inside(folder, target):
            errors.append(f"The cleanup target must not overlap with: {folder}")

    if not cleanup:
        errors.append("No folder in [cleanup_folders]")
    names = [folder.name for folder in dict.fromkeys(cleanup)]
    for name in sorted({name for name in names if names.count(name) > 1}):
        errors.append(f"Several folders in [cleanup_folders] have the same name: {name}")
    for folder in dict.fromkeys(cleanup):
        if not folder.is_dir():
            errors.append(f"Folder does not exist: {folder}")
        for other in dict.fromkeys(listed):
            if other != folder and is_inside(other, folder):
                errors.append(f"{other} is inside of {folder}")
    return errors


def find_files(gather: GatherImages, folder: Path, to_date: date) -> FolderResult:
    """Find all media files up to to_date, using the same rules as gather_images.py."""
    extensions = gather.image_extensions | gather.video_extensions
    files: List[MediaFile] = []
    undated: List[Path] = []

    def fail(error: OSError):
        raise error

    for root, _, filenames in os.walk(folder, onerror=fail):
        for filename in filenames:
            path = Path(root) / filename
            if path.suffix.lower() not in extensions or path.is_symlink():
                continue
            file_date = gather.get_date_from_filename(filename)
            if file_date is None:
                undated.append(path)
            elif file_date.date() <= to_date:
                files.append(MediaFile(path, file_date.date(), path.stat().st_size))
    return FolderResult(folder, sorted(files), sorted(undated))


def format_size(size: int) -> str:
    return f"{size / 1e9:.2f} GB"


def print_report(results: List[FolderResult]) -> None:
    width = max(len(result.folder.name) for result in results)
    for folder, files, _ in results:
        line = f"{folder.name:<{width}}  {len(files):>6} files"
        if files:
            dates = [file.date for file in files]
            size = sum(file.size for file in files)
            line += f"  {format_size(size):>10}  ({min(dates)} to {max(dates)})"
        print(line)

    undated = [path for result in results for path in result.undated]
    if undated:
        print(f"\nSkipped, no date in the filename: {len(undated)} file(s)")
        for path in undated:
            print(f"  {path}")


def new_run_folder(target: Path) -> Path:
    """Path of a folder for this run that doesn't exist yet."""
    today = date.today().isoformat()
    run_folder = target / today
    counter = 2
    while run_folder.exists():
        run_folder = target / f"{today}_{counter}"
        counter += 1
    return run_folder


def move_files(results: List[FolderResult], run_folder: Path) -> Tuple[int, int]:
    """
    Move the files, keeping the folder structure. Returns (moved, errors).

    Only renames within one file system, so there are never incomplete copies.
    """
    run_folder.mkdir(parents=True)
    moved = errors = 0
    for folder, files, _ in results:
        if files and folder.stat().st_dev != run_folder.stat().st_dev:
            run_folder.rmdir()
            raise SystemExit(
                f"Error: The cleanup target must be on the same file system as {folder}"
            )
    for folder, files, _ in results:
        for file in files:
            dest = run_folder / folder.name / file.path.relative_to(folder)
            try:
                dest.parent.mkdir(parents=True, exist_ok=True)
                if dest.exists():
                    raise FileExistsError(f"Target already exists: {dest}")
                os.rename(file.path, dest)
                moved += 1
            except OSError as e:
                print(f"Error moving {file.path}: {e}")
                errors += 1
    return moved, errors


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Move old images and videos out of the synced smartphone folders"
    )
    parser.add_argument(
        '--to-date',
        type=parse_date,
        required=True,
        help='Move everything up to this day (included), in YYYY-MM-DD format. '
             'Only use a date up to which everything has been sorted',
    )
    parser.add_argument(
        '--dry-run',
        action='store_true',
        help='Only list the files that would be moved',
    )
    parser.add_argument(
        '--config',
        default='config.ini',
        help='Path to configuration file (default: config.ini)',
    )
    args = parser.parse_args()
    to_date = args.to_date.date()

    if not os.path.exists(args.config):
        raise SystemExit(f"Error: Configuration file '{args.config}' not found!")
    gather = GatherImages(args.config)
    config = gather.config
    if not config.get('cleanup', 'target', fallback='').strip():
        raise SystemExit("Error: [cleanup] needs a target. See config.ini.example.")
    target = expand_path(config['cleanup']['target'])
    try:
        min_age_months = config.getint('cleanup', 'min_age_months', fallback=6)
    except ValueError as e:
        raise SystemExit(f"Error: min_age_months in [cleanup]: {e}")

    cleanup = read_folders(config, 'cleanup_folders')
    keep = read_folders(config, 'cleanup_keep')
    gathered = [f for section in GATHER_SECTIONS for f in read_folders(config, section)]
    errors = check_folders(gathered, cleanup, keep, target)
    if errors:
        print("Error: Please fix the folders in the configuration:")
        for error in errors:
            print(f"  {error}")
        sys.exit(1)

    latest = months_before(date.today(), min_age_months)
    if to_date > latest:
        raise SystemExit(
            f"Error: --to-date must be at least {min_age_months} months ago "
            f"({latest} or earlier)"
        )

    try:
        results = [find_files(gather, folder, to_date) for folder in cleanup]
    except OSError as e:
        raise SystemExit(f"Error reading folders: {e}")
    total = sum(len(result.files) for result in results)
    run_folder = new_run_folder(target)

    if args.dry_run:
        for result in results:
            for file in result.files:
                print(f"Would move: {file.path}")
        print()
    print_report(results)
    print(f"\nTarget: {run_folder}")

    if args.dry_run:
        print("Dry run: nothing was moved.")
        return
    if total == 0:
        print("Nothing to move.")
        return

    print(f"\nMove {total} files? They will also disappear from the phones. [y/N] ", end='', flush=True)
    try:
        answer = input()
    except EOFError:
        print()
        answer = ''
    if answer.strip().lower() not in ('y', 'yes'):
        print("Nothing was moved.")
        return

    moved, failed = move_files(results, run_folder)
    print(f"Done. moved={moved} errors={failed}")
    if failed:
        sys.exit(1)


if __name__ == '__main__':
    main()
