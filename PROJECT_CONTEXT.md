# Project context

Last reviewed: 2026-12-08 (Europe/Warsaw).

## Purpose and scope

This Python command-line tool downloads YouTube subtitles and converts them into
continuous text that the user can upload to an LLM for summarization. It downloads
existing captions, not video/audio, and does not perform speech recognition or
call an LLM. Progress messages, CLI help, and most code comments are in Polish.

The user has been improving the script incrementally, requesting individual fixes
and explanations of their implementation. Keep completed work distinct from
suggested improvements that have not yet been implemented.

## Files

| File | Role |
| --- | --- |
| `get_yt_video_transcription.py` | CLI, subtitle selection/download, SRT parsing, transcript export, batch reporting. |
| `test_get_yt_video_transcription.py` | Standard-library `unittest` regression suite with mocked downloader calls and temporary files. |
| `README.md` | Setup, usage, HTTP 429 explanation, and troubleshooting. |
| `PROJECT_CONTEXT.md` | Current implementation context and remaining work. |

There is no dependency manifest or packaging configuration in the inspected
project files. The user previously reported that Git had not been initialized;
changes before a future initial commit will not have a Git diff baseline.

## Running the project

Use a Python environment with a current `yt-dlp` executable on `PATH`. The script
itself imports only Python standard-library modules. Subtitle conversion may
require the ffmpeg executable when the downloaded format is not already SRT.

```bash
python3 -m pip install --upgrade 'yt-dlp[default]'
python3 get_yt_video_transcription.py 'https://www.youtube.com/watch?v=0Aw_GVpwwZQ'
python3 get_yt_video_transcription.py --file urls.txt --lang pl --output transcripts
```

Input is either one positional URL or `--file` / `-f`, containing one URL per line.
Blank lines and lines starting with `#` are ignored in URL files.

| Option | Current behavior |
| --- | --- |
| `--output`, `-o` | Output directory; defaults to `temp`. Nested directories are created. |
| `--lang` | Requested language code; defaults to `en`. Track selection also considers language-code prefixes such as `en-US`. |
| `--allow-translated-subs` | Allows an automatic translation only when matching uploaded/native captions are unavailable. Disabled by default. |
| `--cookies FILE` | Explicitly forwards a Netscape-format cookie file to yt-dlp. No automatic browser-cookie access. |
| `--no-save` | Returns text through the Python function without saving a transcript. The CLI currently does not emit that text. |
| `--overwrite` | Allows replacement of an existing transcript. Default: preserve it and report a per-video failure. |

## Current processing flow

1. `main(argv=None)` parses arguments and loads URLs. Input-file failures and empty
   URL lists return exit status 1.
2. `process_videos()` processes URLs sequentially, catches
   per-video exceptions, and continues with remaining videos. Missing/empty
   transcript results count as failures. `main()` returns 1 if any video fails,
   otherwise 0. Argument-parser usage errors use argparse's exit behavior.
3. `get_video_transcript()` enters `download_subtitles()` as a context manager.
4. `download_subtitles()` creates a unique `yt-subs-*` directory under the chosen
   output directory. Its lifetime covers metadata extraction, subtitle download,
   conversion, and final text export. It is cleaned up on success or failure.
5. A simulated yt-dlp call returns JSON metadata without downloading subtitles.
   The command ignores external yt-dlp configuration, disables playlist expansion,
   and spaces extraction requests by one second.
6. `select_subtitle_track()` prefers uploaded/manual captions, then native
   automatic captions. It examines automatic caption URLs for the `tlang` query
   parameter, filters translated formats out of a selected native track, and
   returns a language code, source, and translation flag. This filtering mutates
   the selected format list in the metadata dictionary.
7. Selected metadata is written inside the temporary directory. A second yt-dlp
   process uses `--load-info-json` to reuse it instead of extracting the video
   again. Only the selected caption source and language are enabled. Downloads
   wait five seconds for native/manual captions or 65 seconds for a translation.
8. Exactly one SRT must exist in that temporary directory. Zero or multiple files
   raise `TranscriptError`; shared-directory subtitles are never candidates.
9. `srt_to_text()` reads UTF-8 with optional BOM support and calls `parse_srt()`.
10. The subtitle output template includes the video ID; yt-dlp appends the
    selected caption language. The transcript is saved outside the temporary
    directory as `<title> [<video_id>].<selected_language>_transcript.txt`, unless
    saving is disabled. Metadata must include a valid video ID. Exclusive file
    creation preserves an existing destination, including under concurrent runs.
    Replacing a transcript requires `--overwrite` or Python `overwrite=True`.

`_run_yt_dlp()` wraps subprocess execution, reports a missing executable, preserves
yt-dlp error details, and adds guidance when its output indicates HTTP 429.
Failures are printed to stderr; ordinary progress and the batch counts go to
stdout. Downloads use argument lists rather than a shell command string.

## Subtitle parsing and text preservation

`SubtitleCue` is a frozen dataclass with `start_ms`, `end_ms`, and `text` fields.
`parse_srt(content)` returns these objects in file order. It:

- Normalizes a leading BOM and line endings, then splits on blank separator lines.
- Accepts an optional numeric cue index and parses the following timing line.
- Supports comma/dot millisecond separators and optional SRT positioning fields.
- Converts timestamps to integer milliseconds and rejects an end before its start.
- Preserves numeric speech such as `2024` and joins multiline caption text.
- Normalizes whitespace while preserving words and repeated speech.
- Rejects empty input, invalid timing, textless cues, and detectable missing cue
  separators instead of treating malformed subtitle syntax as transcript text.

