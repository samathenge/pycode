# Brief 14: audio and video, two link fixes

## Audio and video
New `pycode/media.py` (details, frames, audio extraction) and `pycode/transcribe.py` (upload). `read_file` has a new
`time` argument. The system prompt is unchanged; only the `read_file` tool description grew. No new dependency, no
bundled skill, no version bump.

Untrusted files:
- The demuxer is chosen from the file's first bytes; anything else (playlists, ffconcat, XML) never reaches ffmpeg.
- ffmpeg also gets `-f` and `-format_whitelist` for that one demuxer, `-protocol_whitelist file`, mp4/mov external
  references off, and `file:<absolute path>` as input, in an argument list.
- `ffmpeg`/`ffprobe` come from `PATH` only, never the project or current folder.
- Each run has a time limit (process tree killed), a size cap and a temporary folder that is removed.
- Metadata tags (titles and so on) are not shown, and are stripped from uploaded audio.

Judgement calls:
- Uploading needs a "yes" or a `transcribe` allow rule from this session or the user config. `auto` mode, project
  settings and commands' or skills' `allowed-tools` don't count.
- Nothing is uploaded in plan mode.
- The "yes" covers one destination until `/clear` or `/resume`.
- "Deny rules apply" covers the upload. As before, `@file` still shows a file you name yourself even if `read_file`
  is denied for it (details and frames), but nothing is uploaded.
- Transcription sends only extracted audio (16 kHz mono FLAC), never the original file, so it needs ffmpeg and ffprobe.
- Parts are cut every 10 minutes, so a word on a boundary can be split. One call covers at most 2 hours and about
  14,000 characters of transcript, then says where to continue.
- A transcript is not cached: reading the same range again uploads it again.
- Transcript text, like other tool output, is saved in chats. Frames and audio are not.

## Links
- `/undo` skips a file that is now a link, or whose folder is, and names the backup. Other files of the turn are
  restored. The skipped turn is not kept for another `/undo`.
- `delete_file` on a symlink or junction removes the link with `unlink`/`rmdir`, **not** the Recycle Bin / Trash, so
  that no library can follow it to the target. The result names the target. Cloud-only (OneDrive) files are not links
  and still go to the bin.

## Tested
- Ubuntu, Python 3.12: 3134 passed, 12 skipped with ffmpeg 6.1.1; 3132 passed, 14 skipped without it.
- Python 3.10 and 3.15 (beta 4): 3065 passed, 12 skipped; `test_packaging.py` was not collected there.

## Not tested
- Windows, including junctions, `taskkill` and ffmpeg with drive-letter paths. CI should cover the first two.
- Python 3.11, 3.13 and 3.14.
- A real transcription provider (a local fake server stood in) and a real vision model looking at the frames.
- ffmpeg versions other than 6.1.1.
