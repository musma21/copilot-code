import io, json, os, pty, select, subprocess, sys, tempfile, time, contextlib, plistlib, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE)); sys.path.insert(0, HERE)
import ghpush, mock_github as M


def wjson(obj, path):
    with open(path, "w") as f: json.dump(obj, f)


PAGES_ROOT_CNAME = {"cname": "cdn.microbiz.ai", "html_url": "https://cdn.microbiz.ai/", "build_type": "legacy",
                    "source": {"branch": "main", "path": "/"}}


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = M.serve(); cls.api = "http://127.0.0.1:%d" % cls.srv.server_address[1]

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.fav = os.path.join(self.tmp, "fav", "favorite.json")
        os.environ["GH_TOKEN"] = "test-token"
        M.reset(pages=PAGES_ROOT_CNAME, files={"public/hol/Existing.html": b"old", "README.md": b"r"})

    def mk(self, name, data):
        p = os.path.join(self.tmp, name)
        with open(p, "wb") as f: f.write(data)
        return p

    def run_main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = ghpush.main(list(argv) + ["--api", self.api, "--favorites", self.fav, "--no-copy"])
        return code, out.getvalue(), err.getvalue()

    def tree(self):
        S = M.STATE; return S["trees"][S["commits"][S["refs"]["main"]]["tree"]]


