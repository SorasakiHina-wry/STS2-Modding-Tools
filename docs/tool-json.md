# 工具 JSON 输出约定（`--json`）

> 面向**机器消费者**（智能体、脚本）。人读输出不受影响：不带 `--json` 时行为与以前完全一样。
>
> 起因与结论（2026-12-11 讨论）：把工具链组装成 MCP 的收益主要在「少几次往返、免解析中文」，
> 而解析出错的概率并不大，所以**不做 MCP**，改成给现有脚本加一层统一的 `--json`。
> 先覆盖 `cardspec` 与 `design_check` 两个高频工具，其余按真实使用量再决定。

支持的工具：

| 工具 | 命令 | 说明 |
|---|---|---|
| `cardspec.py` | `check`（默认）/ `pending` / `changed` | 设计表四表校验、待办清单、自上次提交的改动 |
| `design_check.py` | `check` | 设计表 ↔ 代码一致性（文本形状、缺失条目） |
| `build_pck.py` | `build`（默认）/ `check` | 按内容哈希重建 `<角色>.pck`；`--check` 只报告是否需要重建 |
| `assets_sync.py` | `check`（默认，仅检查模式） | `resources/` ↔ 派生 ↔ 游戏目录三层漂移；`--source-only` 只看前两层 |
| `release_check.py` | `check` | 发版前一致性：版本号 / tag / 工作区 / zip / PCK / 待办 |
| `tag_implemented.py` | `plan`（`--dry-run`）/ `apply` | 把已实装条目从 `待实装`/`待修改` 推进到 `已实装` |

---

## 1. 调用约定

1. **stdout 只有一个 JSON 对象。** 人类可读的说明（警告、进度）一律走 stderr，不许混进 stdout。
2. **`--json` 不改变退出码语义**：`0` 没有 error，`1` 有 error，`2` 用法错误，`3` 内部错误。
   JSON 无论退出码是多少都完整写到 stdout；用法错误时 stdout 为空（没有可解析的东西）。
3. **UTF-8**：`--json` 模式会把 stdout/stderr 切到 UTF-8，不再受控制台代码页影响。
4. **角色必须显式给**：`--json` 模式下 `-c <角色>` 或环境变量 `STS2_CHARACTER` 二选一，
   两者都没有就按用法错误退出（`2`）。工作区里有多个角色仓库，静默回落到 `saria` 比报错危险。
5. **路径一律工作区相对、正斜杠**（如 `saria/mods-src/saria/design/cards.md`），
   工作区外才给绝对路径。这样输出可 diff、可做 golden 测试。
6. **输出里没有时间戳**，同样的输入给同样的输出（`--changed` 依赖 git HEAD，除外）。

### ⚠️ Windows 下不要用 PowerShell 的 `>` 落盘 JSON

本机是 **Windows PowerShell 5.1**，`>` / `Out-File` 的默认编码是 **UTF-16 LE**（带 `FF FE` BOM）。
下游按 UTF-8 读会直接 `UnicodeDecodeError: byte 0xff`。三种正确做法（任选）：

```powershell
# 1) 让工具自己写 UTF-8 文件（推荐）
python tools/cardspec.py -c saria --json=issues --json-out .tmp/issues.json

# 2) 显式指定编码
python tools/cardspec.py -c saria --json=issues | Out-File -Encoding utf8 .tmp/issues.json

# 3) 交给下游进程直接读 stdout（不要经过 shell 重定向）
python -c "import json,subprocess,sys; ..."
```

`--json-out` 会**同时**写文件与 stdout，写入失败时退出码为 `3`。

```powershell
# 人读
python tools/cardspec.py -c saria

# 机器读
python tools/cardspec.py -c saria --json=issues
```

## 2. 信封（envelope）

```json
{
  "schema": 1,
  "tool": "cardspec",
  "character": "saria",
  "command": "check",
  "ok": true,
  "summary": { "cards": 89, "powers": 31, "mechanics": 1, "relics": 8,
               "issues": 33, "errors": 0, "warnings": 0, "infos": 33 },
  "issues": [],
  "data": { }
}
```

