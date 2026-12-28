<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="focuspet/docs/logo-dark.svg" />
  <source media="(prefers-color-scheme: light)" srcset="focuspet/docs/logo-light.svg" />
  <img src="focuspet/docs/logo-light.svg" width="120" alt="FocusPet · 余光" />
</picture>

<h1>FocusPet · 余光</h1>

<p>A personal Windows time-tracking companion: offline by default, no screen recording, no unsolicited uploads.<br/>
Nudges you gently when you drift off-goal during the day, and generates a local HTML timeline report at night.</p>

<p>
  <img src="https://img.shields.io/badge/Platform-Windows%2010%2F11-0f172a?style=flat-square&logo=windows" alt="Windows 10/11" />
  <img src="https://img.shields.io/badge/Python-3.11%2B-1e40af?style=flat-square&logo=python&logoColor=white" alt="Python 3.11+" />
  <img src="https://img.shields.io/badge/Default-Offline%20Local-15803d?style=flat-square" alt="Offline Local" />
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-475569?style=flat-square" alt="MIT License" /></a>
</p>

<p>
  <a href="README.md">简体中文</a> | <strong>English</strong>
  &nbsp;&nbsp;·&nbsp;&nbsp;
  <a href="#features">Features</a> ·
  <a href="#previews">Previews</a> ·
  <a href="#quick-start">Quick Start</a> ·
  <a href="#privacy">Privacy</a> ·
  <a href="#roadmap">Roadmap</a>
</p>

<br/>

<img src="focuspet/docs/preview.png" width="880" alt="FocusPet Daily Time Report Preview" />

</div>

---

<a id="features"></a>
## Features

> Built strictly for personal use on your own PC — do not use it to monitor anyone else. Runs fully offline by default.

- **Automatic offline tracking**
  - Records your active window every few seconds and classifies common apps and sites locally with built-in rules (editors, terminals, office suites, docs, media, games) without needing any external model.
  - For multi-purpose apps such as browsers or AI clients, you can optionally connect an OpenAI-compatible vision endpoint to check screenshots only when needed.
- **Goal-based nudges**
  - Without a daily goal set, FocusPet records quietly and never alerts you.
  - Once you set a goal and type (Work / Study / Casual / Life / Auto), it nudges only after sustained off-task drift. Studying, looking up documentation, or turning on **Rest Mode** keeps alerts silent.
- **Lightweight desktop pet**
  - The Juyuan desktop pet supports **Always on Top**, **Desktop Only**, and **Hidden** modes, with optional screen wandering and quick right-click snooze.
- **Local HTML reports & personal rules**
  - Generates standalone HTML daily reports at 22:00 (configurable), weekly summaries on Sundays, and monthly summaries at month-end.
  - Click any block to inspect window evidence and screenshots. Misclassifications can be fixed from the panel or right inside the daily report; checking **Remember Rule** or **Exempt Alerts** saves exclusively to your local personal rules.

---

<a id="previews"></a>
## Previews

<table>
  <tr>
    <td width="38%" align="center" valign="top">
      <img src="focuspet/docs/panel-sample.png" alt="Control Panel Preview" /><br/>
      <sub><b>Control Panel</b>: Daily goal, quick presets, Rest toggle & report links</sub>
    </td>
    <td width="62%" align="center" valign="top">
      <img src="focuspet/docs/weekly-sample.png" alt="Weekly Summary Preview" /><br/>
      <sub><b>Weekly Summary</b>: Daily focus vs. distraction bars, category split & daily table</sub>
    </td>
  </tr>
  <tr>
    <td colspan="2" align="center">
      <img src="focuspet/docs/monthly-sample.png" width="840" alt="Monthly Summary Preview" /><br/>
      <sub><b>Monthly Summary</b>: Monthly focus cadence compared with last month (preserved even after old screenshots expire)</sub>
    </td>
  </tr>
</table>

---

<a id="quick-start"></a>
## Quick Start

Requirements: **Windows 10 / 11** + **Python 3.11+** (3.12 recommended).

```powershell
# 1. Create a virtual environment from the repository root
python -m venv .venv
.venv\Scripts\activate
pip install -r focuspet\requirements.txt

# 2. Preview safely with synthetic demo data (never touches your real screen or database)
python -m focuspet --demo

# 3. Test one capture tick and launch the app (tray + pet + control panel)
python -m focuspet --once
python -m focuspet --panel
```

> Always run `python -m focuspet` from the **repository root** (not inside `focuspet/`). Set a daily goal in the panel to enable off-task reminders.

---

## More Options

<details>
<summary>Desktop shortcut & launch at startup</summary>

Run this snippet in PowerShell from the repository root to create a console-free desktop shortcut:

