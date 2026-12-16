import importlib.util
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

root=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location("assembly_health",root/".github/operations/health.py")
health=importlib.util.module_from_spec(spec);spec.loader.exec_module(health)

class ReleaseGuardTests(unittest.TestCase):
    def test_reject_stale_and_all_error_snapshots(self):
        day="2026-12-16"
        snap={"date":day,"sections":{k:{"status":"ok","items":[]} for k in health.SPORTS}}
        self.assertTrue(health.valid(snap,day))
        self.assertFalse(health.valid(snap,"2026-12-17"))
        for section in snap["sections"].values():section["status"]="error"
        self.assertFalse(health.valid(snap,day))
    def test_monitor_date_and_age(self):
        now=datetime(2026,12,16,19,tzinfo=ZoneInfo("Asia/Tokyo"))
        self.assertTrue(health.reasons(now,{}, {}, {}))
    def test_stable_workflow_does_not_promote_on_failure(self):
        workflow=(root/".github/workflows/refresh.yml").read_text()
        self.assertIn("select stable",workflow)
        self.assertIn("select candidate",workflow)
        self.assertGreater(workflow.index("name: Promote only a successfully published candidate"),workflow.index("name: Deploy to GitHub Pages"))
        self.assertIn("github.event_name == 'push' && success()",workflow)
        emergency=(root/".github/workflows/emergency.yml").read_text()
        self.assertIn("workflow_run:",emergency)
        self.assertIn("select stable",emergency)
        self.assertIn("group: assembly-pages",emergency)
