"""Copy finalized weekly archives to a synced folder or over OpenSSH SFTP."""

import asyncio
import ctypes
import errno
import hashlib
import ipaddress
import logging
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from threading import Event
from typing import TYPE_CHECKING, Callable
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


class FolderCopyConflict(FileExistsError):
    """A synced folder already has a different file under the archive name."""


def _publish_new_file(source: Path, destination: Path) -> None:
    if os.name == "nt":
        source.rename(destination)
        return
    if sys.platform == "darwin":
        # An exclusive rename also works on macOS volumes without hard links.
        rename_exclusive = ctypes.CDLL(None, use_errno=True).renamex_np
        rename_exclusive.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
        rename_exclusive.restype = ctypes.c_int
        if rename_exclusive(os.fsencode(source), os.fsencode(destination), 0x00000004) == 0:
            return
        error = ctypes.get_errno()
        if error not in {errno.ENOTSUP, errno.EINVAL}:
            raise OSError(error, os.strerror(error), destination)
    os.link(source, destination)


def _copy_to_folder(
    snapshot: Path, destination: Path, digest: str, prior_digest: str | None, configured: Callable[[], bool],
) -> bool:
    if destination.is_symlink() or (destination.exists() and not destination.is_file()):
        raise FolderCopyConflict(destination)
    existing_digest = _digest(destination) if destination.is_file() else None
    if existing_digest == digest:
        return False
    if existing_digest is not None and existing_digest != prior_digest:
        raise FolderCopyConflict(destination)

    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=destination.parent, prefix=".caelus-", suffix=".part", delete=False) as stage:
            temporary = Path(stage.name)
            with snapshot.open("rb") as source:
                shutil.copyfileobj(source, stage)
            stage.flush()
            os.fsync(stage.fileno())
        if _digest(temporary) != digest:
            raise OSError("Synced folder copy did not match the weekly archive")
        replace_existing = existing_digest is not None and destination.exists()
        if replace_existing:
            if destination.is_symlink() or not destination.is_file() or _digest(destination) != existing_digest:
                raise FolderCopyConflict(destination)
        if not configured():
            return False
        if replace_existing:
            temporary.replace(destination)
        else:
            try:
                _publish_new_file(temporary, destination)
            except FileExistsError as exc:
                raise FolderCopyConflict(destination) from exc
        return True
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


class ArchiveCopyWorker:
    """Queue copies independently of sensor polling and weekly publication."""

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
        """Start the background copy worker for the application lifespan."""
        self.wake = asyncio.Event()
        self.stopping.clear()
        self.task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        """Stop transfers and drain the background worker."""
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

    def _configuration(self) -> tuple[str, str]:
        mode = self.settings.archive_destination
        value = self.settings.archive_sftp_url if mode == "sftp" else self.settings.archive_folder_path
        return mode, value

    def _configured(self, configuration: tuple[str, str]) -> bool:
        return not self.stopping.is_set() and self._configuration() == configuration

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

    def _copy(
        self, target: SFTPDestination | Path, path: Path, executable: str,
        configuration: tuple[str, str], ledger: sqlite3.Connection,
    ) -> bool:
        destination = target / path.name if isinstance(target, Path) else None
        key = str(target) if isinstance(target, Path) else target.url
        signature = _file_signature(path)
        prior = ledger.execute("SELECT signature, digest FROM uploads WHERE destination = ? AND filename = ?",
                               (key, path.name)).fetchone()
        if prior is not None and prior[0] == signature and (
            destination is None or (not destination.is_symlink() and destination.is_file())
        ):
            return False
        with tempfile.TemporaryDirectory(prefix="caelus-archive-") as directory:
            snapshot = Path(directory) / path.name
            shutil.copyfile(path, snapshot)
            if _file_signature(path) != signature or not self._published(path):
                return False
            digest = _digest(snapshot)
            prior_digest = prior[1] if prior is not None else None
            copied = False
            if isinstance(target, Path):
                copied = _copy_to_folder(snapshot, target / path.name, digest, prior_digest,
                                         lambda: self._configured(configuration))
                if not copied and not self._configured(configuration):
                    return False
            elif prior_digest != digest:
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
                copied = True
            with ledger:
                ledger.execute(
                    "INSERT INTO uploads VALUES (?, ?, ?, ?) ON CONFLICT(destination, filename) DO UPDATE SET "
                    "signature = excluded.signature, digest = excluded.digest", (key, path.name, signature, digest),
                )
            return copied

    def sync(self, value: str, mode: str = "sftp") -> int:
        """Copy new or revised weekly files, keeping local copies and retrying failures."""
        configuration = (mode, value)
        if not self._configured(configuration):
            return 0
        if mode == "folder":
            if not Path(value).is_absolute():
                raise ValueError("Synced folder path must be absolute")
            target = Path(value).resolve(strict=True)
            if not target.is_dir() or target in {self.archive.directory.resolve(), self.archive.daily_directory.resolve()}:
                raise ValueError("Choose an existing synced folder separate from the local archive folders")
        else:
            target = parse_sftp_destination(value)
        files = [path for path in sorted(self.archive.directory.glob("caelus-????-W??.sqlite")) if self._published(path)]
        if not files:
            return 0
        executable = shutil.which("sftp") if mode == "sftp" else ""
        if executable is None:
            raise FileNotFoundError("OpenSSH sftp client is unavailable")
        copied = 0
        conflict = None
        with closing(sqlite3.connect(self.ledger)) as database:
            database.execute(
                "CREATE TABLE IF NOT EXISTS uploads (destination TEXT, filename TEXT, signature TEXT, digest TEXT, "
                "PRIMARY KEY (destination, filename))"
            )
            for path in files:
                if not self._configured(configuration):
                    break
                try:
                    copied += self._copy(target, path, executable, configuration, database)
                except FolderCopyConflict as exc:
                    conflict = exc
        if conflict is not None:
            raise conflict
        return copied

    async def _run(self) -> None:
        while not self.stopping.is_set():
            self.wake.clear()
            mode, value = configuration = self._configuration()
            if mode != "local":
                try:
                    copied = await asyncio.to_thread(self.sync, value, mode)
                    if self._configured(configuration):
                        self.error = None
                        if copied:
                            self.last_success = datetime.now(timezone.utc).isoformat()
                except (ValueError, OSError, RuntimeError, sqlite3.Error) as exc:
                    if self._configured(configuration):
                        if mode == "sftp":
                            self.error = "SFTP could not complete the archive copy. Local archives were kept."
                        elif isinstance(exc, FolderCopyConflict):
                            self.error = "A different file in the synced folder has the same name as a weekly archive."
                        else:
                            self.error = "Could not copy weekly archives. Check that the synced folder exists and is writable."
                        logger.warning("Weekly archive copy failed (%s): %s", mode, exc)
            else:
                self.error = None
            try:
                await asyncio.wait_for(self.wake.wait(), timeout=900)
            except TimeoutError:
                pass
