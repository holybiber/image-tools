#!/usr/bin/env python3
"""
Maintain a reduced-resolution mirror of selected photo folders
for smartphone sync.

Usage:

    # Ensure [mirror_images] is set in config.ini
    python3 mirror_images.py [--target DIR] [--no-delete] [--dry-run]
"""

from __future__ import annotations

import argparse
import configparser
import os
import subprocess
import sys
from pathlib import Path
from typing import Dict, Iterable, List, Set, Tuple


IMAGE_EXTENSIONS = {'.jpg', '.jpeg', '.png', '.gif', '.bmp', '.tiff', '.webp'}


def expand_path(path: str) -> Path:
    """Expand ~ and environment variables, return absolute Path."""
    return Path(os.path.expanduser(os.path.expandvars(path))).resolve()


def is_image(path: Path) -> bool:
    return path.suffix.lower() in IMAGE_EXTENSIONS


def is_year_folder(name: str, year_from: int) -> bool:
    """True if name is a 4-digit year >= year_from."""
    return len(name) == 4 and name.isdigit() and int(name) >= year_from


class MirrorImages:
    """Sync reduced-resolution images into a smartphone-friendly mirror."""

    kind = 'images'

    def is_media(self, path: Path) -> bool:
        """True for files this script mirrors, and deletes in the target."""
        return is_image(path)

    def __init__(
        self,
        source: Path,
        target: Path,
        includes: List[str],
        wir_year_from: int,
        delete_orphans: bool = True,
        dry_run: bool = False,
    ):
        self.source = source
        self.target = target
        self.includes = includes
        self.wir_year_from = wir_year_from
        self.delete_orphans = delete_orphans
        self.dry_run = dry_run
        self.stats = {
            'created': 0,
            'updated': 0,
            'skipped': 0,
            'deleted': 0,
            'errors': 0,
        }

    def included_roots(self) -> List[Tuple[Path, Path]]:
        """
        Return list of (source_subdir, relative_prefix) roots to walk.

        relative_prefix is under source/target (e.g. Path('wir/2020')).
        """
        roots: List[Tuple[Path, Path]] = []
        for include in self.includes:
            include = include.strip().strip('/')
            if not include:
                continue
            include_src = self.source / include
            if not include_src.is_dir():
                print(
                    f"Warning: include path missing, "
                    f"skipping: {include_src}"
                )
                continue

            if include == 'wir' or include.endswith('/wir'):
                for child in sorted(include_src.iterdir()):
                    if (
                        child.is_dir()
                        and not child.name.startswith('.')
                        and is_year_folder(child.name, self.wir_year_from)
                    ):
                        rel = Path(include) / child.name
                        roots.append((child, rel))
            else:
                roots.append((include_src, Path(include)))
        return roots

    def iter_source_files(
        self, roots: Iterable[Tuple[Path, Path]]
    ) -> Dict[Path, Path]:
        """Map relative target path -> absolute source path."""
        mapping: Dict[Path, Path] = {}
        for src_root, rel_prefix in roots:
            for dirpath, dirnames, filenames in os.walk(src_root):
                # Skip hidden directories
                dirnames[:] = [d for d in dirnames if not d.startswith('.')]
                for name in filenames:
                    if name.startswith('.'):
                        continue
                    src_file = Path(dirpath) / name
                    if not src_file.is_file() or not self.is_media(src_file):
                        continue
                    rel = rel_prefix / src_file.relative_to(src_root)
                    mapping[rel] = src_file
        return mapping

    def convert_image(self, src: Path, dest: Path) -> bool:
        """
        Create or update reduced-resolution copy with ImageMagick convert.

        Writes to a temporary file first, so an interrupted run never
        leaves an incomplete image that later runs would skip.
        """
        update = dest.exists()
        if self.dry_run:
            print(f"Would {'update' if update else 'create'}: {dest}")
            return True
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(f".mirror_images_tmp{dest.suffix}")
        try:
            subprocess.run(
                [
                    'convert',
                    '-quality', '85',
                    '-resize', '1200x1200>',
                    str(src),
                    str(tmp),
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            os.replace(tmp, dest)
            print(f"{'Updated' if update else 'Created'}: {dest}")
            return True
        except subprocess.CalledProcessError as e:
            err = (e.stderr or e.stdout or str(e)).strip()
            print(f"Error converting {src}: {err}")
            return False
        except OSError as e:
            if e.filename == 'convert':
                print("Error: ImageMagick 'convert' not found in PATH")
            else:
                print(f"Error writing {dest}: {e}")
            return False
        finally:
            tmp.unlink(missing_ok=True)

    def sync_create(self, source_images: Dict[Path, Path]) -> None:
        for rel, src in sorted(source_images.items()):
            dest = self.target / rel
            exists = dest.exists()
            if exists and src.stat().st_mtime <= dest.stat().st_mtime:
                self.stats['skipped'] += 1
                continue
            if self.convert_image(src, dest):
                self.stats['updated' if exists else 'created'] += 1
            else:
                self.stats['errors'] += 1

    def sync_delete(
        self,
        source_images: Dict[Path, Path],
        roots: List[Tuple[Path, Path]],
    ) -> None:
        source_rels: Set[Path] = set(source_images.keys())
        for _, rel_prefix in roots:
            target_root = self.target / rel_prefix
            if not target_root.is_dir():
                continue
            for dirpath, dirnames, filenames in os.walk(target_root):
                dirnames[:] = [d for d in dirnames if not d.startswith('.')]
                for name in filenames:
                    if name.startswith('.'):
                        continue
                    dest_file = Path(dirpath) / name
                    if (
                        not dest_file.is_file()
                        or not self.is_media(dest_file)
                    ):
                        continue
                    rel = dest_file.relative_to(self.target)
                    if rel in source_rels:
                        continue
                    if self.dry_run:
                        print(f"Would delete: {dest_file}")
                    else:
                        try:
                            dest_file.unlink()
                            print(f"Deleted: {dest_file}")
                        except OSError as e:
                            print(f"Error deleting {dest_file}: {e}")
                            self.stats['errors'] += 1
                            continue
                    self.stats['deleted'] += 1

    def run(self) -> None:
        roots = self.included_roots()
        if not roots:
            print("No include roots found; nothing to do.")
            return

        print(f"Source: {self.source}")
        print(f"Target: {self.target}")
        print(f"Includes: {', '.join(str(rel) for _, rel in roots)}")
        if self.dry_run:
            print("Dry run — no changes will be made.")

        if not self.dry_run:
            self.target.mkdir(parents=True, exist_ok=True)

        source_files = self.iter_source_files(roots)
        print(f"Source {self.kind}: {len(source_files)}")

        self.sync_create(source_files)
        if self.delete_orphans:
            self.sync_delete(source_files, roots)

        print(
            f"Done. created={self.stats['created']} "
            f"updated={self.stats['updated']} "
            f"skipped={self.stats['skipped']} "
            f"deleted={self.stats['deleted']} "
            f"errors={self.stats['errors']}"
        )


def check_overlap(source: Path, target: Path) -> None:
    if (
        target == source
        or source in target.parents
        or target in source.parents
    ):
        raise SystemExit(
            f"Error: source and target must not overlap: {source}, {target}"
        )


def load_config(
    config_path: str, name: str = 'mirror_images'
) -> Tuple[Path, Path, List[str], int]:
    """Load required settings from section [name] of the config file."""
    if not os.path.exists(config_path):
        raise SystemExit(
            f"Error: Configuration file '{config_path}' not found!\n"
            "Copy config.ini.example to config.ini and fill in "
            f"the [{name}] section."
        )

    config = configparser.ConfigParser()
    config.read(config_path)
    if not config.has_section(name):
        raise SystemExit(
            f"Error: Missing [{name}] section in '{config_path}'.\n"
            "Add source, target, include1/include2, and wir_year_from.\n"
            "See config.ini.example."
        )

    section = config[name]
    missing = [
        key for key in ('source', 'target', 'wir_year_from')
        if key not in section or not section[key].strip()
    ]
    if missing:
        raise SystemExit(
            f"Error: [{name}] missing required keys: "
            f"{', '.join(missing)}"
        )

    includes = []
    for key in sorted(section.keys()):
        if key.startswith('include') and key[7:].isdigit():
            value = section[key].strip()
            if value:
                includes.append(value)
    if not includes:
        raise SystemExit(
            f"Error: [{name}] needs at least one include "
            "(e.g. include1 = samuel)."
        )

    return (
        expand_path(section['source']),
        expand_path(section['target']),
        includes,
        int(section['wir_year_from']),
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Mirror selected folders into a reduced-resolution "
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
            'Override target folder from config. Images in it are '
            'overwritten and deleted, never use a folder with originals'
        ),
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

    source, target, includes, wir_year_from = load_config(args.config)
    if args.target:
        target = expand_path(args.target)
    check_overlap(source, target)

    try:
        MirrorImages(
            source=source,
            target=target,
            includes=includes,
            wir_year_from=wir_year_from,
            delete_orphans=not args.no_delete,
            dry_run=args.dry_run,
        ).run()
    except Exception as e:
        print(f"Error during execution: {e}")
        sys.exit(1)


if __name__ == '__main__':
    main()
