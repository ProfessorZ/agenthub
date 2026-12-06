#!/usr/bin/env python3
"""Validate and package Agenthub skills into Agensi / Agent Skills .zip bundles.

Usage:
    python3 scripts/package-skills.py --check
    python3 scripts/package-skills.py --out-dir dist/skills
"""

from __future__ import annotations

import argparse
import re
import sys
import zipfile
from pathlib import Path

NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
LINK_RE = re.compile(r"`((?:references|scripts|templates|assets)/[^`\s]+)`")
BINARY_SUFFIXES = frozenset(
    {
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".pdf",
        ".zip",
        ".tar",
        ".gz",
        ".exe",
        ".bin",
        ".pyc",
    }
)


def parse_frontmatter(text: str) -> tuple[dict[str, str], str]:
    """Extract top-level scalar YAML frontmatter keys and the Markdown body."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise ValueError("Missing opening '---' YAML frontmatter delimiter.")
    end = None
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            end = index
            break
    if end is None:
        raise ValueError("Missing closing '---' YAML frontmatter delimiter.")

    fields: dict[str, str] = {}
    for line in lines[1:end]:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if line[0].isspace():
            # Nested mapping/list under a parent key (e.g. metadata:)
            continue
        key, sep, raw_value = line.partition(":")
        if not sep:
            raise ValueError(f"Malformed frontmatter line: {line!r}")
        fields[key.strip()] = raw_value.strip().strip("\"'")

    body = "\n".join(lines[end + 1 :]).strip()
    return fields, body


def validate_skill(skill_dir: Path) -> list[str]:
    """Validate one skill directory against the Agent Skills / Agensi specification."""
    errors: list[str] = []
    skill_md = skill_dir / "SKILL.md"
    if not skill_md.is_file():
        return [f"{skill_dir}: missing SKILL.md"]

    text = skill_md.read_text(encoding="utf-8")
    try:
        fields, body = parse_frontmatter(text)
    except ValueError as exc:
        return [f"{skill_md}: {exc}"]

    name = fields.get("name", "")
    description = fields.get("description", "")

    if not name:
        errors.append(f"{skill_md}: missing required 'name' field")
    else:
        if len(name) > 64:
            errors.append(f"{skill_md}: 'name' exceeds 64 characters ({len(name)})")
        if not NAME_RE.match(name):
            errors.append(
                f"{skill_md}: 'name' must be lowercase alphanumeric and hyphens only ({name!r})"
            )
        if name != skill_dir.name:
            errors.append(
                f"{skill_md}: 'name' ({name!r}) must match directory name ({skill_dir.name!r})"
            )

    if not description:
        errors.append(f"{skill_md}: missing required 'description' field")
    elif len(description) > 1024:
        errors.append(f"{skill_md}: 'description' exceeds 1024 characters ({len(description)})")

    if not body:
        errors.append(f"{skill_md}: Markdown body must not be empty")

    for ref in LINK_RE.findall(body):
        if not (skill_dir / ref).is_file():
            errors.append(f"{skill_md}: referenced file '{ref}' does not exist")

    for path in sorted(skill_dir.rglob("*")):
        if not path.is_file():
            continue
        if path.suffix.lower() in BINARY_SUFFIXES:
            errors.append(f"{path}: binary files should not be packaged in skill bundles")

    return errors


def discover_skills(skills_root: Path) -> list[Path]:
    """Return all skill directories under ``skills_root`` in sorted order."""
    if not skills_root.is_dir():
        return []
    return sorted(
        entry
        for entry in skills_root.iterdir()
        if entry.is_dir() and not entry.name.startswith(".")
    )


def write_zip(out_path: Path, files: list[tuple[Path, str]]) -> None:
    """Write a deterministic zip archive from ``(source_path, arcname)`` pairs."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for source, arcname in sorted(files, key=lambda pair: pair[1]):
            info = zipfile.ZipInfo(arcname, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, source.read_bytes())


def main(argv: list[str] | None = None) -> int:
    """Validate skills and optionally emit individual and pack .zip files."""
    parser = argparse.ArgumentParser(description="Validate and bundle Agenthub skills.")
    parser.add_argument(
        "--skills-dir",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "skills",
        help="Directory containing skill folders.",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        help="Directory where .zip bundles will be written.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Validate skills without writing archives.",
    )
    args = parser.parse_args(argv)

    skill_dirs = discover_skills(args.skills_dir)
    if not skill_dirs:
        print(f"No skills found under {args.skills_dir}", file=sys.stderr)
        return 1

    all_errors: list[str] = []
    for skill_dir in skill_dirs:
        all_errors.extend(validate_skill(skill_dir))

    if all_errors:
        for err in all_errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1

    names = ", ".join(d.name for d in skill_dirs)
    print(f"Validated {len(skill_dirs)} skills: {names}")

    if args.check or args.out_dir is None:
        return 0

    pack_files: list[tuple[Path, str]] = []
    for skill_dir in skill_dirs:
        single_files = [
            (path, str(path.relative_to(skill_dir)))
            for path in sorted(skill_dir.rglob("*"))
            if path.is_file() and not path.name.startswith(".")
        ]
        single_zip = args.out_dir / f"{skill_dir.name}.zip"
        write_zip(single_zip, single_files)
        print(f"  wrote {single_zip}")

        for path, rel in single_files:
            pack_files.append((path, f"{skill_dir.name}/{rel}"))

    pack_zip = args.out_dir / "agenthub-skill-pack.zip"
    write_zip(pack_zip, pack_files)
    print(f"  wrote {pack_zip}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
