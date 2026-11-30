"""Memory sizing and reservation for persistent output (spec R14)."""

from types import SimpleNamespace

from app.config import get_settings
from app.services.agent_runtime import _plan_slot, _sandbox_config
from app.services.sandbox.backends import SandboxConfig
from app.services.sandbox.docker_backend import DockerBackend

MIB = 2**20


def validated(*sizes: int):
    return SimpleNamespace(attached_documents=[SimpleNamespace(file_size=size) for size in sizes])


def test_formula_at_the_smallest_tier():
    config = SandboxConfig().with_persisted_output()
    assert config.output_tmpfs_mb == 216
    assert config.memory_mb == 792


def test_formula_floor_applies_below_512_and_not_above():
    small = SandboxConfig(memory="256m").with_persisted_output()
    assert small.memory_mb == 512 + 216 + 64
    big = SandboxConfig().tiered(60 * MIB).with_persisted_output()
    assert big.memory_mb == 1024 + 216 + 256 == 1496


def test_office_term_is_added(tmp_path):
    config = SandboxConfig().with_persisted_output(office_tmpfs_mb=128)
    assert config.memory_mb == 920
    spec = config.container_spec(run_id="x", host_root=str(tmp_path))
    assert spec.office_tmpfs_mb == 128


def test_margin_comes_from_the_setting(monkeypatch):
    monkeypatch.setattr(get_settings(), "SANDBOX_OUTPUT_TMPFS_MARGIN_MB", 32)
    config = SandboxConfig.from_settings().with_persisted_output()
    assert config.output_tmpfs_mb == 232


def test_a_persist_run_without_files_always_reserves():
    config, reserved = _sandbox_config(validated(), persist_output=True)
    assert reserved == 792 and config.memory_mb == 792
    config, slot = _plan_slot("ws", validated(), persist_output=True)
    assert slot is not None and slot.mb == 792
    config, reserved = _sandbox_config(validated())
    assert reserved == 0
    assert _plan_slot("ws", validated())[1] is None


def test_persist_run_with_a_large_file_uses_the_tier():
    config, reserved = _sandbox_config(validated(60 * MIB), persist_output=True)
    assert reserved == config.memory_mb == 1496


def test_slot_request_reserves_exactly_the_container_memory():
    config, slot = _plan_slot("ws", validated(10), persist_output=True, office_tmpfs_mb=128)
    assert slot.mb == int(config.memory.rstrip("m"))


def test_docker_run_command_uses_the_persist_sizes(tmp_path):
    spec = SandboxConfig().with_persisted_output().container_spec(run_id="x", host_root=str(tmp_path))
    command = DockerBackend(spec)._run_command()
    assert command[command.index("--memory") + 1] == "792m"
    assert command[command.index("--memory-swap") + 1] == "792m"
    assert any(part.startswith("/app/output:size=216m") for part in command)
