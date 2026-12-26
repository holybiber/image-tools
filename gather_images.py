#!/usr/bin/env python3
"""
Image and Video Organizer Script

This script organizes media files from various sources (WhatsApp, regular folders)
into a structured output directory with date filtering and deduplication.

Usage:

cp config.ini.example config.ini
vim config.ini  # Edit paths as needed
python gather_images.py --from-date YYYY-MM-DD [--to-date YYYY-MM-DD] [--dry-run] [--verbose]
"""

import os
import sys
import argparse
import configparser
import hashlib
import shlex
import shutil
from datetime import datetime, timedelta
from typing import List, Dict, Optional, Set, Tuple
import re


# Prefixes in front of the date in filenames (null- is used by WhatsApp for some videos)
FILENAME_PREFIX = r'^(?:IMG[-_]|VID[-_]|null-)'


class GatherImages:
    """Main class for organizing media files."""

    def __init__(self, config_path: str, dry_run: bool = False, verbose: bool = False):
        """Initialize the organizer with configuration."""
        self.config_path = config_path
        self.config = configparser.ConfigParser()
        self.config.read(config_path)
        self.dry_run = dry_run
        self.verbose = verbose

        # Dry run only: target paths that would be used, to detect name conflicts
        self.planned_paths: Set[str] = set()

        # File extensions for different media types (however we warn for anything else than jpg and mp4)
        self.image_extensions = {'.jpg', '.jpeg', '.png', '.gif', '.bmp', '.tiff', '.webp'}
        self.video_extensions = {'.mp4', '.avi', '.mkv', '.mov', '.wmv', '.flv', '.webm', '.m4v'}

        # Hash storage for duplicate detection
        self.file_hashes: Dict[str, str] = {}

        # Statistics
        self.stats = {
            'processed': 0,
            'duplicates': 0,
            'whatsapp_images': 0,
            'whatsapp_videos': 0,
            'regular_images': 0,
            'regular_videos': 0,
            'warnings': 0
        }

        # Warnings
        self.warnings: List[str] = []

        # Files without a date in the filename: never copied, reported at the end
        self.undated_files: List[str] = []

        # Per source folder: name, number of copied files, date of the newest file (None: no dated files)
        self.source_folders: List[Tuple[str, int, Optional[datetime]]] = []

    def warn(self, message: str):
        """Log a warning message."""
        self.stats['warnings'] += 1
        self.warnings.append(message)

    def detail(self, message: str):
        """Print a message about a single file (only with --verbose)."""
        if self.verbose:
            print(message)

    def get_file_hash(self, file_path: str) -> str:
        """Calculate SHA-256 hash of a file."""
        hash_sha256 = hashlib.sha256()
        try:
            with open(file_path, "rb") as f:
                for chunk in iter(lambda: f.read(4096), b""):
                    hash_sha256.update(chunk)
            return hash_sha256.hexdigest()
        except Exception as e:
            print(f"Error calculating hash for {file_path}: {e}")
            return ""

    def is_duplicate(self, file_path: str) -> bool:
        """Check if file is a duplicate based on hash."""
        file_hash = self.get_file_hash(file_path)
        if not file_hash:
            return False

        if file_hash in self.file_hashes:
            self.detail(f"Ignoring duplicate: {file_path} (original: {self.file_hashes[file_hash]})")
            self.stats['duplicates'] += 1
            return True

        self.file_hashes[file_hash] = file_path
        return False

    def clean_filename(self, filename: str) -> str:
        """Clean filename according to rules."""
        name, ext = os.path.splitext(filename)

        # Remove prefixes from filenames
        name = re.sub(FILENAME_PREFIX, '', name)
        ext = ext.lower()
        if (ext == '.jpeg'):
            ext = '.jpg'

        return name + ext

    def validate_filename_format(self, filename: str) -> bool:
        """Check if filename starts with YYYYMMDD_HHMMSS / YYMMDD-WAXXXX format and ends with .jpg or .mp4"""
        pattern = r'^\d{4}(0[1-9]|1[0-2])(0[1-9]|[12][0-9]|3[01])[_-]([W0-9][A0-9]\d{4})'
        if not filename.endswith(('.jpg', '.mp4')):
            return False
        return bool(re.match(pattern, filename))

    def get_date_from_filename(self, filename: str) -> Optional[datetime]:
        """Extract date from filename, None if it doesn't start with a valid date."""
        # YYYYMMDD format, optionally with a known prefix
        match = re.match(r'(\d{4})(\d{2})(\d{2})', re.sub(FILENAME_PREFIX, '', filename))

        if match:
            try:
                year = int(match.group(1))
                month = int(match.group(2))
                day = int(match.group(3))
                return datetime(year, month, day)
            except ValueError:
                pass

        return None

    def is_path_taken(self, path: str) -> bool:
        """Check if a target path is already in use (or would be, in a dry run)."""
        if self.dry_run:
            return path in self.planned_paths
        return os.path.exists(path)

    def get_unique_filename(self, target_dir: str, filename: str) -> str:
        """Get a unique filename if there are conflicts."""
        name, ext = os.path.splitext(filename)
        target_path = os.path.join(target_dir, filename)

        if not self.is_path_taken(target_path):
            return filename

        # For WhatsApp files, increment the WA number
        if 'WA' in name:
            # Pattern: YYYY-MM-DD-WA0001
            wa_pattern = r'(.*-WA)(\d+)$'
            match = re.match(wa_pattern, name)
            if match:
                prefix = match.group(1)
                current_num = int(match.group(2))

                # Find next available number
                for num in range(current_num + 1, current_num + 1000):
                    new_name = f"{prefix}{num:04d}{ext}"
                    if not self.is_path_taken(os.path.join(target_dir, new_name)):
                        return new_name

        # Generic approach: add number suffix
        counter = 1
        while self.is_path_taken(os.path.join(target_dir, f"{name}_{counter}{ext}")):
            counter += 1

        return f"{name}_{counter}{ext}"

    def copy_file(self, src_path: str, dest_dir: str, new_filename: str):
        """Copy file to destination with new filename (dry run: only print it)."""
        unique_filename = self.get_unique_filename(dest_dir, new_filename)
        dest_path = os.path.join(dest_dir, unique_filename)

        if self.dry_run:
            self.planned_paths.add(dest_path)
            self.detail(f"Would copy: {src_path} -> {dest_path}")
            self.stats['processed'] += 1
            return

        os.makedirs(dest_dir, exist_ok=True)
        try:
            shutil.copy2(src_path, dest_path)
            os.chmod(dest_path, 0o644)
            self.detail(f"Copied: {src_path} -> {dest_path}")
            self.stats['processed'] += 1
        except Exception as e:
            self.warn(f"Error copying {src_path} to {dest_path}: {e}")

    def process_files(self, input_folders: List[str], folder_type: str,
                     output_base: str, from_date: datetime, to_date: datetime):
        """Process files from input folders."""

        for folder_path in input_folders:
            folder_name = os.path.basename(os.path.normpath(folder_path))
            if not os.path.exists(folder_path):
                self.warn(f"Warning: Input folder does not exist: {folder_path}")
                self.source_folders.append((folder_name, 0, None))
                continue

            print(f"Processing {folder_type} folder: {folder_path}")
            processed_before = self.stats['processed']
            newest: Optional[datetime] = None

            for root, dirs, files in os.walk(folder_path):
                for filename in files:
                    file_path = os.path.join(root, filename)
                    file_ext = os.path.splitext(filename)[1].lower()

                    # Skip non-media files
                    if file_ext not in self.image_extensions and file_ext not in self.video_extensions:
                        continue

                    # Without a date in the filename we can't assign the file: report it, whatever the date range
                    file_date = self.get_date_from_filename(filename)
                    if file_date is None:
                        self.undated_files.append(file_path)
                        continue

                    # Newest file of the folder, whatever the date range (ignore wrong dates in the future)
                    if file_date <= datetime.now() and (newest is None or file_date > newest):
                        newest = file_date

                    # Check date range (first and last day fully included)
                    if not from_date.date() <= file_date.date() <= to_date.date():
                        continue

                    # Check for duplicates
                    if self.is_duplicate(file_path):
                        continue

                    # Clean filename
                    clean_name = self.clean_filename(filename)

                    # Validate filename format and warn if needed
                    if not self.validate_filename_format(clean_name):
                        self.warn(f"Warning: Filename doesn't match YYYYMMDD_HHMMSS format or has unexpected extension: {clean_name}")

                    # Determine destination folder
                    if folder_type == 'whatsapp_images':
                        dest_dir = os.path.join(output_base, "Whatsapp-Bilder")
                        self.stats['whatsapp_images'] += 1
                    elif folder_type == 'whatsapp_videos':
                        dest_dir = os.path.join(output_base, "Videos")
                        self.stats['whatsapp_videos'] += 1
                    elif file_ext in self.video_extensions:
                        dest_dir = os.path.join(output_base, "Videos")
                        self.stats['regular_videos'] += 1
                    else:
                        dest_dir = os.path.join(output_base, "Bilder")
                        self.stats['regular_images'] += 1

                    # Copy file
                    self.copy_file(file_path, dest_dir, clean_name)

            self.source_folders.append((folder_name, self.stats['processed'] - processed_before, newest))

    def run(self, from_date: datetime, to_date: datetime):
        """Main execution method."""
        print(f"Starting media organization from {from_date.date()} to {to_date.date()}")

        # Get output folder from config
        output_base_dir = self.config.get('output', 'base_folder')
        output_folder_name = f"allebilder-bis-{to_date.strftime('%Y-%m-%d')}"
        output_path = os.path.join(output_base_dir, output_folder_name)

        if self.dry_run:
            print("Dry run: no folders are created, no files are copied.")

        # Exit if output path already exists
        if os.path.exists(output_path):
            if self.dry_run:
                self.warn(f"Warning: Output directory already exists, a real run would stop here: {output_path}")
            else:
                print(f"Error: Output directory '{output_path}' already exists. Exiting to avoid overwriting.")
                sys.exit(1)

        print(f"Output directory: {output_path}")
        # Create output directory structure
        if not self.dry_run:
            os.makedirs(os.path.join(output_path, "Videos"), exist_ok=True)
            os.makedirs(os.path.join(output_path, "Whatsapp-Bilder"), exist_ok=True)
            os.makedirs(os.path.join(output_path, "Bilder"), exist_ok=True)

        # Process different folder types
        folder_types = [
            ('whatsapp_images', 'whatsapp_images'),
            ('whatsapp_videos', 'whatsapp_videos'),
            ('image_folders', 'image_folders')
        ]

        for config_section, folder_type in folder_types:
            if self.config.has_section(config_section):
                folders = []
                for key in self.config[config_section]:
                    folders.append(self.config[config_section][key])

                if folders:
                    self.process_files(folders, folder_type, output_path, from_date, to_date)

        # Print warnings
        if self.warnings:
            print("\nWarnings\n========")
            for warning in self.warnings:
                print(warning)

        print(f"\nOutput folder: {output_path}")

        # Print statistics
        self.print_statistics()

        # Print these last so they can't be overlooked
        self.print_undated_files()
        self.print_source_folders(to_date)
        self.print_shrink_hint(output_path)

    def print_shrink_hint(self, output_path: str):
        """Show how to re-encode the copied videos (originals in the source folders stay as they are)."""
        if self.dry_run or not self.stats['whatsapp_videos'] + self.stats['regular_videos']:
            return
        script = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'shrink_videos.py')
        command = ['python3', script, '--config', os.path.abspath(self.config_path),
                   '--source', os.path.abspath(os.path.join(output_path, 'Videos')), '--encode']
        print("\nNext step: re-encode the copied videos to save space (originals in the source folders are not changed):")
        print(f"  {shlex.join(command)}")

    def print_source_folders(self, to_date: datetime):
        """
        Show per source folder how many files were copied and how recent it is.

        A file newer than the date range means the phone has synced since then.
        Otherwise files may still be missing, and the next run would not pick
        them up: mark the folder with CHECK.
        """
        width = max([len(name) for name, _, _ in self.source_folders] + [len("Source folder")])
        copied_label = "Would copy" if self.dry_run else "Copied"
        print(f"\n{'Source folder':<{width}}  {copied_label:>10}  Newest file")
        print("-" * (width + 32))
        check = False
        for name, copied, newest in self.source_folders:
            ok = newest is not None and newest.date() > to_date.date()
            check = check or not ok
            newest_text = newest.strftime('%Y-%m-%d') if newest else "none"
            print(f"{name:<{width}}  {copied:>10}  {newest_text:<10}  {'ok' if ok else 'CHECK'}")
        if check:
            print(f"\nCHECK: no file newer than {to_date.date()}. Has the phone finished syncing?")

    def print_undated_files(self):
        """List files that were not copied because their filename has no date."""
        if not self.undated_files:
            return
        print("\n" + "!"*50)
        print(f"NOT COPIED: {len(self.undated_files)} file(s) without a date in the filename")
        print("Rename them to YYYYMMDD_HHMMSS... or delete them in the source folder:")
        for file_path in sorted(self.undated_files):
            print(f"  {file_path}")
        print("!"*50)

    def print_statistics(self):
        """Print processing statistics."""
        print("\n" + "="*50)
        print("PROCESSING STATISTICS" + (" (DRY RUN, nothing copied)" if self.dry_run else ""))
        print("="*50)
        print(f"Total files processed: {self.stats['processed']}")
        print(f"Duplicates skipped: {self.stats['duplicates']}")
        print(f"WhatsApp images: {self.stats['whatsapp_images']}")
        print(f"WhatsApp videos: {self.stats['whatsapp_videos']}")
        print(f"Regular images: {self.stats['regular_images']}")
        print(f"Regular videos: {self.stats['regular_videos']}")
        print(f"Not copied (no date in filename): {len(self.undated_files)}")
        print(f"Warnings: {self.stats['warnings']}")
        print("="*50)


