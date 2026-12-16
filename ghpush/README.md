# ghpush v1.0.0 — macOS port of `sunyi-github-push`

Pushes local files to a GitHub repo in **one commit** and prints each file's GitHub Pages URL (custom domain first).
It uses only the Python standard library and calls the GitHub REST API directly (Git Data API), so no clone is needed.

## Install (once)
```zsh
brew install gh && gh auth login          # skip if gh is already signed in
python3 ~/Downloads/ghpush.py --install   # copies to ~/.local/bin/ghpush + adds Finder Quick Action
echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.zshrc && exec zsh   # only if the installer says so
ghpush -h
```
- First run of `/usr/bin/python3` may ask to install Xcode Command Line Tools. Accept it, or use Homebrew `python3`.
- Uninstall: `ghpush --uninstall` (keeps favorite.json).

## Use
```zsh
ghpush Lab.html                                              # menus for repo + folder
ghpush a.html logo.png -r musma21/public-download -p public/hol
ghpush *.html -r public-download -p / -y -m "Update labs"    # root, overwrite without asking
ghpush x.html -n                                             # dry run
ghpush --list                                                # favorites
```
Output (URLs are also copied to the clipboard):
```
✅ b2fccfa — Add Lab.html, logo.png to public/hol
Lab.html → https://cdn.microbiz.ai/public/hol/Lab.html
logo.png → https://cdn.microbiz.ai/public/hol/logo.png
```

## Finder Quick Action
> [!WARNING]
> Finder에서 OneDrive 파일을 업로드하기 전에, **업로드할 파일과 공유 즐겨찾기 `favorite.json`을 우클릭 → Always Keep on This Device(이 장치에 항상 유지)**로 설정하고 **다운로드가 완료될 때까지 기다리세요.**
> 파일이 로컬에 내려와 있어야 합니다. 온라인 전용 상태에서는 파일을 읽지 못해 `Resource deadlock avoided` 오류가 발생할 수 있습니다.

Select one or more files → right-click → **Quick Actions → Push to GitHub**.
It shows dialogs for repo, folder and overwrite, then a result dialog plus a notification, and copies the URLs.
- Not in the menu: System Settings → General → Login Items & Extensions → Extensions → Finder → enable "Push to GitHub" (on older macOS: Privacy & Security → Extensions → Finder). Or log out and back in.
- First run: macOS may ask whether Finder/Automator can access Documents, Desktop or OneDrive. Allow it.
- Log: `~/Library/Logs/ghpush.log`.
- Fallback if the generated workflow does not load: in Automator create a **Quick Action**, set "Workflow receives current **files or folders** in **Finder**", add **Run Shell Script** (Shell `/bin/zsh`, Pass input **as arguments**) with:
  ```zsh
  export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:/usr/bin:/bin"
  "$HOME/.local/bin/ghpush" --gui "$@" >>"$HOME/Library/Logs/ghpush.log" 2>&1
  ```
  Save it as "Push to GitHub".

## Behaviour vs. the Cowork skill
| Skill rule | ghpush |
|---|---|
| One commit, no force-push | blobs → tree on top of HEAD → commit → ref update with `force:false`. If the branch moved meanwhile, nothing is changed and it tells you to re-run. |
| Ask before overwrite | One prompt that lists every clashing file. `-y` skips it. With no terminal and no `-y`, it refuses. |
| Never delete or modify other files | Only the named paths are added to the tree. |
| Branch creation only when named | `-b new-name` asks before creating it from the default branch. |
| Credential check | Regex scan for tokens, keys and connection strings, then a prompt. `--allow-secrets` skips it. |
| Size verification | Re-lists the folder at the new commit and compares byte sizes. |
| Pages URL | `cname` → `CNAME` file in the source folder → `html_url` → `owner.github.io/repo`. Strips the source folder (`/docs`). Reports when the Pages branch differs or Pages is not configured. |
| Binary files | **Supported** (the skill's text-only limit came from `push_files`). Max 100 MB per file. |
| favorite.json | Same OneDrive file if synced: `~/Library/CloudStorage/OneDrive-*/[Documents/]Cowork/Quick GitHub/favorite.json`, else `~/.config/ghpush/favorite.json`. Override with `GHPUSH_FAVORITES`. `repos` may be a list or a dict; unknown keys are preserved. |
| Korean file names | Converted from macOS NFD to NFC before pushing, so names and URLs match what Windows and the web show. |

## Not included in v1
- OneDrive/SharePoint **links** as input. Use the synced local path instead.
- AI-written commit messages. The default is a template, or pass `-m`.
- Folders as input (pass `folder/*`). Folders with more than 1,000 entries (contents-API limit for the conflict check).
