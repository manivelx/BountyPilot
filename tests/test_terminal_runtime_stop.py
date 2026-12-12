import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import tools as tools_module
from app.engine import Engine
from app.runtime import RuntimeUnavailable
from app.tools import ToolGateway


PINNED_IMAGE = "registry.example/kali-runtime@sha256:" + ("a" * 64)
USER_COMMAND = "printf 'literal; $(id)'; curl https://example.invalid/path"


class FakeBus:
    def __init__(self):
        self.events = []

    async def emit(self, mission_id, event_type, data):
        self.events.append((mission_id, event_type, data))


class FakeStore:
    def __init__(self, program_id="program-authoritative"):
        self.mission = {"program_id": program_id, "config": "{}"}
        self.kv = {}
        self.evidence = []
        self.observations = []
        self.attempt_rows = []

    def get_mission(self, _mission_id):
        return self.mission

    def getkv(self, mission_id, key, default=None):
        return self.kv.get((mission_id, key), default)

    def setkv(self, mission_id, key, value):
        self.kv[(mission_id, key)] = value

    def execution_attempts(self, _mission_id):
        return self.attempt_rows

    def save_evidence(self, _mission_id, evidence):
        self.evidence.append(evidence)

    def save_observation(self, observation):
        self.observations.append(observation)


class FakeAuthorization:
    def __init__(self):
        self.attempt = SimpleNamespace(
            id="attempt-1", program_id="program-authoritative", task_id="task-1",
            status="started", started_at=1.0, finished_at=None,
        )

    async def evaluate(self, *_args, **_kwargs):
        return {"allowed": True, "status": "authorized", "reason": "in scope",
                "decision_id": "decision-1", "grant_id": "grant-1"}

    def start_attempt(self, *_args, **_kwargs):
        return self.attempt

    def finish_attempt(self, attempt, result):
        attempt.status = "cancelled" if result.get("cancelled") else ("completed" if result.get("ok") else "failed")
        attempt.finished_at = 2.0
        return attempt


class FakePolicy:
    async def pace(self):
        return None


class FakeReader:
    def __init__(self, chunks=()):
        self.chunks = list(chunks)
        self.closed = asyncio.Event()

    async def read(self, _size):
        if self.chunks:
            return self.chunks.pop(0)
        await self.closed.wait()
        return b""


class FakeProcess:
    def __init__(self, *, stdout=(), stderr=(), returncode=0, wait_forever=False):
        self.stdout = FakeReader(stdout)
        self.stderr = FakeReader(stderr)
        self.returncode = returncode
        self.wait_forever = wait_forever
        self.started = asyncio.Event()

    async def wait(self):
        self.started.set()
        if self.wait_forever:
            await asyncio.Event().wait()
        return self.returncode

    async def communicate(self):
        return b"", b""

    def close_streams(self):
        self.stdout.closed.set()
        self.stderr.closed.set()


def _fake_invocation(command):
    return SimpleNamespace(
        argv=("/bin/bash", "-lc", command), runtime_path="/bin/bash",
        working_directory=Path("/home/kali"), execution_mode="direct-kali",
        authorization_notice="Direct Kali execution; target authorization is enforced by BountyPilot.",
    )


def test_terminal_exec_uses_authoritative_program_and_passes_command_unchanged(monkeypatch):
  async def scenario():
    store = FakeStore()
    bus = FakeBus()
    gateway = ToolGateway(FakePolicy(), bus, store)
    seen = {}

    def build(program_id, command, **_kwargs):
        seen.update(program_id=program_id, command=command)
        return _fake_invocation(command)

    process = FakeProcess(stdout=[b"ok\n"], stderr=[])
    calls = []

    async def create_process(*argv, **_kwargs):
        calls.append(argv)
        return process

    monkeypatch.setattr(tools_module, "build_terminal_invocation", build)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", create_process)

    result = await gateway.terminal_exec({"command": USER_COMMAND}, "mission-1", "attempt-1")

    assert seen == {"program_id": "program-authoritative", "command": USER_COMMAND}
    assert calls[0][-3:] == ("/bin/bash", "-lc", USER_COMMAND)
    assert calls[0][0] == "/bin/bash"
    assert result["stdout"] == "ok\n"
    assert result["command"] == USER_COMMAND
  asyncio.run(scenario())


def test_terminal_exec_surfaces_missing_direct_shell_without_container_fallback(monkeypatch):
  async def scenario():
    gateway = ToolGateway(FakePolicy(), FakeBus(), FakeStore())
    monkeypatch.setattr(tools_module, "build_terminal_invocation",
                        lambda *_args, **_kwargs: (_ for _ in ()).throw(
                            RuntimeUnavailable("BASH_NOT_FOUND", "BountyPilot requires /bin/bash on Kali")))

    async def unexpected_process(*_args, **_kwargs):
        raise AssertionError("terminal.exec must use the direct Kali shell and never fall back to a container")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", unexpected_process)
    result = await gateway.terminal_exec({"command": USER_COMMAND}, "mission-1", "attempt-1")

    assert result["error"] == "DIRECT_RUNTIME_UNAVAILABLE"
    assert result["reason"] == "BASH_NOT_FOUND"
    assert result["command"] == USER_COMMAND
  asyncio.run(scenario())


