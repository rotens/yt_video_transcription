import contextlib
import io
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import get_yt_video_transcription as script


class DownloadIsolationTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.output = Path(self.directory.name)
        output = contextlib.redirect_stdout(io.StringIO())
        output.__enter__()
        self.addCleanup(output.__exit__, None, None, None)
        self.stderr = io.StringIO()
        errors = contextlib.redirect_stderr(self.stderr)
        errors.__enter__()
        self.addCleanup(errors.__exit__, None, None, None)

    @staticmethod
    def metadata_result(command, **kwargs):
        info = {"id": "test", "title": "current", "automatic_captions": {
            "en": [{"url": "https://www.youtube.com/api/timedtext?lang=en", "ext": "srt"}]
        }}
        return subprocess.CompletedProcess(command, 0, stdout=json.dumps(info))

    @staticmethod
    def write_subtitle(command, **kwargs):
        if '--dump-single-json' in command:
            return DownloadIsolationTests.metadata_result(command)
        template = command[command.index('-o') + 1]
        destination = Path(template.replace('%(title)s', 'current').replace('%(ext)s', 'en.srt'))
        destination.write_text('1\n00:00:00,000 --> 00:00:01,000\nCurrent video\n', encoding='utf-8')
        return subprocess.CompletedProcess(command, 0)

    def test_stale_subtitle_is_not_selected_or_deleted(self):
        stale = self.output / 'old.en.srt'
        stale.write_text('Old video', encoding='utf-8')
        with patch.object(script.subprocess, 'run', side_effect=self.metadata_result):
            with self.assertRaises(script.TranscriptError):
                with script.download_subtitles('video', self.output):
                    self.fail('Download should have failed')
        self.assertEqual(stale.read_text(), 'Old video')
        self.assertEqual(list(self.output.iterdir()), [stale])

    def test_overlapping_downloads_have_separate_directories(self):
        with patch.object(script.subprocess, 'run', side_effect=self.write_subtitle):
            with script.download_subtitles('first', self.output) as first:
                with script.download_subtitles('second', self.output) as second:
                    self.assertNotEqual(Path(first).parent, Path(second).parent)
                    self.assertTrue(Path(first).exists())
                    self.assertTrue(Path(second).exists())
                self.assertFalse(Path(second).exists())
                self.assertTrue(Path(first).exists())
        self.assertEqual(list(self.output.iterdir()), [])

    def test_transcript_saved_outside_temporary_directory(self):
        with patch.object(script.subprocess, 'run', side_effect=self.write_subtitle):
            result = script.summarize_youtube_video('video', output_dir=self.output)
        self.assertEqual(result['transcript'], 'Current video')
        transcript = self.output / 'current.en_transcript.txt'
        self.assertEqual(transcript.read_text(), 'Current video')
        self.assertEqual(list(self.output.iterdir()), [transcript])

    def test_conversion_failure_cleans_up_download(self):
        with patch.object(script.subprocess, 'run', side_effect=self.write_subtitle):
            with patch.object(script, 'srt_to_text', side_effect=ValueError('invalid captions')):
                with self.assertRaisesRegex(ValueError, 'invalid captions'):
                    script.summarize_youtube_video('video', output_dir=self.output)
        self.assertEqual(list(self.output.iterdir()), [])

    def test_failed_download_cleans_up_partial_files(self):
        def fail(command, **kwargs):
            if '--dump-single-json' in command:
                return self.metadata_result(command)
            self.write_subtitle(command)
            raise subprocess.CalledProcessError(1, command)

        with patch.object(script.subprocess, 'run', side_effect=fail):
            with self.assertRaises(script.TranscriptError):
                with script.download_subtitles('video', self.output):
                    self.fail('Download should have failed')
        self.assertEqual(list(self.output.iterdir()), [])

    def test_multiple_subtitles_are_rejected(self):
        def multiple(command, **kwargs):
            if '--dump-single-json' in command:
                return self.metadata_result(command)
            self.write_subtitle(command)
            template = command[command.index('-o') + 1]
            (Path(template).parent / 'other.en.srt').write_text('Other video')

        with patch.object(script.subprocess, 'run', side_effect=multiple):
            with self.assertRaises(script.TranscriptError):
                with script.download_subtitles('video', self.output):
                    self.fail('Download should have failed')
        self.assertEqual(list(self.output.iterdir()), [])


    def test_downloader_error_details_are_preserved(self):
        error = subprocess.CalledProcessError(1, ['yt-dlp'], stderr='Video unavailable')
        with patch.object(script.subprocess, 'run', side_effect=error):
            with self.assertRaisesRegex(script.TranscriptError, 'kodem 1: Video unavailable'):
                with script.download_subtitles('video', self.output):
                    self.fail('Download should have failed')
        self.assertEqual(list(self.output.iterdir()), [])

    def test_missing_downloader_has_actionable_message(self):
        with patch.object(script.subprocess, 'run', side_effect=FileNotFoundError()):
            with self.assertRaisesRegex(script.TranscriptError, 'yt-dlp.*PATH'):
                with script.download_subtitles('video', self.output):
                    self.fail('Download should have failed')
        self.assertEqual(list(self.output.iterdir()), [])

    def test_empty_transcript_is_not_saved(self):
        with patch.object(script.subprocess, 'run', side_effect=self.write_subtitle):
            with patch.object(script, 'srt_to_text', return_value='  '):
                with self.assertRaisesRegex(script.TranscriptError, 'pusta'):
                    script.summarize_youtube_video('video', output_dir=self.output)
        self.assertEqual(list(self.output.iterdir()), [])

    def test_mixed_batch_continues_and_cli_returns_failure(self):
        urls = self.output / 'urls.txt'
        urls.write_text('bad\ngood\n', encoding='utf-8')
        with patch.object(script, 'summarize_youtube_video', side_effect=[
            script.TranscriptError('Video unavailable'), {'transcript': 'Good transcript'}
        ]) as process:
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                status = script.main(['--file', str(urls)])
        self.assertEqual(status, 1)
        self.assertEqual(process.call_count, 2)
        self.assertIn('Sukces: 1', stdout.getvalue())
        self.assertIn('Błędy: 1', stdout.getvalue())
        self.assertIn('bad: Video unavailable', self.stderr.getvalue())

    def test_none_result_is_failure(self):
        with patch.object(script, 'summarize_youtube_video', return_value=None):
            self.assertEqual(script.main(['video']), 1)
        self.assertIn('nie zwróciło transkrypcji', self.stderr.getvalue())

    def test_successful_cli_returns_zero(self):
        with patch.object(script.subprocess, 'run', side_effect=self.write_subtitle):
            self.assertEqual(script.main(['video', '-o', str(self.output)]), 0)
        self.assertEqual(self.stderr.getvalue(), '')

    def test_missing_input_file_returns_failure(self):
        missing = self.output / 'missing.txt'
        self.assertEqual(script.main(['--file', str(missing)]), 1)
        self.assertIn(str(missing), self.stderr.getvalue())

    def test_empty_input_file_returns_failure(self):
        empty = self.output / 'urls.txt'
        empty.write_text('# No URLs\n')
        self.assertEqual(script.main(['--file', str(empty)]), 1)
        self.assertIn('Nie podano żadnych URL-i', self.stderr.getvalue())

    def test_save_failure_is_reported_and_temporary_files_are_cleaned(self):
        destination = self.output / 'current.en_transcript.txt'
        destination.mkdir()
        with patch.object(script.subprocess, 'run', side_effect=self.write_subtitle):
            self.assertEqual(script.main(['video', '-o', str(self.output)]), 1)
        self.assertIn('current.en_transcript.txt', self.stderr.getvalue())
        self.assertEqual(list(self.output.iterdir()), [destination])


    def test_original_track_selected_instead_of_translated_en(self):
        info = {"automatic_captions": {
            "en": [{"url": "https://example.test/sub?lang=fr&tlang=en"}],
            "en-orig": [{"url": "https://example.test/sub?lang=en"}],
        }}
        self.assertEqual(script.select_subtitle_track(info, 'en'), ('en-orig', 'automatic', False))

    def test_manual_captions_preferred_over_automatic(self):
        info = {"subtitles": {"en": [{"url": "https://example.test/manual"}]},
                "automatic_captions": {"en-orig": [{"url": "https://example.test/sub?lang=en"}]}}
        self.assertEqual(script.select_subtitle_track(info, 'en'), ('en', 'manual', False))

    def test_translation_requires_explicit_opt_in(self):
        info = {"automatic_captions": {"en": [{"url": "https://example.test/sub?lang=fr&tlang=en"}]}}
        with self.assertRaisesRegex(script.TranscriptError, '--allow-translated-subs'):
            script.select_subtitle_track(info, 'en')
        self.assertEqual(script.select_subtitle_track(info, 'en', True), ('en', 'automatic', True))

    def test_regional_and_non_english_native_captions(self):
        for lang, code in [('en', 'en-US-orig'), ('pl', 'pl-orig')]:
            with self.subTest(lang=lang):
                info = {"automatic_captions": {code: [{"url": f"https://example.test/sub?lang={lang}"}]}}
                self.assertEqual(script.select_subtitle_track(info, lang), (code, 'automatic', False))

    def test_mixed_sources_under_same_code_are_filtered(self):
        info = {"automatic_captions": {"en": [
            {"url": "https://example.test/sub?lang=fr&tlang=en"},
            {"url": "https://example.test/sub?lang=en"},
        ]}}
        self.assertEqual(script.select_subtitle_track(info, 'en'), ('en', 'automatic', False))
        self.assertEqual(len(info['automatic_captions']['en']), 1)
        self.assertNotIn('tlang', info['automatic_captions']['en'][0]['url'])

    def test_live_command_reuses_metadata_and_paces_native_download(self):
        with patch.object(script.subprocess, 'run', side_effect=self.write_subtitle) as run:
            script.summarize_youtube_video('video', output_dir=self.output)
        self.assertEqual(run.call_count, 2)
        extract = run.call_args_list[0].args[0]
        download = run.call_args_list[1].args[0]
        self.assertIn('--simulate', extract)
        self.assertIn('--dump-single-json', extract)
        self.assertIn('--load-info-json', download)
        self.assertNotIn('video', download)
        self.assertIn('--no-write-subs', download)
        self.assertEqual(download[download.index('--sleep-subtitles') + 1], '5')
        for command in [extract, download]:
            self.assertIn('--ignore-config', command)
            self.assertIn('--no-playlist', command)
            self.assertEqual(command[command.index('--sleep-requests') + 1], '1')

    def test_translation_cli_uses_long_delay_and_explicit_cookies(self):
        info = {"automatic_captions": {"en": [{"url": "https://example.test/sub?lang=fr&tlang=en"}]}}
        def run(command, **kwargs):
            if '--dump-single-json' in command:
                return subprocess.CompletedProcess(command, 0, stdout=json.dumps(info))
            return self.write_subtitle(command)
        with patch.object(script.subprocess, 'run', side_effect=run) as process:
            status = script.main(['video', '-o', str(self.output), '--allow-translated-subs',
                                  '--cookies', 'my cookies.txt'])
        self.assertEqual(status, 0)
        download = process.call_args_list[1].args[0]
        self.assertEqual(download[download.index('--sleep-subtitles') + 1], '65')
        for call in process.call_args_list:
            command = call.args[0]
            self.assertEqual(command[command.index('--cookies') + 1], 'my cookies.txt')

    def test_429_has_actionable_diagnostic_and_failure_status(self):
        error = subprocess.CalledProcessError(1, ['yt-dlp'], stderr=
            "ERROR: Unable to download video subtitles for 'en': HTTP Error 429: Too Many Requests")
        with patch.object(script.subprocess, 'run', side_effect=error):
            self.assertEqual(script.main(['video', '-o', str(self.output)]), 1)
        self.assertIn('HTTP Error 429', self.stderr.getvalue())
        self.assertIn('IP/sesji', self.stderr.getvalue())
        self.assertEqual(list(self.output.iterdir()), [])

    def test_invalid_metadata_is_reported_and_cleaned_up(self):
        result = subprocess.CompletedProcess(['yt-dlp'], 0, stdout='not JSON')
        with patch.object(script.subprocess, 'run', return_value=result):
            with self.assertRaisesRegex(script.TranscriptError, 'JSON'):
                with script.download_subtitles('video', self.output):
                    self.fail('Expected invalid metadata failure')
        self.assertEqual(list(self.output.iterdir()), [])