| 字段 | 类型 | 说明 |
|---|---|---|
| `schema` | int | 信封版本，目前恒为 `1`。字段有不兼容变化时递增。 |
| `tool` | str | 产出它的工具：`cardspec` / `design_check`。 |
| `character` | str | 实际使用的角色目录名。**用来发现「我问的是 A、回来的是 B」**。 |
| `command` | str | `check` / `pending` / `changed`。 |
| `ok` | bool | `errors == 0`。`info` / `warn` 不算失败。 |
| `summary` | obj | 计数。带 `issues` / `shown` / `errors` / `warnings` / `infos`，其余键随工具。 |
| `issues` | list | issue 对象数组。`--json=summary` 模式下**整个字段不存在**。 |
| `data` | obj | 工具专属数据。`--json=issues` / `--json=summary` 模式下不存在。 |

`summary` 里三个数字的关系：

- `issues` = 完整问题总数（**不受 `--only-errors` / `--code` 影响**）
- `shown` = `issues` 数组里实际放了几条（受过滤影响；不过滤时等于 `issues`）
- `errors` / `warnings` / `infos` = 完整集合按级别分组的计数

**`ok` 与退出码永远按完整集合算**，所以过滤参数不会把门禁骗过去。

## 3. issue 对象

```json
{
  "code": "TEXT_LINEBREAK_CODE_MISMATCH",
  "severity": "error",
  "message": "  cards 第 412 行 [钙质冲击]: 设计表有 1 个 <br>，src/Cards/CalciumStrike.cs 里只有 0 个 \\n",
  "sheet": "cards.md",
  "kind": "card",
  "entry": "钙质冲击",
  "line": 412,
  "field": "基础",
  "expected": 1,
  "actual": 0,
  "path": "saria/mods-src/saria/src/Cards/CalciumStrike.cs",
  "sel": "cards.md#card:钙质冲击",
  "hint": "改设计表或改 C#，两边换行数量要一致"
}
```

| 字段 | 必有 | 说明 |
|---|---|---|
| `code` | ✔ | 机器分流用。必须在 `tools/_jsonio.py` 的 `CODES` 里登记，全表见第 6 节。 |
| `severity` | ✔ | `error` / `warn` / `info`。`error` 才会让 `ok=false`、退出码 `1`。 |
| `message` | ✔ | **人读的那一行原文**（保留原来的中文、缩进、换行）。机器不要解析它。 |
| `sheet` | 可选 | 出问题的设计表文件：`cards.md` / `powers.md` / `relics.md` / `mechanics.md`。 |
| `kind` | 可选 | 单数：`card` / `power` / `relic` / `mechanic`。 |
| `entry` | 可选 | 条目的中文名（设计表里的「名称」）。 |
| `line` | 可选 | 设计表行号（块条目有），或代码文件行号（代码侧 issue 有）。 |
| `field` | 可选 | 出问题的字段：`基础` / `升级` / `描述` / `词条` … |
| `expected` / `actual` | 可选 | 差异双方。文本比对是字符串，计数比对是数字。 |
| `path` | 可选 | 相关代码/源文件（工作区相对）。 |
| `target` | 可选 | 目标位置，相对某个基准目录（如游戏目录）的路径，正斜杠。 |
| `sel` | 可选 | 稳定定位符 `sheet#kind:entry`，可以直接喂回查询或 `grep`。 |
| `hint` | 可选 | 处置建议（一句话）。 |

约定：

- **`message` 只给人看。** 机器一律读结构化字段——`message` 里带着历史缩进和 `第 N 行` 前缀，
  解析它等于把中文散文又读一遍，那就白做这层了。
- **`code` 只增不改。** 两个角色仓库的会话会按 code 写分流逻辑，改名等于破坏契约。
  确需弃用时保留登记并标注，不要删。

## 4. 三种模式

| 写法 | `data` | `issues` | 典型用途 |
|---|---|---|---|
| `--json`（= `--json=full`） | 有（`cardspec` 为四张表的全量解析） | 有 | 需要整表数据做代码生成 |
| `--json=issues` | 无 | 有 | **日常首选**：只要问题清单 |
| `--json=summary` | 无 | 无（看 `summary.errors`） | 快速探一下规模/是否通过 |

两个过滤器（只影响「展示集」，不影响 `ok` / `summary` 统计）：

```powershell
python tools/cardspec.py -c saria --json=issues --only-errors          # 只要 error
python tools/cardspec.py -c saria --json=issues --code=POWER_UNUSED    # 只看某个 code
```

