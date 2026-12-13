# 内容开发会话：接管指南（从这里开始）

> 面向**新接手某个角色内容开发任务的会话**。读完这份就能开工，不用先翻 git 历史。
> 协作规则的细节在 [`agent-workflow.md`](agent-workflow.md)；这份只讲「地图 + 命令 + 顺序」。

---

## 0. 30 秒版

1. 你负责的是 **`<角色>/` 这个独立仓库**；`docs/` 和 `tools/` 属于**框架仓库**，对你是只读。
2. **设计表（`design/*.md`）是唯一事实来源**：先改表，再改代码，再校验，最后推进状态标记。
3. 一条链：`cardspec` 校验 → 写代码 → `design_check` → `tag_implemented` → `apply.ps1` → 提交
   → （发版时）`package.ps1` → `release_check.py`。
4. **机器读一律 `--json`**，别 grep 中文输出。产物**一律由脚本写**，不手工 `Copy-Item`。
5. 工具有问题**不要改 `tools/`**，写到 `.tmp/toolchain-gaps-<角色>.md`。

## 1. 工作区地图

```
D:\STS2\                        框架仓库（docs/ + tools/），工具会话维护
├─ docs\                        ★ 你要读的通用文档
├─ tools\                       共享工具（只读）
├─ <角色>\                       ★ 你负责的仓库，例如 saria\ / talulah\
│  ├─ mods-src\<角色>\
│  │  ├─ design\                ★ 设计表（唯一事实来源）
│  │  ├─ src\                   C# 源码（Cards / Powers / Relics / Characters / Patches / Pools）
│  │  ├─ assets\                PCK 输入：localization\ + spine\
│  │  ├─ build\                 构建产物（不入库）：<角色>.pck + .inputs.json
│  │  └─ mod_manifest.json      版本号 / has_pck / 依赖
│  ├─ resources\                美术与音频源（不入库，仅派生图例外）
│  └─ docs\                     该角色专属文档（补丁清单、发版流程…）
├─ dist\                        构建产物：dist\<角色>\、dist\<角色>-<ver>.zip、dist\workshop\<角色>\
├─ reference-vanilla\           游戏原版参考素材（只读）
└─ .tmp\                        临时交接区（不入库）；工具反馈写这里
```

**谁改哪里**

| 位置 | 你能改吗 |
|---|---|
`<角色>/` 全部 | ✅ 这是你的仓库 |
`docs/`、`tools/`、`README.md` | ❌ 框架仓库；要改先报给工具会话 |
其它 `<角色>/` | ❌ 别的会话负责 |
`dist/` | ✅ 但只通过 `package.ps1` / `deploy.ps1` 间接写 |

## 2. 第一小时该读的四份

| 文档 | 什么时候读 |
|---|---|
[`agent-workflow.md`](agent-workflow.md) | **必读**。触发式工作、状态标记、提交与版本规则、不推送不上传、收尾汇报格式 |
[`card-spec-format.md`](card-spec-format.md) / [`relic-spec-format.md`](relic-spec-format.md) | 要写/改卡牌或遗物设计表时 |
[`pitfalls.md`](pitfalls.md) | 遇到「补丁不生效 / 贴图加载不了 / 输出乱码 / 脚本语法错」时先查这里 |
[`tool-json.md`](tool-json.md) | 需要脚本化读工具输出时（`--json` 字段与 `issue.code` 全表） |

角色仓库自己的 `README.md`、`docs/`（补丁清单、改数值流程、发版流程）也在必读范围。

## 3. 先把工作目录和解释器定下来

下面所有命令里的 `tools/...` 都是**相对工作区根** `D:\STS2`。如果你的 cwd 在角色仓库里，
要么先 `cd D:\STS2`，要么把前缀换成 `D:\STS2\tools\...`。