class SubtitleParsingTests(unittest.TestCase):
    def convert(self, content):
        with TemporaryDirectory() as directory:
            subtitle = Path(directory) / 'captions.srt'
            subtitle.write_bytes(content.encode('utf-8'))
            with contextlib.redirect_stdout(io.StringIO()):
                return script.srt_to_text(subtitle)

    def test_spoken_numbers_are_preserved(self):
        content = (
            '1\n00:00:01,000 --> 00:00:03,000\nThe year was\n\n'
            '2\n00:00:03,000 --> 00:00:05,000\n2024\n'
        )
        self.assertEqual(self.convert(content), 'The year was 2024')

    def test_multiline_captions_and_numeric_text(self):
        content = '17\n00:00:01,000 --> 00:00:03,000\nThere were\n42\npeople.\n'
        self.assertEqual(self.convert(content), 'There were 42 people.')

    def test_timestamps_are_kept_as_milliseconds(self):
        cue = script.parse_srt('1\n01:02:03,456 --> 01:02:05,789\nHello')[0]
        self.assertEqual(cue.start_ms, 3723456)
        self.assertEqual(cue.end_ms, 3725789)
        self.assertEqual(cue.text, 'Hello')

    def test_bom_crlf_and_whitespace_separators(self):
        content = (
            '\ufeff1\r\n00:00:01,000 --> 00:00:02,000\r\nZażółć gęślą\r\n'
            ' \t\r\n\r\n2\r\n00:00:03,000 --> 00:00:04,000\r\njaźń\r\n'
        )
        self.assertEqual(self.convert(content), 'Zażółć gęślą jaźń')

    def test_missing_indices_and_dot_timestamps_are_supported(self):
        content = '00:00:01.000 --> 00:00:02.000\n2024'
        self.assertEqual(self.convert(content), '2024')

    def test_srt_positioning_is_not_included_in_text(self):
        content = '1\n00:00:01,000 --> 00:00:02,000 X1:10 X2:20 Y1:30 Y2:40\nHello'
        self.assertEqual(self.convert(content), 'Hello')

    def test_repeated_speech_is_preserved(self):
        content = (
            '1\n00:00:01,000 --> 00:00:02,000\nGo\nGo\n\n'
            '2\n00:00:03,000 --> 00:00:04,000\nGo'
        )
        self.assertEqual(self.convert(content), 'Go Go Go')

    def test_overlapping_cues_are_preserved_for_future_deduplication(self):
        content = (
            '1\n00:00:01,000 --> 00:00:03,000\nwe are testing\n\n'
            '2\n00:00:02,000 --> 00:00:04,000\nare testing captions'
        )
        cues = script.parse_srt(content)
        self.assertLess(cues[1].start_ms, cues[0].end_ms)
        self.assertEqual(self.convert(content), 'we are testing are testing captions')

    def test_invalid_input_raises_instead_of_becoming_transcript_text(self):
        for content in [
            '', '   ', 'not subtitles', '1',
            '1\n00:00:01,000 --> bad timestamp\nHello',
            '1\n00:60:01,000 --> 00:60:02,000\nHello',
            '1\n00:00:02,000 --> 00:00:01,000\nHello',
            '1\n00:00:01,000 --> 00:00:02,000',
            '1\n00:00:01,000 --> 00:00:02,000\nHello\n2\n00:00:03,000 --> 00:00:04,000\nWorld',
            '1\n00:00:01,000 --> 00:00:02,000\nHello\n\n2\nbad timestamp\nWorld',
        ]:
            with self.subTest(content=content):
                with self.assertRaises(script.TranscriptError):
                    self.convert(content)


if __name__ == '__main__':
    unittest.main()
