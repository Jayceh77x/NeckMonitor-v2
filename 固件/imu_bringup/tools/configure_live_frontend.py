#!/usr/bin/env python3
"""Add B's serial preview to the fixed D-drive integration copy only."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import stat


DESTINATION = Path("D:/Espressif/local-integration/neckmonitor/frontend")
MANIFEST = DESTINATION.parent / "frontend-live-manifest.json"
SCRIPT_TAG = '<script type="module" src="/local-live-panel.mjs"></script>'
NOTICE_TEXT = (
    "面包板联调 · 历史真机数据回放 + 实时串口预览 · 非佩戴测试；"
    "风险等级、佩戴次数和建议暂不作验收。"
)
START = "// BEGIN B LOCAL REPORT REFRESH"
END = "// END B LOCAL REPORT REFRESH"
REFRESH_BLOCK = """// BEGIN B LOCAL REPORT REFRESH
// Local integration copy: refresh backend cards only after confirmed insertion.
let localRefreshInFlight = false
let localRefreshAgain = false
async function refreshStoredReport() {
  if (localRefreshInFlight) {
    localRefreshAgain = true
    return
  }
  localRefreshInFlight = true
  try {
    do {
      localRefreshAgain = false
      await loadAll()
    } while (localRefreshAgain)
  } finally {
    localRefreshInFlight = false
  }
}
onMounted(() => {
  refreshStoredReport()
  window.addEventListener('neckmonitor:report-stored', refreshStoredReport)
})
onUnmounted(() => {
  window.removeEventListener('neckmonitor:report-stored', refreshStoredReport)
})
// END B LOCAL REPORT REFRESH"""


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def reject_link(path: Path) -> None:
    for part in reversed((path, *path.parents)):
        if not part.exists() and not part.is_symlink():
            continue
        info = part.lstat()
        if part.is_symlink() or (
            getattr(info, "st_file_attributes", 0)
            & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
        ):
            raise RuntimeError(f"Refusing linked or reparse path: {part}")


def configure() -> dict:
    tools = Path(__file__).resolve().parent
    workspace = tools.parents[2]
    destination = DESTINATION
    if destination.drive.upper() != "D:" or not destination.is_dir():
        raise RuntimeError("Prepare the fixed D-drive frontend integration copy first")
    index_path = destination / "index.html"
    component_path = destination / "src/components/PersonalView.vue"
    script_path = destination / "public/local-live-panel.mjs"
    for path in [destination, index_path, component_path, script_path, MANIFEST]:
        reject_link(path)
    originals = {
        "index.html": index_path.read_bytes(),
        "src/components/PersonalView.vue": component_path.read_bytes(),
    }
    before_hashes = {relative: digest(contents) for relative, contents in originals.items()}
    before_hashes["public/local-live-panel.mjs"] = digest(script_path.read_bytes()) if script_path.exists() else None
    index = originals["index.html"].decode("utf-8")
    component = originals["src/components/PersonalView.vue"].decode("utf-8")
    mount = '<div id="app"></div>'
    notice_pattern = re.compile(r'(<aside\b[^>]*\bid="bench-integration-notice"[^>]*>)(.*?)(</aside>)', re.DOTALL)
    if index.count(mount) != 1 or len(list(notice_pattern.finditer(index))) != 1:
        raise RuntimeError("Unexpected integration notice or app mount; review the isolated copy")
    index = notice_pattern.sub(lambda match: match.group(1) + NOTICE_TEXT + match.group(3), index)
    if index.count(SCRIPT_TAG) > 1:
        raise RuntimeError("Multiple local preview script tags found")
    if SCRIPT_TAG not in index:
        if index.count('<script type="module" src="/src/main.js"></script>') != 1:
            raise RuntimeError("Unexpected frontend entry script")
        index = index.replace('<script type="module" src="/src/main.js"></script>',
                              '<script type="module" src="/src/main.js"></script>\n    ' + SCRIPT_TAG)
    old_import = "import { ref, onMounted, computed } from 'vue'"
    new_import = "import { ref, onMounted, onUnmounted, computed } from 'vue'"
    if new_import not in component:
        if component.count(old_import) != 1:
            raise RuntimeError("Unexpected Vue import in PersonalView; review before patching")
        component = component.replace(old_import, new_import)
    if START in component or END in component:
        if component.count(START) != 1 or component.count(END) != 1:
            raise RuntimeError("Ambiguous local refresh markers")
        marked = re.compile(re.escape(START) + r".*?" + re.escape(END), re.DOTALL)
        component = marked.sub(lambda _: REFRESH_BLOCK, component)
    else:
        if component.count("onMounted(loadAll)") != 1:
            raise RuntimeError("Unexpected loadAll hook in PersonalView; review before patching")
        component = component.replace("onMounted(loadAll)", REFRESH_BLOCK)
    if component.count("async function loadAll()") != 1:
        raise RuntimeError("Expected exactly one loadAll function")
    panel = (tools / "live_panel.mjs").read_bytes()
    if b"http://127.0.0.1:8765" not in panel:
        raise RuntimeError("Local panel must address the loopback bridge")
    # Read the team's source for an audit hash; never write to it.
    source_paths = [workspace / "前端/11.5/index.html",
                    workspace / "前端/11.5/src/components/PersonalView.vue"]
    source_hashes = {str(path): digest(path.read_bytes()) for path in source_paths}
    outputs = {
        "index.html": index.encode("utf-8"),
        "src/components/PersonalView.vue": component.encode("utf-8"),
        "public/local-live-panel.mjs": panel,
    }
    previous = json.loads(MANIFEST.read_text(encoding="utf-8")) if MANIFEST.exists() else None
    first_before = (previous or {}).get("before_sha256", before_hashes)
    # An older manifest may predate the explicit new-file audit entry.
    first_before.setdefault("public/local-live-panel.mjs", None)
    for relative, content in outputs.items():
        target = destination / relative
        reject_link(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists() or target.read_bytes() != content:
            target.write_bytes(content)
    for path in source_paths:
        if digest(path.read_bytes()) != source_hashes[str(path)]:
            raise RuntimeError("Team source changed during configuration; review concurrent changes")
    manifest = {
        "created_at_utc": (previous or {}).get("created_at_utc", datetime.now(timezone.utc).isoformat()),
        "updated_at_utc": datetime.now(timezone.utc).isoformat(),
        "destination": str(destination),
        "bridge_api": "http://127.0.0.1:8765",
        "changed_copy_files": list(outputs),
        "before_sha256": first_before,
        "after_sha256": {relative: digest(contents) for relative, contents in outputs.items()},
        "team_source_sha256": source_hashes,
        "team_source_unchanged": True,
        "refresh_event": "neckmonitor:report-stored",
        "notice": NOTICE_TEXT,
        "note": "Bench preview only; no risk or wear classification inferred from serial data.",
    }
    MANIFEST.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"destination": str(destination), "manifest": str(MANIFEST),
                      "team_source_unchanged": True}, ensure_ascii=False, indent=2))
    return manifest


if __name__ == "__main__":
    try:
        configure()
    except (OSError, ValueError, RuntimeError) as failure:
        raise SystemExit(f"Live frontend configuration failed: {failure}") from failure
