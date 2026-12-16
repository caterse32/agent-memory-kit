import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from memory_kit import MemoryStore  # noqa: E402


class MemoryStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "memory.db")
        self.store = MemoryStore(self.db)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_add_get_and_defaults(self):
        mid = self.store.add("Use pytest for all new tests", tags="Testing, python")
        item = self.store.get(mid)
        self.assertEqual(item["content"], "Use pytest for all new tests")
        self.assertEqual(item["tags"], ["python", "testing"])
        self.assertEqual(item["scope"], "project")
        self.assertTrue(item["created_at"].endswith("+00:00"))

    def test_empty_content_rejected(self):
        with self.assertRaises(ValueError):
            self.store.add("   ")

    def test_search_ranks_and_filters(self):
        a = self.store.add("Deploy uses Docker and GitHub Actions", tags="deploy", scope="project")
        self.store.add("The landing page uses a blue theme", tags="design", scope="project")
        self.store.add("Docker compose runs the local DB", tags="deploy", scope="notes")

        hits = self.store.search("Docker deploy")
        self.assertEqual(hits[0]["id"], a)
        self.assertIn("score", hits[0])

        scoped = self.store.search("Docker", scope="notes")
        self.assertEqual(len(scoped), 1)
        self.assertIn("compose", scoped[0]["content"])

        tagged = self.store.search("Docker", tag="design")
        self.assertEqual(tagged, [])

    def test_chinese_substring_search_fallback(self):
        mid = self.store.add("这个仓库统一使用 pytest 跑测试", tags="测试")
        hits = self.store.search("仓库")
        self.assertEqual(hits[0]["id"], mid)

    def test_list_delete_prune(self):
        first = self.store.add("old note")
        second = self.store.add("recent note")
        self.assertEqual(len(self.store.list()), 2)
        self.assertTrue(self.store.delete(first))
        self.assertFalse(self.store.delete(9999))
        self.assertEqual([i["id"] for i in self.store.list()], [second])

        self.store.conn.execute(
            "UPDATE memories SET created_at = '2020-01-01T00:00:00+00:00' WHERE id = ?",
            (second,),
        )
        self.store.conn.commit()
        self.assertEqual(self.store.prune(30), 1)
        self.assertEqual(self.store.list(), [])

    def test_export_import_dedupes(self):
        self.store.add("memory one", tags="a")
        self.store.add("memory two", tags="b,c")
        exported = self.store.export()
        self.assertEqual(len(exported), 2)

        db2 = MemoryStore(os.path.join(self.tmp.name, "second.db"))
        try:
            self.assertEqual(db2.import_data(exported), 2)
            self.assertEqual(db2.import_data(exported), 0)
            self.assertEqual(db2.stats()["total"], 2)
        finally:
            db2.close()

    def test_context_block(self):
        self.store.add("Always run lint before commit", tags="workflow")
        ctx = self.store.build_context("lint")
        self.assertIn("## Relevant memory (agent-memory-kit)", ctx)
        self.assertIn("Always run lint before commit", ctx)
        self.assertIn("[workflow]", ctx)

    def test_stats(self):
        self.store.add("one", tags="x")
        self.store.add("two", tags="x,y", scope="global")
        st = self.store.stats()
        self.assertEqual(st["total"], 2)
        self.assertEqual(st["scopes"]["global"], 1)
        self.assertEqual(st["top_tags"][0]["tag"], "x")

    def test_cli_roundtrip(self):
        env = dict(os.environ, AGENT_MEMORY_DB=self.db)
        cli = [sys.executable, str(ROOT / "memory_kit.py"), "--db", self.db]
        r = subprocess.run(cli + ["add", "CLI remembers this", "-t", "cli"], capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        r = subprocess.run(cli + ["search", "remembers", "--json"], capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        data = json.loads(r.stdout)
        self.assertEqual(data[0]["content"], "CLI remembers this")


if __name__ == "__main__":
    unittest.main()