> `assets_sync --source-only` 比对的是**整个 `resources/` 清单**（源文件 + 派生规则），
> 不只是 PCK 的输入（localization/spine）。所以任何没跑过 `--apply` 的素材改动都会挡打包
> ——这是刻意的：宁可多挡，也不发旧图。

> `--only-errors` / `--code` 是**过滤**，不是**忽略**：`ok` 仍按完整集合算。
> 想让某个 code 不影响门禁，得改检查本身（提 issue 给工具会话），而不是靠过滤绕开。

`--json` 与 `--pending` / `--changed` 组合时：

- `--json --pending` → `command: "pending"`，`data` 是未标「已实装」的条目，
  每条多一个 `sheet` 和 `code_file`（该条目在 `src/` 里的落点，没有则 `null`）。
- `--json --changed` → `command: "changed"`，`data` 是
  `{ "sheets": { "cards.md": {"added": [...], "modified": [...], "removed": [...]} }, "in_git": true }`。
  `in_git` 为 `false` 表示这个目录不在 git 仓库里，`sheets` 为空。
- 这两个组合**永远带 `data`**（它们的存在意义就是数据本身），`=issues` / `=summary` 对它们不起作用。

## 5. 与 MCP 的关系

不做 MCP。需要「执行」的东西继续走命令行（构建、部署、打包），需要「数据」的走 `--json`。
如果将来真要做 MCP，这一层就是它的数据模型底座，不用重写。

---

## 6. issue code 全表

