import subprocess
import re
from contextlib import contextmanager
from dataclasses import dataclass
from tempfile import TemporaryDirectory
from pathlib import Path
import argparse
import sys
import json
from urllib.parse import parse_qs, urlsplit


class TranscriptError(RuntimeError):
    """Nie udało się pobrać lub przygotować transkrypcji."""


def _run_yt_dlp(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, check=True)
    except FileNotFoundError as e:
        raise TranscriptError(
            "Nie znaleziono programu yt-dlp. Zainstaluj go i sprawdź PATH."
        ) from e
    except subprocess.CalledProcessError as e:
        details = (e.stderr or e.stdout or "Brak szczegółów błędu.").strip()
        hint = ""
        if re.search(r"HTTP(?: Error)?\s+429\b|Too Many Requests", details, re.IGNORECASE):
            hint = (
                "\nYouTube odrzucił żądanie (HTTP 429). Może to dotyczyć "
                "auto-tłumaczeń albo limitu IP/sesji. Zaktualizuj yt-dlp. "
                "Jeśli błąd pozostaje dla oryginalnych napisów, przerwij "
                "pobieranie i spróbuj później; opcjonalnie przekaż własny "
                "plik cookies przez --cookies."
            )
        raise TranscriptError(
            f"yt-dlp zakończył się kodem {e.returncode}: {details}{hint}"
        ) from e


def select_subtitle_track(info, lang, allow_translated_subs=False):
    """Wybiera jeden konkretny język i źródło, bez pobierania tłumaczeń w tle."""
    manual = info.get("subtitles") or {}
    automatic = info.get("automatic_captions") or {}
    # Dokładny język, następnie warianty regionalne (np. en-US).
    def matching_codes(tracks):
        return sorted(
            (code for code, formats in tracks.items() if formats and
             (code == lang or code.startswith(f"{lang}-"))),
            key=lambda code: (code != lang, not code.endswith("-orig"), code)
        )

    for code in matching_codes(manual):
        return code, "manual", False

    for code in matching_codes(automatic):
        formats = automatic[code]
        # Sam kod en nie dowodzi, że napisy są oryginalne. Sprawdź też URL.
        native = [fmt for fmt in formats if fmt.get("url") and
                  not parse_qs(urlsplit(fmt["url"]).query).get("tlang")]
        if native:
            # Niektóre wersje yt-dlp łączą kilka źródeł pod jednym kodem.
            # Usuń tłumaczenia z wybranego zestawu formatów przed zapisem JSON.
            automatic[code] = native
            return code, "automatic", False

    if allow_translated_subs:
        for code in matching_codes(automatic):
            return code, "automatic", True

    raise TranscriptError(
        f"Brak oryginalnych lub ręcznych napisów dla języka: {lang}. "
        "Aby dopuścić auto-tłumaczenia, użyj --allow-translated-subs."
        if not allow_translated_subs else
        f"Nie znaleziono napisów dla języka: {lang}."
    )


@contextmanager
def download_subtitles(video_url, output_dir="temp", lang="en", *,
                       allow_translated_subs=False, cookies=None):
    """Udostępnia napisy w osobnym katalogu, usuwanym po wyjściu z kontekstu.

    Użycie: with download_subtitles(url, output_dir, lang) as srt_file.
    Zwrócona ścieżka jest dostępna tylko wewnątrz bloku with.
    """
    print(f"Pobieranie napisów z: {video_url}")
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    base_cmd = ["yt-dlp", "--ignore-config", "--no-playlist", "--sleep-requests", "1"]
    if cookies:
        base_cmd.extend(["--cookies", str(cookies)])

    with TemporaryDirectory(prefix="yt-subs-", dir=output_path) as download_dir:
        # Jedna ekstrakcja metadanych; --simulate nie pobiera plików napisów.
        result = _run_yt_dlp(base_cmd + [
            "--skip-download", "--simulate", "--dump-single-json",
            "--write-subs", "--write-auto-subs", "--sub-langs", lang,
            "--", video_url,
        ])
        try:
            info = json.loads(result.stdout)
            if not isinstance(info, dict) or info.get("_type", "video") != "video":
                raise ValueError("Oczekiwano metadanych jednego filmu")
        except (ValueError, TypeError) as e:
            raise TranscriptError(f"Nieprawidłowe metadane JSON z yt-dlp: {e}") from e
        selected_lang, source, translated = select_subtitle_track(info, lang, allow_translated_subs)
        metadata_path = Path(download_dir) / "metadata.json"
        metadata_path.write_text(json.dumps(info, ensure_ascii=False), encoding="utf-8")
        delay = 65 if translated else 5
        print(f"Wybrane napisy: {selected_lang} ({source}); przerwa: {delay} s.")
        # Użyj tej samej ekstrakcji i tylko wybranego źródła napisów.
        _run_yt_dlp(base_cmd + [
            "--load-info-json", str(metadata_path), "--skip-download",
            "--write-subs" if source == "manual" else "--no-write-subs",
            "--write-auto-subs" if source == "automatic" else "--no-write-auto-subs",
            "--sub-langs", re.escape(selected_lang),
            "--sleep-subtitles", str(delay),
            "--sub-format", "srt/best", "--convert-subs", "srt",
            "-o", str(Path(download_dir) / "%(title)s.%(ext)s"),
        ])

        srt_files = list(Path(download_dir).glob("*.srt"))
        if not srt_files:
            raise TranscriptError(f"Nie znaleziono napisów SRT dla języka: {selected_lang}.")
        if len(srt_files) != 1:
            raise TranscriptError(
                f"Oczekiwano jednego pliku SRT, znaleziono: {len(srt_files)}."
            )
        print("Napisy pobrane!")
        yield str(srt_files[0])


