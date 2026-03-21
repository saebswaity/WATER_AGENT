"""Tests for the create_agent (sub-agent) tool.

These tests require OPENROUTER_API_KEY to be set.
They make real LLM calls — run sparingly.
"""

import asyncio
import os
import pytest
from pathlib import Path

# Load env
from dotenv import load_dotenv
load_dotenv()

from kernel.tools import tool_create_agent, WORKSPACE

HAS_KEY = bool(os.environ.get("OPENROUTER_API_KEY"))
skip_no_key = pytest.mark.skipif(not HAS_KEY, reason="No OPENROUTER_API_KEY")


@skip_no_key
class TestCreateAgentBasic:
    @pytest.mark.asyncio
    async def test_sub_agent_writes_file(self):
        """Sub-agent should create a file when asked."""
        test_file = WORKSPACE / "data" / "test_sub_write.txt"
        test_file.unlink(missing_ok=True)

        result = await tool_create_agent(
            task='Write exactly "test123" to data/test_sub_write.txt using the write tool. Nothing else.',
            tools_list=["write"],
            budget=3,
        )
        assert "completed" in result.lower() or "write" in result.lower()
        assert test_file.exists(), "Sub-agent should have created the file"
        assert "test123" in test_file.read_text()
        test_file.unlink(missing_ok=True)

    @pytest.mark.asyncio
    async def test_sub_agent_reads_file(self):
        """Sub-agent should read a file and return its contents."""
        test_file = WORKSPACE / "data" / "test_sub_read.txt"
        test_file.parent.mkdir(parents=True, exist_ok=True)
        test_file.write_text("secret_value_42")

        result = await tool_create_agent(
            task='Read data/test_sub_read.txt and tell me what it says. Just return the content.',
            tools_list=["read"],
            budget=3,
        )
        assert "secret_value_42" in result
        test_file.unlink(missing_ok=True)

    @pytest.mark.asyncio
    async def test_sub_agent_respects_budget(self):
        """Sub-agent with budget=1 should only make 1 tool call."""
        result = await tool_create_agent(
            task='List all files in the workspace root directory.',
            tools_list=["read"],
            budget=1,
        )
        # Should complete with at most 1 action
        actions_section = result.split("Actions:")[1].split("Result:")[0] if "Actions:" in result else ""
        action_lines = [l.strip() for l in actions_section.strip().split("\n") if l.strip().startswith("-")]
        assert len(action_lines) <= 1

    @pytest.mark.asyncio
    async def test_sub_agent_limited_tools(self):
        """Sub-agent should only have the tools we give it."""
        result = await tool_create_agent(
            task='Try to run the command "echo hello" using the run tool.',
            tools_list=["read"],  # no run tool!
            budget=3,
        )
        # The run tool should be blocked — the sub-agent should acknowledge it can't use run
        r = result.lower()
        assert "not available" in r or "not have access" in r or "error" in r or "cannot" in r or "blocked" in r

    @pytest.mark.asyncio
    async def test_sub_agent_returns_result(self):
        """Sub-agent result should contain both actions and reply."""
        result = await tool_create_agent(
            task='What is 2+2? Answer with just the number.',
            tools_list=[],  # no tools needed for simple question
            budget=1,
        )
        assert "Result:" in result
        assert "4" in result

    @pytest.mark.asyncio
    async def test_sub_agent_search(self):
        """Sub-agent can search the workspace."""
        result = await tool_create_agent(
            task='Search for all .html files in the pages directory and list them.',
            tools_list=["search", "read"],
            budget=3,
        )
        assert "completed" in result.lower() or ".html" in result.lower()


class TestCreateAgentNoKey:
    @pytest.mark.asyncio
    async def test_no_api_key(self):
        """Should handle missing API key gracefully."""
        old = os.environ.pop("OPENROUTER_API_KEY", None)
        try:
            result = await tool_create_agent("test", budget=1)
            # Should return error, not crash
            assert isinstance(result, str)
        finally:
            if old:
                os.environ["OPENROUTER_API_KEY"] = old


class TestCreateAgentSchema:
    def test_tool_in_schema(self):
        from kernel.tools import get_all_tools
        tools = get_all_tools()
        names = [t["function"]["name"] for t in tools]
        assert "create_agent" in names

    def test_schema_has_required_fields(self):
        from kernel.tools import get_all_tools
        tools = get_all_tools()
        ca = next(t for t in tools if t["function"]["name"] == "create_agent")
        params = ca["function"]["parameters"]
        assert "task" in params.get("required", [])
        assert "task" in params["properties"]
        assert "tools" in params["properties"]
        assert "budget" in params["properties"]
