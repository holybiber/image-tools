import argparse
import filecmp
import os
import re
import shutil
from collections import Counter
from datetime import date, datetime
from typing import List, Optional, Tuple

# (month, day), independent of the year
Day = Tuple[int, int]

IMAGE_EXTENSIONS = {'.jpg', '.jpeg', '.png', '.gif', '.bmp', '.tiff', '.webp', '.heic'}
VIDEO_EXTENSIONS = {'.mp4', '.mov', '.m4v', '.mkv', '.avi', '.webm', '.mpg', '.mpeg', '.mts', '.wmv', '.flv', '.3gp'}
MEDIA_EXTENSIONS = IMAGE_EXTENSIONS | VIDEO_EXTENSIONS

# 20241224_180000.jpg, 20241224-WA0001.jpg, 2024-12-24 Title.jpg
DATE_PATTERN = re.compile(r'^(\d{4})(-?)(\d{2})\2(\d{2})(?!\d)')


def parse_day(value: str) -> Day:
    """Parse a day of the year in D.M. format (e.g. 24.12.)."""
    match = re.fullmatch(r'(\d{1,2})\.(\d{1,2})\.?', value.strip())
    if match:
        try:
            # 2000 is a leap year, so 29.2. is accepted
            parsed = date(2000, int(match.group(2)), int(match.group(1)))
            return parsed.month, parsed.day
        except ValueError:
            pass
    raise argparse.ArgumentTypeError(f"Invalid day: {value}. Use D.M. (e.g. 24.12.)")


def positive_int(value: str) -> int:
    try:
        number = int(value)
    except ValueError:
        number = 0
    if number < 1:
        raise argparse.ArgumentTypeError(f"Must be a number of at least 1: {value}")
    return number


def non_negative_int(value: str) -> int:
    try:
        number = int(value)
    except ValueError:
        number = -1
    if number < 0:
        raise argparse.ArgumentTypeError(f"Must be a number of at least 0: {value}")
    return number


def date_from_filename(filename: str) -> Optional[date]:
    """Return the date at the start of the filename, or None if there is no valid one."""
    match = DATE_PATTERN.match(filename)
    if not match:
        return None
    try:
        return datetime.strptime(''.join(match.group(1, 3, 4)), '%Y%m%d').date()
    except ValueError:
        return None


def is_in_day_range(day: Day, from_day: Day, to_day: Day) -> bool:
    """Check a day against an inclusive range, which may span the turn of the year."""
    if from_day <= to_day:
        return from_day <= day <= to_day
    return day >= from_day or day <= to_day


def list_files(folder: str, recursive: bool, output_folder: str) -> List[str]:
    """List files sorted by filename, leaving out hidden subfolders and the output folder."""
    if not recursive:
        paths = [os.path.join(folder, f) for f in os.listdir(folder)]
    else:
        output_path = os.path.realpath(output_folder)
        paths = []
        for root, dirs, files in os.walk(folder):
            dirs[:] = [
                d for d in dirs
                if not d.startswith('.') and os.path.realpath(os.path.join(root, d)) != output_path
            ]
            paths.extend(os.path.join(root, f) for f in files)
    return sorted((p for p in paths if os.path.isfile(p)), key=lambda p: (os.path.basename(p), p))


def copy_image(src_path: str, output_folder: str) -> bool:
    """Copy without overwriting a different file. Returns False if it is already there."""
    filename = os.path.basename(src_path)
    name, ext = os.path.splitext(filename)
    dest_path = os.path.join(output_folder, filename)
    counter = 1
    while os.path.exists(dest_path):
        if filecmp.cmp(src_path, dest_path):
            print(f"Already there: {src_path} -> {dest_path}")
            return False
        dest_path = os.path.join(output_folder, f"{name}_{counter}{ext}")
        counter += 1
    shutil.copy2(src_path, dest_path)
    print(f"Copied: {src_path} -> {dest_path}")
    return True


# Function to gather every nth image from multiple folders, optionally only
# those from certain days of any year, and copy them to an output folder
def distill_images(
    input_folders: List[str],
    n: int,
    offset: Optional[int],
    output_folder: str,
    from_day: Optional[Day] = None,
    to_day: Optional[Day] = None,
    recursive: bool = False,
    dry_run: bool = False,
    verbose: bool = False
) -> None:
    if offset is None:
        offset = 0

    selected: List[str] = []
    undated: List[str] = []
    per_year: Counter = Counter()

    for folder in input_folders:
        if not os.path.isdir(folder):
            print(f"Skipping non-existent folder: {folder}")
            continue

        images = list_files(folder, recursive, output_folder)
        if from_day and to_day:
            matching = []
            for path in images:
                if os.path.splitext(path)[1].lower() not in MEDIA_EXTENSIONS:
                    continue
                taken = date_from_filename(os.path.basename(path))
                if taken is None:
                    undated.append(path)
                elif is_in_day_range((taken.month, taken.day), from_day, to_day):
                    matching.append(path)
            images = matching

        images = images[offset::n]  # Take every nth image
        selected.extend(images)
        if from_day:
            per_year.update(date_from_filename(os.path.basename(p)).year for p in images)

    copied = 0
    if not dry_run:
        os.makedirs(output_folder, exist_ok=True)
        for path in selected:
            copied += copy_image(path, output_folder)

    if undated:
        hint = ":" if verbose else " (use -v to list them)"
        print(f"\n{len(undated)} files ignored, no valid date in filename{hint}")
        if verbose:
            for path in undated:
                print(f"  {path}")

    if per_year:
        print("\nSelected files per year:")
        for year, count in sorted(per_year.items()):
            print(f"  {year}: {count}")

    if dry_run:
        print(f"\nSelected: {len(selected)} (dry run, nothing copied)")
    else:
        print(f"\nSelected: {len(selected)}, copied: {copied}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Select images and videos from given folders (every nth and/or certain days of any year) and copy them to an output folder.")
    parser.add_argument("--input-folders", nargs='+', required=True, help="List of input folders.")
    parser.add_argument("-n", type=positive_int, default=1, help="Take every nth image per input folder, after filtering by day (default: 1, all images).")
    parser.add_argument("-o", type=non_negative_int, required=False, help="Offset: skip this many images per input folder first (default: 0).")
    parser.add_argument("--from-day", type=parse_day, help="First day in D.M. format, any year (e.g. 24.12.). Uses the date in the filename.")
    parser.add_argument("--to-day", type=parse_day, help="Last day (inclusive) in D.M. format. May be in the next year (28.12. to 3.1.).")
    parser.add_argument("--recursive", action=argparse.BooleanOptionalAction, help="Include subfolders (default: only with --from-day/--to-day).")
    parser.add_argument("--dry-run", action="store_true", help="Only show how many files would be selected, copy nothing.")
    parser.add_argument("-v", "--verbose", action="store_true", help="List the files ignored because they have no valid date in the filename.")
    parser.add_argument("--output-folder", required=True, help="Folder where selected images will be copied.")

    args = parser.parse_args()
    if (args.from_day is None) != (args.to_day is None):
        parser.error("--from-day and --to-day must be used together")
    if args.recursive is None:
        args.recursive = args.from_day is not None

    distill_images(
        args.input_folders, args.n, args.o, args.output_folder,
        args.from_day, args.to_day, args.recursive, args.dry_run, args.verbose
    )
