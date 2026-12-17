#!/usr/bin/env python3
"""Convert macOS .webloc files into Windows Internet Shortcut (.url) files."""
from __future__ import annotations

import argparse
import os
import plistlib
import shlex
import shutil
import stat
import subprocess
import sys
import urllib.parse
import uuid
from pathlib import Path

VERSION = "1.0.0"
QUICK_ACTION_NAME = "Convert Webloc to URL"
URL_SAFE = ":/?#[]@!$&'()*+,;=%"


class ConversionError(Exception):
    """An input file cannot be converted safely."""


def extract_url(source: Path) -> str:
    try:
        with source.open("rb") as file:
            data = plistlib.load(file)
    except (OSError, plistlib.InvalidFileException, ValueError) as exc:
        raise ConversionError("cannot read a valid .webloc property list: %s" % exc) from exc

    if not isinstance(data, dict) or not isinstance(data.get("URL"), str):
        raise ConversionError("the .webloc file does not contain a string URL")

    url = data["URL"]
    if any(ord(char) < 32 or ord(char) == 127 for char in url):
        raise ConversionError("the URL contains control characters")

    try:
        parsed = urllib.parse.urlsplit(url)
        valid = parsed.scheme.lower() in ("http", "https") and bool(parsed.hostname)
    except ValueError:
        valid = False
    if not valid:
        raise ConversionError("expected an absolute HTTP or HTTPS URL")
    return url


def convert(source: Path, force: bool = False) -> Path:
    if source.suffix.lower() != ".webloc":
        raise ConversionError("input file must have a .webloc extension")
    url = extract_url(source)
    destination = source.with_suffix(".url")
    encoded_url = urllib.parse.quote(url, safe=URL_SAFE)
    contents = ("[InternetShortcut]\nURL=%s\n" % encoded_url).encode("ascii")

    if force:
        destination.write_bytes(contents)
    else:
        try:
            fd = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
        except FileExistsError as exc:
            raise ConversionError("output already exists (use --force to replace it)") from exc
        try:
            with os.fdopen(fd, "wb") as file:
                file.write(contents)
        except OSError:
            try:
                destination.unlink()
            except OSError:
                pass
            raise
    return destination


