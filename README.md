<div align="center">

<img src="focuspet/assets/pet/juyuan/pose.png" width="96" alt="余光桌宠 菊鸳" />

<h1>余光 · FocusPet</h1>

<p><strong>用余光看着你的 Windows 桌面时间助手——不录屏、不上传、不评判。</strong><br/>
白天在你跑偏太久时轻轻戳一下，晚上给你一张诚实可追溯的时间账单。</p>

<p>
  <img src="https://img.shields.io/badge/Platform-Windows%2010%2F11-0f172a?style=flat-square&logo=windows" alt="Windows 10/11" />
  <img src="https://img.shields.io/badge/Python-3.11%2B-1e40af?style=flat-square&logo=python&logoColor=white" alt="Python 3.11+" />
  <img src="https://img.shields.io/badge/Rules-62%20YAML%20%2B%2011%20Volatile-b45309?style=flat-square" alt="62 Rules" />
  <img src="https://img.shields.io/badge/Privacy-100%25%20Local-15803d?style=flat-square" alt="100% Local" />
  <img src="https://img.shields.io/badge/Tests-29%20Unit%20Tests-0d9488?style=flat-square" alt="29 Unit Tests" />
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-475569?style=flat-square" alt="MIT License" /></a>
</p>

<p>
  <strong>简体中文</strong> | <a href="README_EN.md">English</a>
  &nbsp;&nbsp;·&nbsp;&nbsp;
  <a href="#为什么需要余光">痛点对比</a> ·
  <a href="#核心亮点">核心亮点</a> ·
  <a href="#界面与报表预览">界面预览</a> ·
  <a href="#3-步快速开始">快速开始</a> ·
  <a href="#隐私铁律">隐私铁律</a> ·
  <a href="#路线图">路线图</a>
</p>

<br/>

<img src="focuspet/docs/preview.png" width="880" alt="余光每日时间账单预览" />

</div>

---

<a id="为什么需要余光"></a>
## 为什么需要「余光」？

每个用电脑工作/学习的人都熟悉这种认知缺口：
> **「我知道今天没干什么正事，但说不清具体是哪几个小时、被什么事切成了多少段。」**

| 维度 | 传统窗口时长统计 | 番茄钟 / 手动打卡 | **余光 · FocusPet** |
| :--- | :--- | :--- | :--- |
| **识别「同窗不同意」** | 只按进程名死记时长，分不清在 AI/编辑器里写代码还是闲聊 | 依赖人工点击切换状态 | **元数据 + 规则优先，仅不固定应用（`volatile`）交视觉模型看图** |
| **是否打断心流** | 不提醒或机械弹窗 | 25 分钟一到强制锁屏/打断 | **零手动计时；先声明目标才判跑偏，六道门全过才轻声提醒** |
| **学习/看课误伤** | 把视频网站和 B 站一刀切算摸鱼 | 仍需手动分类 | **支持工作/学习/休闲/生活目标类型；目标外但在学习或工作绝不提醒** |
| **晚间复盘体验** | 只有冰冷的进程饼图 | 只有几行打卡记录 | **可点击放大的时间轴账单 + 截图证据 + 周报/月报 + 本地金标纠错** |
| **隐私与数据主权** | 不少商业软件强制云同步 | 多需注册账号上云 | **SQLite + 单文件 HTML 全留本机，敏感进程连标题都不落库** |

> [!CAUTION]
> **它是什么，不是什么：**
> 余光是一个**只给自己用的行为记录工具**——不是员工监控、不是家长管控软件，**请不要装到别人的电脑上**。
> 默认不联网、不做全量录屏，所有截图与账单都留在你自己的硬盘里。

---

<a id="核心亮点"></a>
## 核心亮点

- **零成本规则优先 + 混合视觉补位**
  - 内置 **62 条 YAML 分类规则**，覆盖常见 IDE、终端、文档、浏览器站点与游戏；不配任何大模型也能纯本地零开销跑通。
  - 仅在窗口未命中规则或属于 **11 类内容不固定进程（`volatile`）**（如 AI IDE、聊天客户端、ComfyUI 等）时，用**图文交错时间锚点**把少量截帧交给视觉模型复核，避免「看截图张冠李戴」。