`srt_to_text()` joins cue text with spaces. It does not currently remove subtitle
markup or deduplicate overlapping captions. Cue timestamps are retained by the
parser but are not exported or returned by the main processing function.

The old implementation removed every numeric-only line and identical adjacent
lines. Those filters were removed because they could delete spoken numbers and
intentional repetition. Any future overlap cleanup should use cue timing and
conservative suffix/prefix matching, with regression coverage for repeated speech.

## Completed reliability changes

- Isolated each download and automatically cleaned up its temporary artifacts.
- Corrected failure reporting, retained downloader diagnostics, rejected empty
  transcripts, and added meaningful process exit statuses.
- Fixed URL-file loading to use its parameter rather than global CLI state.
- Replaced line filtering with structured SRT cue parsing.
- Investigated subtitle-specific HTTP 429 and implemented explicit track selection,
  metadata reuse, pacing, and optional translation/cookie support.

### Transcription naming and CLI cleanup (2026-12-08)

- Renamed `summarize_youtube_video()` to `get_video_transcript()` and
  `run_summarization_for_multiple_videos()` to `process_videos()`.
- Removed unused `api_choice` / `model` parameters, model defaults, and the
  `--api` / `--model` CLI flags. Old Python names have no compatibility aliases.
- Updated the startup banner, function documentation, CLI examples, tests, and
  README to describe transcript downloads accurately.
- Existing transcript CLI commands retain their syntax unless they used the
  removed options. Python integrations must adopt the new names and arguments.

### Filename collision prevention (2026-12-08)

- Added the video ID to the subtitle output template. Transcript names include
  both the video ID and actual selected caption language.
- Rejected missing/invalid video IDs instead of allowing an ambiguous filename.
- Default transcript writes use exclusive creation (`x`) to preserve existing
  files and prevent competing writers from silently replacing each other's output.
- Added `--overwrite` and the keyword-only Python parameter `overwrite=False`.
  Existing destinations cause per-video failures unless replacement is explicit.
- Old files are not migrated. Duplicate runs still perform network requests before
  the final save; there is no transcript cache. Atomic output writes remain open.

## HTTP 429 investigation and evidence

On 2026-11-13, the user supplied:

- Video: `https://www.youtube.com/watch?v=0Aw_GVpwwZQ`
- Error: `Unable to download video subtitles for 'en': HTTP Error 429: Too Many Requests`

A temporary yt-dlp 2026.10.26 installation under `/tmp` was used for a live
comparison, without cookies. The original downloader command reproduced the
reported 429. The updated downloader filtered translated URLs from the available
English track and exported 11,109 characters, approximately 1,970 words.
Test outputs were temporary, not retained project artifacts.

The investigation also found that `youtube:skip=translated_subs` alone did not
reliably exclude every translated automatic caption in the tested release. The
final implementation therefore selects and filters tracks from metadata rather
than relying on that flag or assuming `en` always denotes native captions.

This is historical evidence from one video/network/session, not a guarantee for
all YouTube downloads. Translated-caption delays are a workaround; IP/session
rate limits can still cause 429. The script adds no application-level retry loop.
The temporary diagnostic installation is not a project-managed dependency.

References used during that investigation:

- https://github.com/yt-dlp/yt-dlp/issues/13831
- https://github.com/yt-dlp/yt-dlp/wiki/FAQ#http-error-429-too-many-requests-or-402-payment-required
- https://github.com/yt-dlp/yt-dlp#usage-and-options

## Verification

```bash
python3 -B -m unittest -v test_get_yt_video_transcription
```

Current suite: 40 tests, all passing on 2026-12-08. Coverage includes stale files,
overlapping download contexts, cleanup after failures, transcript persistence,
missing executables, downloader error details, mixed batches, CLI exit statuses,
input/output failures, caption selection, translation opt-in, metadata reuse,
pacing, cookie forwarding, malformed metadata, SRT parsing edge cases, video ID
and selected-language filenames, existing-file protection, explicit overwriting,
no-save behavior, and simultaneous writers.

The automated suite is offline. The live test described above was performed on
2026-11-13 and was not repeated when preparing this document.

## Remaining work and known limitations

The following are proposals or open issues, not completed features:

- Conservative deduplication of temporally overlapping captions. Intentional
  repeated speech must remain intact.
- Write transcripts atomically to avoid partially written output on interruption.
- Return the saved transcript path. The current result contains `transcript` and
  `srt_file`; the latter points to a file deleted when the context closes.
- Make `--no-save` useful at the CLI by emitting the transcript, with progress
  separated from machine-readable output.
- Optional metadata headers, timestamped exports, long-transcript chunking, and
  a keep-subtitles option for verification.
- Configurable timeouts, pacing, and bounded recovery for appropriate transient
  failures. Subprocess calls currently have no explicit timeout.
- Better diagnostics for successful yt-dlp calls that emit warnings; captured
  warnings are not normally shown when the command succeeds.
- Validate/document language-code input more explicitly. Track selection uses
  exact/prefix matching, not the full language-regex syntax accepted by yt-dlp.
- Formal dependency/setup configuration. Keep yt-dlp and its evolving runtime
  requirements separate from the script's standard-library imports.

The inspected Python source uses CRLF line endings. Preserve unrelated formatting
when making focused changes. No sub-agent workflow or external publishing is
needed for the current local project.
