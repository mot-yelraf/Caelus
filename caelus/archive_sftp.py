"""Copy finalized weekly archives over OpenSSH SFTP without blocking local archiving."""

import asyncio
import hashlib
import ipaddress
import logging
import re
import shutil
import sqlite3
import subprocess
import tempfile
import time
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from threading import Event
from typing import TYPE_CHECKING
from urllib.parse import quote, unquote, urlsplit

if TYPE_CHECKING:
    from caelus.archives import WeeklyArchives
    from caelus.settings import AppSettings

logger = logging.getLogger(__name__)
DESTINATION_ERROR = "Use an SFTP URL with a username and an absolute folder, such as sftp://backup@server/caelus."
WEEKLY_FILENAME = re.compile(r"caelus-(\d{4})-W(\d{2})\.sqlite")


@dataclass(frozen=True)
class SFTPDestination:
    """An SSH identity, host, port and absolute remote directory."""

    username: str
    host: str
    port: int
    folder: str

    @property
    def endpoint(self) -> str:
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"sftp://{self.username}@{host}:{self.port}"

    @property
    def url(self) -> str:
        return self.endpoint + quote(self.folder, safe="/")


def parse_sftp_destination(value: str) -> SFTPDestination:
    """Validate a directory URL suitable for a noninteractive SFTP batch."""
    if not isinstance(value, str) or not value or len(value) > 2048 or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ValueError(DESTINATION_ERROR)
    try:
        parsed = urlsplit(value.strip())
        host = parsed.hostname or ""
        username = parsed.username or ""
        port = parsed.port
        folder = unquote(parsed.path, errors="strict")
    except (ValueError, UnicodeError) as exc:
        raise ValueError(DESTINATION_ERROR) from exc
    try:
        address = ipaddress.ip_address(host)
        valid_host = getattr(address, "scope_id", None) is None
    except ValueError:
        valid_host = len(host) <= 253 and all(
            re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", label)
            for label in host.rstrip(".").split(".")
        )
    if (parsed.scheme != "sftp" or not valid_host or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}", username)
        or parsed.password is not None or parsed.query or parsed.fragment or "?" in value or "#" in value
        or port == 0 or not folder.startswith("/") or ".." in folder.split("/")
        or any(not char.isprintable() or char in '\"\\*?[]{}' for char in folder)):
        raise ValueError(DESTINATION_ERROR)
    return SFTPDestination(username, host, port or 22, folder.rstrip("/") or "/")


