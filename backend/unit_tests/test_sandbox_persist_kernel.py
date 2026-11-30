"""The kernel's persist-output mode and the `files` report on every reply."""

import base64
import json

from unit_tests.kernel_driver import running_kernel

EMPTY_DELTA = {"added": [], "changed": [], "removed": []}


def _write(tmp_path, name, text="hello"):
    return f"open({str(tmp_path / 'output' / name)!r}, 'w').write({text!r})"


def test_files_survive_between_jobs_in_persist_mode(tmp_path):
    with running_kernel(tmp_path, persist=True) as k:
        k.python(_write(tmp_path, "a.txt"))
        second = k.python(f"print(open({str(tmp_path / 'output' / 'a.txt')!r}).read())")
        assert second["stdout"] == "hello\n"
        assert k.outputs() == {"a.txt": b"hello"}


def test_legacy_mode_still_empties_output_per_job(tmp_path):
    with running_kernel(tmp_path) as k:
        first = k.python(_write(tmp_path, "a.txt", "x"))
        second = k.python("pass")
        assert "files" not in first and "files" not in second
        assert k.outputs() == {}


def test_python_job_reports_delta_delivered_and_files_key(tmp_path):
    with running_kernel(tmp_path, persist=True) as k:
        reply = k.python(_write(tmp_path, "a.txt"))
    assert reply["status"] == "ok"
    assert reply["files"]["delta"]["added"] == ["a.txt"]
    assert reply["result"] == reply["files"]
    assert reply["files"]["delivered"][0]["name"] == "a.txt"
    assert reply["files"]["not_delivered"] == []


def test_error_reply_still_reports_files(tmp_path):
    with running_kernel(tmp_path, persist=True) as k:
        reply = k.python(_write(tmp_path, "a.txt") + "\nraise RuntimeError('boom')")
    assert reply["status"] == "error"
    assert [item["name"] for item in reply["files"]["delivered"]] == ["a.txt"]


def test_timeout_reply_still_reports_files(tmp_path):
    with running_kernel(tmp_path, persist=True) as k:
        reply = k.python(_write(tmp_path, "a.txt") + "\nwhile True: pass", timeout=1)
        assert reply["status"] == "timeout"
        assert [item["name"] for item in reply["files"]["delivered"]] == ["a.txt"]
        after = k.python("print('alive')")
        assert after["stdout"] == "alive\n"
        assert [item["name"] for item in after["files"]["delivered"]] == ["a.txt"]
        assert k.outputs() == {"a.txt": b"hello"}


def test_tool_job_reports_files(tmp_path):
    source = "def t():\n    ctx.write_output('t.txt', 'x')\n    return 'done'\n"
    with running_kernel(tmp_path, persist=True) as k:
        reply = k.job(kind="tool", tool_name="t", tool_source=source, tool_args={})
    assert reply["status"] == "ok"
    assert reply["result"] == "done"
    assert reply["files"]["delta"]["added"] == ["t.txt"]


def test_catch_all_reply_carries_files_in_persist_mode(tmp_path):
    with running_kernel(tmp_path, persist=True) as k:
        reply = k.send_raw(b"{not json")
        assert reply["status"] == "error"
        assert reply["files"] == {"delta": EMPTY_DELTA, "delivered": [], "not_delivered": []}
        wrong = k.send_raw(json.dumps({"kind": 5, "timeout": 5}).encode())
        assert wrong["status"] == "error"
        assert "files" in wrong


def test_kernel_enforces_output_count_cap(tmp_path):
    code = "\n".join(_write(tmp_path, f"f{i}.txt", "x") for i in range(5))
    with running_kernel(tmp_path, persist=True, max_files=3) as k:
        reply = k.python(code)
        assert len(reply["files"]["delivered"]) == 3
        assert [i["reason"] for i in reply["files"]["not_delivered"]] == ["output_cap_files"] * 2
        assert len(k.outputs()) == 3
        assert len(list((tmp_path / "work" / "rejected").iterdir())) == 2


def test_namespace_and_inputs_behaviour_unchanged(tmp_path):
    inputs_file = str(tmp_path / "work" / "inputs" / "in.txt")
    with running_kernel(tmp_path, persist=True) as k:
        k.python("answer = 42")
        reply = k.python(
            f"print(answer)\nprint(open({inputs_file!r}).read())",
            inputs={"in.txt": base64.b64encode(b"data").decode()},
        )
        assert reply["stdout"].splitlines() == ["42", "data"]
        gone = k.python(f"import os; print(os.path.exists({inputs_file!r}))")
        assert gone["stdout"] == "False\n"


# -- Task 8b: the fileop job -------------------------------------------------- #


