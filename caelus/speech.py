"""Render local speech with macOS say or eSpeak NG and play it on the host."""

import asyncio
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import wave
from html import escape
from pathlib import Path

from caelus.localization import DisplayLocale

VOICE_CHOICES = ("none", "male", "female")
SPEECH_PAUSE_MS = 10
SAY = Path("/usr/bin/say")
# Candidates are ordered female, then male, within each Apple locale.
APPLE_VOICES = {
    "ar_001": ((), ("Majed", "Maged")),
    "de_DE": (("Anna", "Petra"), ("Markus", "Yannick")),
    "en_GB": (("Serena", "Kate"), ("Daniel",)),
    "en_US": (("Samantha", "Victoria"), ("Reed", "Eddy", "Alex", "Fred")),
    "es_ES": (("Mónica", "Monica"), ("Jorge",)),
    "es_MX": (("Paulina",), ("Juan",)),
    "fr_CA": (("Amélie", "Amelie"), ("Nicolas",)),
    "fr_FR": (("Audrey", "Aurélie", "Aurelie"), ("Thomas", "Jacques")),
    "hi_IN": (("Lekha",), ()),
    "it_IT": (("Alice",), ("Luca",)),
    "ja_JP": (("Kyoko",), ("Otoya",)),
    "nl_NL": (("Claire",), ("Xander",)),
    "pl_PL": (("Zosia",), ()),
    "pt_BR": (("Luciana",), ("Felipe",)),
    "pt_PT": (("Joana",), ("Joaquim",)),
    "uk_UA": (("Lesya",), ()),
    "zh_CN": (("Tingting",), ()),
}
DEFAULT_APPLE_LOCALES = {
    "ar": "ar_001", "de": "de_DE", "en": "en_US", "es": "es_MX", "fr": "fr_FR",
    "hi": "hi_IN", "it": "it_IT", "ja": "ja_JP", "nl": "nl_NL", "pl": "pl_PL",
    "pt": "pt_BR", "uk": "uk_UA", "zh": "zh_CN",
}


def _voice_locales(locale: DisplayLocale) -> tuple[str, str]:
    language = locale.language.split("-")[0]
    apple = locale.region.replace("-", "_")
    if apple not in APPLE_VOICES or not apple.startswith(f"{language}_"):
        apple = DEFAULT_APPLE_LOCALES[language]
    espeak = {
        "en_GB": "en-gb", "en_US": "en-us", "es_MX": "es-419", "pt_PT": "pt-pt",
        "pt_BR": "pt-br", "zh_CN": "cmn",
    }.get(apple, language)
    return apple, espeak


