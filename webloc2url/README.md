# webloc2url

`webloc2url` converts macOS `.webloc` web shortcuts into `.url` Internet Shortcut files that can be opened on Windows and macOS.
It uses only the Python standard library.

## Requirements

- Python 3.9 or later
- macOS is required only to install the Finder Quick Action. The conversion command itself also runs on Windows and Linux.

## Run from a shell

From this directory, convert one or more files:

```sh
python3 webloc2url.py path/to/bookmark.webloc
python3 webloc2url.py ./*.webloc
```

Each `.url` file is written beside its source with the same base name. Existing output files are left untouched and reported as errors. To replace them intentionally, use:

```sh
python3 webloc2url.py --force path/to/bookmark.webloc
```

The generated file is a plain-text Windows Internet Shortcut:

```ini
[InternetShortcut]
URL=https://example.com/
```

Only absolute HTTP and HTTPS URLs are accepted. Non-ASCII URL characters and spaces are percent-encoded. A conversion error for one input does not prevent other input files from being processed; the command exits with status `1` if any file failed.

After each successful conversion, `webloc2url` asks whether to delete the original `.webloc` file. In Terminal, answer `y`; in Finder, click **Yes** in the dialog. **No** is the default (pressing Esc also keeps the original). When run without an interactive terminal, the original is always kept.

## Install the macOS Finder Quick Action

Run the installer from this directory:

```sh
python3 webloc2url.py --install
```

The installer copies the command to `~/.local/bin/webloc2url`, adds **Convert Webloc to URL** to `~/Library/Services`, and refreshes the macOS Finder services cache. If `~/.local/bin` is not already on your `PATH`, add this line to `~/.zshrc` and open a new Terminal window:

```sh
export PATH="$HOME/.local/bin:$PATH"
```

After installation, enable the action in System Settings:

1. Open **System Settings → General → Login Items & Extensions**.
2. Under **Extensions**, select **By Category**, then choose **Finder**.
3. Turn on the switch next to **Convert Webloc to URL**.

![System Settings: enable Convert Webloc to URL under Login Items → Extensions → By Category → Finder](images/finder-quick-action-settings.png)

Then, in Finder, select one or more `.webloc` files, right-click, and choose **Quick Actions → Convert Webloc to URL**.

Quick Action output and errors are logged to `~/Library/Logs/webloc2url.log`. macOS may ask for permission to access the selected files.

To remove the installed command and Quick Action:

```sh
webloc2url --uninstall
```

## Run tests

```sh
python3 -m unittest discover -s tests -v
```
