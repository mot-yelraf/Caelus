import os
import runpy
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from packaging.requirements import Requirement
from packaging.version import Version

import caelus.app


ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    ("configured_host", "expected_host"),
    [(None, "0.0.0.0"), ("127.0.0.1", "127.0.0.1")],
)
def test_runtime_listens_on_the_lan_with_a_host_override(
    monkeypatch: pytest.MonkeyPatch, configured_host: str | None, expected_host: str
) -> None:
    calls: list[dict[str, object]] = []
    fake_app = object()
    fake_uvicorn = SimpleNamespace(
        run=lambda app, **kwargs: calls.append({"app": app, **kwargs})
    )
    monkeypatch.setattr(caelus.app, "create_app", lambda: fake_app)
    monkeypatch.setitem(sys.modules, "uvicorn", fake_uvicorn)
    monkeypatch.delenv("CAELUS_HTTP_HOST", raising=False)
    if configured_host is not None:
        monkeypatch.setenv("CAELUS_HTTP_HOST", configured_host)

    runpy.run_path(str(ROOT / "Caelus.py"), run_name="__main__")

    assert calls == [{"app": fake_app, "host": expected_host, "port": 8767, "log_level": "info"}]


def test_application_uses_lifespan_instead_of_removed_fastapi_event_helpers() -> None:
    source = (ROOT / "caelus" / "app.py").read_text(encoding="utf-8")

    assert "lifespan=lifespan" in source
    assert ".add_event_handler(" not in source


def test_unix_installer_and_launcher_have_valid_bash_syntax() -> None:
    for name in ("install.sh", "run_caelus.sh", "run_caelus_gui.sh", "scripts/build_macos_launcher.sh"):
        result = subprocess.run(
            ["bash", "-n", str(ROOT / name)],
            capture_output=True,
            check=False,
            text=True,
        )
        assert result.returncode == 0, result.stderr


def test_unix_installer_preserves_runtime_state_and_uses_private_venv() -> None:
    script = (ROOT / "install.sh").read_text(encoding="utf-8")

    assert 'DEFAULT_INSTALL_DIR="${HOME}/Caelus"' in script
    assert 'INSTALL_STATE_FILE="${INSTALL_STATE_DIR}/install-location"' in script
    assert 'choose_install_location()' in script
    assert 'resolve_selected_install_dir()' in script
    assert 'choose folder with prompt "Choose the Caelus folder or a parent folder.' in script
    assert 'zenity --file-selection --directory' in script
    assert 'from tkinter import filedialog' in script
    assert '[ "${CAELUS_INSTALL_DIR+x}" = "x" ]' in script
    assert 'mkdir -p "$INSTALL_DIR"' in script
    assert '"$PYTHON_BIN" -m venv "$INSTALL_DIR/.venv"' in script
    assert '"$PYTHON_BIN" -m venv --system-site-packages "$INSTALL_DIR/.venv"' in script
    assert '"$INSTALL_DIR/.venv/bin/python" -m pip install' in script
    assert 'cp "$SOURCE_DIR/run_caelus_gui.sh"' in script
    assert 'cp "$SOURCE_DIR/data' not in script
    assert 'rm -' not in script


def test_unix_install_layout_is_idempotent_and_preserves_data(tmp_path) -> None:
    fake_python = tmp_path / "fake-python"
    fake_python.write_text(
        """#!/usr/bin/env bash
set -eu
if [ "${1:-}" = "-m" ] && [ "${2:-}" = "venv" ]; then
  for argument in "$@"; do venv_path="$argument"; done
  mkdir -p "$venv_path/bin"
  cp "$0" "$venv_path/bin/python"
  chmod +x "$venv_path/bin/python"
fi
exit 0
""",
        encoding="utf-8",
    )
    fake_python.chmod(0o755)
    fake_espeak = tmp_path / "espeak-ng"
    fake_espeak.write_text("#!/bin/sh\nexit 0\n")
    fake_espeak.chmod(0o755)
    runtime = tmp_path / "runtime"
    environment = {
        **os.environ,
        "CAELUS_INSTALL_DIR": str(runtime),
        "CAELUS_PYTHON": str(fake_python),
        "XDG_CONFIG_HOME": str(tmp_path / "config"),
        "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
    }

    subprocess.run(
        [str(ROOT / "install.sh")],
        check=True,
        capture_output=True,
        env=environment,
        text=True,
    )
    marker = runtime / "data" / "preserve-me.txt"
    marker.write_text("historical data", encoding="utf-8")
    subprocess.run(
        [str(ROOT / "install.sh")],
        check=True,
        capture_output=True,
        env=environment,
        text=True,
    )

    assert (runtime / ".venv" / "bin" / "python").exists()
    assert (runtime / "caelus" / "app.py").exists()
    assert (runtime / "static" / "dashboard.js").exists()
    assert (runtime / "templates" / "dashboard.html").exists()
    assert (runtime / "run_caelus.sh").stat().st_mode & 0o111
    assert (runtime / "run_caelus_gui.sh").stat().st_mode & 0o111
    assert (runtime / "caelus" / "desktop.py").exists()
    assert (runtime / "static" / "icons" / "caelus-desktop-icon.png").exists()
    assert (runtime / "static" / "icons" / "caelus-desktop-icon.icns").exists()
    assert marker.read_text(encoding="utf-8") == "historical data"
    assert (tmp_path / "config" / "caelus" / "install-location").read_text(encoding="utf-8").strip() == str(runtime)


