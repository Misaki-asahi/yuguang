<div align="center">

<img src="focuspet/assets/pet/juyuan/pose.png" width="96" alt="余光桌宠 菊鸳" />

<h1>余光 · FocusPet</h1>

<p>一个用余光看着你的 Windows 桌面小工具：不录屏、不上传、不评判。<br/>
白天走神太久时轻轻提醒一下，晚上给你一份诚实的时间账单。</p>

<p>
  <img src="https://img.shields.io/badge/Platform-Windows%2010%2F11-0f172a?style=flat-square&logo=windows" alt="Windows 10/11" />
  <img src="https://img.shields.io/badge/Python-3.11%2B-1e40af?style=flat-square&logo=python&logoColor=white" alt="Python 3.11+" />
  <img src="https://img.shields.io/badge/Run-100%25%20Local-15803d?style=flat-square" alt="Local" />
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-475569?style=flat-square" alt="MIT License" /></a>
</p>

<p>
  <strong>简体中文</strong> | <a href="README_EN.md">English</a>
  &nbsp;&nbsp;·&nbsp;&nbsp;
  <a href="#和其他工具的区别">和其他工具的区别</a> ·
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

<a id="和其他工具的区别"></a>
## 和其他工具的区别

用电脑工作和学习时，很多人都会遇到类似的感觉：「我知道今天没干什么正事，但说不清具体是哪几个小时、被什么事切碎了。」

| 对比项 | 传统窗口时长统计 | 番茄钟 / 手动打卡 | **余光 · FocusPet** |
| :--- | :--- | :--- | :--- |
| **分清同一个软件在干嘛** | 只按进程名记时长，分不清在编辑器或 AI 工具里干活还是闲聊 | 靠自己手动切换标签 | **内置几十条常见软件规则，多用途窗口可选接视觉模型看一眼画面** |
| **打断工作节奏吗** | 不提醒，或固定弹窗 | 到点就强制提醒休息 | **不用手动计时；先定好今日目标，持续偏离一段时间才轻声提醒** |
| **看网课会不会被当摸鱼** | 常常把视频网站一刀切算娱乐 | 需要手动归类 | **支持工作、学习、休闲、生活四类目标；看课程或查资料不会误判** |
| **晚上复盘看什么** | 几个进程百分比饼图 | 几行打卡文字 | **带时间轴和截图证据的本地网页账单，可按周、按月汇总** |
| **数据存在哪** | 不少商业软件需要同步云端 | 多数要求登录账号 | **全存在自己硬盘里，敏感软件连窗口标题都不会记录** |

> **只适合装在自己电脑上自用。**
> 它不是员工监控，也不是家长管控软件，请不要装到别人的电脑上。默认全程不联网、不做连续录屏，所有记录都留在本地。

---

<a id="主要功能"></a>
## 主要功能

- **自动记账，不联网也能用**
  - 每隔几秒记录当前前台窗口，内置几十条常见软件分类规则，覆盖代码编辑器、终端、文档、常用网站和游戏。不接任何大模型也能离线正常分类。
  - 遇到浏览器网页或 AI 客户端这类同一个窗口可能干不同事的程序，可选接入视觉模型，只在需要时看一眼画面再归类。
- **先定目标，才算跑偏**
  - 没设定「今日目标」时只记账不提醒；设好目标后（支持面板一键选常用预设），才会关注你有没有跑偏。
  - 持续偏离目标一段时间才会提醒；如果你正在看课程、查其他资料，或者打开了面板里的「小休」开关，都不会打扰你。
- **桌面小宠轻提醒**
  - 桌宠「菊鸳」支持「始终置顶」「只在桌面显示」「不显示」三档切换。走神久了会探头说一句，连续专注够久时也会夸一句。
- **晚上出账单，随时可回看和纠错**
  - 每天 22:00（时间可在面板里改）生成当天的网页版时间账单，每周日出周报，月末出月报。
  - 展开任一时间段就能看窗口统计和对应截图（点击可放大）；哪一段判错了，可以在控制面板「纠错与习惯…」或日报里直接修正，勾选「记住规则」「免提醒」后只存进本机个人规则库，以后新采集到的同类窗口自动按你的习惯走。

---

<a id="界面与报表预览"></a>
## 界面与报表预览

<table>
  <tr>
    <td width="38%" align="center" valign="top">
      <img src="focuspet/docs/panel-sample.png" alt="控制面板预览" /><br/>
      <sub><b>控制面板</b>：改今日目标、一键预设、小休开关、看今日汇总与打开报表</sub>
    </td>
    <td width="62%" align="center" valign="top">
      <img src="focuspet/docs/weekly-sample.png" alt="每周汇总预览" /><br/>
      <sub><b>每周汇总</b>：每日专注与消耗柱状图、各类别耗时、逐日明细与下周建议</sub>
    </td>
  </tr>
  <tr>
    <td colspan="2" align="center">
      <img src="focuspet/docs/monthly-sample.png" width="840" alt="本月汇总预览" /><br/>
      <sub><b>本月汇总</b>：全月节奏与上月对比（汇总只读取时间段数据，旧截图清理后也不影响回看）</sub>
    </td>
  </tr>
</table>

---

<a id="快速开始"></a>
## 快速开始

环境要求：**Windows 10 / 11** + **Python 3.11+**（推荐 3.12）。

```powershell
# 1. 在仓库根目录（包含 focuspet/ 文件夹的位置）安装依赖
python -m venv .venv
.venv\Scripts\activate
pip install -r focuspet\requirements.txt

# 2. 先看效果：用虚拟演示数据生成一份示例日报（不会动你的真实屏幕和记录）
python -m focuspet --demo

# 3. 测试一次采集并正式启动（托盘 + 桌宠 + 控制面板）
python -m focuspet --once
python -m focuspet --panel
```

