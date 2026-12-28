<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="focuspet/docs/logo-dark.svg" />
  <source media="(prefers-color-scheme: light)" srcset="focuspet/docs/logo-light.svg" />
  <img src="focuspet/docs/logo-light.svg" width="120" alt="余光 · FocusPet" />
</picture>

<h1>余光 · FocusPet</h1>

<p>一个跑在 Windows 桌面的个人时间记录工具：默认全程本地、不录屏、不主动上传。<br/>
白天偏离目标太久时轻轻提醒，晚上生成一份带时间轴和证据的本地网页账单。</p>

<p>
  <img src="https://img.shields.io/badge/Platform-Windows%2010%2F11-0f172a?style=flat-square&logo=windows" alt="Windows 10/11" />
  <img src="https://img.shields.io/badge/Python-3.11%2B-1e40af?style=flat-square&logo=python&logoColor=white" alt="Python 3.11+" />
  <img src="https://img.shields.io/badge/Default-Offline%20Local-15803d?style=flat-square" alt="Offline Local" />
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-475569?style=flat-square" alt="MIT License" /></a>
</p>

<p>
  <strong>简体中文</strong> | <a href="README_EN.md">English</a>
  &nbsp;&nbsp;·&nbsp;&nbsp;
  <a href="#主要功能">主要功能</a> ·
  <a href="#界面与报表预览">界面预览</a> ·
  <a href="#快速开始">快速开始</a> ·
  <a href="#隐私说明">隐私说明</a> ·
  <a href="#后续计划">后续计划</a>
</p>

<br/>

<img src="focuspet/docs/preview.png" width="880" alt="余光每日时间账单预览" />

</div>

---

<a id="主要功能"></a>
## 主要功能

> 仅限装在自己电脑上自用，不要用于监控他人。默认完全离线运行，记录只存在本机硬盘。

- **离线自动记账**
  - 每隔几秒记录当前前台窗口，内置常见软件与网站分类规则（编辑器、终端、办公文档、学习网站、视频与游戏等），不接任何大模型即可离线使用。
  - 遇到浏览器或 AI 客户端这类多用途窗口，可选接入兼容 OpenAI 接口的视觉模型，只在需要时看一眼画面再归类。
- **先定目标，才作提醒**
  - 没填「今日目标」时只静默统计，从不弹窗打扰。
  - 设好目标并选定类型（工作 / 学习 / 休闲 / 生活 / 自动）后，持续偏离目标一段时间才会温和提醒；期间看网课、查资料或开启「小休」都不会被打断。
- **轻量桌面小宠**
  - 桌宠「菊鸳」支持「始终置顶」「只在桌面显示」「不显示」三档切换，支持自由踱步开关与右键快速免打扰。
- **本地网页账单与个人习惯**
  - 每晚按设定时间（默认 22:00）生成单文件 HTML 日报，周末出周报、月末出月报；点击任意时间段可查看窗口依据与截图。
  - 发现误判时，可在控制面板「纠错与习惯…」或日报行内直接修正；勾选「记住规则」「免提醒」后仅存入本机个人规则库，以后同类窗口自动按你的习惯归类。

---

<a id="界面与报表预览"></a>
## 界面与报表预览

<table>
  <tr>
    <td width="38%" align="center" valign="top">
      <img src="focuspet/docs/panel-sample.png" alt="控制面板预览" /><br/>
      <sub><b>控制面板</b>：设定今日目标、快捷预设、小休开关与报表入口</sub>
    </td>
    <td width="62%" align="center" valign="top">
      <img src="focuspet/docs/weekly-sample.png" alt="每周汇总预览" /><br/>
      <sub><b>每周汇总</b>：每日专注与消耗柱状图、分类占比与逐日明细</sub>
    </td>
  </tr>
  <tr>
    <td colspan="2" align="center">
      <img src="focuspet/docs/monthly-sample.png" width="840" alt="本月汇总预览" /><br/>
      <sub><b>本月汇总</b>：全月节奏与上月对比（旧截图清理后仍可回看历史汇总）</sub>
    </td>
  </tr>
</table>

---

<a id="快速开始"></a>
## 快速开始

运行环境：**Windows 10 / 11** + **Python 3.11+**（推荐 3.12）。

```powershell
# 1. 在仓库根目录创建虚拟环境并安装依赖
python -m venv .venv
.venv\Scripts\activate
pip install -r focuspet\requirements.txt

# 2. 用虚拟演示数据预览效果（不读取真实屏幕，不写真实库）
python -m focuspet --demo

# 3. 验证单次采集并正式启动（托盘 + 桌宠 + 控制面板）
python -m focuspet --once
python -m focuspet --panel
```

> 请在仓库根目录执行 `python -m focuspet`（先 `cd focuspet` 会找不到包）。启动后在面板填写今日目标，才会开启偏离提醒。

---

## 更多设置与命令

<details>
<summary>桌面快捷方式与开机自启</summary>

在仓库根目录执行以下 PowerShell 脚本，即可在桌面创建无黑框快捷方式：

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

- 如果仓库所在文件夹名含中文，Windows 可能把 `.ico` 图标显示为空白；将图标复制到纯英文目录再指定即可。
- 开机自启可在控制面板直接勾选，或执行：`.venv\Scripts\python.exe focuspet\scripts\autostart.py install`。

