<div align="center">

<img src="focuspet/assets/pet/juyuan/pose.png" width="96" alt="FocusPet Mascot Juyuan" />

<h1>FocusPet · 余光</h1>

<p><strong>A gentle Windows desktop companion in your peripheral vision — no screen recording, no cloud lock-in, no judgment.</strong><br/>
Softly nudges you when you drift off-goal during the day, and delivers an honest, auditable timeline bill at night.</p>

<p>
  <img src="https://img.shields.io/badge/Platform-Windows%2010%2F11-0f172a?style=flat-square&logo=windows" alt="Windows 10/11" />
  <img src="https://img.shields.io/badge/Python-3.11%2B-1e40af?style=flat-square&logo=python&logoColor=white" alt="Python 3.11+" />
  <img src="https://img.shields.io/badge/Rules-62%20YAML%20%2B%2011%20Volatile-b45309?style=flat-square" alt="62 Rules" />
  <img src="https://img.shields.io/badge/Privacy-100%25%20Local-15803d?style=flat-square" alt="100% Local" />
  <img src="https://img.shields.io/badge/Tests-29%20Unit%20Tests-0d9488?style=flat-square" alt="29 Unit Tests" />
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-475569?style=flat-square" alt="MIT License" /></a>
</p>

<p>
  <a href="README.md">简体中文</a> | <strong>English</strong>
  &nbsp;&nbsp;·&nbsp;&nbsp;
  <a href="#why-focuspet">Comparison</a> ·
  <a href="#key-highlights">Highlights</a> ·
  <a href="#ui--report-previews">Previews</a> ·
  <a href="#3-step-quick-start">Quick Start</a> ·
  <a href="#privacy-by-design">Privacy</a> ·
  <a href="#roadmap">Roadmap</a>
</p>

<br/>

<img src="focuspet/docs/preview.png" width="880" alt="FocusPet Daily Time Bill Preview" />

</div>

---

<a id="why-focuspet"></a>
## Why FocusPet?

Everyone working on a PC knows that quiet gap at the end of the day:
> **"I know I didn't get much real work done today — I just can't tell which hours slipped away or what broke my focus."**

| Dimension | Traditional App Trackers | Pomodoro / Manual Timers | **FocusPet (余光)** |
| :--- | :--- | :--- | :--- |
| **Same App, Different Intent** | Counts process names blindly; cannot tell coding vs. chatting in an AI IDE | Relies on manual start/stop | **Metadata + YAML rules first; optional VLM only on unknown or `volatile` apps** |
| **Flow Interruption** | Either silent or rigid popups | Forces breaks every 25 minutes | **Zero manual timers; nudges only after you declare a goal and pass 6 strict gates** |
| **False Positives on Learning** | Flags all video sites as slacking | Requires manual tagging | **Goal types (Work / Study / Casual / Life); studying off-goal never triggers alerts** |
| **End-of-Day Review** | Plain pie charts of `.exe` names | A few manual checklist lines | **Interactive HTML timeline with evidence zoom, weekly/monthly summaries & local labeling** |
| **Data Ownership** | Often synced to vendor clouds | Frequently requires accounts | **Local SQLite + standalone HTML reports; sensitive windows never touch disk** |

> [!CAUTION]
> **What FocusPet is — and is NOT:**
> FocusPet is built strictly for **personal self-reflection**, NOT employee surveillance or parental control. **Do not install it on someone else's machine.**
> By default it runs 100% offline with zero continuous screen recording.

---

<a id="key-highlights"></a>
## Key Highlights

- **Zero-Cost Rules First + Hybrid VLM Fallback**
  - **62 YAML rules** cover IDEs, terminals, documents, browsers, and games offline at zero cost.
  - Only unrecognized windows or **11 `volatile` apps** (AI IDEs, chat tools, ComfyUI, etc.) are sampled for an optional OpenAI-compatible Vision Language Model with **interleaved timestamp/window anchors** (`[图 N | HH:MM | proc | title]`).
- **Goal-Aware Nudge Engine (6-Gate Anti-Nagging Chain)**
  - **No goal, no alerts**: without a declared daily goal, FocusPet simply records quietly.
  - **Fast & Slow Dual Track**: a 1-minute sliding rule window handles real-time L1–L3 nudges (`<= 1 min` latency) independently from 15-minute batch summaries, featuring quick goal presets and a one-click **Rest Mode**.
