# Python tools for image collections

Developed using AI (gather_images.py with Claude.ai)

## mirror_images.py

Maintain a reduced-resolution mirror of selected photo folders for smartphone sync. Creates missing images with ImageMagick (`convert -quality 85 -resize "1200x1200>"`), updates them when the source file is newer, and deletes orphans in the target when the source file is gone (`--no-delete` to keep them).

Images in the target are overwritten and deleted, so never use a folder with originals (e.g. a backup) as the target. Source and target must not overlap.

Requires a `[mirror_images]` section in `config.ini` (see `config.ini.example`).

Usage:

```
cp config.ini.example config.ini   # if needed; then edit [mirror_images]
python3 mirror_images.py
python3 mirror_images.py --dry-run
python3 mirror_images.py --target ~/daten/media_klein --no-delete
```

## mirror_videos.py

Counterpart of mirror_images.py for videos: converts them with ffmpeg to 720p (shorter side, smaller videos are not enlarged), x265 CRF 32 with AAC audio, always as `.mp4`. If the result is not smaller than an original `.mp4` in H.264 or H.265, the original is copied instead.

Both scripts can use the same target, so that images and videos of a year are next to each other. Each only overwrites and deletes its own file types there. As with images, never use a folder with originals as the target.

Recording date, location and file time are kept. The newest folders are converted first. The first run takes many hours: stop it with Ctrl+C at any time, the next run continues. Changing the quality settings in the script does not affect videos that are already converted; delete them in the target to convert them again.

Requires ffmpeg and ffprobe, and a `[mirror_videos]` section in `config.ini` (see `config.ini.example`).

```
python3 mirror_videos.py --dry-run
python3 mirror_videos.py --limit 20
python3 mirror_videos.py
```

## shrink_videos.py

Report how big each video's bitrate is, and re-encode the ones that are still heavy. Phone footage here is usually 15–20 Mbit/s at 1080p. `ffmpeg -i in.mp4 -c:a copy out.mp4` is x264 CRF 23 and only about halves that; CRF 28 (the default) is about half again. A 15-second 1080p phone clip went from 38 MB to 19 MB at CRF 23 and to 9 MB at CRF 28.

The bitrate used for the decision is file size divided by duration, so it reflects the real file and not a nominal encoder setting. The limit is `max_mbps` at 1920×1080 and scales with pixel count. The `encoder` column shows whether ffmpeg has touched the file (`libx264`) or it is still a camera original (`-` or `hevc`).

Videos below 1080p (shorter side, so portrait videos count the same) are skipped: they are mostly old recordings or already compressed WhatsApp videos, with little to gain. Change this with `min_height`, 0 includes all resolutions. `--all` lists them as `lowres`.

`max_height` scales larger videos down, also measured by the shorter side: with 1080, 3840×2160 becomes 1920×1080 and 2160×3840 becomes 1080×1920. The default 0 keeps the resolution.

Without `--encode` nothing is written. With `--encode`, ffmpeg re-encodes in place (audio copied), writes a `shrink_videos` comment, and replaces the original only when the new file is at least 5% smaller, its duration differs by at most 0.5 seconds and ffmpeg reports no errors in either file. Recording date, location and other metadata are kept. A second run skips files already encoded with the same CRF, codec and max height.

With `--backup DIR` (or `backup` in `config.ini`) the replaced originals are kept in that folder, with their full path. Without it they are overwritten. Disk space is only freed once you delete the backups. If a source folder is synced, the smaller files are synced as well.

Requires ffmpeg and ffprobe, and a `[shrink_videos]` section in `config.ini` (see `config.ini.example`) unless `--source` is given.

```
python3 shrink_videos.py
python3 shrink_videos.py --source ~/bildertodo/neu --all
python3 shrink_videos.py --encode --limit 3
python3 shrink_videos.py --encode --backup ~/videos_originale
python3 shrink_videos.py --encode --crf 30
```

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
python3 gather_images.py --from-date 2025-05-01 --dry-run
python3 gather_images.py --from-date 2025-05-01
```

- `--dry-run` only shows the final report (warnings, statistics, source folders) without copying anything.
- `--verbose` additionally lists every copied file and every duplicate, also with `--dry-run`.
- The report ends with the number of copied files and the newest file per source folder. `CHECK` means the folder has no file newer than the date range, so the phone may not have finished syncing. Files arriving later would be missed by the next run. Setting `--to-date` about a week back makes this check more meaningful. `ok` is no proof that every single file has arrived.
- The date is taken from the filename only (`20250501_...`, also with `IMG_`, `IMG-`, `VID_`, `VID-` or `null-` in front). Files without one are never copied and are listed at the end of every run.
- If videos were copied, the run ends with the `shrink_videos.py` command that re-encodes the copies. The originals in the source folders are not changed.

## cleanup.py

Free space on the smartphones after sorting: move everything up to a given day from the synced folders to a new folder below `target`, e.g. `~/bildertodo/cleanup/2026-12-26/`. As the source folders are synced, the files disappear from the phones as well.

Only use a date up to which all images have been gathered and sorted. The script does not check whether an image is in the collection.

```
python3 cleanup.py --to-date 2026-06-26 --dry-run
python3 cleanup.py --to-date 2026-06-26
```

- Shows a summary and asks before moving. `--dry-run` lists the files and stops there.
- `--to-date` is included and must be at least `min_age_months` ago.
- The date is taken from the filename only, as in gather_images.py. Files without one stay where they are and are listed.
- Every folder used by gather_images.py must be either in `[cleanup_folders]` or in `[cleanup_keep]`. The script stops if one is missing, unknown or in both lists.
- To undo, move the files back. To free the space on the computer, delete the folder of the run when nothing is missing.