def test_read_only_fileop_reply_carries_files_in_persist_mode(tmp_path):
    with running_kernel(tmp_path, persist=True) as k:
        k.python(_write(tmp_path, "a.txt"))
        reply = k.fileop("read", path="a.txt")
    assert reply["status"] == "ok"
    assert reply["files"]["delta"] == EMPTY_DELTA
    assert reply["files"]["not_delivered"] == []
    assert [item["name"] for item in reply["files"]["delivered"]] == ["a.txt"]


def test_fileop_read_over_the_socket(tmp_path):
    with running_kernel(tmp_path, persist=True) as k:
        k.python(_write(tmp_path, "a.txt", "one\ntwo\n"))
        reply = k.fileop("read", path="a.txt")
    assert reply["result"]["ok"] is True
    assert "one" in reply["result"]["text"]
    assert "[fileops:" in reply["result"]["text"]


def test_fileop_write_then_python_change_makes_edit_stale(tmp_path):
    with running_kernel(tmp_path, persist=True) as k:
        wrote = k.fileop("write", path="a.md", content="one\ntwo\n")
        assert wrote["result"]["ok"] is True
        assert wrote["files"]["delta"]["added"] == ["a.md"]
        assert wrote["files"]["delivered"][0]["name"] == "a.md"
        k.python(_write(tmp_path, "a.md", "changed\n"))
        edited = k.fileop("edit", path="a.md", old_string="changed", new_string="x")
    assert edited["status"] == "ok"
    assert edited["result"]["ok"] is False


def test_unknown_fileop_is_a_kernel_error(tmp_path):
    with running_kernel(tmp_path, persist=True) as k:
        reply = k.fileop("bogus")
    assert reply["status"] == "error"
    assert reply["error_type"] == "ValueError"
    assert "files" in reply


def test_fileop_write_refused_without_persist_flag(tmp_path):
    with running_kernel(tmp_path) as k:
        reply = k.fileop("write", path="a.md", content="x")
        assert reply["status"] == "ok"
        assert reply["result"]["ok"] is False
        assert "document output is not enabled for this run" in reply["result"]["text"]
        assert "files" not in reply
        assert k.outputs() == {}


def test_grep_catastrophic_regex_times_out_and_kernel_survives(tmp_path):
    import time

    with running_kernel(tmp_path, persist=True) as k:
        k.python(_write(tmp_path, "a.txt", "a" * 40 + "b"))
        started = time.monotonic()
        reply = k.fileop("grep", timeout=1, pattern="(a+)+$", path="a.txt")
        assert time.monotonic() - started < 5
        assert reply["status"] == "timeout"
        assert k.python("print('alive')")["stdout"] == "alive\n"


def test_fileop_job_request_payload_shape_reaches_dispatch(tmp_path):
    """The host's own `JobRequest` wire shape (`tool_name`, `tool_args`) drives a fileop."""
    from app.services.sandbox.protocol import JobRequest

    with running_kernel(tmp_path, persist=True) as k:
        k.python(_write(tmp_path, "a.txt", "hi"))
        payload = JobRequest(kind="fileop", tool_name="read", tool_args={"path": "a.txt"}, timeout=10.0).to_payload()
        reply = k.job(**payload)
        assert reply["status"] == "ok"
        assert "[fileops:" in reply["result"]["text"]
        write = JobRequest(kind="fileop", tool_name="write", tool_args={"path": "b.md", "content": "x\n"}, timeout=10.0)
        wrote = k.job(**write.to_payload())
        assert wrote["result"]["ok"] is True
        assert wrote["files"]["delta"]["added"] == ["b.md"]


def test_failed_mutating_fileop_still_reports_files_written_before_the_failure(tmp_path):
    import importlib.util
    import sys
    from pathlib import Path

    from app.services.sandbox import kernel as kernel_module

    spec = importlib.util.spec_from_file_location("kernel_for_8b", kernel_module.__file__)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    for name in ("data", "work", "output"):
        (tmp_path / name).mkdir()
    sys.path.insert(0, str(Path(kernel_module.__file__).parent))
    try:
        kernel = module.Kernel(
            str(tmp_path / "data"), str(tmp_path / "work"), str(tmp_path / "output"),
            str(tmp_path / "k.sock"), persist_output=True,
        )

        def fake_job(payload):
            (tmp_path / "output" / "half.md").write_text("partial\n")
            return {"status": "timeout", "stdout": "", "stderr": ""}

        kernel._run_job = fake_job
        reply = kernel.run({"kind": "fileop", "tool_name": "write", "tool_args": {}})
    finally:
        sys.path.pop(0)
    assert reply["files"]["delta"]["added"] == ["half.md"]
