from __future__ import annotations

import os
import plistlib
import signal
import subprocess
import sys
import struct
import zlib
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

import caelus.desktop as desktop
from caelus.desktop import _orphaned_server_pids
from caelus.desktop import _register_macos_quit_cleanup, _remove_macos_quit_cleanup


@pytest.fixture(autouse=True)
def _prevent_real_macos_relaunch(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(desktop.MACOS_RELAUNCH_MARKER, "1")
    monkeypatch.setattr(desktop, "_orphaned_server_pids", lambda: [])
    monkeypatch.setattr(desktop, "_register_macos_quit_cleanup", lambda callback: None)


class FakeEvent:
    def __init__(self) -> None:
        self.handlers = []

    def __iadd__(self, handler):
        self.handlers.append(handler)
        return self


class FakeProcess:
    def __init__(self) -> None:
        self.returncode = None
        self.terminated = False
        self.killed = False

    def poll(self):
        return self.returncode

    def terminate(self) -> None:
        self.terminated = True

    def kill(self) -> None:
        self.killed = True
        self.returncode = -9

    def wait(self, timeout=None):
        self.returncode = self.returncode if self.returncode is not None else 0
        return self.returncode


def _fake_webview(calls: list) -> tuple[SimpleNamespace, SimpleNamespace]:
    window = SimpleNamespace(
        events=SimpleNamespace(shown=FakeEvent()),
        native=SimpleNamespace(Icon=None),
        expose=lambda callback: calls.append(("expose", callback.__name__)),
    )

    def create_window(*args, **kwargs):
        calls.append(("create", args, kwargs))
        return window

    webview = SimpleNamespace(
        FileDialog=SimpleNamespace(FOLDER=20),
        create_window=create_window,
        start=lambda *args, **kwargs: calls.append(("start", args, kwargs)),
    )
    return webview, window


def test_archive_folder_picker_exposes_only_loopback_and_checks_page_origin(monkeypatch, tmp_path):
    base_url = "http://127.0.0.1:8767/"
    current = base_url
    exposed = []
    picked = []

    def pick(dialog_type):
        picked.append(dialog_type)
        return (str(tmp_path),) if len(picked) == 1 else None

    window = SimpleNamespace(
        get_current_url=lambda: current, expose=exposed.append, create_file_dialog=pick,
    )
    monkeypatch.setattr(desktop.sys, "platform", "linux")
    desktop.expose_archive_folder_picker(window, "http://weather.example:8767/", 20)
    assert not exposed
    desktop.expose_archive_folder_picker(window, base_url, 20)
    (choose,) = exposed
    current = "http://127.0.0.1:8768/"
    assert choose() is None
    assert not picked
    current = base_url + "?station=ecowitt"
    assert choose() == str(tmp_path)
    assert choose() is None
    assert picked == [20, 20]
    monkeypatch.setattr(desktop.sys, "platform", "darwin")
    monkeypatch.setattr(desktop, "choose_host_folder", lambda: str(tmp_path))
    assert choose() == str(tmp_path)


def test_desktop_icons_are_present_and_transparent() -> None:
    assert desktop.DESKTOP_ICON_PATH.is_file()
    assert desktop.WINDOWS_ICON_PATH.is_file()
    assert desktop.MACOS_ICON_PATH.is_file()
    png = desktop.DESKTOP_ICON_PATH.read_bytes()
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    assert png[25] == 6  # PNG color type 6 is RGBA.
    offset = 8
    compressed = bytearray()
    while offset < len(png):
        length = struct.unpack(">I", png[offset : offset + 4])[0]
        kind = png[offset + 4 : offset + 8]
        if kind == b"IDAT":
            compressed.extend(png[offset + 8 : offset + 8 + length])
        offset += length + 12
    first_scanline = zlib.decompress(compressed)
    assert first_scanline[4] == 0  # Upper-left pixel alpha is transparent.
    assert desktop.WINDOWS_ICON_PATH.read_bytes()[:4] == b"\x00\x00\x01\x00"
    icns = desktop.MACOS_ICON_PATH.read_bytes()
    assert icns[:4] == b"icns"
    chunk_types = set()
    offset = 8
    while offset < len(icns):
        chunk_types.add(icns[offset : offset + 4])
        offset += struct.unpack(">I", icns[offset + 4 : offset + 8])[0]
    assert {b"ic11", b"ic12", b"ic07", b"ic08", b"ic09"} <= chunk_types


def test_macos_app_bundle_contains_identity_and_python_symlink(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    interpreter = tmp_path / "venv" / "bin" / "python"
    launch_services_calls = []
    monkeypatch.setattr(desktop.sys, "executable", str(interpreter))
    monkeypatch.setattr(
        desktop.subprocess,
        "run",
        lambda *args, **kwargs: launch_services_calls.append((args, kwargs))
        or SimpleNamespace(returncode=0),
    )
    bundle_path = tmp_path / "Caelus.app"

    assert desktop.configure_macos_app_bundle(bundle_path) == bundle_path

    contents = bundle_path / "Contents"
    with (contents / "Info.plist").open("rb") as plist_file:
        assert plistlib.load(plist_file) == {
            "CFBundleDisplayName": "Caelus",
            "CFBundleName": "Caelus",
            "CFBundleExecutable": "Caelus",
            "CFBundleIdentifier": desktop.MACOS_BUNDLE_IDENTIFIER,
            "CFBundleIconFile": desktop.MACOS_ICON_PATH.name,
            "CFBundlePackageType": "APPL",
            "CFBundleShortVersionString": desktop.__version__.removeprefix("v"),
            "CFBundleVersion": desktop.__version__.removeprefix("v"),
            "NSHighResolutionCapable": True,
            "NSLocalNetworkUsageDescription": (
                "Caelus connects to your Ecowitt gateway on the local network "
                "to read weather measurements and sensor battery status."
            ),
        }
    executable = contents / "MacOS" / "Caelus"
    assert executable.is_symlink()
    assert os.readlink(executable) == str(interpreter)
    assert (contents / "Resources" / desktop.MACOS_ICON_PATH.name).read_bytes() == (
        desktop.MACOS_ICON_PATH.read_bytes()
    )
    assert launch_services_calls[0][0][0] == [
        str(desktop.MACOS_LAUNCH_SERVICES),
        "-f",
        str(bundle_path),
    ]


def test_macos_relaunch_uses_bundle_module_entrypoint_and_preserves_arguments(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    bundle_path = tmp_path / "Caelus.app"
    executable = bundle_path / "Contents" / "MacOS" / "Caelus"
    calls = []

    def fake_execve(path, arguments, environment):
        calls.append((path, arguments, environment))

    monkeypatch.setattr(desktop.sys, "platform", "darwin")
    monkeypatch.setattr(desktop.sys, "argv", ["desktop.py", "--example", "value"])
    monkeypatch.setattr(desktop, "configure_macos_app_bundle", lambda: bundle_path)
    monkeypatch.setattr(desktop.os, "execve", fake_execve)
    monkeypatch.delenv(desktop.MACOS_RELAUNCH_MARKER, raising=False)
    monkeypatch.delenv(desktop.MACOS_HEADLESS_MARKER, raising=False)
    monkeypatch.setenv("PYTHONPATH", "/installed/caelus/modules:/shared/modules")

    assert desktop.relaunch_with_macos_app_identity() is False
    assert calls[0][0] == executable
    assert calls[0][1] == [
        str(executable),
        "-m",
        "caelus.desktop",
        "--example",
        "value",
    ]
    assert calls[0][2][desktop.MACOS_RELAUNCH_MARKER] == "1"
    assert calls[0][2]["PYTHONPATH"].split(os.pathsep) == [
        str(desktop.PROJECT_ROOT),
        "/installed/caelus/modules",
        "/shared/modules",
    ]


@pytest.mark.parametrize(
    ("platform", "frozen", "packaged", "headless", "relaunched"),
    [
        ("linux", False, False, False, False),
        ("darwin", True, False, False, False),
        ("darwin", False, True, False, False),
        ("darwin", False, False, True, False),
        ("darwin", False, False, False, True),
    ],
)
def test_macos_relaunch_skips_inapplicable_processes(
    monkeypatch: pytest.MonkeyPatch,
    platform: str,
    frozen: bool,
    packaged: bool,
    headless: bool,
    relaunched: bool,
) -> None:
    monkeypatch.setattr(desktop.sys, "platform", platform)
    monkeypatch.setattr(desktop.sys, "frozen", frozen, raising=False)
    if packaged:
        monkeypatch.setattr(desktop.sys, "_MEIPASS", "/bundle", raising=False)
    else:
        monkeypatch.delattr(desktop.sys, "_MEIPASS", raising=False)
    monkeypatch.setenv(desktop.MACOS_HEADLESS_MARKER, "1" if headless else "0")
    monkeypatch.setenv(desktop.MACOS_RELAUNCH_MARKER, "1" if relaunched else "0")
    monkeypatch.setattr(
        desktop,
        "configure_macos_app_bundle",
        lambda: pytest.fail("a skipped launch must not create an app bundle"),
    )

    assert desktop.relaunch_with_macos_app_identity() is False


def test_default_window_is_wide_but_not_sensorius_full_width(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in (
        "CAELUS_GUI_WIDTH",
        "CAELUS_GUI_HEIGHT",
        "CAELUS_GUI_X",
        "CAELUS_GUI_Y",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(desktop, "_available_screen_size", lambda: None)

    assert desktop._window_geometry() == {
        "width": 1600,
        "height": 1000,
        "x": None,
        "y": None,
    }


def test_geometry_overrides_are_clamped_to_the_display(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CAELUS_GUI_WIDTH", "1800")
    monkeypatch.setenv("CAELUS_GUI_HEIGHT", "1200")
    monkeypatch.setenv("CAELUS_GUI_X", "12")
    monkeypatch.setenv("CAELUS_GUI_Y", "40")
    monkeypatch.setattr(desktop, "_available_screen_size", lambda: (1366, 768))

    assert desktop._window_geometry() == {
        "width": 1366,
        "height": 768,
        "x": 12,
        "y": 40,
    }


def test_health_probe_uses_the_direct_no_proxy_opener(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = []

    class Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    opener = SimpleNamespace(
        open=lambda url, timeout: (calls.append((url, timeout)), Response())[1]
    )
    monkeypatch.setattr(desktop, "_direct_opener", opener)

    assert desktop._is_healthy("http://127.0.0.1:8767/", timeout=2.5) is True
    assert calls == [("http://127.0.0.1:8767/healthz", 2.5)]


def test_gui_starts_and_stops_only_the_server_it_owns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list = []
    fake_webview, _ = _fake_webview(calls)
    process = FakeProcess()
    monkeypatch.setitem(sys.modules, "webview", fake_webview)
    monkeypatch.setattr(desktop.sys, "platform", "darwin")
    monkeypatch.setattr(desktop, "_is_healthy", lambda _url: False)
    monkeypatch.setattr(desktop, "_wait_for_health", lambda _url, _process: True)
    monkeypatch.setattr(desktop, "_start_server", lambda: process)
    monkeypatch.setattr(desktop, "_available_screen_size", lambda: None)
    monkeypatch.delenv("CAELUS_GUI_URL", raising=False)

    assert desktop.main() == 0
    assert process.terminated is True
    assert calls[0][0] == "create"
    assert calls[0][2]["width"] == 1600
    assert calls[0][2]["min_size"] == (1100, 700)
    assert calls[1:] == [("expose", "choose_archive_folder"), ("start", (), {})]


def test_gui_cleans_up_orphans_after_attaching_to_an_existing_server(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list = []
    fake_webview, _ = _fake_webview(calls)
    monkeypatch.setitem(sys.modules, "webview", fake_webview)
    monkeypatch.setattr(desktop.sys, "platform", "darwin")
    monkeypatch.setattr(desktop, "_is_healthy", lambda _url: True)
    monkeypatch.setattr(desktop, "_wait_for_health", lambda _url, process: process is None)
    monkeypatch.setattr(
        desktop,
        "_start_server",
        lambda: pytest.fail("an existing server must not be replaced"),
    )
    monkeypatch.setattr(desktop, "_available_screen_size", lambda: None)
    monkeypatch.delenv("CAELUS_GUI_URL", raising=False)
    snapshots = iter([[], [12345]])
    monkeypatch.setattr(desktop, "_orphaned_server_pids", lambda: next(snapshots))
    monkeypatch.setattr(desktop.os, "kill", lambda pid, sig: calls.append(("stop", pid, sig)))

    assert desktop.main() == 0
    assert calls[-2] == ("start", (), {})
    assert calls[-1] == ("stop", 12345, signal.SIGTERM)


def test_orphan_scan_requires_same_user_installation_and_abandoned_parent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    root = tmp_path / "Application Support" / "Caelus"
    script = root / "Caelus.py"
    interpreter = tmp_path / "Python Framework" / "Python"
    interpreter.parent.mkdir()
    interpreter.touch()
    command = f"{interpreter} {script}"
    snapshot = "\n".join([
        f"101 1 501 {command}",
        f"102 1 501 {command}",
        f"103 42 501 {command}",  # Server still has an owner.
        f"104 1 502 {command}",  # Another user.
        "105 1 501 /usr/bin/python3 /another/Caelus.py",
        f"106 1 501 /bin/sh -c {command}",
        f"107 1 501 {command} --other-argument",
        "invalid output",
    ])
    monkeypatch.setattr(desktop, "PROJECT_ROOT", root)
    monkeypatch.setattr(desktop.os, "getuid", lambda: 501)
    monkeypatch.setattr(
        desktop.subprocess, "run", lambda *args, **kwargs: SimpleNamespace(stdout=snapshot),
    )

    assert _orphaned_server_pids() == [101, 102]


def test_startup_waits_for_orphan_exit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(desktop.sys, "platform", "darwin")
    monkeypatch.delenv("CAELUS_GUI_URL", raising=False)
    monkeypatch.setattr(desktop, "_orphaned_server_pids", lambda: [101])
    signals = []

    def kill(pid, sig):
        signals.append((pid, sig))
        if sig == 0:
            raise ProcessLookupError()

    monkeypatch.setattr(desktop.os, "kill", kill)
    assert desktop._stop_orphaned_servers(wait=True)
    assert signals == [(101, signal.SIGTERM), (101, 0)]


def test_startup_refuses_to_attach_when_orphan_cannot_stop(monkeypatch, capsys):
    monkeypatch.setattr(desktop.sys, "platform", "darwin")
    monkeypatch.delenv("CAELUS_GUI_URL", raising=False)
    monkeypatch.setattr(desktop, "_orphaned_server_pids", lambda: [101])
    monkeypatch.setattr(desktop.os, "kill", lambda *args: None)
    times = iter([0, 11])
    monkeypatch.setattr(desktop.time, "monotonic", lambda: next(times))
    assert not desktop._stop_orphaned_servers(wait=True)
    assert "startup cancelled" in capsys.readouterr().err


def test_native_quit_notification_invokes_cleanup_and_unregisters(monkeypatch):
    notifications = []
    callbacks = []
    removed = []
    observer = object()

    def register(name, source, queue, callback):
        notifications.append(name)
        callbacks.append(callback)
        return observer

    center = SimpleNamespace(
        addObserverForName_object_queue_usingBlock_=register,
        removeObserver_=removed.append,
    )
    monkeypatch.setitem(sys.modules, "AppKit", SimpleNamespace(
        NSApplicationWillTerminateNotification="will-terminate",
    ))
    monkeypatch.setitem(sys.modules, "Foundation", SimpleNamespace(
        NSNotificationCenter=SimpleNamespace(defaultCenter=lambda: center),
    ))
    calls = []
    assert _register_macos_quit_cleanup(lambda: calls.append("cleanup")) is observer
    callbacks[0](None)
    assert calls == ["cleanup"]
    assert notifications == ["will-terminate"]
    _remove_macos_quit_cleanup(observer)
    assert removed == [observer]


def test_native_quit_stops_server_before_webview_returns(monkeypatch):
    calls = []
    webview, _ = _fake_webview(calls)
    process = FakeProcess()
    callbacks = []
    monkeypatch.setitem(sys.modules, "webview", webview)
    monkeypatch.setattr(desktop.sys, "platform", "darwin")
    monkeypatch.delenv("CAELUS_GUI_URL", raising=False)
    monkeypatch.setattr(desktop, "_is_healthy", lambda url: False)
    monkeypatch.setattr(desktop, "_wait_for_health", lambda *args: True)
    monkeypatch.setattr(desktop, "_start_server", lambda: process)
    monkeypatch.setattr(desktop, "_available_screen_size", lambda: None)
    monkeypatch.setattr(desktop, "_register_macos_quit_cleanup", callbacks.append)

    def native_quit():
        callbacks[0]()
        assert process.terminated

    webview.start = native_quit
    assert desktop.main() == 0


@pytest.mark.parametrize("platform,remote", [("win32", False), ("darwin", True)])
def test_orphan_cleanup_skips_remote_and_unsupported_process_scans(
    monkeypatch: pytest.MonkeyPatch, platform: str, remote: bool,
) -> None:
    monkeypatch.setattr(desktop.sys, "platform", platform)
    monkeypatch.delenv("CAELUS_GUI_URL", raising=False)
    if remote:
        monkeypatch.setenv("CAELUS_GUI_URL", "http://another-server:8767")
    monkeypatch.setattr(
        desktop, "_orphaned_server_pids", lambda: pytest.fail("must not scan"),
    )

    desktop._stop_orphaned_servers()


def test_orphan_cleanup_handles_exited_process_and_reports_failures(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(desktop.sys, "platform", "darwin")
    monkeypatch.delenv("CAELUS_GUI_URL", raising=False)
    monkeypatch.setattr(desktop, "_orphaned_server_pids", lambda: [101, 102, 103])
    stopped = []

    def stop(pid, sig):
        if pid == 101:
            raise ProcessLookupError()
        if pid == 102:
            raise PermissionError("denied")
        stopped.append(pid)

    monkeypatch.setattr(desktop.os, "kill", stop)
    desktop._stop_orphaned_servers()
    assert stopped == [103]
    assert "could not stop orphaned server 102" in capsys.readouterr().err

    def failed_scan():
        raise subprocess.TimeoutExpired("ps", 5)

    monkeypatch.setattr(desktop, "_orphaned_server_pids", failed_scan)
    desktop._stop_orphaned_servers()
    assert "could not check for orphaned servers" in capsys.readouterr().err


def test_linux_uses_gtk_and_installs_matching_desktop_identity(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    identity_calls = []
    fake_glib = SimpleNamespace(
        set_prgname=lambda value: identity_calls.append(("prgname", value)),
        set_application_name=lambda value: identity_calls.append(("name", value)),
    )
    fake_gi = ModuleType("gi")
    fake_gi.__path__ = []
    fake_repository = ModuleType("gi.repository")
    fake_repository.GLib = fake_glib
    monkeypatch.setitem(sys.modules, "gi", fake_gi)
    monkeypatch.setitem(sys.modules, "gi.repository", fake_repository)
    monkeypatch.setattr(desktop.sys, "platform", "linux")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))

    desktop_path = desktop.configure_linux_app_identity()

    assert identity_calls == [
        ("prgname", desktop.LINUX_APP_ID),
        ("name", "Caelus"),
    ]
    assert desktop_path == tmp_path / "applications" / f"{desktop.LINUX_APP_ID}.desktop"
    text = desktop_path.read_text(encoding="utf-8")
    assert "Name=Caelus\n" in text
    assert f"Icon={desktop.LINUX_APP_ID}\n" in text
    assert f"StartupWMClass={desktop.LINUX_APP_ID}\n" in text


@pytest.mark.parametrize(
    ("model", "codename", "software_rendering"),
    [
        ("Raspberry Pi 5 Model B", "trixie", True),
        ("Raspberry Pi 4 Model B", "bookworm", False),
        ("Generic Linux PC", "trixie", False),
    ],
)
def test_linux_renderer_defaults(monkeypatch, model, codename, software_rendering):
    monkeypatch.setattr(desktop.Path, "read_text", lambda *_args, **_kwargs: model)
    monkeypatch.setattr(desktop.platform, "freedesktop_os_release", lambda: {"VERSION_CODENAME": codename})
    monkeypatch.delenv("WEBKIT_SKIA_ENABLE_CPU_RENDERING", raising=False)
    monkeypatch.delenv("GDK_BACKEND", raising=False)
    monkeypatch.setenv("WEBKIT_DISABLE_DMABUF_RENDERER", "0")

    desktop._configure_linux_rendering()

    assert desktop.os.environ["GDK_BACKEND"] == "wayland,x11"
    assert desktop.os.environ.get("WEBKIT_SKIA_ENABLE_CPU_RENDERING") == ("1" if software_rendering else None)
    assert desktop.os.environ["WEBKIT_DISABLE_DMABUF_RENDERER"] == "0"

    monkeypatch.delenv("WEBKIT_DISABLE_DMABUF_RENDERER")
    desktop._configure_linux_rendering()
    assert desktop.os.environ.get("WEBKIT_DISABLE_DMABUF_RENDERER") == ("1" if software_rendering else None)


def test_linux_launcher_passes_the_native_icon_to_gtk(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list = []
    fake_webview, _ = _fake_webview(calls)
    monkeypatch.setitem(sys.modules, "webview", fake_webview)
    monkeypatch.setattr(desktop.sys, "platform", "linux")
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setattr(desktop, "configure_linux_app_identity", lambda: None)
    monkeypatch.setattr(desktop, "_is_healthy", lambda _url: True)
    monkeypatch.setattr(desktop, "_wait_for_health", lambda _url, _process: True)
    monkeypatch.setattr(desktop, "_available_screen_size", lambda: None)

    assert desktop.main() == 0
    assert calls[-1] == (
        "start",
        (),
        {"gui": "gtk", "icon": str(desktop.DESKTOP_ICON_PATH)},
    )


def test_windows_launcher_applies_ico_to_native_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list = []
    fake_webview, window = _fake_webview(calls)
    icon_instances = []

    class FakeIcon:
        def __init__(self, path: str) -> None:
            icon_instances.append(path)

    drawing = ModuleType("System.Drawing")
    drawing.Icon = FakeIcon
    monkeypatch.setitem(sys.modules, "webview", fake_webview)
    monkeypatch.setitem(sys.modules, "System.Drawing", drawing)
    monkeypatch.setattr(desktop.sys, "platform", "win32")
    monkeypatch.setattr(desktop, "_is_healthy", lambda _url: True)
    monkeypatch.setattr(desktop, "_wait_for_health", lambda _url, _process: True)
    monkeypatch.setattr(desktop, "_available_screen_size", lambda: None)

    assert desktop.main() == 0
    handler = window.events.shown.handlers[0]
    handler()
    assert icon_instances == [str(desktop.WINDOWS_ICON_PATH)]
    assert isinstance(window.native.Icon, FakeIcon)


def test_macos_icon_callback_sets_the_nsapplication_icon(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = []
    icon = object()

    class FakeNSImage:
        @classmethod
        def alloc(cls):
            return cls()

        def initWithContentsOfFile_(self, path: str):
            calls.append(("load", path))
            return icon

    fake_application = SimpleNamespace(
        setApplicationIconImage_=lambda value: calls.append(("set", value))
    )
    fake_nsapplication = SimpleNamespace(
        sharedApplication=lambda: fake_application
    )
    appkit = ModuleType("AppKit")
    appkit.NSApplication = fake_nsapplication
    appkit.NSImage = FakeNSImage
    app_helper = SimpleNamespace(callAfter=lambda callback: callback())
    pyobjc_tools = ModuleType("PyObjCTools")
    pyobjc_tools.AppHelper = app_helper
    monkeypatch.setitem(sys.modules, "AppKit", appkit)
    monkeypatch.setitem(sys.modules, "PyObjCTools", pyobjc_tools)

    desktop.set_macos_app_icon()

    assert calls == [
        ("load", str(desktop.DESKTOP_ICON_PATH)),
        ("set", icon),
    ]
