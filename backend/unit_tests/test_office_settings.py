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
