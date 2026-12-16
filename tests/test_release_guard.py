import importlib.util
import unittest
import json,os,subprocess,tempfile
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

    def test_stable_checkout_preserves_live_data_and_uncommitted_candidate_is_not_promoted(self):
        shell=root/".github/operations/release.sh"
        with tempfile.TemporaryDirectory() as tmp:
            repo=Path(tmp)
            def git(*args):
                return subprocess.check_output(["git","-C",tmp,*args],text=True).strip()
            git("init","-q")
            git("config","user.name","Test")
            git("config","user.email","test@example.invalid")
            for folder in ("scripts","tests","data"):(repo/folder).mkdir()
            for name in ("scripts/worker.py","tests/test_worker.py","requirements.txt","index.html","app.js","holidays.js","styles.css",".nojekyll"):
                (repo/name).write_text("stable\n")
            git("add",".");git("commit","-qm","stable");sha=git("rev-parse","HEAD")
            (repo/"scripts/worker.py").write_text("broken candidate\n")
            (repo/"tests/test_worker.py").write_text("broken test\n")
            (repo/"data/today.json").write_text("latest live data\n")
            (repo/"data/production-release.json").write_text(json.dumps({"sha":sha}))
            git("add",".");git("commit","-qm","candidate")
            env=dict(os.environ);env.pop("GITHUB_ENV",None)
            subprocess.run(["bash",str(shell),"select","stable"],cwd=repo,env=env,check=True)
            self.assertEqual((repo/"scripts/worker.py").read_text(),"stable\n")
            self.assertEqual((repo/"tests/test_worker.py").read_text(),"stable\n")
            self.assertEqual((repo/"data/today.json").read_text(),"latest live data\n")
            self.assertEqual(json.loads((repo/"data/production-release.json").read_text())["sha"],sha)
            subprocess.run(["bash",str(shell),"restore"],cwd=repo,env=env,check=True)
            self.assertEqual((repo/"scripts/worker.py").read_text(),"broken candidate\n")
