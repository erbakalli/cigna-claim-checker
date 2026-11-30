"""Startup failures must release resources and avoid exposing patient values."""
import sys
import threading
import unittest
import uuid
from unittest.mock import MagicMock, patch
from launch_cigna import launch
import main  # Define the Tk subclass before patching the error-dialog root.
from kantime_engine.instance_lock import ApplicationInstanceLock, AlreadyRunningError


class LauncherTests(unittest.TestCase):
    def setUp(self):
        self.logger = MagicMock()
        self.lock = MagicMock()
        self.before_sys = sys.excepthook
        self.before_thread = threading.excepthook
        for context in [patch('diagnostics.new_logger', return_value=self.logger),
                        patch('kantime_engine.instance_lock.ApplicationInstanceLock', return_value=self.lock),
                        patch('tkinter.Tk'), patch('tkinter.messagebox.showerror')]:
            mocked = context.start()
            self.addCleanup(context.stop)
        self.error = sys.modules['tkinter.messagebox'].showerror

    def assert_cleanup(self):
        self.lock.release.assert_called_once()
        self.logger.close.assert_called_once()
        self.assertIs(sys.excepthook, self.before_sys)
        self.assertIs(threading.excepthook, self.before_thread)

    def test_success_passes_arguments_and_cleans_up_resources(self):
        with patch('main.run_application') as application:
            launch(['--input', 'synthetic.xlsx'])
        application.assert_called_once_with(['--input', 'synthetic.xlsx'], app_logger=self.logger)
        self.lock.acquire.assert_called_once()
        self.error.assert_not_called()
        self.assert_cleanup()

    def test_startup_failure_message_does_not_expose_exception_payload(self):
        with patch('main.run_application', side_effect=RuntimeError('PRIVATE PATIENT SECRET-MEMBER')):
            launch([])
        self.error.assert_called_once()
        self.assertNotIn('PRIVATE', str(self.error.call_args))
        self.assertNotIn('SECRET', str(self.error.call_args))
        self.assert_cleanup()

    def test_failed_instance_lock_never_starts_second_application(self):
        self.lock.acquire.side_effect = RuntimeError('Already open')
        with patch('main.run_application') as application:
            launch([])
        application.assert_not_called()
        self.error.assert_called_once()
        self.assert_cleanup()

    def test_normal_command_line_exit_is_not_a_startup_error(self):
        with patch('main.run_application', side_effect=SystemExit(0)):
            launch(['--help'])
        self.error.assert_not_called()
        self.assert_cleanup()

    def test_real_instance_lock_blocks_duplicate_and_can_be_reacquired(self):
        tag = 'cigna-qa-' + uuid.uuid4().hex
        first = ApplicationInstanceLock(tag, 'isolated-test')
        second = ApplicationInstanceLock(tag, 'isolated-test')
        self.addCleanup(first.release)
        self.addCleanup(second.release)
        first.acquire()
        with self.assertRaises(AlreadyRunningError):
            second.acquire()
        first.release()
        second.acquire()
