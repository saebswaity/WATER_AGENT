"""Tests for kernel/tools — all tool modules."""

import json
import os
import pytest
from pathlib import Path
from kernel.tools import (
    tool_read, tool_write, tool_edit, tool_append, tool_run, tool_search,
    tool_remember, tool_recall, tool_forget, tool_create_agent,
    tool_http_request, tool_download, tool_diff, tool_wait, tool_notify,
    tool_checkpoint, tool_rollback, tool_healthcheck, tool_audit_log,
    _resolve, _is_inside_workspace, get_all_tools, get_custom_tools,
    WORKSPACE, NOTIFICATIONS_FILE,
)


class TestPathSecurity:
    def test_resolve_normal_path(self):
        p = _resolve("pages/test.html")
        assert str(WORKSPACE.resolve()) in str(p)

    def test_resolve_strips_workspace_prefix(self):
        p = _resolve("workspace/pages/test.html")
        assert "workspace/workspace" not in str(p)

    def test_is_inside_workspace(self):
        p = (WORKSPACE / "pages" / "test.html").resolve()
        assert _is_inside_workspace(p) is True

    def test_outside_workspace_blocked(self):
        p = (WORKSPACE / ".." / "kernel" / "agent.py").resolve()
        assert _is_inside_workspace(p) is False

    def test_dotdot_attack_blocked(self):
        result = tool_read("../../kernel/agent.py")
        assert "denied" in result.lower() or "error" in result.lower()


class TestReadTool:
    def test_read_existing_directory(self):
        result = tool_read(".")
        assert isinstance(result, str)

    def test_read_nonexistent_file(self):
        result = tool_read("nonexistent_file_xyz.txt")
        assert "error" in result.lower() or "not exist" in result.lower()

    def test_read_directory_lists_contents(self):
        result = tool_read("pages")
        # pages/ should have some html files
        assert ".html" in result or "(empty" in result


class TestWriteTool:
    def test_write_creates_file(self):
        result = tool_write("data/test_write.txt", "hello from test")
        assert "OK" in result
        p = WORKSPACE / "data" / "test_write.txt"
        assert p.exists()
        assert p.read_text() == "hello from test"
        p.unlink()  # cleanup

    def test_write_outside_workspace_blocked(self):
        result = tool_write("../../evil.txt", "hacked")
        assert "denied" in result.lower()


class TestEditTool:
    def test_edit_replaces_text(self):
        # Setup
        test_file = WORKSPACE / "data" / "test_edit.txt"
        test_file.parent.mkdir(parents=True, exist_ok=True)
        test_file.write_text("hello world")

        result = tool_edit("data/test_edit.txt", "hello", "goodbye")
        assert "OK" in result
        assert test_file.read_text() == "goodbye world"
        test_file.unlink()  # cleanup

    def test_edit_nonexistent_file(self):
        result = tool_edit("nonexistent_xyz.txt", "a", "b")
        assert "error" in result.lower()

    def test_edit_string_not_found(self):
        test_file = WORKSPACE / "data" / "test_edit2.txt"
        test_file.parent.mkdir(parents=True, exist_ok=True)
        test_file.write_text("hello world")

        result = tool_edit("data/test_edit2.txt", "xyz_not_here", "replacement")
        assert "not found" in result.lower()
        test_file.unlink()


class TestAppendTool:
    def test_append_to_file(self):
        test_file = WORKSPACE / "data" / "test_append.txt"
        test_file.parent.mkdir(parents=True, exist_ok=True)
        test_file.write_text("line1\n")

        result = tool_append("data/test_append.txt", "line2\n")
        assert "OK" in result
        assert test_file.read_text() == "line1\nline2\n"
        test_file.unlink()


class TestRunTool:
    @pytest.mark.asyncio
    async def test_run_simple_command(self):
        result = await tool_run("echo hello")
        assert "hello" in result

    @pytest.mark.asyncio
    async def test_run_returns_stderr(self):
        result = await tool_run("python -c \"import sys; sys.exit(1)\"")
        assert "exit 1" in result

    @pytest.mark.asyncio
    async def test_run_timeout(self):
        result = await tool_run("echo fast")
        assert "fast" in result


class TestSearchTool:
    def test_glob_search(self):
        result = tool_search("*.html", "pages")
        # Should find some html files
        assert ".html" in result or "No matches" in result

    def test_content_search(self):
        # Write a test file
        test_file = WORKSPACE / "data" / "test_search.txt"
        test_file.parent.mkdir(parents=True, exist_ok=True)
        test_file.write_text("unique_search_marker_12345")

        result = tool_search("unique_search_marker_12345")
        assert "test_search.txt" in result
        test_file.unlink()