def _quoted_path(path: str | Path) -> str:
    value = str(path).replace("\\", "/") if isinstance(path, Path) and path.drive else str(path)
    if any(not char.isprintable() for char in value):
        raise ValueError("Invalid SFTP batch path")
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _digest(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _file_signature(path: Path) -> str:
    stat = path.stat()
    return f"{stat.st_dev}:{stat.st_ino}:{stat.st_size}:{stat.st_mtime_ns}:{stat.st_ctime_ns}"


def _sftp_batch(executable: str, target: SFTPDestination, commands: list[str], stopping: Event) -> None:
    """Run a bounded OpenSSH batch with strict host checking and no prompts."""
    command = [
        executable, "-b", "-", "-oBatchMode=yes", "-oStrictHostKeyChecking=yes",
        "-oPasswordAuthentication=no", "-oKbdInteractiveAuthentication=no", "-oConnectTimeout=10",
        "-oServerAliveInterval=5", "-oServerAliveCountMax=2", "-oClearAllForwardings=yes",
        "-oForwardAgent=no", "-oPermitLocalCommand=no", target.endpoint,
    ]
    batch = (f"cd {_quoted_path(target.folder)}\n" + "\n".join(commands) + "\n").encode("utf-8")
    deadline = time.monotonic() + 300
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as process:
        try:
            while not stopping.is_set() and time.monotonic() < deadline:
                try:
                    output, _ = process.communicate(batch, timeout=1)
                    if process.returncode:
                        raise OSError(output.decode("utf-8", errors="replace").strip()[-500:])
                    return
                except subprocess.TimeoutExpired:
                    batch = None
            raise OSError("SFTP transfer stopped or timed out")
        finally:
            if process.poll() is None:
                process.kill()


class SFTPArchiveWorker:
    """Queue remote copies independently of sensor polling and weekly publication."""

    def __init__(self, archive: "WeeklyArchives", ledger: Path, settings: "AppSettings") -> None:
        self.archive = archive
        self.ledger = ledger
        self.settings = settings
        self.wake = asyncio.Event()
        self.stopping = Event()
        self.task: asyncio.Task | None = None
        self.last_success: str | None = None
        self.error: str | None = None

    def start(self) -> None:
        """Start the background SFTP worker for the application lifespan."""
        self.wake = asyncio.Event()
        self.stopping.clear()
        self.task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        """Interrupt an upload and drain the background worker."""
        self.stopping.set()
        self.wake.set()
        if self.task is not None:
            await self.task
            self.task = None

    def refresh(self, *, settings_changed: bool = False) -> None:
        """Wake the worker after a settings change or weekly publication."""
        if settings_changed:
            self.last_success = None
            self.error = None
        self.wake.set()

    def _configured(self, configuration: str) -> bool:
        return (not self.stopping.is_set() and self.settings.archive_sftp_enabled
                and self.settings.archive_sftp_url == configuration)

    def _published(self, path: Path) -> bool:
        match = WEEKLY_FILENAME.fullmatch(path.name)
        if not match:
            return False
        try:
            monday = date.fromisocalendar(int(match[1]), int(match[2]), 1)
        except ValueError:
            return False
        # Daily files are removed only after the weekly file has been verified.
        return not any((self.archive.daily_directory / f"caelus-{monday + timedelta(days=day)}.sqlite").exists()
                       for day in range(7))

    def _upload(self, target: SFTPDestination, path: Path, executable: str, configuration: str, ledger: sqlite3.Connection) -> bool:
        signature = _file_signature(path)
        prior = ledger.execute("SELECT signature, digest FROM uploads WHERE destination = ? AND filename = ?",
                               (target.url, path.name)).fetchone()
        if prior is not None and prior[0] == signature:
            return False
        with tempfile.TemporaryDirectory(prefix="caelus-sftp-") as directory:
            snapshot = Path(directory) / path.name
            shutil.copyfile(path, snapshot)
            if _file_signature(path) != signature or not self._published(path):
                return False
            digest = _digest(snapshot)
            copied = prior is None or prior[1] != digest
            if copied:
                pending = f".{path.name}.part"
                returned = Path(directory) / "verify.sqlite"
                _sftp_batch(executable, target, [
                    f"put {_quoted_path(snapshot)} {pending}",
                    f"get {pending} {_quoted_path(returned)}",
                ], self.stopping)
                if _digest(returned) != digest:
                    raise OSError("SFTP verification did not match the weekly archive")
                if not self._configured(configuration):
                    return False
                _sftp_batch(executable, target, [f"rename {pending} {path.name}"], self.stopping)
            with ledger:
                ledger.execute(
                    "INSERT INTO uploads VALUES (?, ?, ?, ?) ON CONFLICT(destination, filename) DO UPDATE SET "
                    "signature = excluded.signature, digest = excluded.digest", (target.url, path.name, signature, digest),
                )
            return copied

    def sync(self, configuration: str) -> int:
        """Copy new or revised weekly files, keeping local copies and retrying failures."""
        target = parse_sftp_destination(configuration)
        files = [path for path in sorted(self.archive.directory.glob("caelus-????-W??.sqlite")) if self._published(path)]
        if not files:
            return 0
        executable = shutil.which("sftp")
        if not executable:
            raise FileNotFoundError("OpenSSH sftp client is unavailable")
        copied = 0
        with closing(sqlite3.connect(self.ledger)) as database:
            database.execute(
                "CREATE TABLE IF NOT EXISTS uploads (destination TEXT, filename TEXT, signature TEXT, digest TEXT, "
                "PRIMARY KEY (destination, filename))"
            )
            for path in files:
                if not self._configured(configuration):
                    break
                copied += self._upload(target, path, executable, configuration, database)
        return copied

    async def _run(self) -> None:
        while not self.stopping.is_set():
            self.wake.clear()
            configuration = self.settings.archive_sftp_url
            if self.settings.archive_sftp_enabled:
                try:
                    copied = await asyncio.to_thread(self.sync, configuration)
                    if self._configured(configuration):
                        self.error = None
                        if copied:
                            self.last_success = datetime.now(timezone.utc).isoformat()
                except (ValueError, OSError, sqlite3.Error) as exc:
                    if self._configured(configuration):
                        self.error = "SFTP could not complete the archive copy. Local archives were kept."
                        logger.warning("Weekly archive SFTP failed: %s", exc)
            else:
                self.error = None
            try:
                await asyncio.wait_for(self.wake.wait(), timeout=900)
            except TimeoutError:
                pass