<!-- codes:begin -->
| code | 默认级别 | 说明 |
|---|---|---|
| `CARD_MISSING_FIELD` | error | 卡牌缺少必填字段（名称/稀有度/基础/升级） |
| `CARD_RARITY_UNKNOWN` | error | 卡牌稀有度写法无法识别 |
| `CARD_COST_MISSING` | error | 「基础」里既没有「费用 N」也没有「费用 X」 |
| `CARD_KEYWORD_UNKNOWN` | error | 词条字段里有不认识的词条 |
| `CARD_NAME_DUPLICATE` | error | 卡名重复 |
| `CARD_UPGRADE_SAME` | error | 升级前后文本完全一样 |
| `CARD_STATS_STALE` | error | cards.md 顶部配比表过期（跑 card_stats.py 刷新） |
| `CARD_KEYWORD_MISSING_IN_CODE` | error | 设计表写了词条，代码里没有 CanonicalKeywords |
| `CARD_KEYWORD_MISSING_IN_SHEET` | error | 代码里有词条，设计表没写 |
| `CARD_KEYWORD_MISMATCH` | error | 词条集合不一致（设计表 vs 代码） |
| `POWER_MISSING_FIELD` | error | 状态缺少必填字段（类型/叠层/效果/描述） |
| `POWER_NAME_DUPLICATE` | error | 状态名重复 |
| `POWER_KIND_INVALID` | error | 状态「类型」不是 buff / debuff |
| `POWER_STACK_INVALID` | error | 状态「叠层」不是 计数 / 单次 |
| `POWER_VANILLA_CONFLICT` | error | 自定义状态与原版状态重名 |
| `POWER_UNUSED` | info | 状态还没有被任何卡牌或遗物引用 |
| `POWER_SHEET_NUMBER_MISMATCH` | warn | powers.md 与 cards.md 对同一动作写的数字不一致 |
| `RELIC_MISSING_FIELD` | error | 遗物缺少必填字段（稀有度/效果） |
| `RELIC_NAME_DUPLICATE` | error | 遗物名重复 |
| `RELIC_NO_DESCRIPTION` | info | 遗物没写「描述」，卡面会退化成「效果」原文 |
| `RELIC_RARITY_UNKNOWN` | error | 遗物稀有度写法无法识别 |
| `RELIC_NO_STARTER` | info | 没有「初始」遗物 |
| `RELIC_MULTIPLE_STARTERS` | error | 「初始」遗物多于一个 |
| `RELIC_RARITY_THIN` | info | 某个稀有度的遗物数量偏少 |
| `MECHANIC_MISSING_FIELD` | error | 机制缺少必填字段（范围/一句话） |
| `MECHANIC_NAME_DUPLICATE` | error | 机制名重复 |
| `MECHANIC_SCOPE_INVALID` | error | 机制「范围」不是 关键字 / 单卡 |
| `MECHANIC_UNUSED` | info | 机制还没有被任何卡牌提到 |
| `POOL_TOO_FEW_NON_BASIC` | error | 非基础卡总数太少（奖励抽干会抛异常） |
| `POOL_TOO_FEW_TYPE` | error | 某个类型的非基础卡太少（商店五槽会卡死） |
| `POOL_RARITY_THIN` | info | 某个稀有度的卡偏少 |
| `SHEETS_NOT_FOUND` | error | 找不到设计表目录或文件（角色名写错，或该角色还没有设计表） |
| `DESIGN_UNDEFINED_STATUS` | error | 设计表文本用到了 powers.md 里没定义的层数状态 |
| `DESIGN_ONLY_ENTRY` | error | 设计表有条目，代码里找不到同名 title |
| `CODE_ONLY_ENTRY` | info | 代码里有 title，设计表未收录 |
| `CODE_NO_DESCRIPTION` | error | 代码里没有 description |
| `ENTRY_NO_STATUS` | info | 条目没有写状态标记 |
| `STATUS_DONE_NOT_IN_CODE` | error | 标了「已实装」，但 src 里找不到同名 title |
| `STATUS_TODO_ALREADY_IN_CODE` | error | 标了「待实装」，但代码里已经有同名 |
| `STATUS_DELETE_ALREADY_GONE` | info | 标了「待删除」，代码里已经没有了 |
| `TEXT_WRONG_UNIT` | error | 单位写错（点钙铠 → 层钙铠） |
| `TEXT_NO_SENTENCE_END` | error | 中文句子没有以句号/问号/感叹号结尾 |
| `TEXT_LINEBREAK_BASE_UPGRADE_MISMATCH` | error | 基础与升级的 <br> 数量不一致 |
| `TEXT_LINEBREAK_CODE_MISMATCH` | error | 设计表与代码的换行数量不一致 |
| `TEXT_LOC_NOT_FOUND` | error | 设计表写了 <br>，但 src 里找不到同名本地化 |
| `TEXT_SHAPE_MISMATCH` | error | 设计表与代码在忽略数字/占位后文本不一致 |
| `TEXT_LITERAL_NUMBER_MISSING` | error | 代码里写死的「N层/N张/N点/N次」在设计表里找不到 |
| `CODE_STRAY_BR` | error | C# 里出现了 <br>，必须写成 \n |
| `CODE_UNDECLARED_VAR` | error | 描述里的 {Var} 不是本类声明过的变量 |
| `CODE_ENERGY_ICON_MISSING` | error | 描述里的「N点能量」没有用能量图标占位 |
| `CODE_DAMAGE_SOURCE_SUSPECT` | warn | 卡面显示的伤害可能与实际结算不同源 |
| `ASSETS_NOT_FOUND` | error | 找不到 PCK 的输入目录（assets/） |
| `PCK_OUT_OF_DATE` | error | PCK 不存在或输入已变化，需要重建 |
| `PCK_BUILD_FAILED` | error | PCK 构建失败 |
| `ASSET_SOURCE_NEW` | error | resources/ 里有清单未记录的新文件 |
| `ASSET_SOURCE_CHANGED` | error | resources/ 里的文件内容变了，清单未更新 |
| `ASSET_SOURCE_REMOVED` | error | 清单里有、resources/ 里已删除的文件 |
| `ASSET_DERIVED_STALE` | error | 派生图需要重建（输入变了但没跑 --apply） |
| `ASSET_DEPLOY_MISSING` | error | 游戏目录缺少该素材 |
| `ASSET_DEPLOY_STALE` | error | 游戏目录里的该素材过期 |
| `ASSET_DEPLOY_EXTRA` | error | 游戏目录里有没有来源的孤立素材 |
| `RELEASE_MANIFEST_MISSING` | error | 读不到 mod_manifest.json 的 version |
| `RELEASE_VERSION_MISMATCH` | error | manifest 版本号与 --expect 不一致 |
| `RELEASE_GIT_UNAVAILABLE` | error | 角色目录不是 git 仓库或读不到 HEAD |
| `RELEASE_TAG_MISSING` | error | 找不到 vX.Y.Z 的 git tag |
| `RELEASE_TAG_NOT_HEAD` | error | git tag 没有指向 HEAD |
| `RELEASE_WORKTREE_DIRTY` | error | 工作区有未提交改动（build/ 产物不算） |
| `RELEASE_ZIP_MISSING` | error | 找不到 dist/<角色>-<版本>.zip |
| `RELEASE_ZIP_PCK_MISSING` | error | zip 里没有角色的 PCK |
| `RELEASE_ZIP_PCK_MISMATCH` | error | zip 内 PCK 与 build/<角色>.pck 不一致 |
| `RELEASE_ZIP_MANIFEST_MISSING` | error | zip 里没有 mod_manifest.json |
| `RELEASE_ZIP_MANIFEST_MISMATCH` | error | zip 内 manifest 版本与期望不一致 |
| `RELEASE_PCK_MISSING` | error | 找不到 build/<角色>.pck |
| `RELEASE_PCK_STALE` | error | PCK 与 assets/ 的内容哈希不一致（改了没重建） |
| `RELEASE_PENDING_ENTRIES` | error | 设计表里还有待实装/待修改/待删除 条目 |
| `RELEASE_UNMARKED_ENTRIES` | warn | 有条目没写状态标记（不挡发版） |
| `RELEASE_NOT_PUSHED` | info | 本地提交未推送 / 没有上游分支 |
| `RELEASE_WORKSHOP_STALE` | warn | 工坊工作区里的产物与 build/ 不一致 |
| `RELEASE_WORKSHOP_MISSING` | info | 没有工坊工作区 |
<!-- codes:end -->

