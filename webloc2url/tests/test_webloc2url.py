import plistlib
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import webloc2url


class Webloc2UrlTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def make_webloc(self, name="Example.webloc", url="https://example.com/"):
        path = self.directory / name
        with path.open("wb") as file:
            plistlib.dump({"URL": url}, file)
        return path

    def test_converts_webloc_to_url_with_unicode_percent_encoded(self):
        source = self.make_webloc(url="https://example.com/검색?q=hello world")
        destination = webloc2url.convert(source)
        self.assertEqual(destination, source.with_suffix(".url"))
        self.assertEqual(
            destination.read_text(encoding="ascii"),
            "[InternetShortcut]\nURL=https://example.com/%EA%B2%80%EC%83%89?q=hello%20world\n",
        )

    def test_refuses_to_replace_output_unless_forced(self):
        source = self.make_webloc()
        destination = source.with_suffix(".url")
        destination.write_text("keep", encoding="ascii")
        with self.assertRaisesRegex(webloc2url.ConversionError, "already exists"):
            webloc2url.convert(source)
        self.assertEqual(destination.read_text(encoding="ascii"), "keep")
        webloc2url.convert(source, force=True)
        self.assertIn("URL=https://example.com/", destination.read_text(encoding="ascii"))

    def test_rejects_non_web_url(self):
        source = self.make_webloc(url="file:///tmp/example")
        with self.assertRaisesRegex(webloc2url.ConversionError, "HTTP or HTTPS"):
            webloc2url.convert(source)

    def test_rejects_malformed_and_non_webloc_files(self):
        malformed = self.directory / "Broken.webloc"
        malformed.write_text("not a plist", encoding="ascii")
        with self.assertRaises(webloc2url.ConversionError):
            webloc2url.convert(malformed)
        with self.assertRaisesRegex(webloc2url.ConversionError, "extension"):
            webloc2url.convert(self.directory / "example.txt")

    def test_cli_converts_file(self):
        source = self.make_webloc()
        result = subprocess.run(
            [sys.executable, str(HERE.parent / "webloc2url.py"), str(source)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(source.with_suffix(".url").exists())
        self.assertIn("Example.url", result.stdout)

    def test_cli_deletes_source_only_after_terminal_confirmation(self):
        source = self.make_webloc()
        with mock.patch("webloc2url.sys.stdin.isatty", return_value=True), \
                mock.patch("builtins.input", return_value="y"):
            result = webloc2url.main([str(source)])
        self.assertEqual(result, 0)
        self.assertFalse(source.exists())
        self.assertTrue(source.with_suffix(".url").exists())

    def test_declining_or_noninteractive_run_keeps_source(self):
        source = self.make_webloc()
        with mock.patch("webloc2url.sys.stdin.isatty", return_value=True), \
                mock.patch("builtins.input", return_value="n"):
            self.assertEqual(webloc2url.main([str(source)]), 0)
        self.assertTrue(source.exists())

        noninteractive_source = self.make_webloc("Noninteractive.webloc")
        with mock.patch("webloc2url.sys.stdin.isatty", return_value=False), \
                mock.patch("builtins.input", side_effect=AssertionError("must not prompt")):
            self.assertEqual(webloc2url.main([str(noninteractive_source)]), 0)
        self.assertTrue(noninteractive_source.exists())

    def test_finder_confirmation_defaults_to_no_and_returns_selection(self):
        source = self.make_webloc()
        destination = source.with_suffix(".url")
        for answer, expected in (("No\n", False), ("Yes\n", True)):
            with self.subTest(answer=answer), mock.patch(
                    "webloc2url.subprocess.run",
                    return_value=subprocess.CompletedProcess([], 0, stdout=answer, stderr=""),
            ) as run:
                self.assertEqual(webloc2url.confirm_delete_source(source, destination, gui=True), expected)
                args = run.call_args.args[0]
                self.assertIn('buttons {"No", "Yes"} default button "No"', args[2])
                self.assertEqual(args[3:], ["webloc2url", args[4]])

    def test_finder_confirmation_script_reads_its_arguments(self):
        source = self.make_webloc()
        captured = {}

        def fake_run(cmd, **kwargs):
            captured["cmd"] = cmd
            return subprocess.CompletedProcess(cmd, 0, stdout="No\n", stderr="")

        with mock.patch("webloc2url.subprocess.run", side_effect=fake_run):
            webloc2url.confirm_delete_source(source, source.with_suffix(".url"), gui=True)
        script = captured["cmd"][2]
        self.assertNotIn("item 3", script)
        if sys.platform == "darwin":
            compiled = self.directory / "confirm.scpt"
            subprocess.run(["osacompile", "-o", str(compiled), "-e", script], check=True)

    def test_quick_action_workflow(self):
        workflow = webloc2url.write_quick_action(self.directory / "Services", "/Users/test/.local/bin/webloc2url")
        with (workflow / "Contents" / "Info.plist").open("rb") as file:
            info = plistlib.load(file)
        with (workflow / "Contents" / "document.wflow").open("rb") as file:
            document = plistlib.load(file)
        self.assertEqual(info["NSServices"][0]["NSMenuItem"]["default"], webloc2url.QUICK_ACTION_NAME)
        self.assertEqual(info["NSServices"][0]["NSRequiredContext"]["NSApplicationIdentifier"], "com.apple.finder")
        action = document["actions"][0]["action"]["ActionParameters"]
        command = action["COMMAND_STRING"]
        self.assertIn("webloc2url --gui", command)
        self.assertEqual(action["inputMethod"], 1)
        subprocess.run(["/bin/zsh", "-n", "-c", command], check=True)

    def test_quick_action_command_quotes_installed_path(self):
        _, document = webloc2url._quick_action_plists("/Users/test/Tools With Spaces/webloc2url")
        command = document["actions"][0]["action"]["ActionParameters"]["COMMAND_STRING"]
        self.assertIn(shlex.quote("/Users/test/Tools With Spaces/webloc2url"), command)


if __name__ == "__main__":
    unittest.main()
