#!/usr/bin/env python3
"""Prepare an isolated, clearly labelled frontend for B's local hardware demo.

Only tracked frontend files are read.  C's source tree is never modified, and
this tool does not remove files, install dependencies, or start a web server.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
from datetime import datetime, timezone


DESTINATION = Path("D:/Espressif/local-integration/neckmonitor/frontend")
FRONTEND_PREFIX = PurePosixPath("前端/11.5")
ORIGINAL_DEVICE_LINE = (
    "export const DEMO_DEVICE_ID = '65a1b2c3d4e5f6a7b8c9d0e1_esp32c3'"
)
CONFIGURABLE_DEVICE_LINE = (
    "export const DEMO_DEVICE_ID = import.meta.env.VITE_DEVICE_ID || "
    "'65a1b2c3d4e5f6a7b8c9d0e1_esp32c3'"
)
NOTICE = (
    '<aside role="status" id="bench-integration-notice" '
    'style="box-sizing:border-box;width:100%;padding:12px 16px;'
    'background:#fff4cc;color:#332500;border-bottom:2px solid #e0ac20;'
    'font:600 14px/1.6 system-ui,sans-serif;white-space:normal;'
    'overflow-wrap:anywhere;">'
    "面包板联调 · 历史真机数据回放 · 非佩戴测试；"
    "风险等级、佩戴次数和建议暂不作验收。"
    "</aside>"
)


def git(workspace: Path, *args: str) -> bytes:
    return subprocess.check_output(["git", "-C", str(workspace), *args])


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def reject_reparse_path(path: Path) -> None:
    """Avoid writing through a symlink/junction, including an ancestor."""
    for part in reversed((path, *path.parents)):
        if not part.exists() and not part.is_symlink():
            continue
        info = part.lstat()
        if part.is_symlink() or (
            getattr(info, "st_file_attributes", 0)
            & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
        ):
            raise RuntimeError(f"Refusing linked or reparse path: {part}")


def regular_source(workspace: Path, frontend: Path, git_name: str) -> Path:
    name = PurePosixPath(git_name)
    if name.is_absolute() or ".." in name.parts or "\\" in git_name:
        raise RuntimeError(f"Unsafe tracked path: {git_name}")
    relative = name.relative_to(FRONTEND_PREFIX)
    source = frontend.joinpath(*relative.parts)
    reject_reparse_path(source)
    source.resolve(strict=True).relative_to(frontend.resolve(strict=True))
    if not stat.S_ISREG(source.lstat().st_mode):
        raise RuntimeError(f"Tracked source is not a regular file: {git_name}")
    source.relative_to(workspace)
    return source


def prepare() -> dict:
    workspace = Path(__file__).resolve().parents[3]
    actual_root = Path(os.fsdecode(git(workspace, "rev-parse", "--show-toplevel")).strip())
    if actual_root.resolve() != workspace:
        raise RuntimeError("This tool must be located in the repository's firmware tools directory")
    frontend = workspace.joinpath(*FRONTEND_PREFIX.parts)
    head = git(workspace, "rev-parse", "HEAD").decode("ascii").strip()
    tracked = git(workspace, "ls-files", "-z", "--", FRONTEND_PREFIX.as_posix())
    names = [item.decode("utf-8") for item in tracked.split(b"\0") if item]
    if not names:
        raise RuntimeError("No tracked frontend files found")

    planned: dict[str, tuple[Path, bytes]] = {}
    excluded: list[str] = []
    for name in names:
        relative = PurePosixPath(name).relative_to(FRONTEND_PREFIX)
        if "node_modules" in relative.parts or any(
            part.startswith(".env") and part != ".env.example"
            for part in relative.parts
        ):
            excluded.append(name)
            continue
        source = regular_source(workspace, frontend, name)
        planned[relative.as_posix()] = (source, source.read_bytes())

    if "src/api.js" not in planned or "index.html" not in planned:
        raise RuntimeError("Tracked api.js and index.html are required")
    api = planned["src/api.js"][1].decode("utf-8")
    declaration = re.compile(r"^export const DEMO_DEVICE_ID\b.*$", re.MULTILINE)
    declarations = list(declaration.finditer(api))
    if len(declarations) != 1 or declarations[0].group().rstrip("\r") != ORIGINAL_DEVICE_LINE:
        raise RuntimeError("Unexpected DEMO_DEVICE_ID declaration; review C's changes before copying")
    modified_api = declaration.sub(
        lambda match: CONFIGURABLE_DEVICE_LINE + ("\r" if match.group().endswith("\r") else ""),
        api,
        count=1,
    ).encode("utf-8")

    index = planned["index.html"][1].decode("utf-8")
    mount = '<div id="app"></div>'
    if index.count(mount) != 1 or "bench-integration-notice" in index:
        raise RuntimeError("Unexpected index.html mount point; review before adding the bench notice")
    newline = "\r\n" if "\r\n" in index else "\n"
    modified_index = index.replace(mount, NOTICE + newline + "    " + mount).encode("utf-8")

    destination = DESTINATION
    if destination.drive.upper() != "D:":
        raise RuntimeError("The isolated frontend must remain on drive D")
    reject_reparse_path(destination)
    if destination.exists() and not destination.is_dir():
        raise RuntimeError("The destination is not a directory")
    # Do not silently inherit old environment files with higher Vite precedence.
    if destination.exists():
        for candidate in destination.glob(".env*"):
            if candidate.name not in (".env.example", ".env.local"):
                raise RuntimeError(f"Review existing environment file before preparing: {candidate}")
    for relative in [*planned, ".env.local"]:
        target = destination.joinpath(*PurePosixPath(relative).parts)
        reject_reparse_path(target)
        if target.exists() and not target.is_file():
            raise RuntimeError(f"Destination is not a regular file: {target}")

    manifest_path = destination.parent / "frontend-manifest.json"
    reject_reparse_path(manifest_path)
    source_hashes: dict[str, str] = {}
    destination_hashes: dict[str, str] = {}
    overrides = {"src/api.js": modified_api, "index.html": modified_index}
    for relative, (source, contents) in planned.items():
        target = destination.joinpath(*PurePosixPath(relative).parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        output = overrides.get(relative, contents)
        target.write_bytes(output)
        source_hashes[source.relative_to(workspace).as_posix()] = digest(contents)
        destination_hashes[relative] = digest(output)
    env_contents = (
        "# Local bench integration only; generated outside the repository.\n"
        "VITE_API_BASE=http://127.0.0.1:8080\n"
        "VITE_DEVICE_ID=neck-001\n"
    ).encode("utf-8")
    (destination / ".env.local").write_bytes(env_contents)
    destination_hashes[".env.local"] = digest(env_contents)

    for relative, (source, contents) in planned.items():
        if source.read_bytes() != contents:
            raise RuntimeError(f"Source changed during preparation; rerun after reviewing: {relative}")
    manifest = {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "source_workspace": str(workspace),
        "source_directory": str(frontend),
        "source_head": head,
        "destination": str(destination),
        "copied_files": len(planned),
        "excluded_tracked_files": excluded,
        "source_files_sha256": source_hashes,
        "destination_files_sha256": destination_hashes,
        "copy_only_changes": ["src/api.js", "index.html", ".env.local"],
        "source_files_unchanged": True,
        "note": "Historical non-wear bench data; risk, wear counts and advice are not accepted results.",
    }
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "copied_files": len(planned),
        "source_head": head,
        "destination": str(destination),
        "manifest": str(manifest_path),
        "source_files_unchanged": True,
    }, ensure_ascii=False, indent=2))
    return manifest


if __name__ == "__main__":
    try:
        prepare()
    except (OSError, RuntimeError, ValueError, subprocess.CalledProcessError) as exc:
        raise SystemExit(f"Frontend preparation failed: {exc}") from exc