- **Unobtrusive Desktop Mascot**
  - Powered by the Juyuan frame-animated sprite pack with **Always on Top / Desktop Only / Hidden** display modes; gently peeks in when you drift and praises sustained 25+ minute deep-focus streaks.
- **Auditable, Self-Improving Time Bills**
  - Generates standalone HTML daily (22:00), weekly, and monthly reports with lightbox screenshot inspection and mismatched-window warnings.
  - Includes a loopback-only (`127.0.0.1`) **inline golden-set labeler** that updates your bill in place and permanently archives labeled screenshots into `data/golden_shots/` for reproducible `--eval-golden --with-vlm` benchmarking.

---

<a id="ui--report-previews"></a>
## UI & Report Previews

<table>
  <tr>
    <td width="38%" align="center" valign="top">
      <img src="focuspet/docs/panel-sample.png" alt="Control Panel Preview" /><br/>
      <sub><b>Control Panel</b>: Quick goal presets, Rest toggle, live KPIs & golden-set progress</sub>
    </td>
    <td width="62%" align="center" valign="top">
      <img src="focuspet/docs/weekly-sample.png" alt="Weekly Summary Preview" /><br/>
      <sub><b>Weekly Summary</b>: Stacked daily bars, category breakdown, clickable daily links & next-week focus tip</sub>
    </td>
  </tr>
  <tr>
    <td colspan="2" align="center">
      <img src="focuspet/docs/monthly-sample.png" width="840" alt="Monthly Summary Preview" /><br/>
      <sub><b>Monthly Summary</b>: Full-month trend vs. previous month (reads permanent blocks only — safe across screenshot cleanup)</sub>
    </td>
  </tr>
</table>

---

<a id="3-step-quick-start"></a>
## 3-Step Quick Start

Requirements: **Windows 10 / 11** + **Python 3.11+** (3.12 recommended).

```powershell
# 1. Run from the repository root (the folder containing focuspet/)
python -m venv .venv
.venv\Scripts\activate
pip install -r focuspet\requirements.txt

# 2. Try safely with synthetic demo data (never touches your real screen or DB)
python -m focuspet --demo

# 3. Verify one capture tick, then launch tray + mascot + control panel
python -m focuspet --once
python -m focuspet --panel
```

> [!TIP]
> Always invoke `python -m focuspet` from the **repository root** (not inside `focuspet/`). Set your daily goal from the Control Panel or tray menu to activate gentle off-task reminders.

---

## Advanced Setup & CLI Reference

<details>
<summary><b>Desktop Shortcut & Windows Autostart</b></summary>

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

- Autostart via Startup folder shortcut (no registry edits): `.venv\Scripts\python.exe focuspet\scripts\autostart.py install`

</details>

<details>
<summary><b>Optional Vision Model (OpenAI-Compatible API)</b></summary>

FocusPet runs completely offline on its 62 YAML rules by default. To enable VLM inspection for `unknown` or `volatile` segments (example uses Zhipu `glm-4v-flash`):

```powershell
setx FOCUSPET_KEY "your_api_key"
```

Then configure `focuspet/config.yaml` (auto-created on first run and gitignored):

```yaml
analyze:
  mode: cloud
  endpoint: "https://open.bigmodel.cn/api/paas/v4"
  model: "glm-4v-flash"
  max_tokens: 1024
  trust_vlm_volatile: false
```

Restart FocusPet after updating environment variables or config.

</details>

<details>
<summary><b>CLI Commands & Golden-Set Evaluation</b></summary>

```powershell
python -m focuspet --headless            # Background daemon without GUI
python -m focuspet --report              # Render & open today's daily bill
python -m focuspet --render-all-reports  # Re-render all historical daily bills
python -m focuspet --weekly              # Render & open weekly summary
python -m focuspet --monthly             # Render & open monthly summary
python -m focuspet --export-golden 100   # Stratified export of 100 golden samples
python -m focuspet --eval-golden         # Offline rule benchmark (add --with-vlm for VLM)
python -m focuspet --duration 60         # 60s self-check run
python -m unittest discover -s tests -v  # Run all 29 isolated unit tests
```

See [focuspet/README.md](focuspet/README.md) for the complete Chinese developer handbook.

