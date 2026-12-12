# ShellSense

A keyboard-first command palette for Windows 10/11. Press a hotkey, type, get an answer, press Enter to copy it.

![ShellSense v1.5.1](https://img.shields.io/badge/ShellSense-v1.5.1-blueviolet)
![Platform: Windows](https://img.shields.io/badge/Platform-Windows-0078D6)
![UI: PyQt6](https://img.shields.io/badge/UI-PyQt6-41CD52)
![License: MIT](https://img.shields.io/badge/License-MIT-green)

<p align="center">
  <img src="widget_render.png" alt="ShellSense command bar" width="600">
</p>

> Windows only. It uses Win32 APIs, a named mutex and the registry. macOS and Linux are not supported.

## What it does

| Try typing | Result |
|---|---|
| `15% of 80`, `sqrt(144)`, `25 * 40` | Calculation, copied to clipboard |
| `10 miles to km`, `72 f to c` | Unit conversion |
| `100 usd to eur` | Currency (cached rates; stale rates are labelled) |
| `10:30 am est to ist`, `time in tokyo` | Timezone conversion |
| `today`, `days until 2026-12-25` | Date math |
| `timer 5 min tea`, `stop timer` | Background timer with a Windows alert |
| `open notepad`, `launch chrome`, `open downloads` | Launch apps and folders |
| `open last download`, `copy last download` | Act on your newest download |
| `open resume`, `copy email` | Your own file shortcuts and text snippets |
| `show startup apps`, `clean temp files` | System tune-up (destructive actions ask first) |

Bare category words (`length`, `timer`, `translate`) open a small input panel instead.

## Keyboard

| Key | Action |
|---|---|
| `Ctrl+Shift+Space` | Show or hide the bar |
| `Enter` | Run; on an empty bar, copy the last result and close |
| `Up` / `Down` (empty bar) | Recall earlier queries |
| `Tab` (empty bar) | Accept the suggested example shown as a placeholder |
| `Esc` | Close without copying |

## Install

**From a release:** download the latest build from the [Releases page](https://github.com/VRK1106/ShellSense/releases), extract it, and run `run.bat`.

**From source:**

```powershell
git clone https://github.com/VRK1106/ShellSense.git
cd ShellSense
pip install -r requirements.txt
python run_local.py
```

The app lives in the system tray. To start it with Windows and add a desktop shortcut:

```powershell
powershell -ExecutionPolicy Bypass -File .\create_shortcut.ps1
```

## Your own shortcuts and snippets

`file_shortcuts.json` maps a short name to a file or folder; `snippets.json` maps a name to text.

```json
{ "resume": "C:\\Users\\You\\Documents\\Resume.pdf" }
```

```json
{ "email": "you@example.com" }
```

Then use `open resume`, `copy path resume`, `copy file resume` or `copy email`.

## Privacy

Cloud sync is off by default. Set `SHELLSENSE_CLOUD_SYNC=1` to opt in. Live currency rates are the only routine network use.

## Tests

```powershell
pip install pytest
python -m pytest -q tests
```

## Other components

The repository also holds a local web dashboard, an encrypted snippet vault and an experimental ML natural-language-to-command model. They are not the focus of the palette and are kept out of the default startup path. Research papers and experiment scripts live in `research/`.

## License

MIT. See `LICENSE`.
