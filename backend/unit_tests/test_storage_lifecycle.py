"""B2 lifecycle backstop: configuration shape, show/apply, key pair selection (spec R18)."""

import json

from app.config import get_settings
from app.services.storage import FilesystemStorage, S3Storage
from app.services.storage import lifecycle
from app.services.storage.lifecycle import (
    EXPIRING_PREFIXES,
    apply,
    build_lifecycle_configuration,
    main,
    show,
)
from unit_tests.fakes_storage import FakeS3Client


def _storage(fake=None):
    storage = S3Storage(bucket="b", access_key_id="k", secret_access_key="s")
    storage._client = fake or FakeS3Client()
    return storage


def _rules(days=30):
    return build_lifecycle_configuration(days)["Rules"]


def test_configuration_has_three_rules_for_each_expiring_prefix():
    rules = _rules()
    assert len(rules) == 6
    for prefix in EXPIRING_PREFIXES:
        assert sum(1 for r in rules if r["Filter"]["Prefix"] == prefix) == 3
    assert not any(r["Filter"]["Prefix"].startswith("workspaces/") for r in rules)
    ids = [r["ID"] for r in rules]
    assert len(set(ids)) == len(ids)


def test_rule_bodies_use_only_supported_keys():
    rules = _rules()
    for prefix in EXPIRING_PREFIXES:
        own = [r for r in rules if r["Filter"] == {"Prefix": prefix}]
        assert sum(r.get("Expiration") == {"Days": 30} for r in own) == 1
        assert sum(r.get("Expiration") == {"ExpiredObjectDeleteMarker": True} for r in own) == 1
        assert sum(r.get("NoncurrentVersionExpiration") == {"NoncurrentDays": 1} for r in own) == 1
    assert all(r["Status"] == "Enabled" for r in rules)
    text = json.dumps(rules)
    for banned in ("Tag", "Transition", "And", "ObjectSizeGreaterThan", "NewerNoncurrentVersions", "Date"):
        assert banned not in text


def test_days_follow_the_files_expiry_setting():
    days = [r["Expiration"]["Days"] for r in _rules(45) if "Days" in r.get("Expiration", {})]
    assert days == [45, 45]


def test_show_returns_desired_and_current_and_never_puts():
    fake = FakeS3Client()
    result = show(_storage(fake), 30)
    assert result["current"] == {"Rules": []}
    assert result["desired"] == build_lifecycle_configuration(30)
    assert fake.put_lifecycle is None


def test_apply_puts_the_configuration():
    fake = FakeS3Client()
    apply(_storage(fake), 30)
    assert fake.put_lifecycle == build_lifecycle_configuration(30)


def test_default_mode_is_show(monkeypatch, capsys):
    fake = FakeS3Client()
    monkeypatch.setattr(lifecycle, "get_storage", lambda: _storage(fake))
    monkeypatch.setattr(lifecycle, "lifecycle_storage", lambda: _storage(fake))
    assert main([]) == 0
    assert fake.put_lifecycle is None
    assert "desired" in capsys.readouterr().out


def test_the_cli_refuses_the_filesystem_backend(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(lifecycle, "get_storage", lambda: FilesystemStorage(str(tmp_path)))
    assert main(["--apply"]) == 2
    assert "S3" in capsys.readouterr().err


class _Recorder:
    def __init__(self):
        self.kwargs = None

    def __call__(self, **kwargs):
        self.kwargs = kwargs
        return object()


def _runtime(monkeypatch, **overrides):
    settings = get_settings()
    values = {
        "STORAGE_S3_BUCKET": "bkt",
        "STORAGE_S3_ENDPOINT_URL": "https://s3.example",
        "STORAGE_S3_REGION": "r1",
        "STORAGE_S3_ACCESS_KEY_ID": "rt-id",
        "STORAGE_S3_SECRET_ACCESS_KEY": "rt-secret",
        "STORAGE_S3_LIFECYCLE_ACCESS_KEY_ID": "",
        "STORAGE_S3_LIFECYCLE_SECRET_ACCESS_KEY": "",
        **overrides,
    }
    for name, value in values.items():
        monkeypatch.setattr(settings, name, value)


def test_lifecycle_storage_uses_the_lifecycle_key_pair_when_both_are_set(monkeypatch):
    _runtime(
        monkeypatch,
        STORAGE_S3_LIFECYCLE_ACCESS_KEY_ID="lc-id",
        STORAGE_S3_LIFECYCLE_SECRET_ACCESS_KEY="lc-secret",
    )
    recorder = _Recorder()
    monkeypatch.setattr(lifecycle, "S3Storage", recorder)
    lifecycle.lifecycle_storage()
    assert recorder.kwargs["access_key_id"] == "lc-id"
    assert recorder.kwargs["secret_access_key"] == "lc-secret"
    assert recorder.kwargs["bucket"] == "bkt"
    assert recorder.kwargs["endpoint_url"] == "https://s3.example"
    assert recorder.kwargs["region"] == "r1"


def test_lifecycle_storage_falls_back_to_the_runtime_pair_and_the_aws_fallbacks(monkeypatch):
    _runtime(monkeypatch)
    recorder = _Recorder()
    monkeypatch.setattr(lifecycle, "S3Storage", recorder)
    lifecycle.lifecycle_storage()
    assert (recorder.kwargs["access_key_id"], recorder.kwargs["secret_access_key"]) == ("rt-id", "rt-secret")

    # Only one lifecycle setting set: still the runtime pair.
    _runtime(monkeypatch, STORAGE_S3_LIFECYCLE_ACCESS_KEY_ID="lc-id")
    lifecycle.lifecycle_storage()
    assert (recorder.kwargs["access_key_id"], recorder.kwargs["secret_access_key"]) == ("rt-id", "rt-secret")

    # No explicit runtime pair: the AWS_* fallbacks, as get_storage() does.
    _runtime(
        monkeypatch,
        STORAGE_S3_ACCESS_KEY_ID="",
        STORAGE_S3_SECRET_ACCESS_KEY="",
        STORAGE_S3_ENDPOINT_URL="",
        AWS_ACCESS_KEY_ID="aws-id",
        AWS_SECRET_ACCESS_KEY="aws-secret",
        AWS_ENDPOINT_URL_S3="https://aws.example",
        AWS_REGION="",
    )
    lifecycle.lifecycle_storage()
    assert recorder.kwargs["access_key_id"] == "aws-id"
    assert recorder.kwargs["endpoint_url"] == "https://aws.example"