- **先有目标，才算「跑偏」**
  - **无目标不提醒**：未设定今日目标时只默默记账；设完目标后，支持面板一键切换**快捷目标预设**与**小休模式**（小休期静默不打扰，到期自动恢复）。
  - **快慢双轨判定**：白天走 **1 分钟规则滑窗快轨**（提醒延迟 ≤ 1 分钟，独立于 15 分钟深度汇总），经过「有目标 / 在跑偏 / 非豁免 / 离题达标 / 不在小休 / 冷却已过」**六道门**全过才触发 L1–L3 分级提醒，宁可漏报、绝不误报。
- **克制温暖的桌宠陪伴**
  - 搭载「菊鸳」逐帧动作包桌宠，支持**始终置顶 / 只在桌面显示 / 不显示**三档切换；跑偏太久会探头递话，连续深度专注 ≥ 25 分钟也会顺手夸你一句。
- **可追溯、可纠错、可进化的时间账单**
  - 每天 22:00 自动生成单文件 HTML 日报（以及每周日周报、月末月报），时间段可展开查看窗口统计与点击放大截图，非本窗口错位截图会自动标出提示。
  - 内置**本地标注面板**（仅监听 `127.0.0.1`），看日报时点两下即可同步修正账单并沉淀进金标集；保存金标时**自动把对应截图永久归档到 `data/golden_shots/`**（不随 7 天清理删除），随时跑 `--eval-golden` 量化调优。

---

<a id="界面与报表预览"></a>
## 界面与报表预览

<table>
  <tr>
    <td width="38%" align="center" valign="top">
      <img src="focuspet/docs/panel-sample.png" alt="控制面板预览" /><br/>
      <sub><b>控制面板</b>：快捷目标预设、小休开关、今日速览 KPI 与金标进度</sub>
    </td>
    <td width="62%" align="center" valign="top">
      <img src="focuspet/docs/weekly-sample.png" alt="每周汇总预览" /><br/>
      <sub><b>本周汇总</b>：日柱状图对比、类别耗时分布、可跳回日报的逐日明细与下周建议</sub>
    </td>
  </tr>
  <tr>
    <td colspan="2" align="center">
      <img src="focuspet/docs/monthly-sample.png" width="840" alt="本月汇总预览" /><br/>
      <sub><b>本月汇总</b>：全月专注/消耗节奏与上月同比（仅读永久保留的时间块表，清掉历史截图与明细也不丢账）</sub>
    </td>
  </tr>
</table>

---

<a id="3-步快速开始"></a>
## 3 步快速开始

环境要求：**Windows 10 / 11** + **Python 3.11+**（推荐 3.12）。

```powershell
# 1. 在仓库根目录（包含 focuspet/ 这一层）创建并激活虚拟环境
python -m venv .venv
.venv\Scripts\activate
pip install -r focuspet\requirements.txt

# 2. 先看效果：生成纯虚拟的演示日报（绝不碰你的真实屏幕与数据库）
python -m focuspet --demo

# 3. 验证单次采集并正式启动（托盘 + 桌宠 + 控制面板）
python -m focuspet --once
python -m focuspet --panel
```

> [!TIP]
> 1. 务必在**仓库根目录**执行 `python -m focuspet`（先 `cd focuspet` 会报 `No module named focuspet`）。
> 2. **打开方式**：运行后在系统托盘右键或面板里填写一句「今日目标」（如 `写论文第3章`、`学 Python 网课`），提醒链路才会启动。

---

## 进阶配置与开发参考

<details>
<summary><b>桌面快捷方式与开机自启（无需每次开终端）</b></summary>

在仓库根目录执行以下 PowerShell 生成桌面无黑框快捷方式：