</details>

<details>
<summary><b>Architecture & Repository Layout</b></summary>

```text
Every 5s    Active window (title + proc + parent) ──► sample table     (local, zero cost)
Every 10m   Multi-screen crop + dHash dedup       ──► data/shots/      (sensitive apps skipped)
Every 1m    Fast-track rules + 15m slow batch     ──► analysis / block (6-gate off-task judge)
Daily 22:00 Standalone interactive HTML bills     ──► data/reports/    (inline golden labeling)
```

```text
focuspet/
├─ capture/          ctypes window probe, multi-monitor crop/dHash screenshotter, SQLite WAL
├─ analyze/          YAML rules, anchored VLM client, fast/slow scheduler, aggregator, golden eval
├─ judge/            6-gate off-task chain, L1-L3 nudges & praise, corrections loop
├─ report/           Daily / weekly / monthly HTML renderers & templates
├─ ui/               System tray, Juyuan mascot, unified QSS theme, control panel, settings & fix dialogs
├─ anim/             WebP sprite manifest & frame player
├─ label_server.py   Loopback 127.0.0.1 HTTP server for inline report labeling
└─ config/rules.yaml 62 classification rules + 11 volatile processes
tests/               29 sandboxed unittest suites (no real DB or network)
```

</details>

---

<a id="privacy-by-design"></a>
## Privacy by Design

- **Automatic Retention Cleanup**: Raw screenshots in `focuspet/data/shots/` auto-purge after **7 days** by default (only user-labeled golden samples are archived to `data/golden_shots/`).
- **Sensitive App & Keyword Masking**: Password managers and banking tools are never screenshotted or logged by title; titles matching sensitive keywords are scrubbed to `<sensitive>`.
- **Three Privacy Tiers**: `local` (never upload screenshots), `masked` (default — crops out the taskbar before VLM calls), and `meta_only` (metadata only).
- **Zero User Data in Git**: `focuspet/data/`, `config.yaml`, SQLite DBs, and personal batch scripts are strictly excluded via `.gitignore`.

---

<a id="roadmap"></a>
## Roadmap

- [x] Windows window probe, multi-monitor crop-then-dHash capture, SQLite WAL store
- [x] 62 YAML rules + anchored VLM hybrid scheduler + correction feedback loop
- [x] Fast/slow dual-track 6-gate alerts, Juyuan mascot, quick goal presets & Rest Mode
- [x] Redesigned daily/weekly/monthly HTML reports + inline golden labeling + permanent shot archive + 29 unit tests
- [ ] Standalone PyInstaller `.exe` bundle for zero-setup installation
- [ ] Cross-month trend lines & annual time review report
- [ ] GitHub Actions CI & multi-VLM golden benchmark comparison

---

## Credits & Design Document

- **Concept & Ideation**: Inspired by **yv-bai**, core idea contributor and collaborator.
- **Full Design Document** (Chinese): [余光_流程_大纲_设计方案_v1.1.docx](余光_流程_大纲_设计方案_v1.1.docx) (Markdown sources under `content/`, compiled with `python build_doc.py`).
- **Contributing**: Issues and Pull Requests are welcome! Please run `python -m unittest discover -s tests -v` before submitting.

---

## License & Asset Licensing

> All **source code and documentation** in this repository are licensed under the [MIT License](LICENSE). **Third-party pet animation assets** are governed by separate terms and are **NOT** covered by MIT.

- **Desktop Pet Animation Assets**: Adapted from `pets/claude` in [hunmer/aboutme-pets](https://github.com/hunmer/aboutme-pets), upstream [PC2005-cloud/dsh-pet](https://github.com/PC2005-cloud/dsh-pet). Used with permission from the asset author for this non-commercial public repository, subject to: **non-commercial use only, and attribution to the upstream repository when redistributed publicly**. Converted files reside in `focuspet/assets/pet/juyuan-pack/`; see [`ASSETS-LICENSE.md`](focuspet/assets/pet/juyuan-pack/ASSETS-LICENSE.md) for details.
- **Static Character Portrait**: `focuspet/assets/pet/juyuan/pose.png` is original artwork created for this project and released under MIT with the repository.

---

<div align="center">
<sub>If FocusPet helps you see where your day really went, consider giving it a ⭐️ Star!</sub>
</div>