> **两条小提示：**
> 1. 务必在仓库根目录运行 `python -m focuspet`（先 `cd focuspet` 会提示找不到模块）。
> 2. 跑起来之后，在面板里写一句今天要做的事（例如 `写论文第3章`、`看网课复习`），才会开启偏离提醒。

---

## 更多设置与说明

<details>
<summary>做成桌面快捷方式与开机自启（不用每次开命令行）</summary>

在仓库根目录运行下面几行 PowerShell，即可在桌面生成无黑框快捷方式：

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

- 如果仓库所在文件夹名带中文，Windows 可能会把 `.ico` 图标显示成空白；把图标复制到纯英文目录再指过去即可，不影响程序运行。
- 需要开机自启可在控制面板里直接勾选，也可以运行：`.venv\Scripts\python.exe focuspet\scripts\autostart.py install`。

</details>

<details>
<summary>接入视觉模型（可选，不配也能用）</summary>

不填任何接口时全程纯本地运行。如果想让视觉模型帮忙识别规则认不出的网页或应用画面，可以接入任何兼容 OpenAI 接口的多模态模型（下方以免费的智谱 GLM-4V-Flash 为例）：

```powershell
setx FOCUSPET_KEY "你的API_Key"   # 写进用户环境变量，不要把 Key 直接写进配置文件
```

然后打开首次运行后生成的 `focuspet/config.yaml`，修改 `analyze` 小节：

```yaml
analyze:
  mode: cloud
  endpoint: "https://open.bigmodel.cn/api/paas/v4"
  model: "glm-4v-flash"
  max_tokens: 1024               # GLM-4V 系列上限为 1024
```

保存后重启程序生效。详见 [使用手册](focuspet/README.md)。

</details>

<details>
<summary>常用命令</summary>

```powershell
python -m focuspet --panel               # 打开或唤起控制面板
python -m focuspet --headless            # 只在后台记录，不显示桌面小宠
python -m focuspet --report              # 生成并打开今日日报
python -m focuspet --render-all-reports  # 重新生成全部历史日报
python -m focuspet --weekly              # 生成并打开本周周报
python -m focuspet --monthly             # 生成并打开本月月报
python -m focuspet --duration 60         # 运行 60 秒自检后退出
```

更多设置项与使用细节可查看 [focuspet/README.md](focuspet/README.md)。

</details>

<details>
<summary>参与贡献（开发者参考）</summary>

欢迎提交 Issue 或 Pull Request。如果你想自己改动规则，可以直接编辑 [rules.yaml](focuspet/config/rules.yaml)；改动代码后请先在仓库根目录跑一遍本地测试，确认全部通过再提交：

```powershell
python -m unittest discover -s tests -v
```

完整的设计背景资料见 [余光_流程_大纲_设计方案_v1.1.docx](余光_流程_大纲_设计方案_v1.1.docx)（源文件在 `content/`）。

</details>

---

<a id="隐私说明"></a>
## 隐私说明

- **默认不联网**：只有当你在配置里主动填写了模型接口地址时，才会向外发送画面；否则所有数据全程只待在本机。
- **截图定期清理**：截屏只保存在本机 `focuspet/data/shots/`（含校准归档图 `golden_shots/`），默认保留 7 天后自动删除；撤销/清除校准时自动删去无引用归档图。
- **敏感窗口跳过**：密码管理器、网银等窗口不截图也不记标题；标题里带「密码 / 转账 / 支付 / 身份证 / 银行卡」会自动隐藏为 `<sensitive>`。
- **三档隐私模式**：可在设置里选择「全本地（仅连接本机 Ollama）」「脱敏上云（发图前裁掉任务栏，默认）」「只记元数据（绝不截图、完全不联网）」。
- **个人规则独立隔离**：你自己通过纠错记下的习惯规则只存在本机 `focuspet/data/user_rules.yaml` 中（已在 `.gitignore` 忽略），**每位使用者彼此独立、绝不会上传到 GitHub，拉取最新版代码也不会覆盖你自己的规则**，并且严格只在本机参与判断、绝不发往任何外部接口。
- **不含个人数据**：仓库 `.gitignore` 已排除数据库、配置文件、个人规则、截图与报表目录。

---

<a id="后续计划"></a>
## 后续计划

- [x] 日常窗口记录、默认规则与本地个人习惯规则（支持免提醒豁免及界面管理）
- [x] 今日目标声明、小休开关、温和提醒与桌面小宠
- [x] 每日时间账单、每周汇总与每月汇总本地网页报告
- [ ] 打包为独立安装包，不用自己配 Python 环境即可直接运行
- [ ] 跨月时间趋势图表与年度总结

---

## 鸣谢与素材许可

- 最初的想法来自 **yv-bai**，也是本项目的重要参与者。
- 本仓库**代码与文档**以 [MIT](LICENSE) 许可发布；**第三方桌宠动作素材**有独立的使用限制，**不适用 MIT 许可**：
  - **桌宠动画素材**：来自 [hunmer/aboutme-pets](https://github.com/hunmer/aboutme-pets) 的 `pets/claude` 包，上游归属 [PC2005-cloud/dsh-pet](https://github.com/PC2005-cloud/dsh-pet)。已获素材作者许可用于本项目（非商用二创、公开仓库），须遵守：**禁止商用；在公开渠道使用或分发须署名上游仓库**。转换后的文件见 `focuspet/assets/pet/juyuan-pack/`，具体说明见 [`ASSETS-LICENSE.md`](focuspet/assets/pet/juyuan-pack/ASSETS-LICENSE.md)。
  - **角色静态立绘**：`focuspet/assets/pet/juyuan/pose.png` 为本项目原创美术，随代码仓库按 MIT 发布。
