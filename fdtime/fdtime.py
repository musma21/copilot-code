#!/usr/bin/env python3
"""Change macOS file creation and modification dates from Finder or a shell."""
from __future__ import annotations

import argparse
import ctypes
import os
import plistlib
import shlex
import shutil
import stat
import struct
import subprocess
import sys
import uuid
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from pathlib import Path

VERSION = "1.0.0"
QUICK_ACTION_NAME = "Change fdtime"
LEGACY_QUICK_ACTION_NAME = "Change File Dates"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
NANOSECONDS = 1_000_000_000
ATTR_CMN_CRTIME = 0x00000200
ATTR_CMN_MODTIME = 0x00000400
FSOPT_NOFOLLOW = 0x00000001
FILE_TIMES_BUFFER = struct.Struct("=Iqqqq")

CHOOSE_DATES_SCRIPT = """on run argv
  activate
  set selection to choose from list {"Created date", "Modified date", "Both dates"} with title "fdtime" with prompt (item 1 of argv) default items {"Both dates"}
  if selection is false then return ""
  return item 1 of selection
end run
"""

ENTER_DATE_SCRIPT = """on run argv
  activate
  try
    set answer to display dialog (item 1 of argv) with title "fdtime" default answer (item 2 of argv) buttons {"Cancel", "Apply"} default button "Apply"
    return "ok:" & text returned of answer
  on error number -128
    return "cancel"
  end try
end run
"""

MESSAGE_SCRIPT = """on run argv
  activate
  display dialog (item 2 of argv) with title (item 1 of argv) buttons {"OK"} default button "OK"
end run
"""


class FdtimeError(Exception):
    """Dates could not be read, validated, or changed safely."""


@dataclass(frozen=True)
class FileTimes:
    created_ns: int
    modified_ns: int


class AttributeList(ctypes.Structure):
    _fields_ = [
        ("bitmapcount", ctypes.c_ushort),
        ("reserved", ctypes.c_ushort),
        ("commonattr", ctypes.c_uint32),
        ("volattr", ctypes.c_uint32),
        ("dirattr", ctypes.c_uint32),
        ("fileattr", ctypes.c_uint32),
        ("forkattr", ctypes.c_uint32),
    ]


@lru_cache(maxsize=1)
def _libc() -> ctypes.CDLL:
    if sys.platform != "darwin":
        raise FdtimeError("file date changes are supported only on macOS")
    library = ctypes.CDLL("/usr/lib/libSystem.B.dylib", use_errno=True)
    for name in ("getattrlist", "setattrlist"):
        function = getattr(library, name)
        function.argtypes = [
            ctypes.c_char_p, ctypes.POINTER(AttributeList), ctypes.c_void_p,
            ctypes.c_size_t, ctypes.c_ulong,
        ]
        function.restype = ctypes.c_int
    return library


def _check_result(result: int, path: Path) -> None:
    if result != 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), str(path))


def read_file_times(path: Path) -> FileTimes:
    library = _libc()
    mode = path.lstat().st_mode
    if not (stat.S_ISREG(mode) or stat.S_ISDIR(mode)):
        raise FdtimeError("expected a regular file or folder; symbolic links are not followed")
    attributes = AttributeList(bitmapcount=5, commonattr=ATTR_CMN_CRTIME | ATTR_CMN_MODTIME)
    # getattrlist packs its length and timespec fields on four-byte boundaries.
    buffer = ctypes.create_string_buffer(FILE_TIMES_BUFFER.size)
    _check_result(library.getattrlist(
        os.fsencode(path), ctypes.byref(attributes), buffer, len(buffer), FSOPT_NOFOLLOW,
    ), path)
    length, created_s, created_ns, modified_s, modified_ns = FILE_TIMES_BUFFER.unpack(buffer.raw)
    if length != len(buffer):
        raise FdtimeError("the filesystem returned an unsupported timestamp buffer")
    return FileTimes(
        created_s * NANOSECONDS + created_ns,
        modified_s * NANOSECONDS + modified_ns,
    )


def _set_attribute_time(path: Path, attribute: int, timestamp_ns: int) -> None:
    attributes = AttributeList(bitmapcount=5, commonattr=attribute)
    payload = struct.pack("=qq", *divmod(timestamp_ns, NANOSECONDS))
    buffer = ctypes.create_string_buffer(payload, len(payload))
    _check_result(_libc().setattrlist(
        os.fsencode(path), ctypes.byref(attributes), buffer, len(buffer), FSOPT_NOFOLLOW,
    ), path)


