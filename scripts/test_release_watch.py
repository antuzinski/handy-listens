import hashlib
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from zipfile import ZipFile

from release_watch import releases, since, analyze, report
from release_inbox import ingest, pending, unpack

REPO = "cjpais/Handy"


def item(i):
    return dict(id=i, tag_name=f"v{i}", published_at=f"2026-01-{i:02}T00:00:00Z",
                draft=False, prerelease=False, body="Untrusted release notes")


def row(i):
    return analyze(REPO, item(i-1), item(i), "v1",
                   lambda *_: dict(files=[dict(filename="src/audio.rs")], total_commits=1),
                   {"src/audio.rs"})


def packet(*rows):
    return dict(schema=1, releases=list(rows), checked="2026-01-03", head="test")


class ReleaseTests(unittest.TestCase):
    def test_paginated_out_of_order(self):
        pages = [[item(3), item(1)] + [dict(item(5), draft=True)] * 98,
                 [item(2), dict(item(4), prerelease=True)]]
        stable = releases(REPO, lambda *_: pages.pop(0))
        self.assertEqual([(a["id"], b["id"]) for a,b in since(stable,"v1")], [(1,2),(2,3)])
        self.assertEqual(since(stable,"v3"), [])
        with self.assertRaises(ValueError):
            since(stable,"v0")

    def test_large_change(self):
        def fetch(repo, url):
            if url.startswith("compare/"):
                return dict(files=[dict(filename="first")] * 300, total_commits=4,
                            merge_base_commit={"sha":"base"})
            return dict(truncated=False, tree=[dict(path="LICENSE", type="blob", sha=url, mode="100644")])
        r = analyze(REPO,item(1),item(2),"v1",fetch,{"LICENSE"})
        self.assertIn("Лицензии",r["areas"])
        self.assertEqual(r["overlap_count"],1)

    def test_queue_recovery(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td)/"test.db"
            db = sqlite3.connect(path)
            ingest(db,packet(row(2)),1)
            db.close()
            db = sqlite3.connect(path)
            try:
                ingest(db,packet(row(3),row(2)),2)
                ingest(db,packet(),3)
                with self.assertRaises(ValueError):
                    ingest(db,packet(row(4),dict(row(5),repo="unexpected")),4)
                self.assertEqual([r["id"] for r in pending(db)], [2,3])
                self.assertIn("Запись", report(pending(db)[0]))
                db.execute("UPDATE queue SET status='delivered' WHERE tag='v2'")
                ingest(db,packet(row(2)),5)
                self.assertEqual([r["id"] for r in pending(db)], [3])
            finally:
                db.close()

    def test_integrity(self):
        buf = io.BytesIO()
        with ZipFile(buf,"w") as z:
            z.writestr("releases.json",json.dumps(packet()))
        raw = buf.getvalue()
        digest = "sha256:"+hashlib.sha256(raw).hexdigest()
        self.assertEqual(unpack(raw,digest,"test"),packet())
        with self.assertRaises(ValueError):
            unpack(raw+b"x",digest,"test")
        with self.assertRaises(ValueError):
            unpack(raw,digest,"wrong")


if __name__ == "__main__":
    unittest.main()
