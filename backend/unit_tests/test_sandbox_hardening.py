"""Sandbox hardening (area a): limits as settings, spec fields, run flags, environment."""

from types import SimpleNamespace

import pytest

from app.config import Settings, get_settings
from app.services.sandbox.backends import ContainerSpec, SandboxConfig

LIMIT_FIELDS = (
    "pids_limit",
    "ulimit_nofile",
    "ulimit_nproc",
    "ulimit_fsize_bytes",
    "shm_mb",
    "output_max_files",
    "output_max_total_bytes",
)

SETTING_FOR = {
    "pids_limit": "SANDBOX_PIDS_LIMIT",
    "ulimit_nofile": "SANDBOX_ULIMIT_NOFILE",
    "ulimit_nproc": "SANDBOX_ULIMIT_NPROC",
    "ulimit_fsize_bytes": "SANDBOX_ULIMIT_FSIZE_BYTES",
    "shm_mb": "SANDBOX_SHM_MB",
    "output_max_files": "SANDBOX_OUTPUT_MAX_FILES",
    "output_max_total_bytes": "SANDBOX_OUTPUT_MAX_TOTAL_BYTES",
}


def make_spec(tmp_path, **config_overrides) -> ContainerSpec:
    return SandboxConfig(**config_overrides).container_spec(
        run_id="x", host_root=str(tmp_path)
    )


def test_settings_defaults():
    defaults = {name: field.default for name, field in Settings.model_fields.items()}
    assert defaults["SANDBOX_PIDS_LIMIT"] == 256
    assert defaults["SANDBOX_ULIMIT_NOFILE"] == 1024
    assert defaults["SANDBOX_ULIMIT_NPROC"] == 4096
    assert defaults["SANDBOX_ULIMIT_FSIZE_BYTES"] == 99_614_720
    assert defaults["SANDBOX_SHM_MB"] == 64
    assert defaults["SANDBOX_OUTPUT_MAX_FILES"] == 50
    assert defaults["SANDBOX_OUTPUT_MAX_TOTAL_BYTES"] == 209_715_200


def test_fsize_default_matches_the_upload_ceiling():
    settings = Settings.model_fields
    assert (
        settings["SANDBOX_ULIMIT_FSIZE_BYTES"].default
        == settings["STORAGE_MAX_UPLOAD_BYTES"].default
    )
    assert get_settings().SANDBOX_ULIMIT_FSIZE_BYTES == get_settings().STORAGE_MAX_UPLOAD_BYTES


def test_spec_and_config_defaults_match_settings(tmp_path):
    config = SandboxConfig()
    spec = make_spec(tmp_path)
    for field_name, setting in SETTING_FOR.items():
        expected = Settings.model_fields[setting].default
        assert getattr(config, field_name) == expected, field_name
        assert getattr(spec, field_name) == expected, field_name
    default_spec = ContainerSpec(
        name="n", image="i", memory="256m", cpus="0.5", user="1000:1000",
        network="none", read_only=True, host_root=str(tmp_path),
        output_tmpfs_mb=64, work_tmpfs_mb=64, max_run_seconds=1800,
    )
    for field_name, setting in SETTING_FOR.items():
        assert getattr(default_spec, field_name) == Settings.model_fields[setting].default
    assert default_spec.office_tmpfs_mb == 0


def test_config_from_settings_carries_every_field():
    base = {
        name: field.default
        for name, field in Settings.model_fields.items()
        if name.startswith("SANDBOX_")
    }
    values = {setting: 100 + index for index, setting in enumerate(SETTING_FOR.values())}
    config = SandboxConfig.from_settings(SimpleNamespace(**{**base, **values}))
    for field_name, setting in SETTING_FOR.items():
        assert getattr(config, field_name) == values[setting]


def test_container_spec_carries_every_field(tmp_path):
    values = {name: 7 + index for index, name in enumerate(LIMIT_FIELDS)}
    spec = make_spec(tmp_path, **values)
    for name, value in values.items():
        assert getattr(spec, name) == value
    assert spec.office_tmpfs_mb == 0


def test_tiered_keeps_the_hardening_fields():
    assert SandboxConfig(pids_limit=7).tiered(60 * 2**20).pids_limit == 7


@pytest.mark.parametrize("name", LIMIT_FIELDS)
def test_spec_refuses_non_positive_limits(tmp_path, name):
    with pytest.raises(ValueError):
        make_spec(tmp_path, **{name: 0})


def test_spec_refuses_a_negative_office_tmpfs(tmp_path):
    from dataclasses import replace

    with pytest.raises(ValueError):
        replace(make_spec(tmp_path), office_tmpfs_mb=-1)
