"""Separate the SQL statement from the model's text response."""

from __future__ import annotations


def extract_sql(content: str) -> str:
    """Remove only whitespace and one whole-response SQL code fence."""
    text = content.strip()
    lines = text.splitlines()
    if len(lines) >= 3 and lines[0].strip().lower() in {"```", "```sql", "```mysql"} and lines[-1].strip() == "```":
        if any(line.strip().startswith("```") for line in lines[1:-1]):
            return text
        return "\n".join(lines[1:-1]).strip()
    return text