def _quick_action_plists(command_path: str) -> tuple[dict, dict]:
    command = (
        'export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:/usr/bin:/bin:/usr/sbin:/sbin"\n'
        'mkdir -p "$HOME/Library/Logs"\n'
        '%s --gui "$@" >>"$HOME/Library/Logs/webloc2url.log" 2>&1\n'
        % shlex.quote(command_path)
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
    with (contents / "Info.plist").open("wb") as file:
        plistlib.dump(info, file)
    with (contents / "document.wflow").open("wb") as file:
        plistlib.dump(document, file)
    return workflow


def install() -> int:
    if sys.platform != "darwin":
        print("webloc2url: Finder Quick Actions can only be installed on macOS.", file=sys.stderr)
        return 1
    bindir = Path.home() / ".local" / "bin"
    bindir.mkdir(parents=True, exist_ok=True)
    target = bindir / "webloc2url"
    source = Path(__file__).resolve()
    if source != target.resolve():
        shutil.copyfile(source, target)
    target.chmod(target.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    workflow = write_quick_action(Path.home() / "Library" / "Services", str(target))
    pbs = Path("/System/Library/CoreServices/pbs")
    if pbs.is_file() and os.access(pbs, os.X_OK):
        result = subprocess.run([str(pbs), "-flush"], capture_output=True, text=True)
        if result.returncode:
            detail = result.stderr.strip() or result.stdout.strip() or "exit status %d" % result.returncode
            print("Warning: Finder service cache refresh failed: %s" % detail, file=sys.stderr)
    print("Installed CLI: %s" % target)
    print("Installed Finder Quick Action: %s" % workflow)
    if str(bindir) not in os.environ.get("PATH", "").split(os.pathsep):
        print('Add this to ~/.zshrc to use the command in Terminal:\n  export PATH="$HOME/.local/bin:$PATH"')
    print("In Finder, select a .webloc file, right-click, then choose Quick Actions → %s."
          % QUICK_ACTION_NAME)
    return 0


def uninstall() -> int:
    if sys.platform != "darwin":
        print("webloc2url: Finder Quick Actions can only be uninstalled on macOS.", file=sys.stderr)
        return 1
    for path in (Path.home() / "Library" / "Services" / (QUICK_ACTION_NAME + ".workflow"),
                 Path.home() / ".local" / "bin" / "webloc2url"):
        if path.is_dir():
            shutil.rmtree(path)
            print("Removed %s" % path)
        elif path.exists():
            path.unlink()
            print("Removed %s" % path)
    return 0


def show_gui(title: str, message: str) -> None:
    script = (
        "on run argv\n"
        "  display dialog (item 2 of argv) with title (item 1 of argv) "
        'buttons {"OK"} default button "OK"\n'
        "end run"
    )
    subprocess.run(["osascript", "-e", script, "--", title, message], check=True)


def confirm_delete_source(source: Path, destination: Path, gui: bool = False) -> bool:
    if gui:
        prompt = "Created %s.\n\nDelete the original %s?" % (destination.name, source.name)
        script = (
            "on run argv\n"
            "  try\n"
            "    activate\n"
            "    set r to display dialog (item 2 of argv) with title (item 1 of argv) "
            'buttons {"No", "Yes"} default button "No" with icon caution\n'
            "    return button returned of r\n"
            "  on error number -128\n"
            '    return "No"\n'
            "  end try\n"
            "end run"
        )
        result = subprocess.run(
            ["osascript", "-e", script, "webloc2url", prompt],
            capture_output=True,
            text=True,
            check=True,
        )
        return result.stdout.strip() == "Yes"
    if not sys.stdin.isatty():
        return False
    try:
        answer = input("Created %s\nDelete original %s? [y/N]: " % (destination, source))
    except EOFError:
        return False
    return answer.strip().lower() in ("y", "yes")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="webloc2url",
        description="Convert macOS .webloc files to Windows Internet Shortcut (.url) files.",
        epilog=(
            "examples:\n"
            "  webloc2url A365-Seismic-Page.webloc\n"
            "  webloc2url *.webloc --force\n"
            "  python3 webloc2url.py --install\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("files", nargs="*", metavar="FILE", help="one or more .webloc files")
    parser.add_argument("--force", action="store_true", help="replace existing .url output files")
    parser.add_argument("--gui", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--install", action="store_true", help="install the CLI and Finder Quick Action (macOS)")
    parser.add_argument("--uninstall", action="store_true", help="remove the installed CLI and Finder Quick Action")
    parser.add_argument("-V", "--version", action="version", version="webloc2url " + VERSION)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.install:
        return install()
    if args.uninstall:
        return uninstall()
    if not args.files:
        parser.print_help()
        return 2

    failures = []
    converted = []
    for filename in args.files:
        source = Path(filename)
        try:
            destination = convert(source, force=args.force)
        except (ConversionError, OSError) as exc:
            failures.append("%s: %s" % (source, exc))
            continue

        try:
            deleted = confirm_delete_source(source, destination, gui=args.gui)
            if deleted:
                source.unlink()
                converted.append("%s → %s (original deleted)" % (source, destination))
            else:
                converted.append("%s → %s (original kept)" % (source, destination))
        except (OSError, subprocess.CalledProcessError) as exc:
            detail = getattr(exc, "stderr", None) or str(exc)
            failures.append("%s: created %s, but could not complete the deletion confirmation: %s"
                            % (source, destination, detail.strip()))

    if converted:
        print("\n".join(converted))
    if failures:
        print("webloc2url: conversion failed:\n" + "\n".join(failures), file=sys.stderr)
    if args.gui:
        title = "webloc2url — failed" if failures else "webloc2url — complete"
        message = "\n".join(failures or converted)
        show_gui(title, message)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