```powershell
$pythonw = (Resolve-Path ".venv\Scripts\pythonw.exe").Path
$shell = New-Object -ComObject WScript.Shell
$lnk = $shell.CreateShortcut("$env:USERPROFILE\Desktop\余光.lnk")
$lnk.TargetPath = $pythonw
$lnk.Arguments = "-m focuspet --panel"
$lnk.WorkingDirectory = (Get-Location).Path
$lnk.IconLocation = "$PWD\focuspet\assets\icon.ico"
$lnk.Save()
```

- 若仓库路径含中文，Windows Shell 可能将 `.ico` 显示为空白图标——把 `icon.ico` 复制到纯英文目录引用即可，不影响程序。
- 开机自启（写启动文件夹快捷方式，不改注册表）：`.venv\Scripts\python.exe focuspet\scripts\autostart.py install`

</details>

<details>
<summary><b>接入可选视觉模型（不配也能用；支持任意 OpenAI 兼容接口）</b></summary>

不配模型时全部由 62 条本地规则运行，零成本、完全离线。如需对未识别或 `volatile` 应用启用视觉复核，可接入免费或自选的多模态接口（示例为智谱 GLM-4V-Flash）：

```powershell
setx FOCUSPET_KEY "你的API_Key"   # 写入用户环境变量；不要把 Key 写进 config.yaml
```

然后编辑 `focuspet/config.yaml`（由程序首次运行生成，已在 `.gitignore` 中）：

```yaml
analyze:
  mode: cloud
  endpoint: "https://open.bigmodel.cn/api/paas/v4"
  model: "glm-4v-flash"
  max_tokens: 1024               # GLM-4V 系列上限为 1024
  trust_vlm_volatile: false      # 若换用强视觉模型，可改为 true 允许覆盖规则先验
```

保存后**重启程序**使其读取新的环境变量与配置。

</details>

<details>
<summary><b>常用命令行与金标评测工作流</b></summary>

```powershell
python -m focuspet --headless            # 无界面后台常驻
python -m focuspet --report              # 生成并打开今日日报
python -m focuspet --render-all-reports  # 重新渲染全部历史日报 HTML
python -m focuspet --weekly              # 生成并打开本周周报
python -m focuspet --monthly             # 生成并打开本月月报
python -m focuspet --export-golden 100   # 分层抽样导出 100 条金标草稿
python -m focuspet --eval-golden         # 离线评测金标准确率（加 --with-vlm 测视觉模型）
python -m focuspet --duration 60         # 跑 60 秒自检后自动退出
python -m unittest discover -s tests -v  # 运行全量 29 项单元测试（不碰真实库与网络）
```

> 在日报本地标注栏或桌面「纠错与金标」弹窗保存条目时，关联截图会自动归档至 `focuspet/data/golden_shots/`（不受 7 天清理影响），确保后续随时能用 `--eval-golden --with-vlm` 做跨模型对比。更多内部命令与调度细节见 [focuspet/README.md](focuspet/README.md)。

</details>

<details>
<summary><b>工作原理与仓库目录结构</b></summary>

```text
每 5 秒    前台窗口（标题 + 进程 + 父进程）  ──►  sample 表         ← 永远本地记，零成本
每 10 分钟 多屏定位先裁后 dHash 去重截屏     ──►  data/shots/       ← 敏感进程直接跳过
每 1 分钟  快轨规则滑窗 + 15 分钟慢轨汇总     ──►  analysis / block  ← 目标导向，六道门轻提醒
每晚 22:00 汇总生成单文件交互式 HTML         ──►  data/reports/     ← 内置本地回写金标闭环
```

