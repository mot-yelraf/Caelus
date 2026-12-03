import asyncio
import os
import plistlib
import socket
import stat
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import urlsplit

import pytest

from caelus import launch_icons
from caelus.siri import APPLE_SHORTCUT_COMPANION, SHORTCUT_INSTALL_NAME, SiriPlayback
from scripts import build_macos_shortcut


def test_imported_shortcut_uses_builtin_url_actions_for_caelus(monkeypatch, tmp_path):
    bundle_info = build_macos_shortcut.ROOT / APPLE_SHORTCUT_COMPANION / "Contents" / "Info.plist"
    scheme = plistlib.loads(bundle_info.read_bytes())["CFBundleURLTypes"][0]["CFBundleURLSchemes"][0]

    def check_signing_input(args, *, check):
        assert check
        path = Path(args[args.index("--input") + 1])
        workflow = plistlib.loads(path.read_bytes())
        assert workflow["WFWorkflowName"] == "Get Caelus Forecast"
        url_action, open_action = workflow["WFWorkflowActions"]
        assert url_action["WFWorkflowActionIdentifier"] == "is.workflow.actions.url"
        assert open_action["WFWorkflowActionIdentifier"] == "is.workflow.actions.openurl"
        url_parameters = url_action["WFWorkflowActionParameters"]
        url = urlsplit(url_parameters["WFURLActionURL"])
        assert url.geturl() == f"{scheme}://play-announcements"
        open_input = open_action["WFWorkflowActionParameters"]["WFInput"]
        assert open_input["WFSerializationType"] == "WFTextTokenAttachment"
        assert open_input["Value"] == {
            "Type": "ActionOutput",
            "OutputUUID": url_parameters["UUID"],
            "OutputName": "URL",
        }

    monkeypatch.setattr(build_macos_shortcut, "ROOT", tmp_path)
    monkeypatch.setattr(build_macos_shortcut.subprocess, "run", check_signing_input)
    build_macos_shortcut.main()


@pytest.mark.skipif(not hasattr(socket, "AF_UNIX"), reason="requires a Unix socket")
@pytest.mark.skipif(os.name == "nt", reason="same-user Mac control uses Unix permissions")
def test_mac_action_uses_same_queue_and_only_accepts_playback():
    async def call(path, payload):
        reader, writer = await asyncio.open_unix_connection(path)
        writer.write(payload)
        await writer.drain()
        try:
            return await reader.readline()
        finally:
            writer.close()
            await writer.wait_closed()

    async def exercise(directory):
        path = Path(directory) / "private" / "play.sock"
        settings = SimpleNamespace(announcement_voice="female")
        enqueue = Mock(side_effect=[2, None, ValueError(), ValueError(), RuntimeError()])
        scheduler = SimpleNamespace(enqueue_enabled=enqueue, state=SimpleNamespace(settings=settings))
        server = SiriPlayback(scheduler, path)
        await server.start()
        try:
            assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
            assert stat.S_IMODE(path.stat().st_mode) == 0o600
            assert await call(path, b"settings\n") == b""
            competing = SiriPlayback(scheduler, path)
            await competing.start()
            assert competing.server is None
            assert await call(path, b"play\n") == b"queued\n"
            assert await call(path, b"play\n") == b"busy\n"
            assert await call(path, b"play\n") == b"no-announcements\n"
            settings.announcement_voice = "none"
            assert await call(path, b"play\n") == b"voice-disabled\n"
            assert await call(path, b"play\n") == b"unavailable\n"
            assert enqueue.call_count == 5
        finally:
            await server.stop()
        assert not path.exists()

    # macOS sockaddr_un has a short pathname limit, so avoid the long pytest temp prefix.
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="caelus-socket-") as directory:
        asyncio.run(exercise(directory))


def test_mac_installer_registers_bundled_app_intent_and_preserves_unrelated_apps(monkeypatch, tmp_path):
    home, runtime = tmp_path / "home", tmp_path / "runtime"
    source = runtime / APPLE_SHORTCUT_COMPANION / "Contents"
    source.mkdir(parents=True)
    (source / "Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier": launch_icons.MACOS_SHORTCUT_ID}))
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setattr(launch_icons.platform, "mac_ver", lambda: ("13.0", (), ""))
    run = Mock()
    monkeypatch.setattr(launch_icons.subprocess, "run", run)

    target = launch_icons.write_macos_shortcut_companion(runtime)
    assert target == home / "Applications" / SHORTCUT_INSTALL_NAME
    assert (target / "Contents" / "Info.plist").read_bytes() == (source / "Info.plist").read_bytes()
    assert run.call_args_list[0].args[0][0] == "/usr/bin/codesign"
    assert run.call_args_list[1].args[0] == [str(launch_icons.MACOS_LAUNCH_SERVICES), "-f", str(target)]

    (target / "Contents" / "Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier": "com.other.App"}))
    with pytest.raises(FileExistsError):
        launch_icons.write_macos_shortcut_companion(runtime)