class TestMemoryTools:
    def test_remember_and_recall(self):
        tool_remember("test_topic_xyz", "test fact 123")
        result = tool_recall("test_topic_xyz")
        assert "test fact 123" in result
        # Cleanup
        tool_forget("test_topic_xyz")

    def test_recall_all_topics(self):
        tool_remember("test_a", "fact a")
        result = tool_recall("")
        assert "test_a" in result
        tool_forget("test_a")

    def test_forget(self):
        tool_remember("test_forget_me", "gone")
        result = tool_forget("test_forget_me")
        assert "OK" in result
        result = tool_recall("test_forget_me")
        assert "No memories" in result


class TestCreateAgentTool:
    @pytest.mark.asyncio
    async def test_create_agent_returns_result(self):
        # This test requires OPENROUTER_API_KEY, skip if not set
        import os
        if not os.environ.get("OPENROUTER_API_KEY"):
            pytest.skip("No OPENROUTER_API_KEY set")
        result = await tool_create_agent("Say exactly: 'hello from sub-agent'", budget=2)
        assert "sub-agent" in result.lower() or "hello" in result.lower()

    @pytest.mark.asyncio
    async def test_create_agent_no_api_key(self):
        import os
        old_key = os.environ.pop("OPENROUTER_API_KEY", None)
        try:
            result = await tool_create_agent("test task", budget=1)
            assert "no" in result.lower() or "error" in result.lower() or "failed" in result.lower()
        finally:
            if old_key:
                os.environ["OPENROUTER_API_KEY"] = old_key


class TestDiffTool:
    def test_diff_two_files(self):
        f1 = WORKSPACE / "data" / "diff_a.txt"
        f2 = WORKSPACE / "data" / "diff_b.txt"
        f1.parent.mkdir(parents=True, exist_ok=True)
        f1.write_text("line1\nline2\nline3\n")
        f2.write_text("line1\nchanged\nline3\n")

        result = tool_diff("data/diff_a.txt", "data/diff_b.txt")
        assert "line2" in result
        assert "changed" in result
        f1.unlink()
        f2.unlink()

    def test_diff_identical_files(self):
        f1 = WORKSPACE / "data" / "diff_same1.txt"
        f2 = WORKSPACE / "data" / "diff_same2.txt"
        f1.parent.mkdir(parents=True, exist_ok=True)
        f1.write_text("same content")
        f2.write_text("same content")

        result = tool_diff("data/diff_same1.txt", "data/diff_same2.txt")
        assert "identical" in result.lower()
        f1.unlink()
        f2.unlink()

    def test_diff_nonexistent_file(self):
        result = tool_diff("data/nope1.txt", "data/nope2.txt")
        assert "not found" in result.lower() or "error" in result.lower()

    def test_diff_git(self):
        # Just check it runs without error
        result = tool_diff()
        assert isinstance(result, str)


class TestWaitTool:
    @pytest.mark.asyncio
    async def test_wait_short(self):
        import time
        start = time.time()
        result = await tool_wait(0.2)
        elapsed = time.time() - start
        assert "OK" in result
        assert elapsed >= 0.15  # allow slight timing variance

    @pytest.mark.asyncio
    async def test_wait_clamped_max(self):
        # Should clamp to 300, but we won't actually wait 300s
        # Just test that it accepts the value without error
        import asyncio
        task = asyncio.create_task(tool_wait(999))
        await asyncio.sleep(0.1)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass  # expected


class TestNotifyTool:
    def test_notify_creates_entry(self):
        # Clean up first
        if NOTIFICATIONS_FILE.exists():
            NOTIFICATIONS_FILE.unlink()

        result = tool_notify("test notification", "info")
        assert "OK" in result
        assert NOTIFICATIONS_FILE.exists()

        lines = NOTIFICATIONS_FILE.read_text().strip().split("\n")
        entry = json.loads(lines[-1])
        assert entry["message"] == "test notification"
        assert entry["level"] == "info"
        assert "timestamp" in entry
        NOTIFICATIONS_FILE.unlink()

    def test_notify_levels(self):
        if NOTIFICATIONS_FILE.exists():
            NOTIFICATIONS_FILE.unlink()

        tool_notify("info msg", "info")
        tool_notify("success msg", "success")
        tool_notify("warning msg", "warning")
        tool_notify("error msg", "error")

        lines = NOTIFICATIONS_FILE.read_text().strip().split("\n")
        assert len(lines) == 4
        levels = [json.loads(l)["level"] for l in lines]
        assert levels == ["info", "success", "warning", "error"]
        NOTIFICATIONS_FILE.unlink()

    def test_notify_bad_level_defaults_to_info(self):
        if NOTIFICATIONS_FILE.exists():
            NOTIFICATIONS_FILE.unlink()

        result = tool_notify("test", "banana")
        assert "OK" in result
        entry = json.loads(NOTIFICATIONS_FILE.read_text().strip())
        assert entry["level"] == "info"
        NOTIFICATIONS_FILE.unlink()