```text
with席/
├─ focuspet/                程序本体
│  ├─ capture/              窗口探针（ctypes）、多屏先裁去重截图、SQLite WAL
│  ├─ analyze/              规则表引擎、VLM 图文锚定客户端、快慢调度、聚合、金标评测
│  ├─ judge/                六道门离题判定、L1–L3 分级与正向反馈、纠错回流
│  ├─ report/               日报 / 周报 / 月报渲染与单文件 HTML 模板
│  ├─ ui/                   托盘、菊鸳桌宠、统一 QSS 主题、控制面板、设置与纠错弹窗
│  ├─ anim/                 webp 动作包清单与逐帧播放器
│  ├─ label_server.py       本地 127.0.0.1 标注服务（日报 HTML 直写金标与改账单）
│  └─ config/rules.yaml     62 条分类规则与 11 个 volatile 进程（改规则无需改代码）
├─ tests/                   29 项标准库 unittest 单元测试（全隔离沙箱）
├─ content/                 设计文档 Markdown 源文（可用 build_doc.py 生成 Word）
├─ HANDOFF.md               项目交接备忘录
└─ 余光_流程_大纲_设计方案_v1.1.docx
```

</details>

---

<a id="隐私铁律"></a>
## 隐私铁律

- **截图定期自净**：原始截屏仅存本机 `focuspet/data/shots/`，默认 **7 天自动清理**；清理后旧日报自动替换为文字说明（仅手工纳入金标评测的截图单独留存 `data/golden_shots/`）。
- **敏感窗口零落库**：密码管理器、网银等敏感进程**不截图、不写标题**，仅记时间戳；标题命中「密码 / 转账 / 支付 / 身份证 / 银行卡」自动替换为 `<sensitive>`。
- **三档隐私策略**：可在设置中切换 `local`（本地保存，不外发任何截图）/ `masked`（默认，发往 VLM 前裁掉任务栏）/ `meta_only`（纯元数据，绝不发图）。
- **开源仓库隔离**：`focuspet/data/`、`config.yaml`、数据库与个人脚本均已在 `.gitignore` 严格排除，仓库内不含任何真实用户数据。

---

<a id="路线图"></a>
## 路线图

- [x] Windows 窗口探针、多屏先裁去重与 SQLite WAL 持久化
- [x] 62 条 YAML 规则引擎 + 图文锚定视觉模型混合调度 + 纠错回流
- [x] 快慢双轨六道门提醒、菊鸳桌宠、控制面板快捷目标预设与小休模式
- [x] 日报 / 周报 / 月报统一视觉改版 + 本地直写金标 + 截图永久归档 + 29 项单测
- [ ] PyInstaller 独立 `.exe` 打包（摆脱 Python 环境配置门槛）
- [ ] 跨月趋势折线与年度时间汇总报告
- [ ] GitHub Actions 自动回归测试与多视觉模型金标横向对比

---

## 参与贡献与设计文档

- **设计思路**：想法来源于 **yv-bai**，是本项目的思路提供者和重要参与者。
- **完整设计文档**：见 [余光_流程_大纲_设计方案_v1.1.docx](余光_流程_大纲_设计方案_v1.1.docx)（源文位于 `content/`，改后可运行 `python build_doc.py` 重新渲染）。
- **贡献方式**：欢迎提交 Issue（`bug_report` / `feature`）或 Pull Request，提交前请先跑通 `python -m unittest discover -s tests -v`。

---

## License 与素材许可

> 本仓库**代码与文档**以 [MIT](LICENSE) 许可发布；**第三方桌宠动作素材**有独立使用限制，**不适用 MIT 许可**。

- **桌宠动画素材**：来自 [hunmer/aboutme-pets](https://github.com/hunmer/aboutme-pets) 的 `pets/claude` 包，上游归属 [PC2005-cloud/dsh-pet](https://github.com/PC2005-cloud/dsh-pet)。已获作者许可用于本项目（非商用二创、公开仓库），须遵守：**禁止商用；公开渠道使用/分发须署名上游仓库**。经格式转换后的文件位于 `focuspet/assets/pet/juyuan-pack/`，具体条款见该目录下的 [`ASSETS-LICENSE.md`](focuspet/assets/pet/juyuan-pack/ASSETS-LICENSE.md)。
- **角色静态立绘**：`focuspet/assets/pet/juyuan/pose.png` 为本项目原创美术，随代码仓库按 MIT 发布。

---

<div align="center">
<sub>如果「余光」帮你看清了一天的时间流向，欢迎点亮一颗 ⭐️ Star 支持。</sub>
</div>
