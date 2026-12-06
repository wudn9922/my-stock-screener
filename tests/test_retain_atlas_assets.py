"""Verify Atlas bundle rollover without publishing or contacting Pages."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts import retain_atlas_assets as retain


def bundle(root, name, files):
    path = root / name
    (path / "assets").mkdir(parents=True)
    for relative, text in files.items():
        (path / "assets" / relative).write_text(text, encoding="utf-8")
    (path / "index.html").write_text(f"page {name}", encoding="utf-8")
    (path / "sw.js").write_text(f"worker {name}", encoding="utf-8")
    return path


class AtlasRolloverTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_previous_entry_can_import_its_entire_lazy_graph(self):
        old = bundle(self.root, "a", {
            "index-Aaaaaaaa.js": "export const getMarket=()=>import('./MarketsPage-D30WVi-n.js');",
            "MarketsPage-D30WVi-n.js": "import './shared-S234abcd.js'; export const market='ok';",
            "shared-S234abcd.js": "export const state='old';",
            "site-Xyyyyyyy.css": "body{background:blue}",
            "unversioned.json": '{"shouldNotBeRetained":true}',
        })
        new = bundle(self.root, "b", {"index-Bbbbbbbb.js": "new entry"})
        self.assertFalse((new / "assets/MarketsPage-D30WVi-n.js").exists())
        self.assertEqual(retain.stage(old, new)[:2], (1, 4))
        for name in ("index-Aaaaaaaa.js", "MarketsPage-D30WVi-n.js", "shared-S234abcd.js", "site-Xyyyyyyy.css"):
            self.assertEqual((new / "assets" / name).read_bytes(), (old / "assets" / name).read_bytes())
        self.assertEqual((new / "index.html").read_text(), "page b")
        self.assertEqual((new / "sw.js").read_text(), "worker b")
        self.assertFalse((new / "assets/unversioned.json").exists())

    def test_deduplicates_builds_and_expires_older_files(self):
        a = bundle(self.root, "a", {"screen-aaaaaaaa.js": "a"})
        b = bundle(self.root, "b", {"screen-bbbbbbbb.js": "b"})
        same = bundle(self.root, "same", {"screen-bbbbbbbb.js": "b"})
        c = bundle(self.root, "c", {"screen-cccccccc.js": "c"})
        with patch.object(retain, "MAX_PRIOR", 1):
            retain.stage(a, b)
            self.assertEqual(retain.stage(b, same)[:2], (1, 1))
            self.assertEqual(retain.stage(same, c)[:2], (1, 1))
        doc = json.loads((c / retain.MANIFEST).read_text())
        self.assertEqual(doc["generations"], [["screen-cccccccc.js"], ["screen-bbbbbbbb.js"]])
        self.assertFalse((c / "assets/screen-aaaaaaaa.js").exists())

    def test_does_not_exceed_budget_or_expose_partial_release(self):
        old = bundle(self.root, "a", {"index-aaaaaaaa.js": "abc", "market-bbbbbbbb.js": "def"})
        new = bundle(self.root, "b", {"index-cccccccc.js": "new"})
        with patch.object(retain, "MAX_BYTES", 4):
            self.assertEqual(retain.stage(old, new), (0, 0, 0))
        self.assertEqual(sorted(p.name for p in (new / "assets").iterdir()), ["index-cccccccc.js"])

    def test_rejects_invalid_old_names_and_symlink_files(self):
        old = bundle(self.root, "a", {"market-aaaaaaaa.js": "old"})
        new = bundle(self.root, "b", {"market-bbbbbbbb.js": "new"})
        outside = self.root / "outside-aaaaaaaa.js"
        outside.write_text("outside", encoding="utf-8")
        (old / "assets" / outside.name).symlink_to(outside)
        (old / retain.MANIFEST).write_text(json.dumps({
            "version": 1, "generations": [["../" + outside.name]],
        }), encoding="utf-8")
        self.assertEqual(retain.stage(old, new), (0, 0, 0))
        (old / retain.MANIFEST).write_text(json.dumps({
            "version": 1, "generations": [[outside.name, "market-aaaaaaaa.js"]],
        }), encoding="utf-8")
        self.assertEqual(retain.stage(old, new), (0, 0, 0))

    def test_atlas_workflow_retains_after_build_without_replacing_current_html(self):
        path = Path(__file__).resolve().parents[1] / ".github/workflows/atlas.yml"
        text = path.read_text()
        retain_step = text.index("python scripts/retain_atlas_assets.py --previous docs/atlas --incoming atlas/dist-pages")
        self.assertIn("- 'scripts/retain_atlas_assets.py'", text)
        self.assertLess(retain_step, text.index("rm -rf docs/atlas"))
        self.assertLess(retain_step, text.index("cp atlas/dist-pages/index.html docs/index.html"))

    def test_same_name_different_contents_protect_current_and_reject_old_graph(self):
        old = bundle(self.root, "a", {"entry-aaaaaaaa.js": "old", "chart-bbbbbbbb.js": "old chart"})
        new = bundle(self.root, "b", {"entry-aaaaaaaa.js": "new"})
        self.assertEqual(retain.stage(old, new), (0, 0, 0))
        self.assertEqual((new / "assets/entry-aaaaaaaa.js").read_text(), "new")
        self.assertFalse((new / "assets/chart-bbbbbbbb.js").exists())
