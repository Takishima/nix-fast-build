"""Regression test: SIGTERM must stop running builds like Ctrl-C does."""

import json
import signal
import subprocess
import sys
from pathlib import Path

from .command import Command


def test_sigterm_stops_build(tmp_path: Path, command: Command, test_root: Path) -> None:
    job = {
        "attr": "hello",
        "drvPath": "/nix/store/fake.drv",
        "outputs": {"out": "/nix/store/fake"},
    }
    fake_eval = tmp_path / "nix-eval-jobs"
    fake_eval.write_text(f"#!/usr/bin/env bash\necho '{json.dumps(job)}'\n")
    fake_eval.chmod(0o755)
    # nix stand-in whose build never finishes on its own.
    fake_nix = tmp_path / "nix"
    fake_nix.write_text(
        """#!/usr/bin/env bash
case " $* " in
  *" config show "*) echo '{}' ;;
  *" build "*) echo building; exec sleep 600 ;;
esac
"""
    )
    fake_nix.chmod(0o755)

    proc = command.run(
        [
            sys.executable,
            str(test_root.parent / "bin" / "nix-fast-build"),
            "--nix",
            str(fake_nix),
            "--nix-eval-jobs",
            str(fake_eval),
            "--max-jobs",
            "1",
            "--no-nom",
        ],
        stdout=subprocess.PIPE,
    )
    assert proc.stdout is not None
    assert proc.stdout.readline() == "building\n"

    proc.send_signal(signal.SIGTERM)
    # The build inherited our stdout, so EOF means it is gone as well. An
    # orphaned build keeps the pipe open and this times out.
    proc.communicate(timeout=10)
    assert proc.returncode == 1
