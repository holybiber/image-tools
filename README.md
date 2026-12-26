# Python tools for image collections

Developed using AI (gather_images.py with Claude.ai)

## distill_images.py

Select every nth image from input folders and copy them to an output folder. Intended to get a manageable selection suitable to watch as a family in a reasonable time. Example:

```
cd ~/bilder/wir/
python3 ~/coding/python/image-tools/distill_images.py --input-folders 2016 2017 2018 2019 2020 2021 2022 2023 2024 2025 -n 20 -o 5 --output-folder ~/bildertodo/diverse/2016-2025\ jedes\ 20te\ Offset\ 5/
```

Select images from certain days across all years, e.g. every Christmas:

```
cd ~/bilder/wir/
python3 ~/coding/python/image-tools/distill_images.py --input-folders 20* --from-day 24.12. --to-day 26.12. --output-folder ~/bildertodo/diverse/Weihnachten --dry-run
```

- Works for videos too, e.g. `--input-folders ~/videos`. If a folder contains both, images and videos are selected together.
- The date is taken from the start of the filename only (`20241224_...`, `20241224-WA...`, `2024-12-24 ...`). Files without one are ignored and counted (`-v` to list them).
- The range may span the turn of the year (`--from-day 28.12. --to-day 3.1.`).
- Subfolders are included when filtering by day (`--no-recursive` to turn off). Otherwise use `--recursive`.
- `-n` and `-o` apply per input folder, after filtering by day.
- `--dry-run` only shows what would be selected. Remove it to copy.

Files with the same name but different content get a suffix (`_1`) instead of being overwritten. Identical files are not copied again.

## gather_images.py

Gather images from a specified time span from several input folders (coming in from smartphones with FolderSync via Nextcloud), do some cleanup and put them in a structured way in the desired output folder.
See config.ini for the configuration.

Usage:

```
python3 gather_images.py --from-date 2025-05-01
```