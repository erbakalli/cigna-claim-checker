import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from portal_config import BROWSER_MODES, PortalSettings, load_settings, save_settings, open_portal


class PortalConfigurationTests(unittest.TestCase):
    def test_settings_round_trip_and_missing_file_defaults(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            self.assertEqual(load_settings(path), PortalSettings())
            settings = PortalSettings(browser_mode=BROWSER_MODES[1], batch_size=25)
            save_settings(settings, path)
            self.assertEqual(load_settings(path), settings)
            self.assertFalse(path.with_suffix(".tmp").exists())

    def test_invalid_settings_are_rejected(self):
        for settings in (PortalSettings(search_url="javascript:alert(1)"),
                         PortalSettings(search_url="https://user:secret@host/path"),
                         PortalSettings(batch_size=0), PortalSettings(browser_mode="unknown"),
                         PortalSettings(processing_mode='invalid')):
            with self.subTest(settings=settings), self.assertRaises(ValueError):
                settings.validate()

    def test_old_settings_default_to_row_by_row(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'settings.json'
            path.write_text('{"batch_size": 10}', encoding='utf-8')
            self.assertEqual(load_settings(path).processing_mode, 'Row by row')

    def test_corrupt_settings_report_error_without_overwriting(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            path.write_text("broken", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Could not read"):
                load_settings(path)
            self.assertEqual(path.read_text(), "broken")

    def test_removed_patient_mode_migrates_without_losing_preferences(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'settings.json'
            path.write_text('{"processing_mode": "By patient", "batch_size": 25}', encoding='utf-8')
            settings = load_settings(path)
            self.assertEqual(settings.processing_mode, 'Row by row')
            self.assertEqual(settings.batch_size, 25)
            save_settings(settings, path)
            self.assertNotIn('By patient', path.read_text(encoding='utf-8'))

    def test_separate_profile_uses_engine_with_cigna_isolation(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch("portal_config.LOCAL_DIR", Path(directory)), \
                    patch("portal_config.BrowserSession") as factory:
                session = open_portal(PortalSettings())
                spec, cancellation, paths = factory.call_args.args
                self.assertEqual(spec.start_url, PortalSettings().search_url)
                self.assertEqual(spec.profile_id, "cigna")
                self.assertEqual(spec.legacy_profile_dir, str(Path(directory) / "edge-profile"))
                self.assertEqual(paths.root, Path(directory) / "engine")
                self.assertEqual(paths.application_id, "cigna-claims")
                self.assertIs(session, factory.return_value)
                session.open_window.assert_called_once_with()

    def test_engine_receives_dashboard_url_and_propagates_failure(self):
        from kantime_engine.browser import BrowserSessionError
        with patch("portal_config.BrowserSession") as factory:
            factory.return_value.open_window.side_effect = BrowserSessionError("Edge unavailable")
            with self.assertRaisesRegex(BrowserSessionError, "Edge unavailable"):
                open_portal(PortalSettings(), dashboard=True)
            self.assertEqual(factory.call_args.args[0].start_url, PortalSettings().dashboard_url)

    def test_normal_edge_session_does_not_override_profile(self):
        with patch("portal_config.find_edge", return_value=Path("edge.exe")), \
                patch("portal_config.subprocess.Popen") as launch:
            settings = PortalSettings(browser_mode=BROWSER_MODES[1])
            open_portal(settings, dashboard=True)
            self.assertEqual(launch.call_args.args[0], ["edge.exe", settings.dashboard_url])