def parse_date(date_string: str) -> datetime:
    """Parse date string in YYYY-MM-DD format."""
    try:
        return datetime.strptime(date_string, '%Y-%m-%d')
    except ValueError:
        raise argparse.ArgumentTypeError(f"Invalid date format: {date_string}. Use YYYY-MM-DD")


def main():
    """Main function."""
    parser = argparse.ArgumentParser(
        description="Organize images and videos from various folders with date filtering and deduplication"
    )
    parser.add_argument(
        '--from-date',
        type=parse_date,
        required=True,
        help='Start date in YYYY-MM-DD format'
    )
    parser.add_argument(
        '--to-date',
        type=parse_date,
        help='End date in YYYY-MM-DD format (default: yesterday)'
    )
    parser.add_argument(
        '--config',
        default='config.ini',
        help='Path to configuration file (default: config.ini)'
    )
    parser.add_argument(
        '--dry-run',
        action='store_true',
        help='Only show the final report, without creating or copying anything (add --verbose to list the files)'
    )
    parser.add_argument(
        '--verbose', '-v',
        action='store_true',
        help='Print every copied file and every duplicate'
    )

    args = parser.parse_args()

    # Default to-date is yesterday
    if args.to_date is None:
        args.to_date = datetime.now() - timedelta(days=1)

    # Check if config file exists
    if not os.path.exists(args.config):
        print(f"Error: Configuration file '{args.config}' not found!")
        print("Please create a config.ini file with the following structure:")
        print("""
[whatsapp_images]
folder1 = /path/to/whatsapp/images1
folder2 = /path/to/whatsapp/images2

[whatsapp_videos]
folder1 = /path/to/whatsapp/videos1

[image_folders]
folder1 = /path/to/mixed/media1
folder2 = /path/to/mixed/media2

[output]
base_folder = /path/to/output/directory
        """)
        sys.exit(1)

    # Validate date range
    if args.from_date > args.to_date:
        print("Error: from-date must be before or equal to to-date")
        sys.exit(1)

    try:
        organizer = GatherImages(args.config, dry_run=args.dry_run, verbose=args.verbose)
        organizer.run(args.from_date, args.to_date)

    except Exception as e:
        print(f"Error during execution: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
