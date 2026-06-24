from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path

from mcp.server.fastmcp import FastMCP

logger = logging.getLogger("machine_spirit.memory")

_SCRIPT_DIR = Path(__file__).resolve().parent
MEMORY_DIR = _SCRIPT_DIR.parent.parent / "memory"

INDEX_FILE = MEMORY_DIR / "_memory_index.md"


def _ensure_dir() -> None:
    MEMORY_DIR.mkdir(parents=True, exist_ok=True)


def _ensure_index() -> None:
    _ensure_dir()
    if not INDEX_FILE.exists():
        INDEX_FILE.write_text(
            "# Memory Index\n\n"
            "## Entries\n\n"
            "No entries yet.\n",
            encoding="utf-8",
        )


def _parse_index() -> list[dict]:
    _ensure_index()
    text = INDEX_FILE.read_text(encoding="utf-8")
    entries: list[dict] = []
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("- [") and line.endswith("]"):
            try:
                json_str = line[3:-1]
                entry = json.loads(json_str)
                entries.append(entry)
            except json.JSONDecodeError:
                continue
    return entries


def _save_index(entries: list[dict]) -> None:
    _ensure_index()
    lines = ["# Memory Index", "", "## Entries", ""]
    if not entries:
        lines.append("No entries yet.")
    else:
        for entry in entries:
            lines.append(f"- [{json.dumps(entry, ensure_ascii=False)}]")
    INDEX_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _find_entry(entries: list[dict], key: str) -> dict | None:
    for entry in entries:
        if entry.get("key") == key:
            return entry
    return None


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


mcp = FastMCP(
    "machine-spirit-memory",
    instructions="Local memory storage for Machine Spirit. Stores and retrieves notes as markdown files in the memory/ directory.",
)


@mcp.tool()
async def list_memory() -> str:
    """List all stored memory entries with keys and descriptions."""
    entries = _parse_index()
    if not entries:
        return "No entries in memory."
    lines = []
    for entry in entries:
        key = entry.get("key", "unknown")
        desc = entry.get("description", "")
        updated = entry.get("updated", "")
        lines.append(f"- **{key}** — {desc}")
        if updated:
            lines.append(f"  Updated: {updated}")
    return "\n".join(lines)


@mcp.tool()
async def write_memory(key: str, content: str, description: str = "") -> str:
    """Write or update a memory entry. Creates or overwrites the file.
    
    Args:
        key: Unique identifier for the memory entry.
        content: The actual content to store as markdown.
        description: Short description of the entry.
    """
    _ensure_dir()
    _ensure_index()
    entries = _parse_index()
    existing = _find_entry(entries, key)

    now = _now_iso()
    file_path = MEMORY_DIR / f"{key}.md"

    header = ""
    if description:
        header = f"---\ndescription: {description}\n---\n\n"
    if existing and existing.get("created"):
        header += f"> Saved: {existing['created']}\n\n"
    else:
        header += f"> Saved: {now}\n\n"

    file_path.write_text(header + content, encoding="utf-8")

    if existing:
        entries = [e for e in entries if e.get("key") != key]
        entries.append({"key": key, "description": description, "created": existing.get("created", now), "updated": now})
    else:
        entries.append({"key": key, "description": description, "created": now, "updated": now})

    _save_index(entries)
    return f"Memory written: {key}"


@mcp.tool()
async def read_memory(key: str) -> str:
    """Read a memory entry by key.
    
    Args:
        key: The unique identifier of the memory entry.
    """
    _ensure_index()
    entries = _parse_index()
    entry = _find_entry(entries, key)
    if not entry:
        return f"Memory not found: {key}"

    file_path = MEMORY_DIR / f"{key}.md"
    if not file_path.exists():
        return f"Memory file missing: {key}"

    content = file_path.read_text(encoding="utf-8")
    desc = entry.get("description", "")
    updated = entry.get("updated", "")

    header = f"Key: {key}"
    if desc:
        header += f"\nDescription: {desc}"
    if updated:
        header += f"\nLast updated: {updated}"
    header += "\n\n"

    return header + content


if __name__ == "__main__":
    import sys

    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    mcp.run(transport="stdio")