</details>

<details>
<summary>接入视觉模型（可选，不配也能离线使用）</summary>

默认不填接口时全程离线。如需让视觉模型协助判断多用途窗口，可接入任意兼容 OpenAI 接口的多模态模型（远端接口须使用 `https://`，本机回环如 Ollama 可用 `http://`）：

```powershell
setx FOCUSPET_KEY "你的API_Key"   # 存入用户环境变量，不要把 Key 写进 config.yaml
```

打开首次运行后生成的 `focuspet/config.yaml`，修改 `analyze` 段落：

```yaml
analyze:
  mode: cloud
  endpoint: "https://open.bigmodel.cn/api/paas/v4"
  model: "glm-4v-flash"
  max_tokens: 1024
```

保存后重启生效。更多选项见 [使用手册](focuspet/README.md)。

</details>

<details>
<summary>常用命令</summary>

```powershell
python -m focuspet --panel               # 打开或唤起控制面板
python -m focuspet --headless            # 无界面后台记录
python -m focuspet --report              # 生成并打开今日日报
python -m focuspet --render-all-reports  # 重新生成全部历史日报
python -m focuspet --weekly              # 生成并打开本周周报
python -m focuspet --monthly             # 生成并打开本月月报
python -m focuspet --rotate-token        # 轮换并作废所有旧日报的本机回写令牌
python -m focuspet --duration 60         # 试运行 60 秒后退出
```

完整说明见 [focuspet/README.md](focuspet/README.md)。

</details>

<details>
<summary>参与贡献</summary>

欢迎提交 Issue 或 Pull Request。调整默认分类规则可直接编辑 [rules.yaml](focuspet/config/rules.yaml)；提交代码前请在仓库根目录运行全部单元测试：

```powershell
python -m unittest discover -s tests -v
```

</details>

---

<a id="隐私说明"></a>
## 隐私说明

- **默认离线，显式配置才联网**：不填写模型接口地址时所有数据留在本地；开启云端模型时仅向已配置的 `https://` 接口发送裁剪后的截图与非敏感窗口标题，且禁止 3xx 重定向。
- **敏感窗口跳过截图与标题**：默认对密码管理器（KeePass / KeePassXC / 1Password / Bitwarden）与常见网银、支付窗口（支付宝、微信支付、各大银行网银页面等），以及标题含「密码 / 转账 / 支付 / 身份证 / 银行卡 / 网银 / 网上银行 / 手机银行」的窗口跳过截图，标题脱敏为 `<sensitive>`；无法读取进程名且标题为空的窗口同样不截图。
- **三档隐私模式**：可在「偏好设置」中切换：
  - **脱敏上云（默认）**：发图前按前台窗口裁切或裁掉任务栏，只连已配置的 `https://` 接口；
  - **全本地**：仅允许连接本机回环接口（如本机 Ollama），拦截所有外部地址且禁用系统代理；
  - **只记元数据**：绝不截图、完全不联网。
- **自动定期清理**：截图（含校准归档图与演示图）默认保留 7 天，窗口明细默认保留 30 天，到期自动删除；删图前自动断开旧日报中的图片引用。
- **个人规则严格隔离**：你记下的习惯规则只保存在本机 `focuspet/data/user_rules.yaml`（已在 `.gitignore` 排除），不随仓库上传、更新代码不被覆盖，且绝不写入任何外部模型提示词。
- **日报回写令牌可随时作废**：每份日报内嵌仅限当日的本机回写令牌；若误将日报 HTML 分享给他人，可在「偏好设置 → 数据与缓存」点击「作废旧日报令牌」或运行 `--rotate-token` 立即失效。

---

<a id="后续计划"></a>
## 后续计划

- [x] 本地窗口记录、默认规则与本机个人习惯规则管理
- [x] 今日目标声明、小休开关、温和提醒与桌面小宠
- [x] 日报、周报与月报单文件本地网页报告
- [ ] 打包为独立可执行程序，免配置 Python 环境
- [ ] 跨月趋势图表与年度汇总

---

## 鸣谢与素材许可

- 最初的想法来自 **yv-bai**，也是本项目的重要参与者。
- 本仓库**代码与文档**以 [MIT](LICENSE) 许可发布；**第三方桌宠动作素材**有独立使用限制，**不适用 MIT 许可**：
  - **桌宠动画素材**：来自 [hunmer/aboutme-pets](https://github.com/hunmer/aboutme-pets) 的 `pets/claude` 包，上游归属 [PC2005-cloud/dsh-pet](https://github.com/PC2005-cloud/dsh-pet)。已获素材作者许可用于本项目（非商用二创、公开仓库），须遵守：**禁止商用；在公开渠道使用或分发须署名上游仓库**。转换后的文件见 `focuspet/assets/pet/juyuan-pack/`，详见 [`ASSETS-LICENSE.md`](focuspet/assets/pet/juyuan-pack/ASSETS-LICENSE.md)。
  - **角色静态立绘**：`focuspet/assets/pet/juyuan/pose.png` 为本项目原创美术，随代码仓库按 MIT 发布。