新增 code 的流程：

1. 在 `tools/_jsonio.py` 的 `CODES` 里按分组插入一行；
2. 跑 `python tools/_selftest.py --sync-codes` 重新生成上表；
3. 跑 `python tools/_selftest.py` 确认没破。

## 7. 相对旧版的**行为变更**（两个角色会话升级时看这里）

| 变更 | 旧 | 新 |
|---|---|---|
| `cardspec --json` 是否校验 | **跳过全部校验**，永远退出 `0` | 完整校验，有问题退出 `1` |
| `cardspec --json` 的形状 | 平铺 `{cards, powers, mechanics, relics}` | 信封，数据在 `data` 里 |
| `cardspec --json --pending` 形状 | 平铺的四个数组 | 信封；`data.cards` 等，条目多 `sheet` / `code_file` |
| `--json` 缺 `-c` | 静默用 `saria` | 用法错误，退出 `2` |
| `design_check --json` | 不存在 | 新增 |
| `design_check --verbose` 的计数 | 「发现 N 处」= 打印行数（含差异明细行） | 「发现 N 处」= 问题条数 |
| `summary` 字段 | 无 `shown` | 新增 `shown`（过滤后实际放了几条） |
| `--json` 全量 `data` 里的条目 | 含 `_raw`（原文键值又抄了一遍） | 去掉 `_raw`（`--pending` / `--changed` 的条目**保留**） |
| `POWER_UNUSED` 的判定 | 只看卡面/遗物**文字**里有没有出现状态名 | 改看**代码引用**（`Apply<T>` / `GetPower<T>` / `FromPower<T>` / `PowerVar<T>`）；还没写实现的 power 不报 |

> `POWER_UNUSED` 这条改动的理由：原版卡面本来就可以不提状态原词（例：卡面写「阻止所有敌人下一次获得格挡」，
> 不写「限位」）。旧判定在 saria 上 31 个状态误报 30 个；改完后 `--json=issues` 从 33 条降到 3 条。

**不带 `--json` 时的输出格式与语义没有变化**（2026-12-11 逐字比对过 `saria` / `talulah`
的 `cardspec`、`cardspec --pending`、`cardspec --changed`、`design_check`、`design_check --verbose`）。
唯一的内容变化是 `POWER_UNUSED` 的判定（见上表）——它属于「检查本身改了」，不是输出格式改了。

## 8. 自查与维护

```powershell
python tools/_selftest.py              # 跑所有 --json 工具的契约检查 + 文档同步检查
python tools/_selftest.py --sync-codes # 重新生成第 6 节的 code 表
python tools/_jsonio.py --codes        # 只看 code 表
```

`_selftest.py` 会覆盖工作区里所有带 `design/cards.md` 的角色，检查：stdout 是单个 JSON 对象、
信封必填字段齐全、`code` 都在登记表里、`ok` 与退出码一致、路径是工作区相对、文档里每个 code
都被提到。