@dataclass(frozen=True)
class SubtitleCue:
    start_ms: int
    end_ms: int
    text: str


# Akceptuj także kropkę jako separator milisekund i opcjonalne pozycjonowanie SRT.
_TIMESTAMP = r"([0-9]{2,}):([0-5][0-9]):([0-5][0-9])[,.]([0-9]{3})"
_TIMING_LINE = re.compile(
    rf"{_TIMESTAMP}\s*-->\s*{_TIMESTAMP}"
    r"(?:\s+X1:[0-9]+\s+X2:[0-9]+\s+Y1:[0-9]+\s+Y2:[0-9]+)?"
)


def parse_srt(content):
    """Parsuje bloki SRT; zachowuje czas oraz całą treść każdego napisu.

    Błędne bloki są zgłaszane zamiast trafiać do transkrypcji jako tekst.
    Numer bloku jest opcjonalny; liczby w jego treści pozostają bez zmian.
    """
    content = content.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not content:
        raise TranscriptError("Plik SRT jest pusty.")

    cues = []
    for block_number, block in enumerate(re.split(r"\n(?:[ \t]*\n)+", content), 1):
        lines = [line.strip() for line in block.splitlines()]
        # Numerem napisu jest wyłącznie pierwsza linia przed czasem.
        timing_index = 1 if re.fullmatch(r"[0-9]+", lines[0]) else 0
        timing = _TIMING_LINE.fullmatch(lines[timing_index]) if timing_index < len(lines) else None
        if timing is None:
            raise TranscriptError(f"Nieprawidłowy czas w bloku SRT {block_number}.")

        values = [int(value) for value in timing.groups()]
        start_ms = ((values[0] * 60 + values[1]) * 60 + values[2]) * 1000 + values[3]
        end_ms = ((values[4] * 60 + values[5]) * 60 + values[6]) * 1000 + values[7]
        if end_ms < start_ms:
            raise TranscriptError(f"Koniec napisu poprzedza początek w bloku SRT {block_number}.")

        text_lines = lines[timing_index + 1:]
        if any(_TIMING_LINE.fullmatch(line) for line in text_lines):
            raise TranscriptError(f"Brak pustej linii między blokami SRT przy bloku {block_number}.")
        text = " ".join(" ".join(text_lines).split())
        if not text:
            raise TranscriptError(f"Brak tekstu w bloku SRT {block_number}.")
        cues.append(SubtitleCue(start_ms=start_ms, end_ms=end_ms, text=text))

    return cues


def srt_to_text(srt_file):
    """Łączy tekst bloków SRT, zachowując liczby i powtórzenia wypowiedzi."""
    print(f"Konwersja napisów z: {srt_file}")
    with open(srt_file, 'r', encoding='utf-8-sig') as f:
        cues = parse_srt(f.read())

    final_text = ' '.join(cue.text for cue in cues)
    print(f"Tekst przekonwertowany: {len(final_text)} znaków, ~{len(final_text.split())} słów")
    return final_text


def summarize_youtube_video(video_url, api_choice="ollama", model=None, save_output=True, lang="en", output_dir="temp", *, allow_translated_subs=False, cookies=None):
    """
    Główna funkcja - pobiera, konwertuje i streszcza wideo.
    
    Args:
        video_url: link do wideo YouTube
        api_choice: "ollama", "openai", "anthropic" lub "gemini"
        model: nazwa modelu (None = domyślny dla wybranego API)
        save_output: czy zapisać wyniki do plików
    """
    # Domyślne modele
    if model is None:
        default_models = {
            "ollama": "llama3.2",
            "openai": "gpt-4o-mini",
            "anthropic": "claude-3-5-sonnet-20241022",
            "gemini": "gemini-pro"
        }
        model = default_models.get(api_choice, "llama3.2")
    
    print(f"=== YouTube Video Summarizer ===")
    print(f"URL: {video_url}")
    #print(f"LLM: {api_choice} ({model})")
    print("=" * 40)
    
    # Każde pobranie ma własny katalog, usuwany także w razie błędu.
    with download_subtitles(
        video_url, output_dir, lang,
        allow_translated_subs=allow_translated_subs, cookies=cookies
    ) as srt_file:
        text = srt_to_text(srt_file)
        if not text.strip():
            raise TranscriptError("Transkrypcja jest pusta po przetworzeniu napisów.")

        if save_output:
            subtitle_path = Path(srt_file)
            text_file = Path(output_dir) / f"{subtitle_path.stem}_transcript.txt"
            with open(text_file, 'w', encoding='utf-8') as f:
                f.write(text)
            print(f"Transkrypcja zapisana: {text_file}")

        return {
            "transcript": text,
            "srt_file": srt_file
        }

    
    
