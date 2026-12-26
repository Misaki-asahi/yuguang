# 余光 · 使用手册

> 一个用余光看着你的 Windows 桌面小工具：不录屏、不上传、不评判。
> 白天走神太久时轻轻提醒一下，晚上给你一份诚实的时间账单。

想先快速了解项目亮点或下载运行，可看仓库首页 [README](../README.md)。

---

## 一、安装与首次运行

需要 **Windows 10 / 11** 和 **Python 3.11+**（建议把依赖装在项目自己的虚拟环境 `.venv` 里，避免系统 Python 升级后缺包）。

```powershell
# 在仓库根目录（含 focuspet/ 这一层的目录）执行
python -m venv .venv
.venv\Scripts\activate
pip install -r focuspet\requirements.txt

# 1) 先用虚拟数据看效果（不会读取你的屏幕，也不会写入真实记录）
python -m focuspet --demo

# 2) 测试一次窗口采集，确认权限正常
python -m focuspet --once

# 3) 正式启动并打开控制面板
python -m focuspet --panel
```

> 一定要在仓库根目录运行 `python -m focuspet`（如果 `cd` 进 `focuspet/` 再跑会报找不到模块）。不激活虚拟环境时，直接调用 `.venv\Scripts\python.exe -m focuspet` 也可以。

### 找不到右下角托盘图标？

Windows 11 默认会把新程序的图标收进托盘「隐藏的图标」折叠区。有两种处理方式：

1. 直接再运行一次 `python -m focuspet --panel`，程序会自动把已经在后台运行的控制面板呼到前台，不会重复启动第二份。
2. 在 Windows 的 **设置 → 个性化 → 任务栏 → 其他系统托盘图标** 里，找到余光图标并设为常显。

---

## 二、日常怎么用

### 1. 控制面板与今日目标

通过托盘菜单或 `--panel` 可以打开控制面板，里面集中了日常全部操作：

- **设定今日目标**：写一句今天打算做的事（例如 `完成项目报告`、`看网课复习`），程序才会开启走神提醒；不填目标时，它只安静记录时间，从不打扰。
- **选择目标类型**（工作 / 学习 / 休闲 / 生活 / 自动）：
  - 比如目标是「看完机器学习第 3 讲」时选「学习」，看课程视频就不会被当成摸鱼；
  - 选「自动」会根据目标里的关键词自动识别，认不出来时默认按「工作」处理。
- **快捷预设与小休**：面板上方提供常用目标预设，点一下即可切换目标；临时想歇一会儿时点「小休」，期间会暂停一切走神提醒，到期自动恢复。
- **纠正分类与我的习惯规则**：
  - 觉得哪段时间判错了，点控制面板的「纠错与习惯…」或在日报里展开该段点选目标分类即可修正；仅当你主动勾选 **记住规则**（可选同时勾选 **免提醒**）时，才会将规则保存到本机私有文件 `focuspet/data/user_rules.yaml`。
  - 在弹窗的「我的习惯规则」页签里，可以随时查看、停用、双击修改匹配关键词（留空代表整款软件）或删除错加的规则，改完立即生效且不改变当天之前其他时段的历史记录。
  - 个人规则与仓库共用默认规则 `focuspet/config/rules.yaml` 完全分离：每位用户的规则彼此独立、绝不上传 GitHub，日后拉取新版代码也不会覆盖你的个人规则。

### 2. 桌宠怎么调

- **显示方式**：在控制面板底部的下拉框里可以选 **始终置顶 / 只在桌面显示 / 不显示**。
- **走动开关**：桌宠默认待在原地，只会在你偏离目标或专注够久时探头说话；如果想让它在桌面上慢慢散步、走到屏幕边缘自己掉头，可以直接在「偏好设置 → 提醒与桌宠」里勾选「允许桌宠在屏幕上自由踱步」即时生效（移动速度可在 `focuspet/config.yaml` 调整 `ui.pet_speed`，默认 `60` 像素/秒）。

---

## 三、日报、周报与月报

程序默认按下面节奏把每天记录整理成本地网页报表（存在 `focuspet/data/reports/`）：

| 报表 | 自动生成时间 | 文件名示例 | 手动生成命令 |
|---|---|---|---|
| 日报 | 每天 `22:00` | `2026-12-17.html` | `python -m focuspet --report` |
| 周报 | 每周日与日报同一时间 | `weekly-2026-W50.html` | `python -m focuspet --weekly` |
| 月报 | 每月最后一天与日报同一时间 | `monthly-2026-11.html` | `python -m focuspet --monthly` |

- 同一天 / 同一周 / 同一月重复生成会直接覆盖旧文件，不会攒一堆重复页面。
- 在控制面板底部可以直接调整每日出报表的时间；想改每周汇总放在周几，可调整 `focuspet/config.yaml` 里的 `report.weekly_day`（`0` 为周一 … `6` 为周日）。
- 报表默认调用系统里的 Edge / Chrome / Firefox 打开；如果想固定用某一个浏览器，可在 `focuspet/config.yaml` 里填写 `report.browser` 的可执行文件路径。
- 日报里若发现某段记录没有截图或截图来自切换前的窗口，页面上会直接给出提示文字，不会显示空白裂图。

