# 「余光」项目交接 Prompt

> 用法：新会话开始时整段贴给模型（或让它先读这个文件）。最后一节写这次要做什么。
> 更新于 2026-12-26（上线本地个人习惯规则隔离与双语文档改版后同步）。

---

## 0. 一句话

我在做一个**个人自用**的 Windows 桌面工具「余光」：后台常驻，每 5 秒记一次前台窗口、按需截屏，用规则＋视觉大模型判断我此刻在干什么；白天用桌宠轻提醒，晚上出一张时间轴日报，让我知道时间被什么吃掉了。

```text
仓库    https://github.com/Misaki-asahi/yuguang   （main，公开）
本地    E:\deepseek-data\workspaces\DeepSeekProjects\with席
运行    python -m focuspet
体量    62 条默认规则 + 11 个 volatile 进程 + 本地个人规则 data/user_rules.yaml
```

**不是**课程作业、不是比赛作品、不追求商业化。MVP 优先，砍冗余。

---

## 1. 文件地图

| 路径 | 是什么 | 能不能改 |
|---|---|---|
| `HANDOFF.md` | 项目交接与状态（36 万字级细节都在这里） | 每次会话结束更新 |
| `PROMPT.md` | 本文件，新会话的启动 Prompt | 大改动后同步 |
| `余光_流程_大纲_设计方案_v1.1.docx` | 40 页设计文档（当前交付物） | 只由 `build_doc.py` 生成 |
| `content/*.md` | 文档源文（改文字改这里） | 可改 |
| `build_doc.py` / `make_diagrams.py` | Markdown→docx 渲染 / 5 张示意图 | 可改 |
| `大纲.docx` | 用户原始构想（11KB） | **只读，不要动** |
| `focuspet/` | 全部代码（含 `label_server.py` 本地标注服务） | 可改 |
| `focuspet/config/rules.yaml` | 62 条默认分类规则 + 11 个 `volatile` 列表 | 只放通用规则，不写个人习惯 |
| `focuspet/data/user_rules.yaml` | 本机个人习惯与纠错规则（最高本地裁决权） | **gitignore，不上传不被 pull 覆盖** |
| `tests/` | 标准库 `unittest` 单元测试套件（隔离真实库与网络） | 改代码同步更新 |
| `focuspet/data/` | 运行时数据（db / shots / reports / logs / golden.json） | **gitignore，绝不提交** |
| `config.yaml`（仓库根） | 用户本机覆盖配置 | **gitignore，绝不提交** |
| `启动余光.bat` / `查看今日日报.bat` | 本机双击启动器 | 已 gitignore，纯 ASCII + CRLF |

代码分成六层：

```text
focuspet/
  capture/   采集：win.py 窗口探针 · shot.py 多屏先裁后去重 · store.py SQLite
  analyze/   分析：rules.py 规则 · vlm.py 视觉模型 · aggregate.py 合并 · scheduler.py 调度 · golden.py 金标评测
  judge/     判定：engine.py 判定链 · intervene.py 提醒 · learn.py 纠错学习
  report/    报表：summary.py 周月报 · render.py 日报 HTML（内置本地标注）
  ui/        界面：tray.py 托盘 · panel.py 控制面板 · pet.py 桌宠 · settings.py · fix.py 纠错
  label_server.py  本地 127.0.0.1 标注服务（供日报回写 golden.json）
  main.py    入口与 CLI；config.py 默认配置；goalkind.py 目标类型
```

---

## 2. 运行流程（数据从屏幕到日报）

```text
① 采集（5 秒一次）
   前台窗口 → 进程名 / 标题 / 父进程（psutil 缓存）
   空闲检测（静止 5 分钟 → 记 idle，不出图）
   截图：10 分钟一张 + 切窗口停住 5 秒补拍（普通 120 秒 / volatile 与 unknown 60 秒）
         按前台窗口所在物理屏抓屏并先裁剪窗口再 dHash 去重，1280 长边、q70
         黑屏跳过、默认跳过全屏（可配 shot_fullscreen）

② 分类（每批一次，默认 1 分钟 / 配模型时 15 分钟）
   规则优先：rules.yaml 命中 → 类别 + 权重（≥0.9 硬判，0.6~0.9 参考）
   只把两类段交给模型：
     a) unknown（规则认不出）
     b) volatile 列表里的进程（Gemini / WorkBuddy / Cursor / Code / Comfy…）
   图文交错发送（每张图前附 [图 N | HH:MM | 进程 | 标题] 锚点），已知段原样保留
   默认模型若把工作降级成 life/system → 保留类别只借描述（analyze.trust_vlm_volatile 可放开）

③ 合并成块
   段合并（gap 180s / min_len 60s；同类时长加权置信度，异类短碎片不拉垮宿主置信度）
   证据投票：按「时长 × 置信度」复核类别，新类别需 >1.25 倍才改
   补灰段（未采集的时间，不插值）
   挂截图：优先同窗口的图，并记录 shot_ts / shot_proc

④ 出报表（默认 22:00）
   日报：单文件 HTML，结论 + 指标 + 时间轴 + 证据 + 本地金标标注面板（直写/离线导出）
   周报（周日出）/ 月报（月末出）跟日报同一时间一起出，出完弹托盘通知
   出报表前自动跑：低置信度复核 → 规则巡检 → 目标语义匹配（附带主导窗口标题）

⑤ 判定（快慢双轨）
   快轨：每分钟用最近 30 分钟采样的纯规则滑窗判定离题（不等 15 分钟 VLM 批次）
   只在「已声明目标」时生效；判定链全否才退出（宁可漏报）
   2/3 分钟升级 L1→L2→L3，冷却 + 日上限 + 跨段独立重置，正向反馈走慢轨单独计数
```