def _run(command: list[str], *, text: bytes | None = None) -> str:
    result = subprocess.run(
        command, input=text, capture_output=True, timeout=15,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    if result.returncode:
        raise RuntimeError(result.stderr.decode("utf-8", errors="replace").strip()[-300:])
    return result.stdout.decode("utf-8", errors="replace")


def _render_say(text: str, apple_locale: str, voice: str, output: Path) -> bytes:
    listing = _run([str(SAY), "-v", "?"])
    installed = {
        name.partition(" (")[0]: name
        for name, region in re.findall(r"^(.+?)\s+([a-z]{2,3}_[A-Za-z0-9_]+)\s+#", listing, re.M)
        if region == apple_locale
    }
    candidates = APPLE_VOICES[apple_locale][voice == "male"]
    available = [installed[name] for name in candidates if name in installed]
    if not available:
        raise RuntimeError("No installed macOS voice matches the language and voice selection.")
    source = output.with_suffix(".txt")
    source.write_text(text, encoding="utf-8")
    errors = []
    for name in available:
        try:
            _run([str(SAY), "-v", name, "--file-format=WAVE", "--data-format=LEI16",
                  "-f", str(source), "-o", str(output)])
            return _read_audio(output)
        except (OSError, EOFError, RuntimeError, ValueError, subprocess.TimeoutExpired, wave.Error) as exc:
            errors.append(f"{name}: {exc}")
            output.unlink(missing_ok=True)
    raise RuntimeError(" ".join(errors))


def _espeak_executable() -> str | None:
    found = shutil.which("espeak-ng")
    if found or os.name != "nt":
        return found
    candidates = [Path(os.environ[key]) / "eSpeak NG/espeak-ng.exe"
                  for key in ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)") if os.environ.get(key)]
    return next((str(path) for path in candidates if path.is_file()), None)


def _read_audio(output: Path) -> bytes:
    if output.stat().st_size > 8_000_000:
        raise ValueError("Announcement audio exceeds the size limit.")
    with wave.open(str(output), "rb") as clip:
        if not clip.getnframes() or not clip.readframes(1):
            raise ValueError("Speech engine produced empty audio.")
    return output.read_bytes()


def render_speech(text: str | list[str], locale: DisplayLocale, voice: str) -> tuple[bytes, str]:
    """Render one or more spoken items to a WAV using the host's speech engine."""
    parts = [part.strip() for part in ([text] if isinstance(text, str) else text) if part.strip()]
    if voice not in VOICE_CHOICES[1:] or not parts:
        raise ValueError("Select Male or Female to enable speech.")
    apple_locale, espeak_locale = _voice_locales(locale)
    with tempfile.TemporaryDirectory(prefix="caelus-speech-") as directory:
        output = Path(directory) / "speech.wav"
        if platform.system() == "Darwin":
            # Keep embedded commands in configured names and provider text literal.
            spoken = f" [[slnc {SPEECH_PAUSE_MS}]] ".join(
                part.translate(str.maketrans("[]", "［］")) for part in parts
            )
            try:
                return _render_say(spoken, apple_locale, voice, output), "macOS say"
            except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
                raise RuntimeError(f"macOS say: {exc}") from exc
        executable = _espeak_executable()
        if not executable:
            raise RuntimeError("Install eSpeak NG on the Caelus host to enable speech.")
        variant = "m2" if voice == "male" else "f2"
        spoken = f' <break time="{SPEECH_PAUSE_MS}ms"/> '.join(escape(part, quote=False) for part in parts)
        try:
            _run([executable, "-v", f"{espeak_locale}+{variant}", "-m", "-w", str(output), "--stdin"],
                 text=spoken.encode("utf-8"))
            return _read_audio(output), "eSpeak NG"
        except (OSError, EOFError, RuntimeError, ValueError, subprocess.TimeoutExpired, wave.Error) as exc:
            raise RuntimeError(f"eSpeak NG: {exc}") from exc


async def play_on_host(audio: bytes) -> None:
    """Play one clip on the host with bounded, cancellable playback."""
    system = platform.system()
    with tempfile.TemporaryDirectory(prefix="caelus-play-") as directory:
        output = Path(directory) / "speech.wav"
        output.write_bytes(audio)
        if system == "Darwin":
            players = [["/usr/bin/afplay", str(output)]]
        elif system == "Windows":
            players = [[sys.executable, "-c", "import sys,winsound; winsound.PlaySound(sys.argv[1], winsound.SND_FILENAME)", str(output)]]
        else:
            players = [[program, str(output)] for name in ("paplay", "aplay") if (program := shutil.which(name))]
        if not players:
            raise RuntimeError("Install paplay or aplay for scheduled playback on this Caelus host.")
        with wave.open(str(output), "rb") as clip:
            timeout = clip.getnframes() / clip.getframerate() + 10
        for command in players:
            try:
                process = await asyncio.create_subprocess_exec(
                    *command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
            except OSError:
                continue
            try:
                if await asyncio.wait_for(process.wait(), timeout) == 0:
                    return
            except TimeoutError:
                pass
            finally:
                if process.returncode is None:
                    try:
                        process.kill()
                    except ProcessLookupError:
                        pass
                    await process.wait()
    raise RuntimeError("Scheduled audio could not play on the Caelus host. Check its audio output.")
