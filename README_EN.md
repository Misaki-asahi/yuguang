<div align="center">

<img src="focuspet/assets/pet/juyuan/pose.png" width="96" alt="FocusPet Mascot Juyuan" />

<h1>FocusPet · 余光</h1>

<p>A quiet Windows desktop companion in your peripheral vision — no screen recording, no forced uploads, no judgment.<br/>
Gently nudges you when you drift off-goal during the day, and gives you an honest timeline bill at night.</p>

<p>
  <img src="https://img.shields.io/badge/Platform-Windows%2010%2F11-0f172a?style=flat-square&logo=windows" alt="Windows 10/11" />
  <img src="https://img.shields.io/badge/Python-3.11%2B-1e40af?style=flat-square&logo=python&logoColor=white" alt="Python 3.11+" />
  <img src="https://img.shields.io/badge/Run-100%25%20Local-15803d?style=flat-square" alt="Local" />
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-475569?style=flat-square" alt="MIT License" /></a>
</p>

<p>
  <a href="README.md">简体中文</a> | <strong>English</strong>
  &nbsp;&nbsp;·&nbsp;&nbsp;
  <a href="#how-it-differs">How It Differs</a> ·
  <a href="#features">Features</a> ·
  <a href="#previews">Previews</a> ·
  <a href="#quick-start">Quick Start</a> ·
  <a href="#privacy">Privacy</a> ·
  <a href="#roadmap">Roadmap</a>
</p>

<br/>

<img src="focuspet/docs/preview.png" width="880" alt="FocusPet Daily Time Bill Preview" />

</div>

---

<a id="how-it-differs"></a>
## How It Differs

Almost everyone who works or studies on a PC has felt this gap:
> "I know I didn't get much done today, yet I can't tell which hours slipped away or what broke my focus into pieces."

| Aspect | App Time Trackers | Pomodoro / Manual Timers | **FocusPet (余光)** |
| :--- | :--- | :--- | :--- |
| **Knowing what you actually did** | Tracks app names only; cannot tell coding vs. chatting in an AI tool | Relies on manual labels | **Built-in rules for common apps, plus optional vision model check for ambiguous windows** |
| **Interrupting your flow** | Silent or rigid reminders | Forces breaks every 25 minutes | **No manual timer; nudges softly only after you set a goal and stay off-task** |
| **Video courses & tutorials** | Often flags all video sites as entertainment | Requires manual switching | **Supports Work / Study / Casual / Life goal types; learning off-goal will not nag you** |
| **Evening review** | Plain percentage pie charts | Short checklist logs | **Interactive local HTML timeline with screenshots, plus weekly & monthly summaries** |
| **Where data lives** | Often synced to vendor servers | Usually requires an account | **Stored strictly on your own disk; sensitive apps never get screenshotted or logged by title** |

> **Built for personal use on your own computer.**
> It is not employee monitoring or parental control software — please do not install it on someone else's machine. Everything stays local unless you choose to connect your own model endpoint.

---

<a id="features"></a>
## Features

- **Automatic local tracking that works offline**
  - Checks your active window every few seconds and classifies most apps and websites locally using built-in rules (editors, terminals, office docs, browsers, games, etc.) without needing an internet connection.
  - For browsers or AI apps where one window can serve many purposes, you can optionally connect a vision model to glance at a screenshot only when needed.
- **Goal-based nudges without nagging**
  - With no daily goal set, FocusPet simply keeps a quiet log without reminding you.
  - Once a goal is set (with one-click presets in the panel), it only nudges after sustained distraction. Studying, doing unrelated productive work, or toggling **Rest Mode** keeps alerts silent.
- **Friendly desktop pet**
  - The Juyuan desktop pet supports **Always on Top**, **Desktop Only**, and **Hidden** modes. She peeks out with a gentle reminder when you drift for too long, and gives a nod when you stay focused.
- **Readable reports & personal habits**
  - Generates standalone HTML daily reports at 22:00 (configurable), weekly summaries on Sundays, and monthly summaries at month-end.
  - Click any segment to inspect window stats and zoom into its screenshot. If something was misclassified, fix it in the panel ("纠错与习惯…") or right inside the report — check **Remember Rule** or **Exempt Alerts** to save it locally into your personal rules without modifying repository files.

---

<a id="previews"></a>
## Previews

<table>
  <tr>
    <td width="38%" align="center" valign="top">
      <img src="focuspet/docs/panel-sample.png" alt="Control Panel Preview" /><br/>
      <sub><b>Control Panel</b>: Daily goal, quick presets, Rest toggle, live summary & report links</sub>
    </td>
    <td width="62%" align="center" valign="top">
      <img src="focuspet/docs/weekly-sample.png" alt="Weekly Summary Preview" /><br/>
      <sub><b>Weekly Summary</b>: Daily stacked bars, category breakdown, day-by-day table & next-week tip</sub>
    </td>
  </tr>
  <tr>
    <td colspan="2" align="center">
      <img src="focuspet/docs/monthly-sample.png" width="840" alt="Monthly Summary Preview" /><br/>
      <sub><b>Monthly Summary</b>: Full-month focus trend compared with last month (preserved even after old screenshots expire)</sub>
    </td>
  </tr>