def test_unix_installer_reuses_remembered_location_without_a_gui(tmp_path) -> None:
    fake_python = tmp_path / "fake-python"
    fake_python.write_text(
        """#!/usr/bin/env bash
set -eu
if [ "${1:-}" = "-m" ] && [ "${2:-}" = "venv" ]; then
  for argument in "$@"; do venv_path="$argument"; done
  mkdir -p "$venv_path/bin"
  cp "$0" "$venv_path/bin/python"
  chmod +x "$venv_path/bin/python"
fi
exit 0
""",
        encoding="utf-8",
    )
    fake_python.chmod(0o755)
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    fake_uname = fake_bin / "uname"
    fake_uname.write_text("#!/usr/bin/env bash\nprintf 'TestOS\\n'\n", encoding="utf-8")
    fake_uname.chmod(0o755)
    remembered_runtime = tmp_path / "remembered" / "Caelus"
    state_file = tmp_path / "config" / "caelus" / "install-location"
    state_file.parent.mkdir(parents=True)
    state_file.write_text(f"{remembered_runtime}\n", encoding="utf-8")
    environment = {
        **os.environ,
        "CAELUS_PYTHON": str(fake_python),
        "XDG_CONFIG_HOME": str(tmp_path / "config"),
        "PATH": f"{fake_bin}{os.pathsep}{os.environ['PATH']}",
    }
    environment.pop("CAELUS_INSTALL_DIR", None)

    result = subprocess.run(
        [str(ROOT / "install.sh")],
        check=True,
        capture_output=True,
        env=environment,
        text=True,
    )

    assert f"using {remembered_runtime}" in result.stdout
    assert (remembered_runtime / "Caelus.py").is_file()
    assert state_file.read_text(encoding="utf-8").strip() == str(remembered_runtime)


@pytest.mark.parametrize("select_existing_caelus", [False, True])
def test_macos_installer_uses_native_folder_selection(
    tmp_path, select_existing_caelus: bool
) -> None:
    fake_python = tmp_path / "fake-python"
    fake_python.write_text(
        """#!/usr/bin/env bash
set -eu
if [ "${1:-}" = "-m" ] && [ "${2:-}" = "venv" ]; then
  for argument in "$@"; do venv_path="$argument"; done
  mkdir -p "$venv_path/bin"
  cp "$0" "$venv_path/bin/python"
  chmod +x "$venv_path/bin/python"
fi
exit 0
""",
        encoding="utf-8",
    )
    fake_python.chmod(0o755)
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    for name, content in {
        "uname": "#!/usr/bin/env bash\nprintf 'Darwin\\n'\n",
        "osascript": "#!/usr/bin/env bash\nprintf '%s\\n' \"$TEST_SELECTED_PARENT\"\n",
    }.items():
        executable = fake_bin / name
        executable.write_text(content, encoding="utf-8")
        executable.chmod(0o755)
    selected_location = tmp_path / ("Caelus" if select_existing_caelus else "Applications")
    selected_location.mkdir()
    state_file = tmp_path / "config" / "caelus" / "install-location"
    environment = {
        **os.environ,
        "CAELUS_PYTHON": str(fake_python),
        "XDG_CONFIG_HOME": str(tmp_path / "config"),
        "TEST_SELECTED_PARENT": str(selected_location),
        "PATH": f"{fake_bin}{os.pathsep}{os.environ['PATH']}",
    }
    environment.pop("CAELUS_INSTALL_DIR", None)

    subprocess.run(
        [str(ROOT / "install.sh")],
        check=True,
        capture_output=True,
        env=environment,
        text=True,
    )

    runtime = selected_location if select_existing_caelus else selected_location / "Caelus"
    assert (runtime / "Caelus.py").is_file()
    assert state_file.read_text(encoding="utf-8").strip() == str(runtime)
    assert not (runtime / "caelus" / "Caelus.py").exists()


