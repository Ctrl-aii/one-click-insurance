import unittest
from pathlib import Path
from unittest.mock import patch
from tests.gigachat_eval.v10 import run_failure_cycle
from tests.gigachat_eval.v10.run_failure_cycle import choose, summarize

class FailureCycleTests(unittest.TestCase):
    def test_selects_failures_reproducibly(self):
        rows=[{"id":"a1","mode":"ERROR","category":"complex","ok_v8":False},{"id":"a2","mode":"ERROR","category":"rag","ok_v8":False},{"id":"b1","mode":"FALLBACK","category":"history","ok_v8":False},{"id":"p1","mode":"GIGACHAT","ok_v8":True}]
        path=Path(__file__)
        with patch.object(run_failure_cycle,"load_rows",return_value=rows):
            first=choose(run_failure_cycle.failed_cases([path]),3)
            second=choose(run_failure_cycle.failed_cases([path]),3)
        self.assertEqual([x["id"] for x in first],[x["id"] for x in second])
        self.assertEqual({x["id"] for x in first},{"a1","a2","b1"})
    def test_include_passing_keeps_all_rows(self):
        rows=[{"id":"a1","mode":"ERROR","category":"complex","ok_v8":False},{"id":"p1","mode":"GIGACHAT","category":"short","ok_v8":True}]
        with patch.object(run_failure_cycle,"load_rows",return_value=rows):
            selected=choose(run_failure_cycle.failed_cases([Path(__file__)],include_passing=True),2)
        self.assertEqual({x["id"] for x in selected},{"a1","p1"})
    def test_summary_counts_fallback(self):
        self.assertEqual(summarize([{"id":"a","mode":"FALLBACK","ok_v8":False,"category":"short"}])["fallbacks"],1)

if __name__=="__main__": unittest.main()