def set_file_times(
    path: Path, created_ns: int | None = None, modified_ns: int | None = None,
) -> FileTimes:
    if created_ns is None and modified_ns is None:
        raise FdtimeError("select a created date, a modified date, or both")
    before = read_file_times(path)
    expected = FileTimes(
        before.created_ns if created_ns is None else created_ns,
        before.modified_ns if modified_ns is None else modified_ns,
    )
    try:
        if modified_ns is not None:
            _set_attribute_time(path, ATTR_CMN_MODTIME, modified_ns)
        # macOS lowers the created date when an earlier modified date is set.
        if created_ns is not None or (
            modified_ns is not None and modified_ns < before.created_ns
        ):
            _set_attribute_time(path, ATTR_CMN_CRTIME, expected.created_ns)
        actual = read_file_times(path)
    except OSError as exc:
        raise FdtimeError("dates may be partially updated: %s" % exc) from exc
    if actual != expected:
        raise FdtimeError(
            "the filesystem did not retain the exact timestamps; expected %s, got %s"
            % (expected, actual)
        )
    return actual


def parse_datetime(value: str) -> int:
    try:
        date = datetime.strptime(value, DATE_FORMAT)
        seconds = int(date.timestamp())
        if datetime.fromtimestamp(seconds) != date:
            raise ValueError("this local time does not exist")
    except (ValueError, OverflowError, OSError) as exc:
        raise FdtimeError(
            "Invalid date %r. Use YYYY-MM-DD HH:MM:SS in your local time zone." % value
        ) from exc
    return seconds * NANOSECONDS


