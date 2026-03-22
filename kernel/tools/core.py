"""File & workspace tools — read, write, edit, append, run, search, diff, checkpoint, rollback."""

import difflib
import subprocess
from kernel.tools._base import (
    logger, WORKSPACE, _resolve, _is_inside_workspace, _git_commit,
)


def tool_read(path: str) -> str:
    """Read a file or list a directory. Cell can ONLY read inside workspace/."""
    p = _resolve(path)
    if not _is_inside_workspace(p):
        return "Error: access denied — cannot read outside workspace"
    if not p.exists():
        return f"Error: {path} does not exist"
    if p.is_dir():
        items = []
        for f in sorted(p.iterdir()):
            if f.name.startswith(".git"):
                continue
            name = f.name + ("/" if f.is_dir() else "")
            if f.is_file():
                name += f" ({f.stat().st_size}b)"
            items.append(name)
        return "\n".join(items) or "(empty directory)"
    return p.read_text(encoding="utf-8", errors="replace")


def tool_write(path: str, content: str) -> str:
    """Write/create a file inside workspace/. Auto git commits."""
    p = _resolve(path)
    if not _is_inside_workspace(p):
        return "Error: access denied — cannot write outside workspace"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    rel = p.relative_to(WORKSPACE)
    _git_commit(f"write: {rel}")
    logger.info(f"Wrote {rel} ({len(content)}b)")
    return f"OK: wrote {rel} ({len(content)} bytes)"


def tool_edit(path: str, old_string: str, new_string: str) -> str:
    """Find and replace a specific string in a file. The old_string must appear exactly ONCE."""
    p = _resolve(path)
    if not _is_inside_workspace(p):
        return "Error: access denied — cannot edit outside workspace"
    if not p.exists():
        return f"Error: {path} does not exist"
    if not p.is_file():
        return f"Error: {path} is not a file"
    content = p.read_text(encoding="utf-8", errors="replace")
    count = content.count(old_string)
    if count == 0:
        return f"Error: old_string not found in {path}. Read the file first to get the exact text."
    if count > 1:
        return f"Error: old_string found {count} times in {path}. Provide more context to make it unique."
    new_content = content.replace(old_string, new_string, 1)
    p.write_text(new_content, encoding="utf-8")
    rel = p.relative_to(WORKSPACE)
    _git_commit(f"edit: {rel}")
    logger.info(f"Edited {rel}")
    return f"OK: edited {rel} (replaced {len(old_string)} chars with {len(new_string)} chars)"


def tool_append(path: str, content: str) -> str:
    """Append content to end of a file inside workspace/."""
    p = _resolve(path)
    if not _is_inside_workspace(p):
        return "Error: access denied — cannot append outside workspace"
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a", encoding="utf-8") as f:
        f.write(content)
    rel = p.relative_to(WORKSPACE)
    _git_commit(f"append: {rel}")
    logger.info(f"Appended to {rel} ({len(content)}b)")
    return f"OK: appended {len(content)} bytes to {rel}"


async def tool_run(command: str) -> str:
    """Run a shell command. CWD is workspace/. 30s timeout. Non-blocking (async)."""
    import asyncio
    try:
        proc = await asyncio.create_subprocess_shell(
            command,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=str(WORKSPACE),
        )
        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=30)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            return "Error: timed out (30s)"

        out = ""
        if stdout:
            out += stdout.decode(errors="replace")
        if stderr:
            out += ("\n" if out else "") + stderr.decode(errors="replace")
        if proc.returncode != 0:
            out += f"\n[exit {proc.returncode}]"
        return (out.strip() or "(no output)")[:5000]
    except Exception as e:
        return f"Error: {e}"


def tool_search(pattern: str, path: str = ".") -> str:
    """Search filenames (glob: *.py) or file contents (plain text)."""
    clean = path.strip()
    if clean.startswith("workspace"):
        clean = clean.replace("workspace", ".", 1)
    p = _resolve(clean)
    if not _is_inside_workspace(p):
        return "Error: search path outside workspace"
    results = []
    if "*" in pattern or "?" in pattern:
        for m in sorted(p.rglob(pattern)):
            if "__pycache__" in str(m) or ".git" in str(m):
                continue
            results.append(str(m.relative_to(WORKSPACE)))
    else:
        exts = {".py", ".yaml", ".json", ".html", ".js", ".css", ".md", ".txt", ".sh"}
        for f in sorted(p.rglob("*")):
            if not f.is_file() or f.suffix not in exts:
                continue
            if "__pycache__" in str(f) or ".git" in str(f):
                continue
            try:
                for i, line in enumerate(f.read_text(errors="replace").split("\n"), 1):
                    if pattern.lower() in line.lower():
                        results.append(f"{f.relative_to(WORKSPACE)}:{i}: {line.strip()}")
            except Exception:
                pass
    return "\n".join(results[:50]) or "No matches"


