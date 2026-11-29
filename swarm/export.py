"""Approved posts as CSV or Markdown. The AI label is added here, in code, so
an export can't go out without it."""
import csv
import io
from datetime import date, timedelta

COLUMNS = ["date", "persona", "ai_label", "format", "topic", "hook", "caption",
           "hashtags", "image_prompt", "demo_text"]


def ai_label(name: str) -> str:
    return f"{name} is an AI character. This post was made with AI."


def post_date(start: str, day: int) -> date:
    return date.fromisoformat(start) + timedelta(days=day - 1)


def _cell(value: str) -> str:
    # Spreadsheets run cells that start with these as formulas.
    return "'" + value if value[:1] in "=+-@\t\r" else value


def to_csv(rows: list[dict]) -> str:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(COLUMNS)
    for r in rows:
        label = ai_label(r["name"])
        writer.writerow([_cell(str(v)) for v in (
            post_date(r["start_date"], r["day"]), r["name"], label, r["format"], r["topic"], r["hook"],
            f"{r['caption']}\n\n{label}", " ".join(r["hashtags"]), r["image_prompt"],
            "yes" if r["source"] == "stub" else "no")])
    return out.getvalue()


def to_markdown(rows: list[dict]) -> str:
    parts = ["# Approved posts", ""]
    for r in rows:
        demo = " (demo text)" if r["source"] == "stub" else ""
        parts += [f"## {post_date(r['start_date'], r['day'])}: {r['name']}, {r['format']}{demo}", "",
                  f"**{r['hook']}**", "", r["caption"], "", " ".join(r["hashtags"]), "",
                  f"_{ai_label(r['name'])}_", "", f"Image prompt: {r['image_prompt']}", ""]
    return "\n".join(parts)