```powershell
$pythonw = (Resolve-Path ".venv\Scripts\pythonw.exe").Path
$shell = New-Object -ComObject WScript.Shell
$lnk = $shell.CreateShortcut("$env:USERPROFILE\Desktop\FocusPet.lnk")
$lnk.TargetPath = $pythonw
$lnk.Arguments = "-m focuspet --panel"
$lnk.WorkingDirectory = (Get-Location).Path
$lnk.IconLocation = "$PWD\focuspet\assets\icon.ico"
$lnk.Save()
```

- Toggle startup launch inside the Control Panel, or run `.venv\Scripts\python.exe focuspet\scripts\autostart.py install`.

</details>

<details>
<summary>Connect a vision model (optional — works offline without it)</summary>

FocusPet stays 100% offline unless you configure an endpoint. Remote endpoints require `https://`; local loopback endpoints (such as local Ollama) may use `http://`:

```powershell
setx FOCUSPET_KEY "your_api_key"
```

Edit `focuspet/config.yaml` (created on first launch):

```yaml
analyze:
  mode: cloud
  endpoint: "https://open.bigmodel.cn/api/paas/v4"
  model: "glm-4v-flash"
  max_tokens: 1024
```

Restart FocusPet for changes to take effect.

</details>

<details>
<summary>Common commands</summary>

```powershell
python -m focuspet --panel               # Open or focus the control panel
python -m focuspet --headless            # Run quietly in the background without GUI
python -m focuspet --report              # Generate and open today's report
python -m focuspet --render-all-reports  # Regenerate all historical daily reports
python -m focuspet --weekly              # Generate and open the weekly summary
python -m focuspet --monthly             # Generate and open the monthly summary
python -m focuspet --rotate-token        # Rotate and revoke all old daily report tokens
python -m focuspet --duration 60         # Run a 60-second check and exit
```

See [focuspet/README.md](focuspet/README.md) for the full Chinese user manual.

</details>

<details>
<summary>Contributing</summary>

Issues and Pull Requests are welcome. You can adjust built-in categorization rules in [rules.yaml](focuspet/config/rules.yaml). Please run the unit test suite from the repository root before submitting changes:

```powershell
python -m unittest discover -s tests -v
```

</details>

---

<a id="privacy"></a>
## Privacy

- **Offline by default**: Nothing leaves your machine unless you explicitly configure a model endpoint. Remote endpoints must use `https://`, and HTTP 3xx redirects are rejected.
- **Sensitive windows skipped**: Password managers (KeePass, KeePassXC, 1Password, Bitwarden), common online banking and payment windows (Alipay, WeChat Pay, major bank web portals, PayPal), and titles containing sensitive banking/credential keywords are never screenshotted and have titles masked to `<sensitive>`. Unidentifiable windows (empty process name and title) are also skipped.
- **Three privacy modes** in Preferences:
  - **Masked (default)**: Crops to the foreground window (or strips the taskbar) before sending to your configured `https://` endpoint;
  - **Local-only**: Strictly allows loopback endpoints (such as local Ollama) and disables system proxies;
  - **Metadata-only**: No screenshots and completely offline.
- **Automatic cleanup**: Screenshots (including calibration snapshots and demo placeholders) expire after 7 days and window details after 30 days by default. Image references in older HTML reports are detached before deletion.
- **Isolated personal rules**: Rules you save live strictly in `focuspet/data/user_rules.yaml` (gitignored). They are never committed, never overwritten on `git pull`, and never sent in any external model prompt.
- **Revocable report tokens**: Each daily HTML report embeds a day-scoped local token. If you accidentally share a report file, revoke all old tokens immediately from **Preferences → Data & Cache** or via `python -m focuspet --rotate-token`.

---

<a id="roadmap"></a>
## Roadmap

- [x] Local window tracking, built-in rules & personal habits UI
- [x] Goal-based nudges, Rest Mode & desktop pet companion
- [x] Daily, weekly, and monthly standalone HTML reports
- [ ] Standalone executable/installer with no Python setup required
- [ ] Multi-month trend charts & annual summary report

---

## Credits & Licensing

- Original concept by **yv-bai**, core idea contributor and collaborator.
- Source code and documentation are released under the [MIT License](LICENSE). **Third-party desktop pet animation assets** carry separate restrictions and are **NOT** covered by MIT:
  - **Desktop Pet Animations**: Adapted from `pets/claude` in [hunmer/aboutme-pets](https://github.com/hunmer/aboutme-pets), upstream [PC2005-cloud/dsh-pet](https://github.com/PC2005-cloud/dsh-pet). Used with permission from the author for this non-commercial public repository: **non-commercial use only, and credit the upstream repository when redistributed publicly**. Converted files live in `focuspet/assets/pet/juyuan-pack/` (`ASSETS-LICENSE.md`).
  - **Static Character Portrait**: `focuspet/assets/pet/juyuan/pose.png` is original artwork created for this project and licensed under MIT.
