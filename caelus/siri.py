"""The Mac App Intent's same-user connection to saved announcement playback."""

import asyncio
import logging
import os
import stat
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from caelus.announcements import AnnouncementScheduler

logger = logging.getLogger(__name__)
APPLE_SHORTCUT = Path("static/launchers/Get Caelus Forecast.shortcut")
APPLE_SHORTCUT_COMPANION = Path("static/launchers/Caelus Shortcuts.app")
SHORTCUT_INSTALL_NAME = "Caelus Shortcuts.app"


def installed_shortcut(runtime: Path) -> Path | None:
    """Locate the certified import file on a Mac with the action installed."""
    shortcut = runtime / APPLE_SHORTCUT
    companion = Path.home() / "Applications" / SHORTCUT_INSTALL_NAME / "Contents" / "Info.plist"
    return shortcut if sys.platform == "darwin" and shortcut.is_file() and companion.is_file() else None


def open_shortcut(shortcut: Path) -> None:
    """Hand the bundled shortcut directly to the Mac Shortcuts app."""
    subprocess.run(
        ["/usr/bin/open", "-b", "com.apple.shortcuts", str(shortcut)],
        check=True, capture_output=True, timeout=5,
    )


class SiriPlayback:
    """Accept the single playback command over a socket private to the current user."""

    def __init__(self, scheduler: "AnnouncementScheduler", path: Path) -> None:
        self.scheduler = scheduler
        self.path = path
        self.server: asyncio.AbstractServer | None = None
        self.lock: int | None = None
        self.connections: set[asyncio.StreamWriter] = set()

    async def start(self) -> None:
        """Listen for the Mac action without exposing a new HTTP endpoint."""
        import fcntl

        if self.server is not None:
            return
        lock = None
        try:
            self.path.parent.mkdir(mode=0o700, exist_ok=True)
            directory = self.path.parent.lstat()
            if not stat.S_ISDIR(directory.st_mode) or directory.st_uid != os.getuid() or directory.st_mode & 0o077:
                raise PermissionError("Siri control requires a private, user-owned directory")
            lock = os.open(self.path.with_suffix(".lock"), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            try:
                existing = self.path.lstat()
            except FileNotFoundError:
                pass
            else:
                if not stat.S_ISSOCK(existing.st_mode) or existing.st_uid != os.getuid():
                    raise OSError("Siri playback socket path is occupied")
                self.path.unlink()
            self.server = await asyncio.start_unix_server(self._request, path=self.path, limit=32)
            self.path.chmod(0o600)
            self.lock, lock = lock, None
        except OSError as exc:
            await self.stop()
            logger.warning("Mac Shortcuts playback unavailable: %s", exc)
        finally:
            if lock is not None:
                os.close(lock)

    async def stop(self) -> None:
        """Release local clients and the private socket before scheduler shutdown."""
        if self.server is not None:
            self.server.close()
            for writer in tuple(self.connections):
                writer.close()
            await self.server.wait_closed()
            self.server = None
            self.path.unlink(missing_ok=True)
        if self.lock is not None:
            os.close(self.lock)
            self.lock = None

    async def _request(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.connections.add(writer)
        try:
            command = await asyncio.wait_for(reader.readline(), timeout=2)
            if command != b"play\n":
                return
            try:
                queued = self.scheduler.enqueue_enabled()
                result = b"busy\n" if queued is None else b"queued\n"
            except ValueError:
                result = b"voice-disabled\n" if self.scheduler.state.settings.announcement_voice == "none" else b"no-announcements\n"
            except RuntimeError:
                result = b"unavailable\n"
            writer.write(result)
            await writer.drain()
        except (OSError, TimeoutError, ValueError):
            pass
        finally:
            self.connections.discard(writer)
            writer.close()
            try:
                await writer.wait_closed()
            except OSError:
                pass