---

## 3. 已完成

### 3.1 采集
- ctypes 窗口探针：标题 / 进程 / PID / **父进程**（父进程用于认 Steam/Epic 启动的游戏）
- 多屏按前台窗口自动定位抓屏；先裁剪前台窗口再算 dHash 去重；DRM 黑屏跳过；可选 `shot_fullscreen`
- `volatile`/`unknown` 切窗口停住补拍冷却缩至 60 秒；每张图记录「拍的是哪个窗口、什么时候拍的」
- SQLite WAL + 写失败落 jsonl + 启动回放

### 3.2 分类与金标评测
- **62 条默认规则 + 个人规则层 `data/user_rules.yaml`**（A 档，零成本），个人规则享有本地最高裁决权、自动迁移旧 `learned_*`、绝不写进任何 VLM Prompt
- **视觉模型**（B 档）：OpenAI 兼容协议，图文交错时间锚点，`match_goal` 携带主导窗口标题，支持 `trust_vlm_volatile` 开关；个人规则锁定段自动跳过 VLM 重判
- **volatile 机制**：内容不固定的应用每批交给模型看画面，并支持 `--eval-golden --with-vlm` 量化评估
- **金标体系**：`--export-golden` 分层抽样导出，`--eval-golden [--save-baseline]` 离线对比基线；日报 HTML 内置本地标注面板直写 `golden.json`

### 3.3 聚合、判定与报表
- 段合并（时长加权置信度，异类短碎片不污染宿主）+ **证据投票** + 灰段补洞 + 五项指标
- 快慢双轨：每分钟滑窗快轨触发实时提醒（修复跨段状态重置与 L3 上限冷却），慢轨出报
- 日报单文件 HTML（同日覆盖，先写 `.tmp` 再原子替换，缺失历史截图自动替换占位提示，显式调浏览器打开）
- 周报 / 月报读 `block` 表本地汇总，零 token

### 3.4 界面与运维（含阶段 4 升级）
- 托盘菜单、控制面板（快捷目标预设 / 小休开关 / 目标类型 / 今日概览 / 金标进度）、设置面板
- 纠错弹窗（「纠错与习惯…」）含「今日时间段纠错」与「我的习惯规则」双页签（支持编辑关键词、免提醒 `exempt`、启停与删除）；日报校准区同步支持「记住规则 + 免提醒」并只影响本地判断
- 桌宠：动作包 > 静态立绘 > 手画小熊，三级显示层级（top / desktop / hidden）
- 心跳文件、看门狗、开机自启、截图保留策略清理
- `--demo` 完全隔离（独立 db / 截图目录 / 报表），且**强制 rules_only 不出网**、不注入标注脚本

### 3.5 文档
- 40 页设计文档（封面 + 三部分 + 附录 A–E）
- 质量检查：427 段 / 65 表 / 5 图，零 Markdown 残留

---

## 4. 配置流程

### 4.1 环境（这台机器）

```powershell
# 跑 focuspet 只用这个解释器（纯英文路径，换中文路径会 Edge 秒退、托盘注册不上）
$py = "C:\Users\22760\AppData\Local\FocusPet\venv\Scripts\python.exe"
# 依赖：mss Pillow psutil PyYAML PySide6-Essentials
# 生成 docx 用 DSH 运行时（它才有 python-docx），两个解释器别混
```

### 4.2 视觉模型（可选，不配也能跑）

```yaml
analyze:
  mode: rules+vlm          # rules_only 则完全不出网
  endpoint: https://open.bigmodel.cn/api/paas/v4
  model: glm-4v-flash      # 免费；max_tokens 硬上限 1024
```

Key 走环境变量 `FOCUSPET_KEY`（已写入用户环境变量）；也可写进 `config.yaml`。
换别家模型改 `endpoint` / `model` / `max_tokens` 即可。

### 4.3 配置文件

- `focuspet/config.py`：默认值（提交进仓库，改结构改这里）
- `config.yaml`（仓库根，gitignore）：本机覆盖，只写要改的键
- `focuspet/config/rules.yaml`：分类规则 + volatile 列表（**最常改**）