---

## 四、接入视觉模型（可选，不配也能用）

默认不填接口时，程序只靠内置的几十条常见软件规则在本地离线运行，零花费也不联网。

如果你希望在遇到浏览器网页、AI 客户端这类「同一个窗口里既可能干活也可能摸鱼」的场景时，让视觉模型看一眼画面辅助分类，可以接入任意兼容 OpenAI 接口的多模态模型（或本地 Ollama）：

```powershell
# 1) 把 API Key 写进用户环境变量（不要直接把 Key 写进配置文件）
setx FOCUSPET_KEY "你的API_Key"
```

2) 修改首次运行后生成的 `focuspet/config.yaml`：

```yaml
analyze:
  mode: cloud
  endpoint: "https://open.bigmodel.cn/api/paas/v4"   # 兼容 OpenAI 协议的接口地址；本地 Ollama 填 http://localhost:11434/v1
  model: "glm-4v-flash"
  max_tokens: 1024
  daily_budget_cny: 2.0                              # 超出每日预算后自动切回纯本地规则
```

改完后重启程序即可。不配或断网时会自动回退到本地规则，不影响正常记录。

---

## 五、数据保留与隐私设置

在托盘菜单或控制面板打开 **偏好设置 → 数据与缓存**，可以查看和调整以下选项：

| 设置项 | 默认值 | 说明 |
|---|---|---|
| 截图保留天数 | 7 天 | 到期自动删除 `focuspet/data/shots/` 与校准归档图 `golden_shots/` 中的过期截图；清理后历史周报/月报统计不受影响 |
| 窗口明细保留 | 30 天 | 定期清理更早的逐秒记录，汇总后的时间段与网页报表永久保留 |
| 自动清理 | 开启 | 每次启动和每晚出完日报后自动执行一次 |
| 隐私档位 | 脱敏上云 | 可选 **全本地（仅连本机 Ollama）** / **脱敏上云（发图前裁掉任务栏，默认）** / **只记元数据（绝不截图、完全不联网）** |

- **个人习惯不上云**：通过「记住规则」保存的个人习惯与分类偏好只在本机参与匹配和免打扰判断，绝不会写进发往任何外部接口的提示词里。
- 密码管理器、网银等敏感软件默认跳过截图，且连窗口标题都不记录。
- 窗口标题命中「密码 / 转账 / 支付 / 身份证 / 银行卡」时会自动脱敏。
- 如果在公共或共用电脑上使用，建议给 `focuspet/data/` 所在磁盘开启系统加密（如 BitLocker）。

---

## 六、常用命令与开机自启

```powershell
python -m focuspet --panel                 # 打开或呼出控制面板
python -m focuspet --headless              # 无界面纯后台运行
python -m focuspet --report 2026-12-01     # 生成并打开指定日期的日报
python -m focuspet --report --no-open      # 只生成日报文件，不自动打开浏览器
python -m focuspet --render-all-reports    # 按最新模板重新生成全部历史日报
python -m focuspet --reclassify            # 按当前规则重算今天的时间段分类
python -m focuspet --duration 60           # 试运行 60 秒后退出
```

### 开机自启

除了在控制面板底部直接勾选「开机自启」，也可以用命令行安装或卸载（会在当前用户的「启动」文件夹建立快捷方式，不修改系统注册表）：

```powershell
.venv\Scripts\python.exe focuspet\scripts\autostart.py install
.venv\Scripts\python.exe focuspet\scripts\autostart.py uninstall
```

---

## 七、已知限制

1. **仅支持 Windows**：窗口采集依赖 Windows 桌面环境，暂不支持 macOS 或手机端。
2. **全屏窗口默认跳过截图**：为避免游戏或版权视频全屏独占时截出黑屏，默认跳过全屏截屏（如需开启，可在「偏好设置 → 隐私与分析」直接勾选「全屏窗口也截图」即时生效）。
3. **默认只截当前所在屏幕**：多显示器环境下会自动定位前台活动窗口所在的屏幕进行记录。

---

<details>
<summary>参与贡献（开发者参考）</summary>

如果想自己增删软件分类规则，可直接修改 `focuspet/config/rules.yaml`。改动代码后，请在仓库根目录运行单元测试确认全部通过再提交 PR：

```powershell
python -m unittest discover -s tests -v
```

</details>

---

## 素材来源与许可

> 本仓库的**代码**以 MIT 许可发布（见根目录 `LICENSE`）；但**桌宠动作素材**来自第三方，有独立的使用限制，**不适用 MIT 许可**。

- **桌宠动画素材**：来自 [hunmer/aboutme-pets](https://github.com/hunmer/aboutme-pets) 的 `pets/claude` 包，上游归属 [PC2005-cloud/dsh-pet](https://github.com/PC2005-cloud/dsh-pet)。已获素材作者许可用于本项目（非商用二创、公开仓库），要求：**禁止商用；在公开渠道使用/分发须署名上游仓库**。转换后的文件见 `focuspet/assets/pet/juyuan-pack/`，具体许可见该目录下的 `ASSETS-LICENSE.md`。
- **角色静态立绘**：`focuspet/assets/pet/juyuan/pose.png` 为本项目原创美术，随仓库以 MIT 发布。