def format_datetime(timestamp_ns: int) -> str:
    return datetime.fromtimestamp(timestamp_ns // NANOSECONDS).strftime(DATE_FORMAT)


def _run_osascript(script: str, *arguments: str) -> str:
    result = subprocess.run(
        ["/usr/bin/osascript", "-e", script, "--", *arguments],
        capture_output=True, text=True, check=True,
    )
    return result.stdout.rstrip("\n")


def prompt_for_times(files: list[Path]) -> tuple[int | None, int | None] | None:
    target = files[0].name if len(files) == 1 else "%d selected items" % len(files)
    selection = _run_osascript(CHOOSE_DATES_SCRIPT, "Change which dates for %s?" % target)
    if not selection:
        return None
    if selection not in ("Created date", "Modified date", "Both dates"):
        raise FdtimeError("unexpected date selection: %r" % selection)
    prompt = "%s for %s.\nEnter local date and time: YYYY-MM-DD HH:MM:SS" % (selection, target)
    default = datetime.now().strftime(DATE_FORMAT)
    while True:
        answer = _run_osascript(ENTER_DATE_SCRIPT, prompt, default)
        if answer == "cancel":
            return None
        if not answer.startswith("ok:"):
            raise FdtimeError("unexpected response from the date input dialog")
        default = answer[3:]
        try:
            timestamp = parse_datetime(default)
        except FdtimeError as exc:
            _run_osascript(MESSAGE_SCRIPT, "fdtime - invalid date", str(exc))
            continue
        return (
            timestamp if selection in ("Created date", "Both dates") else None,
            timestamp if selection in ("Modified date", "Both dates") else None,
        )


def _quick_action_plists(command_path: str) -> tuple[dict, dict]:
    command = (
        '/bin/mkdir -p "$HOME/Library/Logs" &&\n'
        'exec %s %s --gui "$@" >>"$HOME/Library/Logs/fdtime.log" 2>&1\n'
        % (shlex.quote(sys.executable), shlex.quote(command_path))
    )
    info = {
        "NSServices": [{
            "NSBackgroundColorName": "background",
            "NSIconName": "NSActionTemplate",
            "NSMenuItem": {"default": QUICK_ACTION_NAME},
            "NSMessage": "runWorkflowAsService",
            "NSRequiredContext": {"NSApplicationIdentifier": "com.apple.finder"},
            "NSSendFileTypes": ["public.item"],
        }]
    }
    action = {
        "AMAccepts": {"Container": "List", "Optional": True, "Types": ["com.apple.cocoa.string"]},
        "AMActionVersion": "2.0.3",
        "AMApplication": ["Automator"],
        "AMParameterProperties": {"COMMAND_STRING": {}, "CheckedForUserDefaultShell": {},
                                  "inputMethod": {}, "shell": {}, "source": {}},
        "AMProvides": {"Container": "List", "Types": ["com.apple.cocoa.string"]},
        "ActionBundlePath": "/System/Library/Automator/Run Shell Script.action",
        "ActionName": "Run Shell Script",
        "ActionParameters": {"COMMAND_STRING": command, "CheckedForUserDefaultShell": True,
                             "inputMethod": 1, "shell": "/bin/zsh", "source": ""},
        "BundleIdentifier": "com.apple.RunShellScript",
        "CFBundleVersion": "2.0.3",
        "CanShowSelectedItemsWhenRun": False,
        "CanShowWhenRun": True,
        "Category": ["AMCategoryUtilities"],
        "Class Name": "RunShellScriptAction",
        "InputUUID": str(uuid.uuid4()).upper(),
        "Keywords": ["Shell", "Script", "Command", "Run", "Unix"],
        "OutputUUID": str(uuid.uuid4()).upper(),
        "UUID": str(uuid.uuid4()).upper(),
        "UnlocalizedApplications": ["Automator"],
        "arguments": {},
        "isViewVisible": 1,
        "location": "309.000000:253.000000",
        "nibPath": "/System/Library/Automator/Run Shell Script.action/Contents/Resources/Base.lproj/main.nib",
    }
    document = {
        "AMApplicationBuild": "523",
        "AMApplicationVersion": "2.10",
        "AMDocumentVersion": "2",
        "actions": [{"action": action, "isViewVisible": 1}],
        "connectors": {},
        "workflowMetaData": {
            "applicationBundleIDsByPath": {},
            "applicationPaths": [],
            "inputTypeIdentifier": "com.apple.Automator.fileSystemObject",
            "outputTypeIdentifier": "com.apple.Automator.nothing",
            "presentationMode": 15,
            "processesInput": False,
            "serviceApplicationBundleID": "com.apple.finder",
            "serviceApplicationPath": "/System/Library/CoreServices/Finder.app",
            "serviceInputTypeIdentifier": "com.apple.Automator.fileSystemObject",
            "serviceOutputTypeIdentifier": "com.apple.Automator.nothing",
            "serviceProcessesInput": False,
            "systemImageName": "NSActionTemplate",
            "useAutomaticInputType": False,
            "workflowTypeIdentifier": "com.apple.Automator.servicesMenu",
        },
    }
    return info, document


def write_quick_action(services_dir: Path, command_path: str) -> Path:
    workflow = services_dir / (QUICK_ACTION_NAME + ".workflow")
    contents = workflow / "Contents"
    contents.mkdir(parents=True, exist_ok=True)
    info, document = _quick_action_plists(command_path)
    for name, data in (("Info.plist", info), ("document.wflow", document)):
        with (contents / name).open("wb") as file:
            plistlib.dump(data, file)
    return workflow


def _refresh_services() -> None:
    pbs = Path("/System/Library/CoreServices/pbs")
    if pbs.is_file() and os.access(pbs, os.X_OK):
        result = subprocess.run([str(pbs), "-flush"], capture_output=True, text=True)
        if result.returncode:
            detail = result.stderr.strip() or result.stdout.strip() or "exit status %d" % result.returncode
            print("Warning: Finder service cache refresh failed: %s" % detail, file=sys.stderr)


def _remove_quick_action(workflow: Path) -> None:
    if workflow.is_symlink() or workflow.is_file():
        workflow.unlink()
    elif workflow.is_dir():
        shutil.rmtree(workflow)
    elif workflow.exists():
        raise FdtimeError("cannot remove an unexpected Quick Action path: %s" % workflow)
    else:
        return
    print("Removed %s" % workflow)


def install() -> int:
    bindir = Path.home() / ".local" / "bin"
    bindir.mkdir(parents=True, exist_ok=True)
    target = bindir / "fdtime"
    source = Path(__file__).resolve()
    if source != target.resolve():
        shutil.copyfile(source, target)
    target.chmod(target.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    services_dir = Path.home() / "Library" / "Services"
    workflow = write_quick_action(services_dir, str(target))
    _remove_quick_action(services_dir / (LEGACY_QUICK_ACTION_NAME + ".workflow"))
    _refresh_services()
    print("Installed CLI: %s" % target)
    print("Installed Finder Quick Action: %s" % workflow)
    if str(bindir) not in os.environ.get("PATH", "").split(os.pathsep):
        print('Add this to ~/.zshrc to use the command in Terminal:\n  export PATH="$HOME/.local/bin:$PATH"')
    print("Enable %s in System Settings, then select files in Finder and choose "
          "Quick Actions > %s." % (QUICK_ACTION_NAME, QUICK_ACTION_NAME))
    return 0


def uninstall() -> int:
    services_dir = Path.home() / "Library" / "Services"
    for name in (QUICK_ACTION_NAME, LEGACY_QUICK_ACTION_NAME):
        _remove_quick_action(services_dir / (name + ".workflow"))
    command = Path.home() / ".local" / "bin" / "fdtime"
    if command.is_dir() and not command.is_symlink():
        raise FdtimeError("refusing to remove a directory at the CLI path: %s" % command)
    if command.exists() or command.is_symlink():
        command.unlink()
        print("Removed %s" % command)
    _refresh_services()
    return 0


def _error_text(exc: Exception) -> str:
    if isinstance(exc, subprocess.CalledProcessError) and exc.stderr:
        return exc.stderr.strip()
    return str(exc)


def _report_error(exc: Exception, gui: bool) -> int:
    message = _error_text(exc)
    print("fdtime: %s" % message, file=sys.stderr)
    if gui:
        try:
            _run_osascript(MESSAGE_SCRIPT, "fdtime - failed", message)
        except (OSError, subprocess.CalledProcessError) as dialog_error:
            print("fdtime: could not show error dialog: %s" % _error_text(dialog_error), file=sys.stderr)
    return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="fdtime",
        description="Change macOS file creation and modification dates.",
        epilog='Dates use local time: "YYYY-MM-DD HH:MM:SS".',
    )
    parser.add_argument("files", nargs="*", metavar="FILE", help="one or more files or folders")
    parser.add_argument("--created", metavar="DATETIME", help="set the creation date")
    parser.add_argument("--modified", metavar="DATETIME", help="set the modification date")
    parser.add_argument("--gui", action="store_true", help=argparse.SUPPRESS)
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--install", action="store_true", help="install the CLI and Finder Quick Action")
    actions.add_argument("--uninstall", action="store_true", help="remove the installed CLI and Quick Action")
    parser.add_argument("-V", "--version", action="version", version="fdtime " + VERSION)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if sys.platform != "darwin":
        return _report_error(FdtimeError("fdtime requires macOS"), args.gui)
    if (args.install or args.uninstall) and (
        args.files or args.created is not None or args.modified is not None or args.gui
    ):
        parser.error("--install and --uninstall cannot be combined with files or date options")
    if not (args.install or args.uninstall):
        if not args.files:
            parser.print_help()
            return 2
        if not args.gui and args.created is None and args.modified is None:
            parser.error("specify --created, --modified, or both")

    try:
        if args.install:
            return install()
        if args.uninstall:
            return uninstall()
        files = [Path(filename) for filename in args.files]
        if args.gui and args.created is None and args.modified is None:
            selected = prompt_for_times(files)
            if selected is None:
                print("fdtime: cancelled; no files changed")
                return 0
            created, modified = selected
        else:
            created = parse_datetime(args.created) if args.created is not None else None
            modified = parse_datetime(args.modified) if args.modified is not None else None
    except (FdtimeError, OSError, subprocess.CalledProcessError) as exc:
        return _report_error(exc, args.gui)

    changed = []
    failures = []
    for path in files:
        try:
            actual = set_file_times(path, created, modified)
        except (FdtimeError, OSError) as exc:
            failures.append("%s: %s" % (path, exc))
            continue
        details = []
        if created is not None:
            details.append("created %s" % format_datetime(actual.created_ns))
        if modified is not None:
            details.append("modified %s" % format_datetime(actual.modified_ns))
        changed.append("%s: %s" % (path, ", ".join(details)))

    if changed:
        print("\n".join(changed))
    if failures:
        print("fdtime: failed:\n" + "\n".join(failures), file=sys.stderr)
    if args.gui:
        title = "fdtime - failed" if failures else "fdtime - complete"
        message = "Updated %d item(s). Failed %d item(s)." % (len(changed), len(failures))
        if failures:
            message += "\n\n" + "\n".join(failures[:10])
            if len(failures) > 10:
                message += "\nSee ~/Library/Logs/fdtime.log for all errors."
        try:
            _run_osascript(MESSAGE_SCRIPT, title, message)
        except (OSError, subprocess.CalledProcessError) as exc:
            return _report_error(exc, gui=False)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
