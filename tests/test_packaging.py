"""Release tags are both user input and package-manager version strings."""
from pathlib import Path
import runpy
import unittest

version = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'packaging/ci/source.py'))['version']


class ReleaseVersions(unittest.TestCase):
    def test_manual_snapshot_uses_the_selected_commit(self):
        self.assertEqual(version('', '0123456789abcdef'), '0.0.0+git0123456789ab')

    def test_release_and_preview_versions(self):
        self.assertEqual(version('v1.2.3', ''), '1.2.3')
        self.assertEqual(version('1.2.3-rc.2', ''), '1.2.3~rc.2')
        for tag in ('master', 'v1', 'v1.2.3/feature', 'v1.2.3\n', 'v1.2.3-rc.$(example)'):
            with self.subTest(tag=tag), self.assertRaises(ValueError):
                version(tag, '')
