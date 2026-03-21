"""Tests for kernel/agent.py — multi-cell agent."""

import pytest
from pathlib import Path
from kernel.agent import load_cell, list_cells, _system_prompt, _filter_tools, _estimate_tokens, _context_info


CELL_ROOT = Path(__file__).resolve().parent.parent


class TestLoadCell:
    def test_load_default_water(self):
        cell = load_cell("water")
        assert cell["name"] == "water"
        assert cell["_id"] == "water"
        assert "llm" in cell

    def test_load_researcher(self):
        cell = load_cell("researcher")
        assert cell["name"] == "researcher"
        assert cell["_id"] == "researcher"
        assert cell["llm"]["temperature"] == 0.1
        assert "tools" in cell
        assert "web_search" in cell["tools"]
        assert "run" not in cell["tools"]

    def test_load_builder(self):
        cell = load_cell("builder")
        assert cell["name"] == "builder"
        assert "run" in cell["tools"]
        assert "web_search" not in cell["tools"]

    def test_load_nonexistent_falls_back(self):
        cell = load_cell("nonexistent_cell_xyz")
        # Should fall back to cell.yaml or defaults
        assert cell["_id"] == "nonexistent_cell_xyz"
        assert "llm" in cell

    def test_cell_has_id(self):
        for cell_id in ["water", "researcher", "builder"]:
            cell = load_cell(cell_id)
            assert cell["_id"] == cell_id


class TestListCells:
    def test_lists_all_cells(self):
        cells = list_cells()
        names = [c["id"] for c in cells]
        assert "water" in names
        assert "researcher" in names
        assert "builder" in names

    def test_cell_has_required_fields(self):
        cells = list_cells()
        for c in cells:
            assert "id" in c
            assert "name" in c
            assert "purpose" in c


class TestSystemPrompt:
    def test_contains_cell_name(self):
        cell = load_cell("water")
        prompt = _system_prompt(cell)
        assert "water" in prompt

    def test_contains_cell_purpose(self):
        cell = load_cell("researcher")
        prompt = _system_prompt(cell)
        assert "search the web" in prompt.lower() or "research" in prompt.lower()

    def test_contains_other_cells(self):
        cell = load_cell("water")
        prompt = _system_prompt(cell)
        # water should see researcher and builder
        assert "researcher" in prompt
        assert "builder" in prompt

    def test_cell_doesnt_see_itself(self):
        cell = load_cell("researcher")
        prompt = _system_prompt(cell)
        # researcher should NOT be listed in "OTHER CELLS"
        # (it should see itself in the header, but not in OTHER CELLS section)
        lines = prompt.split("\n")
        other_section = False
        for line in lines:
            if "OTHER CELLS" in line:
                other_section = True
            if other_section and line.strip().startswith("- researcher:"):
                pytest.fail("Cell sees itself in OTHER CELLS section")

    def test_contains_create_agent_docs(self):
        cell = load_cell("water")
        prompt = _system_prompt(cell)
        assert "create_agent" in prompt.lower() or "sub-agent" in prompt.lower()

    def test_no_sidecar_in_instructions(self):
        cell = load_cell("water")
        prompt = _system_prompt(cell)
        # Sidecar should not be mentioned in instructions/rules
        # (it may appear in workspace file listing if sidecar/main.py exists)
        assert "proxies /x/*" not in prompt
        assert "port 8001" not in prompt


class TestFilterTools:
    def test_no_filter_returns_all(self):
        all_tools = [
            {"function": {"name": "read"}},
            {"function": {"name": "write"}},
            {"function": {"name": "run"}},
        ]
        cell = {"name": "water"}  # no "tools" key = all allowed
        result = _filter_tools(all_tools, cell)
        assert len(result) == 3

    def test_filter_limits_tools(self):
        all_tools = [
            {"function": {"name": "read"}},
            {"function": {"name": "write"}},
            {"function": {"name": "run"}},
            {"function": {"name": "web_search"}},
        ]
        cell = {"name": "researcher", "tools": ["read", "web_search"]}
        result = _filter_tools(all_tools, cell)
        assert len(result) == 2
        names = [t["function"]["name"] for t in result]
        assert "read" in names
        assert "web_search" in names
        assert "run" not in names

    def test_researcher_has_no_run(self):
        from kernel.tools import get_all_tools
        all_tools = get_all_tools()
        cell = load_cell("researcher")
        filtered = _filter_tools(all_tools, cell)
        names = [t["function"]["name"] for t in filtered]
        assert "run" not in names
        assert "web_search" in names

    def test_builder_has_no_web_search(self):
        from kernel.tools import get_all_tools
        all_tools = get_all_tools()
        cell = load_cell("builder")
        filtered = _filter_tools(all_tools, cell)
        names = [t["function"]["name"] for t in filtered]
        assert "web_search" not in names
        assert "run" in names


class TestTokenEstimation:
    def test_empty_messages(self):
        assert _estimate_tokens([]) == 0

    def test_simple_message(self):
        msgs = [{"role": "user", "content": "hello world"}]  # 11 chars = ~2 tokens
        tokens = _estimate_tokens(msgs)
        assert tokens > 0

    def test_with_tool_calls(self):
        msgs = [{"role": "assistant", "content": "thinking",
                 "tool_calls": [{"function": {"name": "read", "arguments": '{"path":"test.txt"}'}}]}]
        tokens = _estimate_tokens(msgs)
        assert tokens > 0


class TestContextInfo:
    def test_returns_required_fields(self):
        msgs = [{"role": "user", "content": "hi"}]
        info = _context_info(msgs, "google/gemini-3-flash-preview")
        assert "used" in info
        assert "limit" in info
        assert "percent" in info

    def test_known_model_limit(self):
        info = _context_info([], "google/gemini-3-flash-preview")
        assert info["limit"] == 1_000_000

    def test_unknown_model_default(self):
        info = _context_info([], "unknown/model")
        assert info["limit"] == 128_000

    def test_percent_calculation(self):
        msgs = [{"role": "user", "content": "a" * 4000}]  # ~1000 tokens
        info = _context_info(msgs, "google/gemini-3-flash-preview")
        assert info["percent"] == pytest.approx(0.1, abs=0.1)