def test_windows_installer_uses_user_runtime_and_private_venv() -> None:
    installer = (ROOT / "install.ps1").read_text(encoding="utf-8")
    launcher = (ROOT / "run_caelus.cmd").read_text(encoding="utf-8")

    assert 'Join-Path $env:USERPROFILE "Caelus"' in installer
    assert 'System.Windows.Forms.FolderBrowserDialog' in installer
    assert '$InstallStateFile = Join-Path $InstallStateDir "install-location.txt"' in installer
    assert '$PSBoundParameters.ContainsKey("InstallDir")' in installer
    assert '[System.IO.Path]::GetFileName(' in installer
    assert '-ieq "Caelus"' in installer
    assert '$InstallDir = $SelectedLocation' in installer
    assert '$InstallDir = Join-Path $SelectedLocation "Caelus"' in installer
    assert '-m venv (Join-Path $InstallDir ".venv")' in installer
    assert 'pip install --disable-pip-version-check' in installer
    assert 'Copy-Item (Join-Path $SourceDir "data' not in installer
    assert ".venv\\Scripts\\python.exe" in launcher
    assert '"run_caelus_gui.cmd"' in installer
    assert (ROOT / "run_caelus_gui.ps1").is_file()


def test_requirements_are_pinned_and_avoid_native_uvicorn_extras() -> None:
    requirements = (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()

    assert requirements
    assert all("==" in line for line in requirements if line.strip())
    for package in ("uvicorn", "skyfield", "skyfield-data", "pywebview"):
        assert any(line.startswith(f"{package}==") for line in requirements)
    assert not any("uvicorn[standard]" in line for line in requirements)


def test_development_requirements_pin_the_ci_toolchain() -> None:
    requirements = (ROOT / "requirements-dev.txt").read_text(encoding="utf-8").splitlines()

    assert "-r requirements.txt" in requirements
    for package in ("anyio", "httpx2", "playwright", "pytest", "ruff"):
        assert any(line.startswith(f"{package}==") for line in requirements)


def test_pillow_pin_includes_security_fixes() -> None:
    requirements = [
        Requirement(line) for line in (ROOT / "requirements.txt").read_text().splitlines()
        if line.lower().startswith("pillow")
    ]
    assert len(requirements) == 1
    pins = [Version(spec.version) for spec in requirements[0].specifier if spec.operator == "=="]
    assert len(pins) == 1 and pins[0] >= Version("13.0.0")


def test_unix_installer_rejects_python_310_before_writing_runtime(tmp_path) -> None:
    fake_python = tmp_path / "python310"
    fake_python.write_text(
        f"#!{sys.executable}\nimport sys\nsys.version_info = (3, 10, 0)\nexec(sys.argv[2])\n"
    )
    fake_python.chmod(0o755)
    runtime = tmp_path / "runtime"
    result = subprocess.run(
        [str(ROOT / "install.sh")], capture_output=True, text=True,
        env={**os.environ, "CAELUS_PYTHON": str(fake_python), "CAELUS_INSTALL_DIR": str(runtime)},
    )
    assert result.returncode != 0
    assert "Python 3.11 or newer is required" in result.stderr
    assert not runtime.exists()


def test_windows_installer_requires_python_311() -> None:
    installer = (ROOT / "install.ps1").read_text()
    assert "sys.version_info >= (3, 11)" in installer
    assert "Python 3.11 or newer is required" in installer


def test_linux_installer_requires_espeak_before_writing_runtime(tmp_path) -> None:
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    (fake_bin / "dirname").symlink_to("/usr/bin/dirname")
    uname = fake_bin / "uname"
    uname.write_text("#!/bin/sh\nprintf 'Linux\\n'\n")
    uname.chmod(0o755)
    runtime = tmp_path / "runtime"
    result = subprocess.run(
        ["/bin/bash", str(ROOT / "install.sh")], capture_output=True, text=True,
        env={**os.environ, "PATH": str(fake_bin), "CAELUS_PYTHON": sys.executable, "CAELUS_INSTALL_DIR": str(runtime)},
    )
    assert result.returncode != 0
    assert "eSpeak NG is required" in result.stderr
    assert not runtime.exists()


def test_windows_installer_requires_espeak_and_uses_winget() -> None:
    installer = (ROOT / "install.ps1").read_text()
    assert "Get-Command espeak-ng.exe -CommandType Application" in installer
    assert "install --id eSpeak-NG.eSpeak-NG --exact --source winget" in installer
    assert installer.index('throw "eSpeak NG is required.') < installer.index("$Directories = @(")