def tool_diff(path: str = "", path2: str = "") -> str:
    """Show differences. No args = git diff. Two paths = compare files."""
    if path and path2:
        p1, p2 = _resolve(path), _resolve(path2)
        if not _is_inside_workspace(p1) or not _is_inside_workspace(p2):
            return "Error: access denied"
        if not p1.exists():
            return f"Error: {path} not found"
        if not p2.exists():
            return f"Error: {path2} not found"
        try:
            lines1 = p1.read_text(errors="replace").splitlines(keepends=True)
            lines2 = p2.read_text(errors="replace").splitlines(keepends=True)
            diff = difflib.unified_diff(lines1, lines2, fromfile=path, tofile=path2)
            result = "".join(diff)
            return (result[:5000] or "(files are identical)")
        except Exception as e:
            return f"Error: {e}"
    else:
        args = ["git", "diff"]
        if path:
            p = _resolve(path)
            if not _is_inside_workspace(p):
                return "Error: access denied"
            try:
                args.append(str(p.relative_to(WORKSPACE)))
            except ValueError:
                return "Error: path outside workspace"
        try:
            r = subprocess.run(args, capture_output=True, text=True, timeout=10, cwd=str(WORKSPACE))
            return (r.stdout[:5000] or "(no changes)")
        except Exception as e:
            return f"Error: {e}"


# ── NEW: checkpoint & rollback ────────────────────────────────

def tool_checkpoint(label: str) -> str:
    """Create a named save-point (git tag). Use before risky operations so you can rollback."""
    import re
    safe = re.sub(r'[^a-zA-Z0-9_-]', '_', label.strip())[:50]
    if not safe:
        return "Error: label cannot be empty"
    try:
        # Check if tag already exists
        r = subprocess.run(["git", "tag", "-l", safe], capture_output=True, text=True,
                           timeout=5, cwd=str(WORKSPACE))
        if safe in r.stdout:
            return f"Error: checkpoint '{safe}' already exists. Use a different name."
        # Commit any pending changes first
        _git_commit(f"checkpoint: {safe}")
        # Create the tag
        subprocess.run(["git", "tag", safe, "-m", f"Checkpoint: {label}"],
                       capture_output=True, timeout=5, cwd=str(WORKSPACE))
        logger.info(f"Checkpoint created: {safe}")
        return f"OK: checkpoint '{safe}' created. Use rollback('{safe}') to restore."
    except Exception as e:
        return f"Error creating checkpoint: {e}"


def tool_rollback(label: str) -> str:
    """Rollback workspace to a named checkpoint. Undoes all changes since that point."""
    import re
    safe = re.sub(r'[^a-zA-Z0-9_-]', '_', label.strip())[:50]
    if not safe:
        return "Error: label cannot be empty"
    try:
        # Verify tag exists
        r = subprocess.run(["git", "tag", "-l", safe], capture_output=True, text=True,
                           timeout=5, cwd=str(WORKSPACE))
        if safe not in r.stdout:
            # List available checkpoints
            all_tags = subprocess.run(["git", "tag", "-l"], capture_output=True, text=True,
                                      timeout=5, cwd=str(WORKSPACE))
            tags = all_tags.stdout.strip()
            return f"Error: checkpoint '{safe}' not found. Available: {tags or '(none)'}"
        # Restore files to checkpoint state and commit
        subprocess.run(["git", "checkout", safe, "--", "."],
                       capture_output=True, timeout=10, cwd=str(WORKSPACE))
        _git_commit(f"rollback to: {safe}")
        logger.info(f"Rolled back to: {safe}")
        return f"OK: workspace restored to checkpoint '{safe}'"
    except Exception as e:
        return f"Error rolling back: {e}"