```powershell
cd D:\STS2
$env:PYTHONUTF8='1'                                  # 不设的话中文输出可能乱码
$exe = 'D:\STS2\.python312\python.exe'                # 以你仓库 README 里写的为准
& $exe tools\_selftest.py                            # 可选：确认工具链本身是好的（应全绿）
```

## 4. 设计表：唯一事实来源

| 表 | 内容 |
|---|---|
`design/cards.md` | 卡牌（名称/稀有度/费用/基础/升级/词条/备注） |
`design/powers.md` | 自定义状态（buff/debuff），一个机制一个 power |
`design/mechanics.md` | 跨卡机制 / 关键字 |
`design/relics.md` | 遗物 |
`design/card-ids.md`、`design/power-ids.md` | **自动生成**，别手改（跑 `card_ids.py` / `power_ids.py`） |

**状态标记**写在条目的 `备注` 里，决定你要做什么：

| 标记 | 你的动作 |
|---|---|
`待实装` | 写实现 |
`待修改` | 按备注改 |
`待删除` | 删代码 + 删表里这一条 |
`已实装` | **不看**。表里数值与代码不一致也不用管（用户自己会调），但**文案不一致要提示** |

推进标记：`tag_implemented.py`（`待实装`/`待修改` → `已实装`）、`tag_status.py`（给代码里已有的补标记）、
`prune.py`（删除 `待删除`、`--retag` 比对实现翻标记）。

## 5. 一条命令链（按阶段）

> 所有工具都接受 `-c <角色>`。下面用 `saria` 举例，`python` 指上一节定下的 `$exe`；
> 建议先 `$env:PYTHONUTF8='1'`。

### 5.1 开工前：看有什么待办

```powershell
python tools/cardspec.py -c saria --pending     # 所有未标 已实装 的条目 + 完整规格
python tools/cardspec.py -c saria --changed     # 自上次提交以来设计表改了哪些条目
```

### 5.2 改完设计表：结构校验

```powershell
python tools/cardspec.py -c saria
```
必须看到 `校验通过 ✅`。它检查：必填字段、稀有度、费用、词条、卡池配比、状态引用、
`<br>` 与代码 `\n` 的数量、描述里的 `{Var}` 是否声明过、文本与代码是否同形、句号、
硬编码「N层/N张/N点/N次」是否在表里存在、power 是否真被代码引用。

### 5.3 写代码 → 一致性检查

```powershell
python tools/design_check.py -c saria           # 表↔代码 文本形状、孤儿条目
python tools/design_check.py -c saria --verbose # 打印差异双方原文
```

### 5.4 标记完成

```powershell
python tools/tag_implemented.py -c saria --dry-run   # 先看会改哪几条
python tools/tag_implemented.py -c saria
```

### 5.5 编译 + 部署（一条命令）

```powershell
powershell -ExecutionPolicy Bypass -File tools/apply.ps1 -Character saria
```

它依次做五件事：**素材预检（源→派生，有漂移直接中止）→ 编译 → 按内容哈希重建 PCK →（关掉游戏进程）→ 部署**
（`dll` / `mod_manifest.json` / `pck` + 用 `assets_sync --deploy` 同步 `images/` `spine/` `audio/`）。

- 默认会**关闭正在运行的游戏**（dll 被占用）；不想关用 `-NoKill`（但部署会失败，只用来确认编译）；
- 编译完想顺手开游戏：`-Launch`（这条只在用户明确要求时用）；
- 只想部署、不想编译：`powershell -File tools/deploy.ps1 -Character saria`；
- 部署是**按 SHA256 增量**的，会逐条打印「更新 / 未变」。

### 5.6 发版（只在用户要求时）

```powershell
powershell -ExecutionPolicy Bypass -File tools/package.ps1 -Character saria
python tools/release_check.py -c saria --expect v0.12.3
```

`package.ps1`：素材门禁（`assets_sync --source-only`，有漂移直接中止）→ 编译 → 重建/校验 PCK
→ 组 staging → 出 zip → 校验 zip 内 PCK 哈希。
`release_check.py`：版本号 / tag / 工作区 / zip / PCK / 待办 一次性核对，硬性项不过就别发。

