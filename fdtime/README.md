# fdtime

`fdtime` changes the **Created** and **Modified** dates shown in macOS Finder.
It uses only the Python standard library and built-in macOS APIs and dialogs.
No pip packages, `SetFile`, Xcode, or Command Line Tools are required if Python is already installed.

## Requirements

- macOS
- Python 3.9 or later
- Permission to change the selected files' metadata and a filesystem that supports creation dates

## Install the Finder Quick Action

From this directory, run:

```sh
python3 fdtime.py --install
```

The installer copies the standalone command to `~/.local/bin/fdtime`, installs
**Change fdtime** in `~/Library/Services`, and refreshes the Finder services cache.
The Quick Action uses the Python interpreter that ran the installer. Reinstall the
action if that interpreter is moved or removed.

Re-running the installer also removes the old **Change File Dates** action to
avoid duplicate menus. Enable **Change fdtime** again if needed after upgrading.

Enable the action in System Settings:

1. Open **System Settings > General > Login Items & Extensions**.
2. Under **Extensions**, select **By Category**, then choose **Finder**.
3. Turn on **Change fdtime**.

The settings panel is the same as for `webloc2url`. The screenshot below shows
**Convert Webloc to URL**; enable **Change fdtime** in that same panel.

![System Settings: enable the Finder Quick Action under Login Items & Extensions](../webloc2url/images/finder-quick-action-settings.png)

## Use in Finder

1. Select one or more files or folders.
2. Right-click and choose **Quick Actions > Change fdtime**.
3. Choose **Created date**, **Modified date**, or **Both dates**.
4. Enter a date and time such as `2026-12-01 14:30:00`, then click **Apply**.

Dates are interpreted in your Mac's local time zone. The format is
`YYYY-MM-DD HH:MM:SS`; include the year and time. **Both dates** sets both fields
to the same value, and multiple selected items receive the same value.
Invalid dates are rejected and can be corrected. Cancelling either input dialog
leaves all files unchanged.

Folders are changed only themselves; their contents are not processed.
Symbolic links are rejected rather than following them to another file.
macOS may ask for permission to access selected files.

## Run from a shell

Set either date independently:

```sh
python3 fdtime.py example.txt --created "2026-12-01 10:00:00"
python3 fdtime.py example.txt --modified "2026-12-02 15:30:00"
```

Set different creation and modification dates, or process several files:

```sh
python3 fdtime.py "a file.txt" another.txt \
  --created "2026-12-01 10:00:00" \
  --modified "2026-12-02 15:30:00"
```

After installation, `fdtime` can replace `python3 fdtime.py` if `~/.local/bin`
is on your `PATH`. If needed, add this to `~/.zshrc`:

```sh
export PATH="$HOME/.local/bin:$PATH"
```

## Preservation and errors

- File contents and access times are not changed. Dates that were not selected
  are preserved, including their nanoseconds.
- macOS normally moves the creation date back when an earlier modification date
  is set. `fdtime` restores the original creation date unless you explicitly change it.
- The result is checked by reading the actual timestamps back from the filesystem.
  Unsupported filesystems, timestamp rounding, permission errors, and read-only
  volumes are reported rather than silently treated as success.
- The inode status-change time (`ctime`) is managed by macOS and may change.
  It is not the Finder creation date. Embedded metadata, such as EXIF, is not edited.
- Items are processed independently. Other items are still attempted after a
  failure, and the command exits with status `1` if any item failed. Changes are
  not transactional; an error can leave an item partially updated.

Finder output and errors are logged to `~/Library/Logs/fdtime.log`.

## Uninstall

```sh
python3 fdtime.py --uninstall
```

## Run tests

```sh
python3 -m unittest discover -s tests -v
```

The tests use temporary files and a temporary installation directory. They do
not install a Quick Action into your actual home directory or show dialogs.
