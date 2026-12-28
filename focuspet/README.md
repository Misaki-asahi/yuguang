# 余光 · 使用手册

> 一个跑在 Windows 桌面的个人时间记录工具：默认全程本地、不录屏、不主动上传。
> 白天偏离目标太久时轻轻提醒，晚上生成一份带时间轴和证据的本地网页账单。

想先看界面预览或快速安装，见仓库首页 [README](../README.md)。

---

## 一、安装与首次运行

需要 **Windows 10 / 11** 和 **Python 3.11+**（建议把依赖装在独立的虚拟环境 `.venv` 里）。

```powershell
# 在仓库根目录（含 focuspet/ 的目录）执行
python -m venv .venv
.venv\Scripts\activate
pip install -r focuspet\requirements.txt

# 1) 用虚拟演示数据先看效果（不读取真实屏幕，不写真实库）
python -m focuspet --demo

# 2) 验证一次窗口采集
python -m focuspet --once

# 3) 正式启动并打开控制面板
python -m focuspet --panel
```

> 务必在仓库根目录运行 `python -m focuspet`（先 `cd focuspet` 会提示找不到模块）。

### 找不到右下角托盘图标？

Windows 11 默认会把新程序的图标收进托盘「隐藏的图标」折叠区：

1. 再运行一次 `python -m focuspet --panel`，程序会自动呼出已在后台运行的控制面板，不会重复启动第二份。
2. 在 Windows **设置 → 个性化 → 任务栏 → 其他系统托盘图标** 里把余光图标设为常显。

---

## 二、日常使用

### 1. 控制面板与今日目标

通过托盘菜单或 `--panel` 打开控制面板：

- **设定今日目标**：写一句今天打算做的事（如 `完成项目报告`、`看网课复习`），程序才会开启偏离提醒；不填目标时只静默记账，从不打扰。
- **目标类型**（工作 / 学习 / 休闲 / 生活 / 自动）：
  - 目标为看课复习时选「学习」，看视频课程不会被当成摸鱼；
  - 选「自动」按目标关键词识别，认不出来时默认按「工作」处理。
- **快捷预设与小休**：点击目标区下方的快捷预设一键切换；临时想休息时点「小休」，期间暂停所有走神提醒，到期自动恢复。
- **纠错与我的习惯规则**：
  - 觉得某段归类不准，可在控制面板「纠错与习惯…」或日报展开行中修正；仅主动勾选 **记住规则**（可选同时勾选 **免提醒**）时，才会写入本机私有文件 `focuspet/data/user_rules.yaml`。
  - 在「我的习惯规则」页签中可随时启用/停用、双击编辑匹配关键词（留空匹配整款软件）或删除规则，修改即时生效，不会改动当天其他已生成时段。
  - 个人规则与仓库共享默认规则 `focuspet/config/rules.yaml` 完全分离，更新代码不会覆盖，也绝不上传。

### 2. 桌宠设置

- **显示方式**：在控制面板底部切换 **始终置顶 / 只在桌面显示 / 不显示**。
- **自由踱步**：默认待在原地；如需让它在桌面走动，在「偏好设置 → 提醒与桌宠」勾选「允许桌宠在屏幕上自由踱步」即时生效（速度可在 `focuspet/config.yaml` 调整 `ui.pet_speed`，默认 `60` 像素/秒）。

---

## 三、日报、周报与月报

网页报表保存在 `focuspet/data/reports/`：

| 报表 | 自动生成时间 | 文件名示例 | 手动命令 |
|---|---|---|---|
| 日报 | 每天 `22:00` | `2026-12-17.html` | `python -m focuspet --report` |
| 周报 | 每周日与日报同时间 | `weekly-2026-W50.html` | `python -m focuspet --weekly` |
| 月报 | 每月最后一天与日报同时间 | `monthly-2026-11.html` | `python -m focuspet --monthly` |

- 同日 / 同周 / 同月重复生成会直接覆盖旧文件。
- 每日出报时间可在控制面板底部直接调整；周报生成日可在 `focuspet/config.yaml` 修改 `report.weekly_day`（`0` 为周一 … `6` 为周日）。
- 默认依次调用系统 Edge / Chrome / Firefox 打开；可在 `focuspet/config.yaml` 的 `report.browser` 指定浏览器路径。

---

## 四、接入视觉模型（可选）

不填接口时全程离线，零花费。若想在浏览器或 AI 客户端等多用途窗口中借助视觉模型看画面辅助判断，可接入兼容 OpenAI 接口的多模态模型（远端接口强制使用 `https://`，本机回环如 Ollama 可用 `http://`）：

```powershell
# 1) 将 API Key 写入用户环境变量（不要直接写入 config.yaml）
setx FOCUSPET_KEY "你的API_Key"
```

2) 修改首次运行后生成的 `focuspet/config.yaml`：

