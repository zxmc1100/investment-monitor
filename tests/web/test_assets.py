"""Static checks on the SPA: index.html's assets exist; every relative ES import resolves."""
import re
from pathlib import Path

WEB = Path(__file__).resolve().parents[2] / "web"


def test_index_references_exist():
    html = (WEB / "index.html").read_text(encoding="utf-8")
    refs = re.findall(r'(?:src|href)="(app/[^"]+)"', html)
    assert len(refs) == 6, refs
    assert '<link rel="icon" href="app/icon.svg" type="image/svg+xml">' in html       # the bookmark's icon
    assert '<link rel="apple-touch-icon" href="app/icon-180.png">' in html            # Safari's
    missing = [r for r in refs if not (WEB / r).exists()]
    assert not missing, missing
    assert '<meta name="im-mode" content="live">' in html


def test_relative_imports_resolve():
    bad = []
    for f in sorted((WEB / "app").rglob("*.js")):
        if "vendor" in f.parts:
            continue
        for spec in re.findall(r'from\s+"(\.{1,2}/[^"]+)"', f.read_text(encoding="utf-8")):
            if not (f.parent / spec).resolve().exists():
                bad.append(f"{f.relative_to(WEB)} -> {spec}")
    assert not bad, bad


def test_a_view_switch_redraws_followers():
    """A chip that switches a table's view can move its cursor (the old row may not be in the new view): the panels
    following that table are drawn again, as after a cursor move (a detail table following a list split into views)."""
    src = (WEB / "app" / "app.js").read_text(encoding="utf-8")
    body = re.search(r"\n    setPick\(id, k\) \{\n(.*?)\n    \},\n", src, re.S)
    assert body and "followers(id)" in body.group(1)


def test_a_view_switch_opens_on_page_one():
    """Another view of a panel opens on its first row, page 1 (the owner, 2026-12-09) — as a new sort does (`top`)."""
    src = (WEB / "app" / "app.js").read_text(encoding="utf-8")
    body = re.search(r"\n    setPick\(id, k\) \{\n(.*?)\n    \},\n", src, re.S)
    assert body and "if (p.views) t.top = true;" in body.group(1)
