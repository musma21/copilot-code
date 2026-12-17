import contextlib
import io
import json
import os
import plistlib
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import fdtime


class DateInputTests(unittest.TestCase):
    def test_parses_local_date_and_rejects_invalid_input(self):
        self.assertEqual(
            fdtime.parse_datetime("2026-12-01 14:30:00"),
            int(datetime(2026, 12, 1, 14, 30).timestamp()) * 1_000_000_000,
        )
        for value in ("2026-02-30 12:00:00", "2026-12-01", "", "tomorrow"):
            with self.subTest(value=value), self.assertRaisesRegex(fdtime.FdtimeError, "Invalid date"):
                fdtime.parse_datetime(value)

    def test_gui_retries_invalid_input_before_updating_all_selected_files(self):
        timestamp = fdtime.parse_datetime("2026-12-01 14:30:00")
        for selection, created, modified in (
            ("Created date", timestamp, None),
            ("Modified date", None, timestamp),
            ("Both dates", timestamp, timestamp),
        ):
            responses = [selection, "ok:", "", "ok:2026-12-01 14:30:00", ""]
            with self.subTest(selection=selection), \
                    mock.patch("fdtime.sys.platform", "darwin"), \
                    mock.patch("fdtime._run_osascript", side_effect=responses), \
                    mock.patch("fdtime.set_file_times", return_value=fdtime.FileTimes(timestamp, timestamp)) as update, \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(fdtime.main(["--gui", "first.txt", "second.txt"]), 0)
                self.assertEqual(update.call_args_list, [
                    mock.call(Path("first.txt"), created, modified),
                    mock.call(Path("second.txt"), created, modified),
                ])

    def test_cancelling_either_gui_step_changes_nothing(self):
        for responses in ([""], ["Modified date", "cancel"]):
            with self.subTest(responses=responses), \
                    mock.patch("fdtime.sys.platform", "darwin"), \
                    mock.patch("fdtime._run_osascript", side_effect=responses), \
                    mock.patch("fdtime.set_file_times") as update, \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(fdtime.main(["--gui", "example.txt"]), 0)
                update.assert_not_called()

    def test_dialog_failures_are_reported_without_changing_files(self):
        error = subprocess.CalledProcessError(1, ["osascript"], stderr="dialog permission denied")
        with mock.patch("fdtime.sys.platform", "darwin"), \
                mock.patch("fdtime._run_osascript", side_effect=error), \
                mock.patch("fdtime.set_file_times") as update, \
                contextlib.redirect_stderr(io.StringIO()) as stderr:
            self.assertEqual(fdtime.main(["--gui", "example.txt"]), 1)
        self.assertIn("dialog permission denied", stderr.getvalue())
        update.assert_not_called()