def test_cancelled_terminal_call_persists_partial_stream_and_redacts_generic_trace(monkeypatch):
  async def scenario():
    store = FakeStore()
    bus = FakeBus()
    gateway = ToolGateway(FakePolicy(), bus, store)
    gateway.authorization = FakeAuthorization()
    run_process = FakeProcess(stdout=[b"partial stdout\n"], stderr=[b"partial stderr\n"], wait_forever=True)
    stop_process = FakeProcess()
    calls = []

    def build(_program_id, command, **_kwargs):
        return _fake_invocation(command)

    async def create_process(*argv, **_kwargs):
        calls.append(argv)
        return run_process

    async def terminate(proc):
        proc.returncode = 137
        proc.close_streams()
        return True

    monkeypatch.setattr(tools_module, "build_terminal_invocation", build)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", create_process)
    monkeypatch.setattr(gateway, "_terminate_process", terminate)

    caller = asyncio.create_task(gateway.call("mission-1", "terminal.exec", {"command": USER_COMMAND, "_task_id": "task-1"}))
    await asyncio.wait_for(run_process.started.wait(), 1)
    gateway.cancel_mission("mission-1")
    result = await asyncio.wait_for(caller, 2)

    assert result["cancelled"] is True
    assert result["termination_confirmed"] is True
    assert result["stdout"] == "partial stdout\n"
    assert result["stderr"] == "partial stderr\n"
    assert len(store.evidence) == 1
    persisted = json.loads(store.evidence[0].content)
    assert persisted["stdout"] == "partial stdout\n"
    assert persisted["stderr"] == "partial stderr\n"
    starts = [data for _, kind, data in bus.events if kind == "tool.start"]
    outputs = [data for _, kind, data in bus.events if kind == "tool.output"]
    assert starts[0]["args"]["command"] == "[REDACTED; retained in program-scoped execution evidence]"
    assert starts[0]["terminal_command"] == "direct-kali:/bin/bash -lc [REDACTED]"
    assert all(item["command"] == "[REDACTED]" for item in outputs)
    assert all(USER_COMMAND not in str(event) for event in bus.events)
  asyncio.run(scenario())


class StopStore:
    def __init__(self, attempts=()):
        self.values = {("mission-1", "stop_requested"): False}
        self.attempts = list(attempts)
        self.calls = []
        self.mission = {"program_id": "program-1"}

    def request_stop(self, mission_id, reason):
        self.calls.append(("request", mission_id, reason))
        self.values[(mission_id, "stop_requested")] = True

    def acknowledge_stop(self, mission_id, status):
        self.calls.append(("ack", mission_id, status))

    def execution_attempts(self, _mission_id):
        return self.attempts

    def setkv(self, mission_id, key, value):
        self.values[(mission_id, key)] = value

    def getkv(self, mission_id, key, default=None):
        return self.values.get((mission_id, key), default)

    def update_state(self, _mission_id, state):
        self.calls.append(("state", state))

    def get_mission(self, _mission_id):
        return self.mission

    def update_program_run(self, *_args):
        return None


class StopModel:
    def __init__(self):
        self.cancelled = []
        self.cleared = []

    def cancel(self, mission_id):
        self.cancelled.append(mission_id)

    def clear_cancel(self, mission_id):
        self.cleared.append(mission_id)


class StopTools:
    def __init__(self):
        self.cancelled = []

    def cancel_mission(self, mission_id):
        self.cancelled.append(mission_id)


@pytest.mark.parametrize(("attempts", "expected"), [([], "stopped"), ([{"status": "started"}], "outcome_unknown")])
def test_stop_is_durable_cancels_active_work_and_acknowledges_outstanding_attempts(attempts, expected):
  async def scenario():
    store = StopStore(attempts)
    model = StopModel()
    tools = StopTools()
    bus = FakeBus()
    engine = Engine.__new__(Engine)
    engine.s, engine.model, engine.tools, engine.bus = store, model, tools, bus
    engine.running, engine.cancel, engine.stop_requested = set(), set(), set()

    engine.cancel_mission("mission-1")
    await asyncio.sleep(0)

    assert store.values[("mission-1", "stop_requested")] is True
    assert ("ack", "mission-1", expected) in store.calls
    assert model.cancelled == ["mission-1"]
    assert tools.cancelled == ["mission-1"]
  asyncio.run(scenario())


def test_run_does_not_clear_durable_stop():
  async def scenario():
    store = StopStore()
    store.values[("mission-1", "stop_requested")] = True
    model = StopModel()
    engine = Engine.__new__(Engine)
    engine.s, engine.model = store, model
    engine.running, engine.cancel = set(), set()

    await engine.run("mission-1")

    assert store.values[("mission-1", "stop_requested")] is True
    assert model.cleared == []
    assert ("ack", "mission-1", "stopped") in store.calls
  asyncio.run(scenario())


def test_active_stop_waits_for_run_finally_to_acknowledge():
  async def scenario():
    store = StopStore()
    model = StopModel()
    tools = StopTools()
    engine = Engine.__new__(Engine)
    engine.s, engine.model, engine.tools, engine.bus = store, model, tools, FakeBus()
    engine.running, engine.cancel, engine.stop_requested = {"mission-1"}, set(), set()

    engine.cancel_mission("mission-1")

    assert store.values[("mission-1", "stop_requested")] is True
    assert not any(call[0] == "ack" for call in store.calls)
    assert model.cancelled == ["mission-1"]
    assert tools.cancelled == ["mission-1"]
  asyncio.run(scenario())


def test_mission_created_event_contains_hashes_not_raw_config_or_goal():
  async def scenario():
    class CreateStore:
        def mission(self, **_kwargs):
            return None

    bus = FakeBus()
    engine = Engine.__new__(Engine)
    engine.s, engine.bus = CreateStore(), bus

    await engine.create("safe-name", "private goal value", {"token": "private credential"})

    payload = next(data for _, kind, data in bus.events if kind == "mission.created")
    assert "config" not in payload and "goal" not in payload
    assert "private credential" not in str(payload)
    assert len(payload["config_sha256"]) == 64
    assert len(payload["goal_sha256"]) == 64
  asyncio.run(scenario())