def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Pobierz napisy z YouTube i przekształć je do ciągłego tekstu",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Przykłady użycia:
        """
    )
    
    # Grupa: URL lub plik z URL-ami (wzajemnie wykluczające się)
    url_group = parser.add_mutually_exclusive_group(required=True)
    url_group.add_argument(
        "url",
        nargs="?",
        help="Link do filmu YouTube"
    )
    url_group.add_argument(
        "--file", "-f",
        help="Plik tekstowy z linkami do filmów (jeden link na linię)"
    )
    
    parser.add_argument(
        "--output", "-o",
        default="temp",
        help="Katalog do zapisu wyników (domyślnie: temp)"
    )
    
    parser.add_argument(
        "--api",
        choices=["ollama", "openai", "anthropic", "gemini"],
        default="ollama",
        help="Wybór API do generowania streszczenia (domyślnie: ollama)"
    )
    
    parser.add_argument(
        "--model",
        help="Nazwa modelu do użycia (domyślnie: zależy od wybranego API)"
    )
    
    parser.add_argument(
        "--no-save",
        action="store_true",
        help="Nie zapisuj wyników do plików"
    )
    
    parser.add_argument(
        "--lang",
        default="en",
        help="Język napisów (domyślnie: en, dla polskiego użyj: pl)"
    )
    
    parser.add_argument(
        "--allow-translated-subs",
        action="store_true",
        help="Dopuść automatyczne tłumaczenia, gdy brak oryginalnych napisów (przerwa: 65 s)"
    )
    parser.add_argument(
        "--cookies",
        metavar="FILE",
        help="Opcjonalny plik cookies w formacie Netscape dla yt-dlp"
    )

    return parser.parse_args(argv)
    
    
def read_urls_from_file(file_path: str):
    with open(file_path, 'r', encoding='utf-8') as f:
        urls = [line.strip() for line in f if line.strip() and not line.strip().startswith('#')]
    print(f"Wczytano {len(urls)} linków z pliku: {file_path}")
    return urls


def run_summarization_for_multiple_videos(urls, args):
    total = len(urls)
    results = []
    
    for idx, url in enumerate(urls, 1):
        print(f"\n{'='*60}")
        print(f"Przetwarzanie {idx}/{total}: {url}")
        print(f"{'='*60}")
        
        try:
            result = summarize_youtube_video(
                video_url=url,
                api_choice=args.api,
                model=args.model,
                save_output=not args.no_save,
                lang=args.lang,
                output_dir=args.output,
                allow_translated_subs=args.allow_translated_subs,
                cookies=args.cookies
            )
            if not result or not result.get("transcript", "").strip():
                raise TranscriptError("Przetwarzanie nie zwróciło transkrypcji.")
            results.append({"url": url, "status": "success", "result": result})
        except Exception as e:
            print(f"Błąd podczas przetwarzania {url}: {e}", file=sys.stderr)
            results.append({"url": url, "status": "error", "error": str(e)})
            
    return results


def main(argv=None):
    args = parse_args(argv)
    try:
        urls = [args.url] if args.url else read_urls_from_file(args.file)
    except (OSError, UnicodeError) as e:
        print(f"Błąd podczas wczytywania pliku {args.file}: {e}", file=sys.stderr)
        return 1

    if not urls:
        print("Błąd: Nie podano żadnych URL-i!", file=sys.stderr)
        return 1

    results = run_summarization_for_multiple_videos(urls, args)
    errors = [r for r in results if r['status'] == 'error']

    print(f"\n{'='*60}")
    print("PODSUMOWANIE")
    print(f"{'='*60}")
    print(f"Przetworzono: {len(urls)} filmów")
    print(f"Sukces: {sum(1 for r in results if r['status'] == 'success')}")
    print(f"Błędy: {len(errors)}")

    if errors:
        print("\nFilmy z błędami:", file=sys.stderr)
        for result in errors:
            print(f"  - {result['url']}: {result['error']}", file=sys.stderr)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