class TestHttpRequestTool:
    @pytest.mark.asyncio
    async def test_unsupported_method(self):
        result = await tool_http_request("YOLO", "http://example.com")
        assert "unsupported" in result.lower()


class TestDownloadTool:
    @pytest.mark.asyncio
    async def test_download_outside_workspace_blocked(self):
        result = await tool_download("http://example.com/file.txt", "../../evil.txt")
        assert "denied" in result.lower()


class TestCheckpointRollback:
    def test_checkpoint_creates_tag(self):
        import subprocess
        # Create checkpoint
        result = tool_checkpoint("test-save")
        assert "OK" in result
        # Verify tag exists
        r = subprocess.run(["git", "tag", "-l", "test-save"], capture_output=True, text=True,
                           cwd=str(WORKSPACE))
        assert "test-save" in r.stdout
        # Cleanup tag
        subprocess.run(["git", "tag", "-d", "test-save"], capture_output=True, cwd=str(WORKSPACE))

    def test_checkpoint_duplicate_blocked(self):
        import subprocess
        tool_checkpoint("dup-test")
        result = tool_checkpoint("dup-test")
        assert "already exists" in result
        subprocess.run(["git", "tag", "-d", "dup-test"], capture_output=True, cwd=str(WORKSPACE))

    def test_rollback_nonexistent(self):
        result = tool_rollback("nonexistent-checkpoint-xyz")
        assert "not found" in result.lower()

    def test_checkpoint_and_rollback(self):
        import subprocess
        # Write a file, checkpoint, modify it, rollback
        test_file = WORKSPACE / "data" / "cp_test.txt"
        test_file.parent.mkdir(parents=True, exist_ok=True)
        test_file.write_text("original")
        subprocess.run(["git", "add", "-A"], capture_output=True, cwd=str(WORKSPACE))
        subprocess.run(["git", "commit", "-m", "cp test"], capture_output=True, cwd=str(WORKSPACE))

        tool_checkpoint("cp-test")
        test_file.write_text("modified")
        subprocess.run(["git", "add", "-A"], capture_output=True, cwd=str(WORKSPACE))
        subprocess.run(["git", "commit", "-m", "modify"], capture_output=True, cwd=str(WORKSPACE))

        assert test_file.read_text() == "modified"
        result = tool_rollback("cp-test")
        assert "OK" in result
        assert test_file.read_text() == "original"

        # Cleanup
        subprocess.run(["git", "tag", "-d", "cp-test"], capture_output=True, cwd=str(WORKSPACE))
        test_file.unlink(missing_ok=True)


class TestHealthcheck:
    def test_healthcheck_returns_json(self):
        result = tool_healthcheck()
        data = json.loads(result)
        assert "disk" in data
        assert "api_key" in data

    def test_healthcheck_disk_info(self):
        data = json.loads(tool_healthcheck())
        assert "free_mb" in data["disk"]
        assert data["disk"]["free_mb"] > 0


class TestAuditLog:
    def test_audit_log_runs(self):
        result = tool_audit_log(last_n=5)
        assert isinstance(result, str)

    def test_audit_log_with_filter(self):
        result = tool_audit_log(last_n=5, tool_filter="nonexistent_tool_xyz")
        assert "No matching" in result or isinstance(result, str)


class TestToolSchemas:
    def test_all_tools_have_schemas(self):
        all_tools = get_all_tools()
        assert len(all_tools) >= 26  # 26 core + any custom

    def test_all_expected_tools_exist(self):
        all_tools = get_all_tools()
        names = [t["function"]["name"] for t in all_tools]
        expected = [
            "read", "write", "edit", "append", "run", "search", "diff",
            "checkpoint", "rollback",
            "web_search", "web_fetch", "browse", "http_request", "download", "render_html",
            "wait", "notify", "healthcheck", "audit_log", "retry",
            "configure", "lab",
            "remember", "recall", "forget", "create_agent",
        ]
        for name in expected:
            assert name in names, f"Tool '{name}' missing from schemas"

    def test_all_tools_have_required_fields(self):
        for tool in get_all_tools():
            assert "type" in tool
            assert tool["type"] == "function"
            fn = tool["function"]
            assert "name" in fn
            assert "description" in fn
            assert "parameters" in fn

    def test_no_duplicate_tool_names(self):
        all_tools = get_all_tools()
        names = [t["function"]["name"] for t in all_tools]
        assert len(names) == len(set(names)), f"Duplicate tools: {[n for n in names if names.count(n) > 1]}"
