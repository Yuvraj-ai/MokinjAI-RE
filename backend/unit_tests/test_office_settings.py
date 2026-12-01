"""Office image settings: the tag helper and the Dockerfile parity with the base image."""

from __future__ import annotations

import re

from unit_tests.office_helpers import REPO, load_module, OFFICE_DIR


def _image_tag():
    return load_module(OFFICE_DIR / "image_tag.py", "office_image_tag")


def test_image_tag_strips_epoch_and_unsafe_characters():
    module = _image_tag()
    assert module.image_tag("4:25.2.3-2+deb13u12", 1) == "1-lo25.2.3-2-deb13u12"
    assert module.image_tag("4:25.2.3~rc1-2", 2) == "2-lo25.2.3-rc1-2"
    assert module.image_tag("1:7.0-1", "3") == "3-lo7.0-1"


def test_office_dockerfile_matches_the_base_copy_lines():
    base = (REPO / "docker" / "Dockerfile.sandbox").read_text().splitlines()
    office = (REPO / "docker" / "Dockerfile.sandbox-office").read_text().splitlines()
    wanted = [
        line
        for line in office
        if line.startswith("COPY docker/sandbox-requirements.txt")
        or re.match(r"COPY backend/app/services/sandbox/(kernel\.py /app/kernel\.py|fileops /app/fileops)$", line)
    ]
    assert len(wanted) == 3
    for line in wanted:
        assert line in base
    assert "FROM python:3.12-slim-trixie" in office


# -- settings and SandboxConfig plumbing (Task 4) ------------------------------- #

from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.config import Settings
from app.services.sandbox.backends import SandboxConfig


def test_office_settings_defaults():
    defaults = {name: field.default for name, field in Settings.model_fields.items()}
    assert defaults["SANDBOX_OFFICE_IMAGE"] == "mokinjay-sandbox-office:1"
    assert defaults["SANDBOX_OFFICE_TMPFS_MB"] == 128
    assert defaults["SANDBOX_OFFICE_CONFINEMENT"] == "enforce"
    assert defaults["SANDBOX_OFFICE_TIMEOUT_SECONDS"] == 60.0


def test_confinement_rejects_unknown_values():
    with pytest.raises(ValidationError):
        Settings(SANDBOX_OFFICE_CONFINEMENT="strict")


def test_config_from_settings_carries_the_office_fields():
    base = {
        name: field.default
        for name, field in Settings.model_fields.items()
        if name.startswith("SANDBOX_")
    }
    values = {
        "SANDBOX_OFFICE_IMAGE": "other-office:9",
        "SANDBOX_OFFICE_TMPFS_MB": 77,
        "SANDBOX_OFFICE_CONFINEMENT": "required",
        "SANDBOX_OFFICE_TIMEOUT_SECONDS": 12.5,
    }
    config = SandboxConfig.from_settings(SimpleNamespace(**{**base, **values}))
    assert config.office_image == "other-office:9"
    assert config.office_tmpfs_size_mb == 77
    assert config.office_confinement == "required"
    assert config.office_timeout_seconds == 12.5


def test_with_office_image_sets_image_and_mount():
    base = SandboxConfig()
    config = base.with_office_image()
    assert config.image == "mokinjay-sandbox-office:1"
    assert config.office_tmpfs_mb == 128
    assert config.memory == base.memory
    assert config.output_tmpfs_mb == base.output_tmpfs_mb


def test_with_office_memory_adds_the_tmpfs():
    assert SandboxConfig(memory="256m").with_office_image().with_office_memory().memory == "640m"
    assert SandboxConfig(memory="1g").with_office_image().with_office_memory().memory == "1152m"


def test_persist_office_formula_is_920_mb():
    config = SandboxConfig().with_office_image().with_persisted_output(office_tmpfs_mb=128)
    assert config.memory_mb == 920


def test_run_command_mounts_the_office_tmpfs_only_for_office(tmp_path):
    from app.services.sandbox.docker_backend import DockerBackend

    office = DockerBackend(
        SandboxConfig().with_office_image().container_spec(run_id="x", host_root=str(tmp_path))
    )._run_command()
    pair = ["--tmpfs", "/app/office:size=128m,mode=1777,noexec,nosuid,nodev"]
    assert any(office[i : i + 2] == pair for i in range(len(office) - 1))
    base = DockerBackend(
        SandboxConfig().container_spec(run_id="x", host_root=str(tmp_path))
    )._run_command()
    assert not any("/app/office" in part for part in base)
