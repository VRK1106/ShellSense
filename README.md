# ShellSense

A keyboard-first command palette for Windows 10/11. Press a hotkey, type, get an answer, press Enter to copy it.

![ShellSense v1.7.0](https://img.shields.io/badge/ShellSense-v1.7.0-blueviolet)
![Platform: Windows](https://img.shields.io/badge/Platform-Windows-0078D6)
![UI: PyQt6](https://img.shields.io/badge/UI-PyQt6-41CD52)
![License: GPL-3.0](https://img.shields.io/badge/License-GPL--3.0-green)

<p align="center">
  <img src="widget_render.png" alt="ShellSense answering 18% gst on 2499 with 449.82" width="600">
</p>

> Windows only. It uses Win32 APIs, a named mutex and the registry. macOS and Linux are not supported.

## What it does

| Try typing | Result |
|---|---|
| `15% of 80`, `18% gst on 2499`, `sqrt(144)` | Calculation, copied to clipboard |
| `10 miles to km`, `72 f to c` | Unit conversion |
| `100 usd to eur` | Currency (cached rates; stale rates are labelled) |
| `10:30 am est to ist`, `time in tokyo` | Timezone conversion |
| `today`, `days until 2026-12-25` | Date math |
| `timer 5 min tea`, `stop timer` | Background timer with a Windows alert |
| `open notepad`, `launch chrome`, `open downloads` | Launch apps and folders |
| `open last download`, `copy last download` | Act on your newest download |
| `open resume`, `copy email` | Your own file shortcuts and text snippets |
| `save email = me@example.com`, `save this`, `add file` | Save your own text, copied text, files, commands and passwords |
| `show startup apps`, `clean temp files` | System tune-up (destructive actions ask first) |

Bare category words (`length`, `timer`, `translate`) open a small input panel instead.

## Keyboard

| Key | Action |
|---|---|
| `Ctrl+Shift+Space` | Show or hide the bar (change it in Settings) |
| `Enter` | Run; on an empty bar, copy the last result and close |
| `Up` / `Down` (empty bar) | Recall earlier queries |
| `?` (empty bar) | List every feature; click an example to put it in the bar |
| `1` to `9` | Pick from a numbered list in the answer |
| `Tab` (empty bar) | Accept the suggested example shown as a placeholder |
| `Esc` | Close without copying |

## Install

**For most people:** download the newest `ShellSense_Setup_v….exe` from the [Releases page](https://github.com/VRK1106/ShellSense/releases) and run it. Python is not needed, and neither is an administrator password or an account.

The installer is not code-signed yet, so Windows SmartScreen may show "Windows protected your PC".

**From source:**

```powershell
git clone https://github.com/VRK1106/ShellSense.git
cd ShellSense
pip install -r requirements.txt
python run_local.py
```

Opening ShellSense from the desktop, Start menu or taskbar shows the bar, even when it is already running. For one-click access, open Start, right-click ShellSense and choose **Pin to taskbar** (on Windows 11 it may be under **More**).

The app lives in the system tray. To start it with Windows and add a desktop shortcut:

```powershell
powershell -ExecutionPolicy Bypass -File .\create_shortcut.ps1
```

## Your own shortcuts and snippets

Type what you want to save in the bar. ShellSense shows it first and asks before replacing anything.

| Type | What happens |
|---|---|
| `save email = me@example.com` | Saves a text snippet. Use it with `copy email` |
| `save this`, or the **Save copied text** button | Saves the text you copied last, under a name you choose |
| `add file` | Links a file or folder. Use it with `open resume`, `copy path resume` or `copy file resume` |
| `add command` | Saves a command to run from Records |
| `add password` | Saves it encrypted with a master password. Names such as `wifi password` always use this form |

Snippets are not encrypted. To see, edit or delete everything, right-click the tray icon and choose **Open Records**.

Type `settings` in the bar to change the keyboard shortcut, start ShellSense with Windows, or export a backup.

## Privacy

There is no account, and your records stay on your PC. ShellSense uses the internet only for:

| When | What is sent | Where |
|---|---|---|
| Currency rates are over a day old | Nothing about you | open.er-api.com |
| You translate a phrase the app does not know | The phrase and the languages | mymemory.translated.net |
| You press Send in Feedback | Rating, comment and result type. What you typed and the answer only if you tick the box. Never your name or email. | Google Forms |
| You turn on cloud sync with `SHELLSENSE_CLOUD_SYNC=1` and your own Firebase key (off by default) | Your records | Your Firebase project |

ShellSense never watches the clipboard. When the bar opens it checks whether there is copied text, and reads that text only when you choose to save it.

ShellSense keeps a log on your PC for fixing problems (`%LOCALAPPDATA%\ShellSense\shellsense.log`). It records what the app did, not what you typed. It is never sent anywhere. Logs written by v1.6.1 or earlier can contain words you typed; close ShellSense and delete the `shellsense.log` files to remove them.

## Tests

```powershell
pip install pytest
python -m pytest -q tests
```

## Other components

The repository also holds a local web dashboard, an encrypted snippet vault and an experimental ML natural-language-to-command model. They are not the focus of the palette and are kept out of the default startup path. Research papers and experiment scripts live in `research/`. The training scripts also need `pip install pandas`.

## License

GPL-3.0. See `LICENSE`.