### 4.4 常用命令

```powershell
& $py -m focuspet                    # 正式跑：托盘 + 桌宠
& $py -m focuspet --demo             # 造一天数据出日报，不碰屏幕/真实库/网络
& $py -m focuspet --report [日期] --no-open   # 生成日报
& $py -m focuspet --render-all-reports        # 刷新全部历史日报 HTML
& $py -m focuspet --export-golden 100         # 抽样导出金标草稿
& $py -m focuspet --eval-golden               # 离线评测金标（加 --with-vlm 测视觉模型）
& $py -m focuspet --import-golden <路径>      # 导入日报导出的离线标注 JSON
& $py -m focuspet --weekly / --monthly        # 周报 / 月报
& $py -m focuspet --reclassify 2026-11-28     # 用新规则重算某天（会调模型）
& $py -m focuspet --unknown 2                 # 看还有哪些窗口没被识别
& $py -m focuspet --suggest-rules 7           # 从历史未识别归纳候选规则
& $py -m focuspet --fill-unknown 2            # 手动补洞
& $py -m focuspet --review / --rule-check / --match-goal
& $py -m focuspet --duration 25               # 试跑 25 秒（常驻在跑时会变成唤起面板）
& $py -m focuspet --once                      # 采样一次
```

### 4.5 自测（改完代码必跑）

```powershell
& $py -m compileall -q focuspet tests        # 语法
& $py -m unittest discover -s tests -v        # 单元测试套件
& $py -m focuspet --demo                      # 链路：期望 19 段 / 专注 6h53 / 有效比 70%
```

---

## 5. 未解决的痛点（按严重度）

| # | 痛点 | 现状 | 影响 |
|---|---|---|---|
| 1 | **免费视觉模型在 `volatile` 上判别力弱** | 已加图文时间锚点、`--eval-golden --with-vlm` 与 `trust_vlm_volatile` 开关 | 默认免费模型对对话/创作界面常判成 `life`/`system`，待用金标对比更强模型后放开 |
| 2 | **全屏窗口默认不截图** | 已加 `shot_fullscreen` 配置开关（默认关） | 默认配置下游戏/全屏视频无画面，仅靠进程/父进程识别 |
| 3 | **短段被吞** | 已修复 `min(confidence)` 污染；`min_len 60s` 仍合并极短碎片 | 快速切换时极短段归属邻居，1.25 倍投票可救回主体 |
| 4 | **金标集仍在逐步标注中** | 已导出 100 条草稿 + 日报内置标注直写面板 | 标注积累越多，规则与模型对比越可信 |
| 5 | **模型输出偶发不稳定** | 已修：裸数组 / 中文类别 / 截断 / 时间容差 / 图文锚点 | 仍偶发校验失败降级 |
| 6 | **只支持 Windows、未打包** | 已补齐 26 个单元测试；尚未做 PyInstaller 打包 | 换机仍需配置纯英文 venv |

---

## 6. 不能推翻的四条判断

1. **元数据优先、截图兜底**——不是「每隔一段截图让 AI 猜」
2. **先有目标声明，才有摸鱼判定**——没目标只做分类，不提醒
3. **宁可漏报，不可误报**——判定链全否才退出；误报一次用户就关提醒
4. **目标外但在学习/工作，不提醒**——算进有效比，不涨深度专注

另有两条硬边界：**只做 Windows**；**专注口径不变**（`deep_work + on_task + 单段 ≥25 分钟`）。

---

## 7. 接手须知

- 推送到 GitHub **不必每次问**；只有重写历史 / 删数据 / 改 `.gitignore` 时才先说明
- **永远不要提交** `focuspet/data/`、`config.yaml`、`*.db`、两个 `.bat`
- 改代码后至少跑 `compileall` + `unittest discover -s tests -v` + `--demo`，三者都要过
- 改完记得重启常驻进程（`Stop-Process` on `data/instance.lock` 里的 PID，再 `启动余光.bat`）
- 分析类改动先在当天数据上 `--reclassify <今天>` 与 `--eval-golden` 看效果，再决定要不要推
- 中文路径下的 `.venv` 能起但会连带 Edge 秒退——只用 `%LOCALAPPDATA%\FocusPet\venv`

---

## 8. 下一步候选（按性价比）

1. **逐步补全金标并用 `--eval-golden --with-vlm` 对比更强视觉模型**（`qwen-vl-plus` / `gpt-4o-mini` / `gemini-2.5-flash`），验证效果后可开启 `analyze.trust_vlm_volatile: true`
2. **打包 exe**（PyInstaller `onedir`），换机即用
3. 跨月趋势折线、年度汇总与 GitHub Actions 自动跑 `unittest` + `--demo`

---

## 9. 这次要做的是

> 在这里写具体需求。动手前先读 `HANDOFF.md` 第 4、7 节，别把踩过的坑再踩一遍。
