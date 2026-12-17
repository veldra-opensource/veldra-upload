"""Vérifie une relance réelle avec l'environnement d'un parent PyInstaller."""

import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import veldra_update


def verify_restart(executable: Path) -> None:
    launch = subprocess.Popen

    def wait_for_child(*args, **kwargs):
        with launch(*args, **kwargs) as child:
            try:
                status = child.wait(timeout=90)
            except subprocess.TimeoutExpired:
                child.kill()
                raise
            if status:
                raise RuntimeError(f"Échec du démarrage du bureau : {executable}")
            return child

    inherited = {
        "_PYI_ARCHIVE_FILE": str(executable),
        "_PYI_PARENT_PROCESS_LEVEL": "1",
        "PYINSTALLER_RESET_ENVIRONMENT": "0",
    }
    with patch.dict(os.environ, inherited), patch("subprocess.Popen", side_effect=wait_for_child):
        os.environ.pop("_PYI_APPLICATION_HOME_DIR", None)
        with patch.object(veldra_update.os, "_exit") as leave_parent:
            veldra_update.restart(executable, ["--verifier-bureau"])
            leave_parent.assert_called_once_with(0)
    print(f"Relance vérifiée : {executable}", flush=True)


if __name__ == "__main__":
    for argument in sys.argv[1:]:
        verify_restart(Path(argument).resolve(strict=True))
