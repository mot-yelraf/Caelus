"""Build the importable macOS workflow using Apple's Shortcut signing service."""

import plistlib
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
PLAYBACK_URL = "caelus-shortcuts://play-announcements"
URL_ACTION_ID = "8183AB62-CBEB-4328-B806-1F7A27A4E057"


def main() -> None:
    """Sign a workflow that opens Caelus playback using built-in Shortcuts actions."""
    workflow = {
        "WFWorkflowName": "Get Caelus Forecast",
        "WFWorkflowClientVersion": "2606.0.0",
        "WFWorkflowMinimumClientVersion": 900,
        "WFWorkflowMinimumClientVersionString": "900",
        "WFWorkflowIcon": {"WFWorkflowIconGlyphNumber": 59511, "WFWorkflowIconStartColor": 946986751},
        "WFWorkflowTypes": [],
        "WFWorkflowInputContentItemClasses": [],
        "WFWorkflowOutputContentItemClasses": [],
        "WFWorkflowImportQuestions": [],
        "WFWorkflowActions": [
            {
                "WFWorkflowActionIdentifier": "is.workflow.actions.url",
                "WFWorkflowActionParameters": {"WFURLActionURL": PLAYBACK_URL, "UUID": URL_ACTION_ID},
            },
            {
                "WFWorkflowActionIdentifier": "is.workflow.actions.openurl",
                "WFWorkflowActionParameters": {
                    "Show-WFInput": True,
                    "WFInput": {
                        "WFSerializationType": "WFTextTokenAttachment",
                        "Value": {
                            "Type": "ActionOutput",
                            "OutputUUID": URL_ACTION_ID,
                            "OutputName": "URL",
                        },
                    },
                },
            },
        ],
    }
    with TemporaryDirectory(prefix="caelus-shortcut-") as directory:
        source = Path(directory) / "Get Caelus Forecast.shortcut"
        source.write_bytes(plistlib.dumps(workflow, fmt=plistlib.FMT_BINARY))
        output = ROOT / "static/launchers/Get Caelus Forecast.shortcut"
        subprocess.run([
            "/usr/bin/shortcuts", "sign", "--mode", "anyone", "--input", str(source),
            "--output", str(output),
        ], check=True)


if __name__ == "__main__":
    main()