@unittest.skipUnless(sys.platform == "darwin", "macOS native file attributes are required")
class MacFileDateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="fdtime-test-")
        self.directory = Path(self.temp.name)
        self.source = self.directory / "a file's \ud55c\uae00.txt"
        self.source.write_bytes(b"keep these contents\n")

    def tearDown(self):
        self.temp.cleanup()

    def test_sets_independent_dates_without_changing_contents_or_access_time(self):
        before_atime = self.source.stat().st_atime_ns
        expected = fdtime.FileTimes(1_600_000_000_123_456_789, 1_650_000_000_987_654_321)
        actual = fdtime.set_file_times(self.source, expected.created_ns, expected.modified_ns)
        self.assertEqual(actual, expected)
        self.assertEqual(self.source.stat().st_atime_ns, before_atime)
        self.assertEqual(self.source.read_bytes(), b"keep these contents\n")

    def test_earlier_modified_date_preserves_exact_creation_date(self):
        original = fdtime.set_file_times(
            self.source, 1_600_000_000_123_456_789, 1_650_000_000_987_654_321,
        )
        actual = fdtime.set_file_times(self.source, modified_ns=1_500_000_000_111_222_333)
        self.assertEqual(actual, fdtime.FileTimes(original.created_ns, 1_500_000_000_111_222_333))

    def test_created_date_can_be_after_modified_date_without_changing_modified(self):
        original = fdtime.set_file_times(
            self.source, 1_500_000_000_123_456_789, 1_600_000_000_987_654_321,
        )
        actual = fdtime.set_file_times(self.source, created_ns=1_700_000_000_444_555_666)
        self.assertEqual(actual, fdtime.FileTimes(1_700_000_000_444_555_666, original.modified_ns))

    def test_changes_folder_without_recursing_and_rejects_symlinks(self):
        original = fdtime.read_file_times(self.source)
        folder_times = fdtime.set_file_times(
            self.directory, 1_500_000_000_123_456_789, 1_600_000_000_987_654_321,
        )
        self.assertEqual(fdtime.read_file_times(self.directory), folder_times)
        self.assertEqual(fdtime.read_file_times(self.source), original)
        link = self.directory / "link.txt"
        link.symlink_to(self.source)
        with self.assertRaisesRegex(fdtime.FdtimeError, "symbolic links"):
            fdtime.set_file_times(link, modified_ns=1_500_000_000_000_000_000)
        self.assertEqual(fdtime.read_file_times(self.source), original)

    def test_cli_continues_after_failure_and_handles_quoted_unicode_paths(self):
        result = subprocess.run(
            [sys.executable, str(HERE.parent / "fdtime.py"), str(self.directory / "missing.txt"),
             str(self.source), "--created", "2020-01-02 03:04:05",
             "--modified", "2021-02-03 04:05:06"],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("missing.txt", result.stderr)
        self.assertIn(str(self.source), result.stdout)
        self.assertEqual(fdtime.read_file_times(self.source), fdtime.FileTimes(
            fdtime.parse_datetime("2020-01-02 03:04:05"),
            fdtime.parse_datetime("2021-02-03 04:05:06"),
        ))

    def test_invalid_cli_date_does_not_change_any_timestamps(self):
        before = fdtime.read_file_times(self.source)
        result = subprocess.run(
            [sys.executable, str(HERE.parent / "fdtime.py"), str(self.source),
             "--created", "2020-01-01 00:00:00", "--modified", "2026-02-30 00:00:00"],
            capture_output=True, text=True, check=False,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Invalid date", result.stderr)
        self.assertEqual(fdtime.read_file_times(self.source), before)

    def test_gui_scripts_compile_without_showing_dialogs(self):
        for index, script in enumerate((
            fdtime.CHOOSE_DATES_SCRIPT, fdtime.ENTER_DATE_SCRIPT, fdtime.MESSAGE_SCRIPT,
        )):
            with self.subTest(index=index):
                subprocess.run(
                    ["/usr/bin/osacompile", "-o", str(self.directory / ("%d.scpt" % index)),
                     "-e", script],
                    capture_output=True, text=True, check=True,
                )

    def test_workflow_passes_selected_paths_as_arguments_without_shell_expansion(self):
        command = self.directory / "Tool's Folder" / "fdtime"
        command.parent.mkdir()
        command.write_text("import json, sys\nprint(json.dumps(sys.argv[1:]))\n", encoding="ascii")
        workflow = fdtime.write_quick_action(self.directory / "Services", str(command))
        with (workflow / "Contents" / "Info.plist").open("rb") as file:
            info = plistlib.load(file)
        with (workflow / "Contents" / "document.wflow").open("rb") as file:
            document = plistlib.load(file)
        self.assertEqual(
            info["NSServices"][0]["NSRequiredContext"]["NSApplicationIdentifier"],
            "com.apple.finder",
        )
        parameters = document["actions"][0]["action"]["ActionParameters"]
        self.assertEqual(parameters["inputMethod"], 1)
        paths = [str(self.source), str(self.directory / 'a;$(touch unexpected).txt')]
        subprocess.run(
            ["/bin/zsh", "-c", parameters["COMMAND_STRING"], "fdtime", *paths],
            env=dict(os.environ, HOME=str(self.directory)),
            capture_output=True, text=True, check=True,
        )
        log = self.directory / "Library" / "Logs" / "fdtime.log"
        self.assertEqual(json.loads(log.read_text()), ["--gui", *paths])

    def test_installs_migrates_runs_and_uninstalls_in_temporary_home(self):
        services_dir = self.directory / "Library" / "Services"
        with mock.patch("fdtime.QUICK_ACTION_NAME", "Change File Dates"):
            legacy = fdtime.write_quick_action(services_dir, "/old/fdtime")
        with mock.patch("fdtime.Path.home", return_value=self.directory), \
                mock.patch("fdtime.subprocess.run", return_value=subprocess.CompletedProcess([], 0)), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(fdtime.main(["--install"]), 0)
        command = self.directory / ".local" / "bin" / "fdtime"
        workflow = self.directory / "Library" / "Services" / (fdtime.QUICK_ACTION_NAME + ".workflow")
        self.assertTrue(workflow.is_dir())
        self.assertFalse(legacy.exists())
        with (workflow / "Contents" / "Info.plist").open("rb") as file:
            info = plistlib.load(file)
        self.assertEqual(info["NSServices"][0]["NSMenuItem"]["default"], "Change fdtime")
        subprocess.run(
            [str(command), str(self.source), "--modified", "2020-01-02 03:04:05"],
            capture_output=True, text=True, check=True,
        )
        self.assertEqual(
            fdtime.read_file_times(self.source).modified_ns,
            fdtime.parse_datetime("2020-01-02 03:04:05"),
        )
        legacy.mkdir()
        with mock.patch("fdtime.Path.home", return_value=self.directory), \
                mock.patch("fdtime.subprocess.run", return_value=subprocess.CompletedProcess([], 0)), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(fdtime.main(["--uninstall"]), 0)
        self.assertFalse(command.exists())
        self.assertFalse(workflow.exists())
        self.assertFalse(legacy.exists())

    def test_uninstall_refuses_to_delete_an_unexpected_directory_at_cli_path(self):
        command = self.directory / ".local" / "bin" / "fdtime"
        command.mkdir(parents=True)
        keep = command / "keep.txt"
        keep.write_text("not an installed command", encoding="ascii")
        with mock.patch("fdtime.Path.home", return_value=self.directory), \
                contextlib.redirect_stderr(io.StringIO()) as stderr:
            self.assertEqual(fdtime.main(["--uninstall"]), 1)
        self.assertIn("refusing to remove a directory", stderr.getvalue())
        self.assertTrue(keep.is_file())


if __name__ == "__main__":
    unittest.main()
