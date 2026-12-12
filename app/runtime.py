"""Direct Kali terminal runtime for BountyPilot.

BountyPilot runs inside the user's Kali VM, so terminal commands execute directly
on that Kali environment. Authorization, mission state, evidence capture and
process termination remain owned by BountyPilot.
"""
from __future__ import annotations

from dataclasses import dataclass
import os
import shutil
from pathlib import Path


class RuntimeUnavailable(RuntimeError):
    """The direct Kali shell cannot be constructed."""

    code = "DIRECT_RUNTIME_UNAVAILABLE"

    def __init__(self, reason: str, detail: str = "") -> None:
        self.reason = reason
        self.detail = detail
        super().__init__(reason if not detail else f"{reason}: {detail}")

    def as_dict(self) -> dict[str, str]:
        result = {"code": self.code, "reason": self.reason}
        if self.detail:
            result["detail"] = self.detail
        return result


@dataclass(frozen=True)
class DirectTerminalInvocation:
    """Prepared argv for the direct Kali shell; it has not been started."""

    argv: tuple[str, ...]
    runtime_path: str
    working_directory: Path
    execution_mode: str = "direct-kali"
    authorization_notice: str = (
        "Command executes directly on the BountyPilot Kali host. "
        "BountyPilot target/action authorization remains enforced before execution; "
        "host changes occur directly in this Kali VM."
    )


def _shell_path() -> str:
    shell = shutil.which("bash")
    if not shell or not Path(shell).exists():
        raise RuntimeUnavailable("BASH_NOT_FOUND", "BountyPilot requires /bin/bash on Kali")
    return shell


def direct_working_directory(workspace_roots: list[str] | tuple[str, ...] | None = None) -> Path:
    """Select the first existing configured Kali workspace, falling back to $HOME."""
    candidates = [str(x).strip() for x in (workspace_roots or []) if str(x).strip()]
    candidates.extend([os.path.expanduser("~/"), "/home/kali", "/tmp"])
    for candidate in candidates:
        path = Path(candidate).expanduser()
        try:
            if path.is_dir():
                return path.resolve()
        except OSError:
            continue
    raise RuntimeUnavailable("WORKING_DIRECTORY_NOT_FOUND", "No usable Kali working directory is available")


def build_terminal_invocation(
    program_id: str,
    command: str,
    *,
    workspace_roots: list[str] | tuple[str, ...] | None = None,
    **_ignored,
) -> DirectTerminalInvocation:
    """Construct the direct Kali bash invocation without starting it.

    ``program_id`` is accepted so the caller retains the authoritative Program
    boundary in the audit path; it is deliberately not used as a filesystem path.
    """
    if not str(program_id or ""):
        raise RuntimeUnavailable("PROGRAM_ID_REQUIRED")
    if not isinstance(command, str):
        raise TypeError("command must be a string")
    shell = _shell_path()
    cwd = direct_working_directory(workspace_roots)
    return DirectTerminalInvocation(
        argv=(shell, "-lc", command),
        runtime_path=shell,
        working_directory=cwd,
    )


def runtime_configuration() -> dict[str, object]:
    """Describe the live execution mode without probing or starting a shell."""
    try:
        shell = _shell_path()
        cwd = direct_working_directory([os.path.expanduser(x.strip()) for x in os.getenv("WORKSPACE_ROOTS", "/home/kali").split(",") if x.strip()])
    except RuntimeUnavailable as exc:
        return {
            "configured": False,
            "runtime_available": False,
            "execution_mode": "direct-kali",
            "runtime_name": "bash",
            "working_directory": "",
            "detail": exc.detail or exc.reason,
        }
    return {
        "configured": True,
        "runtime_available": True,
        "execution_mode": "direct-kali",
        "runtime_name": Path(shell).name,
        "working_directory": str(cwd),
        "detail": "Terminal commands execute directly on the current Kali environment.",
    }
