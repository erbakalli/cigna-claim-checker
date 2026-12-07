import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from runtime_paths import local_root


class RuntimePathTests(unittest.TestCase):
    def test_source_preserves_existing_state_location(self):
        with patch.object(sys, 'frozen', False, create=True):
            self.assertEqual(local_root(), Path(__file__).resolve().parent / '.local')

    def test_frozen_state_survives_temporary_bundle_cleanup(self):
        with patch.object(sys, 'frozen', True, create=True), patch.dict(
            os.environ, {'LOCALAPPDATA': str(Path.home() / 'test-appdata')}
        ):
            self.assertEqual(local_root(), Path.home() / 'test-appdata' / 'Cigna Claim Checker')
