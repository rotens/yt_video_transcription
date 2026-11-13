# YouTube transcript downloader

Download subtitles and export continuous text:

```bash
python3 get_yt_video_transcription.py 'https://www.youtube.com/watch?v=0Aw_GVpwwZQ'
python3 get_yt_video_transcription.py --file urls.txt --lang pl --output transcripts
```

Install a current yt-dlp in your Python environment (use a virtual environment if
needed), with its executable on PATH:

```bash
python3 -m pip install --upgrade 'yt-dlp[default]'
```

Subtitle conversion may also require the ffmpeg executable. The script does not
download video or audio.

## Subtitle selection and HTTP 429

The downloader extracts metadata once, selects one caption track, then reuses
that metadata to download it. Selection prefers uploaded captions in the requested
language, then original automatic captions, including regional language variants.
It checks caption URLs for YouTube's `tlang` translation parameter: the language
code `en` alone does not guarantee an original English track. Translated formats
mixed into a native track's format list are excluded before downloading.

Automatic translations are disabled by default. A video with no matching native
or uploaded captions reports an error instead of silently selecting a translation.
To allow a translated fallback:

```bash
python3 get_yt_video_transcription.py 'VIDEO_URL' --lang pl --allow-translated-subs
```

Requests during extraction are spaced by one second. Subtitle downloads wait five
seconds for native/uploaded captions, or 65 seconds when a translation is selected.
The translated-caption delay is a documented yt-dlp workaround, not a guarantee:
YouTube can also impose IP/session rate limits. The script preserves error details
and adds guidance for HTTP 429; it does not repeatedly retry a rejected download.

If needed, explicitly provide your own Netscape-format cookie file:

```bash
python3 get_yt_video_transcription.py 'VIDEO_URL' --cookies /path/to/cookies.txt
```

The script does not read browser cookies automatically. It ignores external
yt-dlp configuration files for predictable selection and pacing; pass cookies
through the script's option rather than relying on a global yt-dlp configuration.
Video links containing playlist parameters process only that video.

If original captions still return HTTP 429, pause downloads and retry later.
Update yt-dlp before investigating further. Cookie authentication may help some
session-related blocks, but cannot guarantee removal of an IP-wide limit.

References:

- [yt-dlp subtitle 429 investigation and workarounds](https://github.com/yt-dlp/yt-dlp/issues/13831)
- [yt-dlp HTTP 429 FAQ](https://github.com/yt-dlp/yt-dlp/wiki/FAQ#http-error-429-too-many-requests-or-402-payment-required)
- [yt-dlp options](https://github.com/yt-dlp/yt-dlp#usage-and-options)

## Verification

```bash
python3 -B -m unittest -v test_get_yt_video_transcription
```

These are offline regression tests. A live comparison on the example URL with
yt-dlp 2026.10.26 reproduced HTTP 429 using the old command and successfully
exported the transcript using explicit native-track selection, without cookies.
YouTube behavior can vary by network and session.
