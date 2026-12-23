"""Tests isolés : aucun appel au démon Docker ni aux caches réels."""
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import diskwatch as dw


class CacheTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        self.enterContext(patch.object(dw, "HOME", str(self.home)))
        self.cancel = threading.Event()
        self.report = dw.Report(False, False, True, 24, 24)

    def test_downloads(self):
        root = self.home / ".cache/pip/http-v2"
        root.mkdir(parents=True)
        target = root / "payload"
        target.write_bytes(b"cache")
        project = self.home / "project"
        project.write_bytes(b"keep")
        (root / "link").symlink_to(project)
        os.link(project, root / "hardlink")
        future = time.time() + 60
        for cutoff, opened, dry in [(0, set(), False), (future, {str(root)}, False), (future, set(), True)]:
            self.report.dry_run = dry
            dw.clean_downloads("pythonCache", cutoff, opened, self.report, self.cancel)
            self.assertTrue(target.exists())
        self.report.dry_run = False
        dw.clean_downloads("pythonCache", future, set(), self.report, self.cancel)
        self.assertFalse(target.exists())
        self.assertTrue((root / "link").is_symlink())
        self.assertEqual(project.stat().st_nlink, 2)

    def test_browsers(self):
        root = self.home / ".cache/ms-playwright"
        (root / ".links").mkdir(parents=True)
        (root / ".links/pkg").write_text(str(self.home))
        (self.home / "browsers.json").write_text(json.dumps({"browsers": [{"revision": "41"}]}))
        for rev in ("40", "41"):
            folder = root / f"chromium-{rev}"
            folder.mkdir()
            (folder / "INSTALLATION_COMPLETE").touch()
        dw.playwright_cleanup(time.time() + 60, set(), self.report, self.cancel)
        self.assertTrue((root / "chromium-41").exists())
        self.assertFalse((root / "chromium-40").exists())

    @patch("diskwatch.os.path.exists", return_value=True)
    @patch("diskwatch.docker_request")
    def test_local_docker(self, request, exists):
        cfg = dict(dw.DEFAULT_CONFIG, cleanupRules={"dockerBuild": True, "dockerImages": True})
        build = dict(Size=123, InUse=False, Shared=False, Type="regular", CreatedAt="2020-01-01T00:00:00Z")
        image = dict(Size=456, SharedSize=100, RepoTags=[], Containers=0, Created=1)
        stats = {"BuildCache": [build, dict(build, InUse=True), dict(build, Shared=True),
                                dict(build, LastUsedAt="2099-01-01T00:00:00Z")],
                 "Images": [image, dict(image, Containers=1), dict(image, RepoTags=["app:latest"])]}
        request.return_value = stats
        self.report.dry_run = True
        dw.docker_cleanup(cfg, self.report, self.cancel)
        self.assertEqual(request.call_count, 1)
        self.assertEqual(self.report.total, 479)
        request.reset_mock()
        request.side_effect = [stats, {"SpaceReclaimed": 100}, {"SpaceReclaimed": 200}]
        report = dw.Report(False, True, True, 24, 3)
        dw.docker_cleanup(cfg, report, self.cancel)
        self.assertEqual([call.args for call in request.call_args_list], [
            ("system/df?type=build-cache&type=image",),
            ("build/prune", {"until": ["168h"]}),
            ("images/prune", {"until": ["720h"], "dangling": ["true"]})])
        self.assertEqual(report.total, 300)