**推送、打 Release、传创意工坊一律等用户点名**（见 `agent-workflow.md` §10、§14）。
用户点名推送时**只走脚本**，不要手工 `git push`：

```powershell
powershell -ExecutionPolicy Bypass -File tools/push.ps1 -Character saria
```

它从 `.local/repo.json` 读一次性令牌、推成功后把令牌置 null
（细节见 [`agent-workflow.md`](agent-workflow.md) §12.5）。

## 6. 维护工具速查（低频，但会用）

| 工具 | 用途 | 常用开关 |
|---|---|---|
`normalize_text.py` | 去中文空格、补句号（表与 C# 同步） | `--dry-run` |
`fix_sentence_breaks.py` | 非末句补 `<br>`，并同步代码 `\n` | `--dry-run` / `--apply` |
`sort_cards.py` | 稀有度小节内按 攻击→技能→能力 重排 | `--dry-run` / `--check` |
`sort_powers.py` | 按 `cards.md` 顺序重排 `powers.md` | `--dry-run` |
`gold_tags.py` | 给有悬停详情的词条加 `[gold]` | `--dry-run` |
`hover_tips.py` | 给卡面提到的状态补 `ExtraHoverTips` | `--dry-run` |
`card_ids.py` / `power_ids.py` | 刷新 `design/card-ids.md` / `power-ids.md` | `--dry-run` |
`card_stats.py` | 刷新 `cards.md` 顶部配比表（过期会被 `cardspec` 报 `CARD_STATS_STALE`） | `--check` / `--print` |
`fill_templates.py` | 按配额补空样板 | `--dry-run` |
`import_writing.py` | 把 `design/character-writing.md` 转成本地化 JSON | `--dry-run` |
`prune.py` | 删 `待删除` 条目；`--retag` 只给未标记条目补 `已实装`（**不覆盖** `待实装/待修改`），`--force` 才覆盖 | `--dry-run` / `--retag` / `--retag --force` / `--clean-notes` |
`assets_sync.py` | `resources/` ↔ 派生 ↔ 游戏目录 三层漂移 | `--apply` / `--deploy` / `--prune` / `--source-only` |
`build_pck.py` | 从 `assets/` 重建 `<角色>.pck` | `--check` / `--force` |
`preflight.py` | **收尾自检**：换行 / 悬停 / 高亮 / 配比 / 排序 五项呈现检查（只读，默认不阻断） | `--strict` |
`sync_workshop.py` | 由 `steam/<lang>/` 生成 `workshop.json`；`--content` 把 `dist/<角色>/` 同步进工坊 `content/`（上传前必须做） | `--lang` / `--content` |

## 7. `--json`：脚本化读输出

```powershell
python tools/cardspec.py -c saria --json=issues           # 首选：只要问题清单
python tools/cardspec.py -c saria --json=issues --only-errors
python tools/cardspec.py -c saria --json=issues --json-out .tmp/issues.json
python tools/cardspec.py -c saria --json=summary          # 只要计数
```

- 门禁看 `ok` 或 `summary.errors`；每条 issue 有 `code` / `severity` / `entry` / `line` / `expected` / `actual`；
- `code` 全表在 [`tool-json.md`](tool-json.md) 第 6 节；
- 支持 `--json` 的：`cardspec`、`design_check`、`build_pck`、`assets_sync`、`release_check`、`tag_implemented`。

**三个必知的坑**（都写进 `pitfalls.md` 了）：

1. PowerShell 5.1 的 `>` 会把 stdout 写成 **UTF-16**，下游按 UTF-8 读会炸 → 用 `--json-out` 或 `Out-File -Encoding utf8`；
2. `tools/*.ps1` 必须保留 **UTF-8 BOM**，否则 PS 5.1 解析中文会语法错；
3. `build/` 是构建产物（已 gitignore），**不要**把 PCK 提交进仓库。

