import os
from pathlib import Path

import pytest

from app.runtime import RuntimeUnavailable, build_terminal_invocation, direct_working_directory, runtime_configuration


def test_direct_runtime_builds_bash_invocation_and_keeps_command_unchanged(tmp_path):
    command = "printf 'literal ; && $(id)'; curl https://example.invalid/x"
    built = build_terminal_invocation("program-alpha", command, workspace_roots=[str(tmp_path)])
    assert built.argv[-3:] == (built.runtime_path, "-lc", command)
    assert built.execution_mode == "direct-kali"
    assert built.working_directory == tmp_path.resolve()
    assert built.runtime_path.endswith("bash")
    assert "directly" in built.authorization_notice.lower()


def test_program_id_is_required_but_not_used_as_a_path(tmp_path):
    with pytest.raises(RuntimeUnavailable) as exc:
        build_terminal_invocation("", "echo ok", workspace_roots=[str(tmp_path)])
    assert exc.value.reason == "PROGRAM_ID_REQUIRED"


def test_direct_working_directory_uses_first_existing_workspace(tmp_path):
    chosen = direct_working_directory([str(tmp_path / "missing"), str(tmp_path)])
    assert chosen == tmp_path.resolve()


def test_runtime_configuration_reports_direct_kali_without_container_setup(monkeypatch, tmp_path):
    monkeypatch.setenv("WORKSPACE_ROOTS", str(tmp_path))
    result = runtime_configuration()
    assert result["execution_mode"] == "direct-kali"
    assert result["runtime_name"] == "bash"
    assert result["configured"] is True
    assert result["runtime_available"] is True
    assert result["working_directory"] == str(tmp_path.resolve())


def test_missing_bash_is_reported(monkeypatch):
    import app.runtime as runtime
    monkeypatch.setattr(runtime.shutil, "which", lambda name: None)
    with pytest.raises(RuntimeUnavailable) as exc:
        runtime.build_terminal_invocation("p-1", "echo ok")
    assert exc.value.reason == "BASH_NOT_FOUND"
