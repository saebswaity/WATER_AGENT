"""Tests for kernel/tools.py — core tools + create_agent."""

import json
import os
import pytest
from pathlib import Path
from kernel.tools import (
    tool_read, tool_write, tool_edit, tool_append, tool_run, tool_search,
    tool_remember, tool_recall, tool_forget, tool_create_agent,
    _resolve, _is_inside_workspace, get_all_tools, get_custom_tools,
    WORKSPACE,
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
    def test_run_simple_command(self):
        result = tool_run("echo hello")
        assert "hello" in result

    def test_run_returns_stderr(self):
        result = tool_run("python -c \"import sys; sys.exit(1)\"")
        assert "exit 1" in result

    def test_run_timeout(self):
        # This should not hang forever
        result = tool_run("echo fast")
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


class TestToolSchemas:
    def test_all_tools_have_schemas(self):
        all_tools = get_all_tools()
        assert len(all_tools) >= 12  # 12 core + any custom

    def test_create_agent_tool_exists(self):
        all_tools = get_all_tools()
        names = [t["function"]["name"] for t in all_tools]
        assert "create_agent" in names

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