class T(Base):
    def test_help(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as c:
            ghpush.main(["-h"])
        self.assertEqual(c.exception.code, 0)
        self.assertIn("examples:", out.getvalue()); self.assertIn("--install", out.getvalue())

    def test_no_args_prints_help(self):
        code, out, _ = self.run_main()
        self.assertEqual(code, 2); self.assertIn("usage: ghpush", out)

    def test_push_text_and_binary_one_commit(self):
        png = bytes(range(256)) * 10
        a = self.mk("Lab.html", "<h1>한글</h1>\r\n".encode()); b = self.mk("logo.png", png)
        commits_before = len(M.STATE["commits"])
        code, out, err = self.run_main(a, b, "-r", "musma21/public-download", "-p", "public/hol")
        self.assertEqual(code, 0, err)
        self.assertEqual(len(M.STATE["commits"]), commits_before + 1)        # ONE commit
        t = self.tree()
        self.assertEqual(M.STATE["blobs"][t["public/hol/logo.png"]], png)    # binary intact
        self.assertEqual(M.STATE["blobs"][t["public/hol/Lab.html"]], "<h1>한글</h1>\r\n".encode())  # CRLF kept
        self.assertIn("public/hol/Existing.html", t); self.assertIn("README.md", t)  # untouched
        self.assertIn("Lab.html → https://cdn.microbiz.ai/public/hol/Lab.html", out)
        self.assertIn("logo.png → https://cdn.microbiz.ai/public/hol/logo.png", out)
        self.assertRegex(out.splitlines()[0], r"^✅ [0-9a-f]{7} — Add Lab.html, logo.png to public/hol$")
        fav = json.loads(open(self.fav).read())
        self.assertEqual(fav["last"], "musma21/public-download")
        self.assertEqual(fav["repos"][0]["count"], 1); self.assertEqual(fav["repos"][0]["last_path"], "public/hol")
        self.assertRegex(fav["repos"][0]["last_used"], r"T\d\d:\d\d:\d\d[+-]\d\d:\d\d$")

    def test_conflict_batch_without_yes_refuses(self):
        a = self.mk("Existing.html", b"new")
        before = M.STATE["refs"]["main"]
        code, out, err = self.run_main(a, "-r", "musma21/public-download", "-p", "public/hol")
        self.assertEqual(code, 3); self.assertIn("--yes", err)
        self.assertEqual(M.STATE["refs"]["main"], before)                  # nothing pushed

    def test_conflict_with_yes_overwrites(self):
        a = self.mk("Existing.html", b"new")
        code, out, err = self.run_main(a, "-r", "musma21/public-download", "-p", "/public/hol/", "-y")
        self.assertEqual(code, 0, err)
        self.assertEqual(M.STATE["blobs"][self.tree()["public/hol/Existing.html"]], b"new")
        self.assertIn("Update Existing.html in public/hol", out)

    def test_identical_content_no_commit(self):
        a = self.mk("Existing.html", b"old")
        before = M.STATE["refs"]["main"]
        code, out, _ = self.run_main(a, "-r", "musma21/public-download", "-p", "public/hol", "-y")
        self.assertEqual(code, 0); self.assertIn("No changes", out)
        self.assertEqual(M.STATE["refs"]["main"], before)

    def test_repo_root_and_owner_shorthand(self):
        a = self.mk("x.txt", b"x")
        code, out, err = self.run_main(a, "-r", "public-download", "-p", "/")
        self.assertEqual(code, 0, err)
        self.assertIn("x.txt", self.tree()); self.assertIn("https://cdn.microbiz.ai/x.txt", out)

    def test_dry_run_changes_nothing(self):
        a = self.mk("Lab.html", b"x")
        before = M.STATE["refs"]["main"]
        code, out, _ = self.run_main(a, "-r", "musma21/public-download", "-p", "public/hol", "-n")
        self.assertEqual(code, 0); self.assertIn("Dry run", out)
        self.assertEqual(M.STATE["refs"]["main"], before); self.assertFalse(os.path.exists(self.fav))

    def test_no_pages(self):
        M.reset(pages=None, files={"a": b"a"})
        a = self.mk("Lab.html", b"x")
        code, out, _ = self.run_main(a, "-r", "musma21/public-download", "-p", "hol")
        self.assertEqual(code, 0); self.assertIn("no GitHub Pages configured", out)

    def test_docs_source_and_cname_file(self):
        M.reset(pages={"cname": None, "html_url": "https://musma21.github.io/public-download/",
                       "build_type": "legacy", "source": {"branch": "main", "path": "/docs"}},
                files={"a": b"a"}, cname_file=("docs/CNAME", "cdn.example.com\n"))
        a = self.mk("in.html", b"x");
        code, out, _ = self.run_main(a, "-r", "musma21/public-download", "-p", "docs/labs")
        self.assertIn("in.html → https://cdn.example.com/labs/in.html", out)
        code, out, _ = self.run_main(a, "-r", "musma21/public-download", "-p", "other")
        self.assertIn("outside the Pages source folder /docs", out)

    def test_default_github_io_and_url_encoding(self):
        M.reset(pages={"cname": None, "html_url": "https://musma21.github.io/public-download/",
                       "build_type": "legacy", "source": {"branch": "main", "path": "/"}}, files={"a": b"a"})
        a = self.mk("My Lab 가이드.html", b"x")
        code, out, _ = self.run_main(a, "-r", "musma21/public-download", "-p", "hol")
        self.assertIn("https://musma21.github.io/public-download/hol/My%20Lab%20%EA%B0%80%EC%9D%B4%EB%93%9C.html", out)

    def test_nfd_filename_normalized(self):
        import unicodedata
        a = self.mk(unicodedata.normalize("NFD", "가이드.html"), b"x")
        code, out, err = self.run_main(a, "-r", "musma21/public-download", "-p", "hol")
        self.assertEqual(code, 0, err); self.assertIn("hol/" + unicodedata.normalize("NFC", "가이드.html"), self.tree())

    def test_other_branch_than_pages(self):
        M.STATE["refs"]["dev"] = M.STATE["refs"]["main"]
        a = self.mk("x.html", b"x")
        code, out, _ = self.run_main(a, "-r", "musma21/public-download", "-p", "hol", "-b", "dev")
        self.assertEqual(code, 0); self.assertIn("Pages serves branch 'main'", out)

    def test_new_branch_requires_confirmation(self):
        a = self.mk("x.html", b"x")
        code, _, err = self.run_main(a, "-r", "musma21/public-download", "-p", "hol", "-b", "feature")
        self.assertEqual(code, 3); self.assertNotIn("feature", M.STATE["refs"])

    def test_race_reports_and_does_not_force(self):
        M.STATE["race"] = True
        a = self.mk("x.html", b"x")
        code, _, err = self.run_main(a, "-r", "musma21/public-download", "-p", "hol")
        self.assertEqual(code, 1); self.assertIn("moved while pushing", err)

    def test_secret_detected_blocks_in_batch(self):
        a = self.mk("conf.js", b"const k = 'ghp_" + b"a" * 36 + b"';")
        code, _, err = self.run_main(a, "-r", "musma21/public-download", "-p", "hol")
        self.assertEqual(code, 3); self.assertIn("GitHub token", err)
        code, _, err = self.run_main(a, "-r", "musma21/public-download", "-p", "hol", "--allow-secrets")
        self.assertEqual(code, 0, err)

    def test_folder_and_missing_and_duplicate(self):
        code, _, err = self.run_main(self.tmp, "-r", "x/y", "-p", "/"); self.assertEqual(code, 2)
        code, _, err = self.run_main("/nope.txt", "-r", "x/y", "-p", "/"); self.assertEqual(code, 2)
        os.makedirs(os.path.join(self.tmp, "d"))
        a = self.mk("same.txt", b"1"); b = self.mk(os.path.join("d", "same.txt"), b"2")
        code, _, err = self.run_main(a, b, "-r", "x/y", "-p", "/"); self.assertEqual(code, 2); self.assertIn("share", err)

    def test_no_push_permission(self):
        M.STATE["push"] = False
        a = self.mk("x.html", b"x")
        code, _, err = self.run_main(a, "-r", "musma21/public-download", "-p", "hol")
        self.assertEqual(code, 1); self.assertIn("no push permission", err)

    def test_unknown_repo_and_bad_token(self):
        a = self.mk("x.html", b"x")
        code, _, err = self.run_main(a, "-r", "musma21/nope", "-p", "hol"); self.assertIn("not found", err)
        os.environ["GH_TOKEN"] = "wrong"
        code, _, err = self.run_main(a, "-r", "musma21/public-download", "-p", "hol")
        self.assertIn("401", err); self.assertNotIn("wrong", err)

    def test_batch_missing_repo_needs_flag(self):
        a = self.mk("x.html", b"x")
        code, _, err = self.run_main(a, "-p", "hol")
        self.assertEqual(code, 2); self.assertIn("pass it as a flag", err)

    def test_favorites_dict_shape_preserved(self):
        os.makedirs(os.path.dirname(self.fav))
        wjson({"last": "musma21/public-download", "extra": 1,
                   "repos": {"musma21/public-download": {"count": 4, "note": "keep"}}}, self.fav)
        a = self.mk("x.html", b"x")
        code, _, err = self.run_main(a, "-r", "musma21/public-download", "-p", "hol")
        d = json.loads(open(self.fav).read())
        self.assertEqual(d["extra"], 1); self.assertEqual(d["repos"]["musma21/public-download"]["count"], 5)
        self.assertEqual(d["repos"]["musma21/public-download"]["note"], "keep")

    def test_quick_action_plists_valid(self):
        svc = os.path.join(self.tmp, "Services")
        wf = ghpush.write_quick_action(svc, "/Users/me/.local/bin/ghpush")
        info = plistlib.load(open(os.path.join(wf, "Contents", "Info.plist"), "rb"))
        doc = plistlib.load(open(os.path.join(wf, "Contents", "document.wflow"), "rb"))
        self.assertEqual(info["NSServices"][0]["NSMenuItem"]["default"], "Push to GitHub")
        cmd = doc["actions"][0]["action"]["ActionParameters"]["COMMAND_STRING"]
        self.assertIn('"/Users/me/.local/bin/ghpush" --gui "$@"', cmd)
        self.assertEqual(doc["actions"][0]["action"]["ActionParameters"]["inputMethod"], 1)  # as arguments
        r = subprocess.run(["sh", "-n", "-c", cmd]); self.assertEqual(r.returncode, 0)


class Interactive(Base):
    """Real pseudo-terminal: menus, overwrite prompt."""

    def pty_run(self, argv, answers):
        pid, fd = pty.fork()
        if pid == 0:
            os.execv(sys.executable, [sys.executable, os.path.join(os.path.dirname(HERE), "ghpush.py")] + argv +
                     ["--api", self.api, "--favorites", self.fav, "--no-copy"])
        buf, answers = b"", list(answers)
        deadline = time.time() + 20
        while time.time() < deadline:
            r, _, _ = select.select([fd], [], [], 0.2)
            if r:
                try: chunk = os.read(fd, 4096)
                except OSError: break
                if not chunk: break
                buf += chunk
                if answers and buf.rstrip().endswith((b":", b"]:")):
                    os.write(fd, answers.pop(0).encode() + b"\n")
        if answers or time.time() >= deadline:
            os.kill(pid, 9)
        _, status = os.waitpid(pid, 0)
        return os.waitstatus_to_exitcode(status), buf.decode("utf-8", "replace")

    def test_menus_then_overwrite_yes(self):
        os.makedirs(os.path.dirname(self.fav))
        wjson({"last": "musma21/public-download",
                   "repos": [{"repo": "musma21/public-download", "count": 7, "last_path": "public/hol"},
                             {"repo": "musma21/other", "count": 2}]}, self.fav)
        a = self.mk("Existing.html", b"brand new")
        code, out = self.pty_run([a], ["", "", "y"])     # repo=last, folder=last_path, overwrite=y
        self.assertEqual(code, 0, out)
        self.assertIn("musma21/public-download  (last, 7×)", out)
        self.assertIn("/public/hol  (last used)", out)
        self.assertIn("Overwrite 1 file?", out)
        self.assertIn("https://cdn.microbiz.ai/public/hol/Existing.html", out)
        self.assertEqual(M.STATE["blobs"][self.tree()["public/hol/Existing.html"]], b"brand new")

    def test_overwrite_declined(self):
        a = self.mk("Existing.html", b"brand new")
        before = M.STATE["refs"]["main"]
        code, out = self.pty_run([a, "-r", "musma21/public-download", "-p", "public/hol"], ["n"])
        self.assertEqual(code, 3, out); self.assertIn("Nothing was pushed", out)
        self.assertEqual(M.STATE["refs"]["main"], before)

    def test_other_repo_typed(self):
        a = self.mk("n.html", b"n")
        code, out = self.pty_run([a], ["musma21/public-download", "2", "labs/new"])  # no favs -> typed; folder Other
        self.assertEqual(code, 0, out); self.assertIn("labs/new/n.html", self.tree())


class Gui(Base):
    """--gui with a fake osascript on PATH: checks argv plumbing of the AppleScript dialogs."""

    def test_file_read_failure_shows_gui_error_without_pushing(self):
        a = self.mk("cloud.html", b"cloud")
        before = M.STATE["refs"]["main"]
        for error in (OSError(ghpush.errno.EDEADLK, "Resource deadlock avoided"),
                      PermissionError(ghpush.errno.EACCES, "Permission denied")):
            with self.subTest(error=error):
                reader = mock.mock_open()
                reader.return_value.read.side_effect = error
                with mock.patch.object(ghpush, "open", reader), \
                     mock.patch.object(ghpush, "GuiUI", autospec=True) as gui:
                    code, _, _ = self.run_main(a, "--gui")
                self.assertEqual(code, ghpush.EXIT_ERR)
                message = gui.return_value.error.call_args.args[0]
                self.assertIn(a, message)
                self.assertIn(str(error), message)
                if error.errno == ghpush.errno.EDEADLK:
                    self.assertIn("Always Keep on This Device", message)
                self.assertEqual(M.STATE["refs"]["main"], before)

    def test_gui_flow_with_fake_osascript(self):
        bindir = os.path.join(self.tmp, "bin"); os.makedirs(bindir)
        log = os.path.join(self.tmp, "osa.log")
        with open(os.path.join(bindir, "osascript"), "w") as f:
            f.write("#!/bin/sh\nshift 2\nprintf '%%s|' \"$@\" >> %s\necho >> %s\n"
                    "case \"$1\" in Which*|Target*) echo \"$2\";;"
                    " *) echo OK;; esac\n" % (log, log))
        os.chmod(os.path.join(bindir, "osascript"), 0o755)
        a = self.mk("g.html", b"g")
        os.makedirs(os.path.dirname(self.fav))
        wjson({"last": "musma21/public-download", "repos": [{"repo": "musma21/public-download", "count": 1}]}, self.fav)
        env = dict(os.environ, PATH=bindir + ":" + os.environ["PATH"])
        p = subprocess.run([sys.executable, os.path.join(os.path.dirname(HERE), "ghpush.py"), a, "--gui",
                            "--api", self.api, "--favorites", self.fav, "--no-copy"], env=env,
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("g.html", self.tree())
        calls = open(log).read()
        self.assertIn("Which repo?|musma21/public-download  (last, 1×)|", calls)
        self.assertIn("ghpush — pushed", calls)


if __name__ == "__main__":
    unittest.main(verbosity=1)