</table>

---

<a id="quick-start"></a>
## Quick Start

Requirements: **Windows 10 / 11** + **Python 3.11+** (3.12 recommended).

```powershell
# 1. Create a virtual environment from the repository root (the folder containing focuspet/)
python -m venv .venv
.venv\Scripts\activate
pip install -r focuspet\requirements.txt

# 2. Preview safely with synthetic demo data (never touches your real screen or records)
python -m focuspet --demo

# 3. Test one capture tick and launch the app (tray + pet + control panel)
python -m focuspet --once
python -m focuspet --panel
```

> **Two quick notes:**
> 1. Run `python -m focuspet` from the **repository root** (running it after `cd focuspet` will fail to locate the package).
> 2. Write down your goal for the day in the Control Panel or tray menu to enable gentle off-task reminders.

---

## More Options

<details>
<summary>Create a desktop shortcut & enable launch at startup</summary>

Run this snippet in PowerShell from the repository root to add a console-free desktop shortcut:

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

- You can toggle startup launch right inside the Control Panel, or run `.venv\Scripts\python.exe focuspet\scripts\autostart.py install`.

</details>

<details>
<summary>Connect a vision model (optional — works offline without it)</summary>

By default FocusPet stays 100% offline. If you want an AI model to check ambiguous browser tabs or multi-purpose apps, connect any OpenAI-compatible vision endpoint (Zhipu `glm-4v-flash` shown below):

```powershell
setx FOCUSPET_KEY "your_api_key"
```

Then edit `focuspet/config.yaml` (created on first launch):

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
python -m focuspet --duration 60         # Run a 60-second check and exit
```

See [focuspet/README.md](focuspet/README.md) for the full Chinese user manual.

</details>

<details>
<summary>Contributing (for developers)</summary>

Issues and Pull Requests are welcome. You can tweak app categorization directly in [rules.yaml](focuspet/config/rules.yaml). If you change any code, please run the unit test suite from the repository root before submitting:

```powershell
python -m unittest discover -s tests -v
```

</details>

---

<a id="privacy"></a>
## Privacy

- **Offline by default**: Nothing leaves your machine unless you explicitly fill in a model endpoint in settings.
- **Automatic screenshot cleanup**: Screenshots stay under `focuspet/data/shots/` (along with archived calibration snapshots under `golden_shots/`) and are deleted automatically after 7 days by default; reverting or clearing a calibration removes unreferenced archived snapshots automatically.
- **Sensitive apps skipped**: Password managers and banking tools are never screenshotted or logged by title; titles matching sensitive words are masked to `<sensitive>`.
- **Three privacy modes**: Choose between local-only (strictly loopback endpoints such as local Ollama), masked (default — crops out the taskbar before sending images), or metadata-only (no screenshots and completely offline).
- **Isolated personal rules**: Preferences you save from corrections live strictly in `focuspet/data/user_rules.yaml` (gitignored). Every user's rules stay independent, are never uploaded to GitHub, are never overwritten on `git pull`, and are never sent to any external endpoint.
- **Clean repository**: Databases, user configs, personal rules, screenshots, and reports are excluded via `.gitignore`.

---

<a id="roadmap"></a>
## Roadmap

- [x] Background window tracking, default rules & local per-user personal rules UI (with alert exemptions)
- [x] Goal-based nudges, Rest Mode & desktop pet companion
- [x] Daily, weekly, and monthly local HTML time reports
- [ ] Standalone installer/executable so no Python setup is required
- [ ] Multi-month trend charts & annual summary report

---

## Credits & Licensing

- Original concept by **yv-bai**, core idea contributor and collaborator.
- Source code and documentation are released under the [MIT License](LICENSE). **Third-party desktop pet animation assets** carry separate restrictions and are **NOT** covered by MIT:
  - **Desktop Pet Animations**: Adapted from `pets/claude` in [hunmer/aboutme-pets](https://github.com/hunmer/aboutme-pets), upstream [PC2005-cloud/dsh-pet](https://github.com/PC2005-cloud/dsh-pet). Used with permission from the author for this non-commercial public repository: **non-commercial use only, and credit the upstream repository when redistributed publicly**. Converted files live in `focuspet/assets/pet/juyuan-pack/` (`ASSETS-LICENSE.md`).
  - **Static Character Portrait**: `focuspet/assets/pet/juyuan/pose.png` is original artwork created for this project and licensed under MIT.