## 8. 两条容易被忽略的流水线

### PCK（本地化 + Spine）

- PCK 只装 `assets/localization/*` 与 `assets/spine/*`；**图片走散文件**（PCK 里的 `.ctex` 在 mod 环境加载不可靠）；
- 改了本地化/Spine **必须**重建 PCK，否则表现为「代码更新了、文本没变」；
- 重建由 `apply.ps1` / `package.ps1` 自动做，也可以单独 `build_pck.py`；是否重建看**内容哈希**，不看 mtime。

### 素材（images / spine / audio）

- 由 `assets_sync.py --deploy` 从 `resources/` 写进游戏目录，按哈希增量；
- 改了图要先 `assets_sync.py --apply`（重跑派生脚本 + 重写清单），再 `--deploy`；
- **手工 `Copy-Item` 是事故来源**：2026-12-11 就出现过「游戏里是手工拷的新 PCK、`build\` 里是 16 天前的旧包」。

## 9. 工具出问题怎么反馈

**不要改 `tools/`。** 写到 `.tmp/toolchain-gaps-<角色>.md`，每条固定五栏：

```
优先级：P0（每次发版都碰）/ P1（反复手工、易错）/ P2（体验）
现象：
影响：
建议：
复现命令：      ← 一条能跑出问题的命令行
期望输出：
```

工具会话会排期；已修的好消息通常也写回 `.tmp/` 的同名回复文件。

## 10. 十条硬规则（浓缩）

1. **只做当轮用户说的事**，不要顺手把攒着的待办做掉。
2. **只处理被标记的条目**；`已实装` 的不看（数值差异不管，文案差异要提）。
3. **设计表缺条目、卡牌与状态耦合、任何可能造成不一致的地方 → 先报告再动手**。
4. **不主动启动游戏**做验证；需要实机测试时把「测什么、看什么」写清楚交给用户。
5. **不主动 push / 打 Release / 上传创意工坊**，都等用户点名。
6. **每次任务收尾版本号 patch +1**（`0.12.3` → `0.12.4`），同一次提交，标题 `vX.Y.Z: 摘要`。
7. **提交标题要能看懂改了什么**，禁止 `update` / `fix` 这类空泛信息。
8. **废弃素材不删源文件**，只从打包/部署映射里排除。
9. **同一处问题改 3 次还不行 → 停下来汇报**（现象、已排除什么、怀疑什么）。
10. **收尾汇报必须带版本信息**：版本号 + 提交哈希 + 是否干净 + 是否已推送。

## 11. 每次任务收尾自检

```powershell
python tools/cardspec.py -c saria                  # 必须「校验通过」
python tools/design_check.py -c saria              # 文本层面无不一致
python tools/tag_implemented.py -c saria --dry-run # 该标记的都标记了
python tools/assets_sync.py -c saria --source-only # 素材没有未 apply 的漂移
python tools/preflight.py -c saria                 # 呈现层：换行/悬停/高亮/配比/排序
python tools/release_check.py -c saria             # 只在要发版时
```

然后：编译 →（部署）→ 本地 git 提交 → 按 §10.10 汇报。

> 想确认工具链本身没坏：`python tools/_selftest.py`（工具会话维护，跑一遍全绿说明工具契约正常）。

---

## 附录：这份文档的维护

- 写于工具链提交 `bf3d03d`（2026-12-12）。工具一旦增减参数，这份文档要跟着改；
- 判断「文档是否过期」的最快办法：`python tools/_selftest.py` 是否全绿 + 本文引用的工具文件是否都还在
  （`tools/` 里没有 `release_check.py` 之类就说明文档比工具新）；
- 工具行为细节以 `docs/tool-json.md` 与各脚本的 `--help` / 文件头 docstring 为准，
  本文只保证「常用路径」是对的。