```yaml
analyze:
  mode: cloud
  endpoint: "https://open.bigmodel.cn/api/paas/v4"   # 远端须用 https://；本机 Ollama 可填 http://localhost:11434/v1
  model: "glm-4v-flash"
  max_tokens: 1024
  daily_budget_cny: 2.0                              # 超出每日预算后自动切回本地规则
```

保存后重启生效。未配置或断网时自动退回本地规则，不影响正常记录。

---

## 五、数据保留与隐私设置

在托盘菜单或控制面板打开 **偏好设置 → 数据与缓存**：

| 设置项 | 默认值 | 说明 |
|---|---|---|
| 截图保留天数 | 7 天 | 到期自动清理 `focuspet/data/shots/`、校准归档图 `golden_shots/` 与演示图 `shots-demo/`；历史周报/月报统计不受影响 |
| 窗口明细保留 | 30 天 | 定期清理过期逐秒采样与辅助记录，汇总后的时间段与网页报表长期保留 |
| 自动清理 | 开启 | 每次启动和每晚出完日报后自动执行 |
| 隐私档位 | 脱敏上云 | 可选 **全本地（仅连本机回环接口，如 Ollama）** / **脱敏上云（发图前裁掉任务栏，默认）** / **只记元数据（绝不截图、完全不联网）** |

- **个人习惯不上云**：通过「记住规则」保存的个人偏好只在本地生效，绝不写入任何发往外部接口的提示词。
- **敏感窗口跳过截图与标题**：密码管理器（KeePass / KeePassXC / 1Password / Bitwarden）、常见网银与支付窗口（支付宝、微信支付、各大银行网银页面等），以及标题含「密码 / 转账 / 支付 / 身份证 / 银行卡 / 网银 / 网上银行 / 手机银行」的窗口均默认不截图且标题脱敏为 `<sensitive>`；无法读取进程名且标题为空的窗口同样不截图。
- **旧日报回写令牌作废**：如果误将本地日报 HTML 发给他人，可在「偏好设置 → 数据与缓存」点击 **作废旧日报令牌**，或退出后台后执行 `python -m focuspet --rotate-token` 立即失效所有旧令牌。
- 在共用电脑上使用时，建议对 `focuspet/data/` 所在磁盘启用系统加密（如 BitLocker）。

---

## 六、常用命令与开机自启

```powershell
python -m focuspet --panel                 # 打开或呼出控制面板
python -m focuspet --headless              # 无界面后台运行
python -m focuspet --report 2026-12-01     # 生成并打开指定日期日报
python -m focuspet --report --no-open      # 只生成日报，不自动打开浏览器
python -m focuspet --render-all-reports    # 按最新模板重新生成全部历史日报
python -m focuspet --reclassify            # 按当前规则重算今天的时间段分类
python -m focuspet --rotate-token          # 轮换并作废旧日报回写令牌
python -m focuspet --duration 60           # 试运行 60 秒后退出
```

### 开机自启

除了在控制面板直接勾选「开机自启」，也可用命令行安装或卸载（在当前用户「启动」文件夹建快捷方式，不改注册表）：

```powershell
.venv\Scripts\python.exe focuspet\scripts\autostart.py install
.venv\Scripts\python.exe focuspet\scripts\autostart.py uninstall
```

---

## 七、已知限制

1. **仅支持 Windows**：窗口采集依赖 Windows 桌面 API，暂不支持 macOS 或手机端。
2. **全屏窗口默认跳过截图**：为避免游戏或版权视频全屏独占时截出黑屏，默认跳过全屏截屏（如需开启，可在「偏好设置 → 隐私与分析」勾选「全屏窗口也截图」即时生效）。
3. **多显示器按前台窗口定位**：默认只截取当前前台活动窗口所在的屏幕。

---

<details>
<summary>参与贡献</summary>

调整默认分类规则可直接编辑 `focuspet/config/rules.yaml`。改动代码后请在仓库根目录运行全部单元测试：

```powershell
python -m unittest discover -s tests -v
```

</details>

---

## 素材来源与许可

> 本仓库的**代码**以 MIT 许可发布（见根目录 `LICENSE`）；**桌宠动作素材**来自第三方，有独立使用限制，**不适用 MIT 许可**。

- **桌宠动画素材**：来自 [hunmer/aboutme-pets](https://github.com/hunmer/aboutme-pets) 的 `pets/claude` 包，上游归属 [PC2005-cloud/dsh-pet](https://github.com/PC2005-cloud/dsh-pet)。已获素材作者许可用于本项目（非商用二创、公开仓库），须遵守：**禁止商用；在公开渠道使用或分发须署名上游仓库**。转换后的文件见 `focuspet/assets/pet/juyuan-pack/`，详见该目录下的 `ASSETS-LICENSE.md`。
- **角色静态立绘**：`focuspet/assets/pet/juyuan/pose.png` 为本项目原创美术，随仓库以 MIT 发布。
