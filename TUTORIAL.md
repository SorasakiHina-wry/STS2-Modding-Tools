# 从零用起这套工具链（详细教程）

> 面向两类人：
>
> 1. **想直接用**这套工具做《杀戮尖塔 2》角色 mod 的人；
> 2. **想借鉴/裁剪**这套工具到自己项目里的人。
>
> 读完这份文档你应该能：从空目录建出一个能跑的角色工程 → 写完设计表 → 生成校验 → 编译部署 →
> 打包发版。文中命令都按本仓库的实际接口核对过；如果命令报错，先看第 13 节「故障排查」。
>
> 配套文档：协作规则见 [`docs/agent-workflow.md`](docs/agent-workflow.md)，
> 设计表写法见 [`docs/card-spec-format.md`](docs/card-spec-format.md) /
> [`docs/relic-spec-format.md`](docs/relic-spec-format.md)，踩坑见 [`docs/pitfalls.md`](docs/pitfalls.md)，
> 脚本化读输出见 [`docs/tool-json.md`](docs/tool-json.md)，新会话入口见 [`docs/onboarding.md`](docs/onboarding.md)。

---

## 目录

1. [这套东西是什么](#1-这套东西是什么)
2. [核心设计：为什么是「表驱动 + 多仓库」](#2-核心设计为什么是表驱动--多仓库)
3. [前置条件](#3-前置条件)
4. [15 分钟快速开始](#4-15-分钟快速开始)
5. [工作区与角色仓库的布局](#5-工作区与角色仓库的布局)
6. [设计表：唯一事实来源](#6-设计表唯一事实来源)
7. [从设计表到代码](#7-从设计表到代码)
8. [校验体系地图](#8-校验体系地图)
9. [构建产物链：PCK、素材、部署](#9-构建产物链pck素材部署)
10. [发版流程](#10-发版流程)
11. [新增一个角色要做什么](#11-新增一个角色要做什么)
12. [把这套工具借到自己的项目](#12-把这套工具借到自己的项目)
13. [故障排查](#13-故障排查)
14. [工具速查表](#14-工具速查表)
15. [文档索引](#15-文档索引)

---

## 1. 这套东西是什么

一个**围绕「设计表」组织的工作台**，用于开发《杀戮尖塔 2》（Slay the Spire 2）的**多角色 mod**。

它回答四个问题：

| 问题 | 本仓库的答案 |
|---|---|
内容以什么为准？ | **设计表**（`design/*.md`）。表错了代码就错，工具负责让两者不漂 |
怎么保证不出错？ | 一串**可执行的门禁**：表结构校验、表↔代码一致性、素材三层哈希、PCK 哈希、发版一致性 |
怎么构建部署？ | 脚本：`build.ps1` / `apply.ps1` / `deploy.ps1` / `package.ps1` / `build_pck.py` |
多个角色怎么共存？ | 一个工作区 + 每个角色**一个独立 git 仓库**，工具用 `-c <角色>` 选目标 |

它**不**包含：任何角色内容、任何游戏素材、任何 UI。

## 2. 核心设计：为什么是「表驱动 + 多仓库」

### 2.1 表驱动

mod 的内容不是「代码 + 一堆散落的常量」，而是**先写规格、再由规格驱动实现**：

```
design/cards.md ─┐
design/powers.md ├─► cardspec.py 校验 ─► 人/智能体写 C# ─► design_check.py 比对 ─► 编译
design/relics.md │
design/mechanics.md ┘
```

好处是**可校验**：工具能拿「表」和「代码」互相印证，发现漂移。
代价是**必须保持表最新**——所以表里每条内容都带一个状态标记（见 6.3）。

### 2.2 为什么一个角色一个仓库

- 角色之间零共享内容：`saria` 的 89 张卡和 `talulah` 的卡池互不相干；
- 不同的开发会话可以各管一个仓库，互不打断；
- 每个角色可以独立发版、独立打 tag、独立上工坊。

工作区根（本仓库）只放**跨角色共用**的东西：文档 + 工具。

## 3. 前置条件

| 依赖 | 说明 |
|---|---|
**.NET 9 SDK** | 编译 C# mod |
**游戏本体** | 默认 `D:\SteamLibrary\steamapps\common\Slay the Spire 2`，可用环境变量 `STS2_GAME_DIR` 或 `-p:Sts2GameDir=` 覆盖 |
**BaseLib** | Steam 创意工坊依赖，游戏内运行必需（编译时用工程 `lib/` 下 vendor 的 `BaseLib.dll`） |
**Python 3.10+** | 所有 `.py` 工具。工作区自带 `.python312\python.exe`，**已装 Pillow** |
**Pillow** | 仅素材派生脚本需要。用别的解释器时给它装 `pip install pillow`，或用 `STS2_PYTHON` 指定 |
**代理（可选）** | 推送/联网操作需要时读 `.dsh/proxy.json`（见 10.4） |

三个环境变量值得先记住：

```powershell
$env:STS2_CHARACTER   # 默认角色（不设时为 saria）
$env:STS2_GAME_DIR    # 游戏安装目录
$env:STS2_PYTHON      # 指定跑 Python 工具的解释器（默认 python）
```

> **重要约定**：工具的默认角色是 `saria`。多角色工作区里请**永远显式传 `-c <角色>`**，
> 不要依赖默认值（这也是 `--json` 模式强制要求显式角色的原因）。

## 4. 15 分钟快速开始

下面假设工作区在 `D:\STS2`，角色名 `demo`，游戏装在默认路径。

### 4.1 建骨架

```powershell
cd D:\STS2
# 目录约定：<角色>/mods-src/<角色>/{src,design,assets}
New-Item -ItemType Directory -Force demo\mods-src\demo\design, demo\mods-src\demo\src\Cards | Out-Null
```

> 这里只建**设计表**这一层，目的是先把「表 → 校验」跑通。
> 要跑 4.6 的编译和 4.7 的打包，还需要完整的工程骨架（`.csproj`、`mod_manifest.json`、
> 卡池类、角色入口），见 [第 11 节](#11-新增一个角色要做什么)。

最小设计表（四张都要有，哪怕先空着）：

```powershell
Set-Content demo\mods-src\demo\design\cards.md    "# 卡牌`n" -Encoding UTF8
Set-Content demo\mods-src\demo\design\powers.md   "# 状态`n" -Encoding UTF8
Set-Content demo\mods-src\demo\design\mechanics.md "# 机制`n" -Encoding UTF8
Set-Content demo\mods-src\demo\design\relics.md   "# 遗物`n" -Encoding UTF8
```

### 4.2 写第一张卡

`demo\mods-src\demo\design\cards.md`：

````markdown
# 卡牌

## 普通

```card
名称: 示例打击
稀有度: 普通
类型: 攻击
目标: 单体敌人
基础: 费用1 | 造成6点伤害。
升级: 费用1 | 造成9点伤害。
备注: 待实装
```
````

### 4.3 校验表

```powershell
D:\STS2\.python312\python.exe tools\cardspec.py -c demo
```

会看到两类结果，要分开看：

- **结构问题**（字段缺失、稀有度写错、文本格式…）：**必须改**，表不过就别写代码；
- **卡池配比问题**：新角色只有 1 张卡时**必然报错**，例如

  ```
  卡池: 非基础卡共 1 张，太少（奖励抽干且上位稀有度也空时会抛异常）
  卡池: 非基础 Attack 只有 1 张，至少需要 2 张（商店五槽会卡死）
  ```

  这不是你写错了，是**卡池还没成型**。通过这些检查的最低条件是：
  非基础卡 ≥ 12 张，其中非基础攻击 ≥ 2、技能 ≥ 2、能力 ≥ 1（每档稀有度建议 ≥ 6）。
  骨架阶段可以让它红着；等卡池铺开再让它变绿。

只想看某一类问题时，用 `--code=` 过滤：

```powershell
D:\STS2\.python312\python.exe tools\cardspec.py -c demo --json=issues --code=CARD_MISSING_FIELD
```

### 4.4 写实现

`demo\mods-src\demo\src\Cards\DemoCards.cs`：

```csharp
using System.Collections.Generic;
using System.Threading.Tasks;
using BaseLib.Utils;                                // [Pool(...)]
using MegaCrit.Sts2.Core.Commands;                  // DamageCmd
using MegaCrit.Sts2.Core.Entities.Cards;            // CardType / CardRarity / TargetType
using MegaCrit.Sts2.Core.GameActions.Multiplayer;   // PlayerChoiceContext / CardPlay
using MegaCrit.Sts2.Core.Localization.DynamicVars;  // DynamicVar / DamageVar
using MegaCrit.Sts2.Core.ValueProps;                // ValueProp.Move

namespace Demo.Cards;

[Pool(typeof(DemoCardPool))]
public sealed class DemoStrike : CardModel
{
    public DemoStrike() : base(1, CardType.Attack, CardRarity.Common, TargetType.AnyEnemy) { }

    protected override IEnumerable<DynamicVar> CanonicalVars => new DynamicVar[]
    {
        new DamageVar(6m, ValueProp.Move),
    };

    protected override async Task OnPlay(PlayerChoiceContext ctx, CardPlay play)
    {
        await DamageCmd.Attack(DynamicVars.Damage.BaseValue)
            .FromCard(this, play).Targeting(play.Target)
            .WithHitFx("vfx/vfx_attack_slash").Execute(ctx);
    }

    protected override void OnUpgrade() => DynamicVars.Damage.UpgradeValueBy(3m);

    public override List<(string, string)>? Localization => new()
    {
        ("title", "示例打击"),
        ("description", "造成{Damage:diff()}点伤害。"),
    };
}
```

> 说明：多数工程会先写一个自己的基类（例如 `SariaCardModel`）再让卡牌继承它，
> 用来统一卡框颜色、图鉴归类和公共逻辑；这里为了最短示例直接继承 `CardModel`。
> `[Pool]` 来自 `BaseLib.Utils`，卡池类型要在 `src/Pools/` 里定义过。
> 具体 API 以游戏程序集为准；本仓库的 `reference-vanilla/` 与 `.cache/decompiled_*/`
> 可用于查原版实现（`cardspec` 的很多约定就是从原版反推的）。

### 4.5 一致性检查 + 标记完成

```powershell
D:\STS2\.python312\python.exe tools\design_check.py -c demo    # 表↔代码文本是否同形
D:\STS2\.python312\python.exe tools\tag_implemented.py -c demo --dry-run
D:\STS2\.python312\python.exe tools\tag_implemented.py -c demo
```

### 4.6 编译 + 部署

```powershell
# 只编译
powershell -ExecutionPolicy Bypass -File tools\build.ps1 -Character demo

# 编译 → 重建 PCK → 关游戏 → 部署（dll + manifest + pck + images/spine/audio）
powershell -ExecutionPolicy Bypass -File tools\apply.ps1 -Character demo
```

### 4.7 打包

```powershell
powershell -ExecutionPolicy Bypass -File tools\package.ps1 -Character demo
# 产物：dist\demo\ 与 dist\demo-<version>.zip
```

到这里你已经跑完了整条链。下面解释每一步背后的东西。

## 5. 工作区与角色仓库的布局

```
D:\STS2\                         框架仓库（本仓库）：docs/ + tools/ + README + 本教程
├─ docs\                         通用文档
├─ tools\                        共享工具（Python + PowerShell）
├─ <角色>\                       每个角色一个独立 git 仓库
│  ├─ mods-src\<角色>\
│  │  ├─ design\                 设计表（唯一事实来源）
│  │  ├─ src\                    C# 源码
│  │  ├─ assets\                 PCK 输入：localization\ + spine\
│  │  ├─ build\                  构建产物（.pck 与 .inputs.json，**不入库**）
│  │  ├─ lib\                    vendor 的 BaseLib.dll（不入库）
│  │  ├─ *.csproj                工程文件（RootNamespace 被多个工具读取）
│  │  └─ mod_manifest.json       id / 版本 / has_pck / 依赖
│  ├─ resources\                 美术与音频源（原图/PSD 不入库）
│  └─ docs\                      该角色专属文档
├─ dist\                         所有构建产物（不属于任何仓库）
│  ├─ <角色>\                    可直接放进游戏 mods\ 的目录
│  ├─ <角色>-<version>.zip
│  └─ workshop\<角色>\           工坊工作区（workshop.json / image.png / content\）
├─ reference-vanilla\            从游戏导出的原版参考素材（不入库）
└─ .tmp\                         临时交接区（不入库）
```

路径解析集中在两个文件里，想改约定只改它们：

- `tools/_charpaths.py`（Python）
- `tools/_charpaths.ps1`（PowerShell）

## 6. 设计表：唯一事实来源

### 6.1 四张表分别管什么

| 文件 | 内容 | 什么时候用 |
|---|---|---|
`design/cards.md` | 卡牌 | 卡牌的名称/稀有度/费用/基础/升级/词条 |
`design/powers.md` | 自定义状态（buff/debuff） | 头顶显示层数的东西 |
`design/mechanics.md` | 跨卡机制 / 关键字 | 不显示层数、只是一条行为规则 |
`design/relics.md` | 遗物 | 遗物的稀有度/效果/描述 |

「该写在哪张表」的判定表和字段说明见 [`docs/card-spec-format.md`](docs/card-spec-format.md) §10。

### 6.2 两条硬性写法

1. 一张卡一个 ```` ```card ```` 块（复杂卡）或一行表格（简单卡），字段用中文冒号；
2. 卡面文本**就是你写的原文**：`<br>` 是换行，`{Damage:diff()}` / `{Amount}` 是变量，
   工具会把它们翻译成 C# 的 `\n` 与 `DynamicVars`。

### 6.3 状态标记（决定「该做什么」）

每条内容在 `备注` 里带一个标记：

| 标记 | 含义 | 谁推进它 |
|---|---|---|
`待实装` | 要写实现 | 人写完后跑 `tag_implemented.py` |
`待修改` | 表改了，代码要跟着改 | 同上 |
`待删除` | 要删 | `prune.py` 删除条目，代码手动删 |
`已实装` | 完成，**不要动** | 人 |

> 约定细节：`已实装` 条目的**数值**与代码不一致时不用管（作者会自己调），
> 但**文案**不一致仍然值得提示。见 `docs/agent-workflow.md` §3。

### 6.4 校验器能查什么、查不了什么

`cardspec.py` 能查（几十项，按 `issue.code` 分类）：

- 结构：必填字段、稀有度/类型/目标写法、卡名与状态名重复；
- 配比：非基础卡总数、每种类型的下限、稀有度分布、遗物档位；
- 交叉引用：卡面提到的状态必须在 `powers.md` 里定义；
- 文本：`<br>` 与代码 `\n` 数量一致、句号、单位（层/点）、描述与代码同形、
  硬编码的「N层/N张/N点/N次」是否在表里存在；
- 代码侧：`{Var}` 是否声明过、能量图标是否用占位符、`DamageCmd.Attack` 的实参与卡面是否同源；
- 工作流：标记为 `已实装` 但代码里找不到、标了 `待实装` 但代码已存在。

**查不了**（靠人/实机）：

- 数值平衡、卡牌是否好玩；
- 运行时行为（触发顺序、异步、多人同步）；
- 贴图是否正确（那属于素材层，见第 9 节）。

## 7. 从设计表到代码

### 7.1 三件事必须对上

| 设计表 | 代码 | 谁检查 |
|---|---|---|
`名称` | `("title", "…")` | `cardspec` / `design_check` |
`基础`/`升级`/`描述` | `("description", "…")` 的形状 | `design_check` / `cardspec` 的文本比对 |
`效果` 里的数字 | 卡面 `DynamicVars` 初值 | 只能靠人（`cardspec` 查硬编码文本） |

### 7.2 卡牌类的最小形状

见 4.4 的例子，必须有的部分：

- 构造函数里的 `(费用, CardType, CardRarity, TargetType)`；
- `CanonicalVars`：卡面变量（`DamageVar` / `BlockVar` / `PowerVar<T>` …）；
- `OnPlay`：实际效果；
- `OnUpgrade`：升级时改什么；
- `Localization`：`("title", …)` 与 `("description", …)`；
- 类上方的 `[Pool(typeof(<角色>CardPool))]`：告诉游戏这张牌属于哪个卡池。

### 7.3 几个容易被工具抓到的坑

- **卡面写 `{Damage}`，结算却用别的量** → 显示 10、实际打 25。
  用 `{CalculatedDamage}` + `CalculatedDamageVar`，或者让 `DamageCmd.Attack` 的实参就是
  `DynamicVars.Damage` / `DynamicVars.CalculatedDamage`；
- **描述里的 `{Xxx}` 没声明** → 卡面原样显示 `{Xxx}`。自定义变量要在
  `AddExtraArgsToDescription` 里 `description.Add("Xxx", …)`（工具会自动识别，不用改脚本）；
- **卡面提到状态/机制但悬停看不到** → 补 `ExtraHoverTips`（`tools/hover_tips.py` 可批量补）；
- **名字含「打击/防御」但没打标签** → 原版按 `CardTag` 检索，补 `CanonicalTags`。

## 8. 校验体系地图

按「查什么」分工，不要指望一个工具全包：

| 工具 | 查什么 | 什么时候跑 | 阻断？ |
|---|---|---|---|
`cardspec.py` | 设计表结构 + 表↔代码交叉校验 | 每次改表/改代码 | **是**（有 error 就退出 1） |
`design_check.py` | 表↔代码**文本形状**、孤儿条目 | 实现完一批后 | 是 |
`preflight.py` | 呈现层五项：换行 / 悬停 / 高亮 / 配比表 / 排序 | 收尾自查 | **否**（默认只提示，`--strict` 才非 0） |
`assets_sync.py` | `resources/` ↔ 派生 ↔ 游戏目录 三层哈希 | 改图后、部署前、打包前 | 是 |
`build_pck.py` | PCK 是否与 `assets/` 一致 | 改本地化/Spine 后 | 是（`--check` 时非 0） |
`release_check.py` | 版本 / tag / zip / PCK / 工坊一致性 | 只在发版前 | 是 |

**跑的顺序**（收尾惯例）：

```powershell
cardspec.py -c <角色>                 # 表对不对
design_check.py -c <角色>             # 表与代码同形吗
preflight.py -c <角色>                # 呈现层还有没有欠账
assets_sync.py -c <角色> --source-only# 图有没有改完没 apply
```

### 8.1 想脚本化读结果：`--json`

支持 `--json` 的工具（`cardspec` / `design_check` / `assets_sync` / `build_pck` /
`release_check` / `tag_implemented`）输出统一信封：

```json
{
  "schema": 1, "tool": "cardspec", "character": "demo", "command": "check", "ok": false,
  "summary": { "issues": 3, "shown": 3, "errors": 1, "warnings": 0, "infos": 2 },
  "issues": [
    { "code": "CARD_MISSING_FIELD", "severity": "error", "message": "…",
      "sheet": "cards.md", "entry": "示例打击", "line": 12, "sel": "cards.md#card:示例打击" }
  ]
}
```

- 只看问题：`--json=issues`；只看计数：`--json=summary`；
- `ok = (errors == 0)`；`--only-errors` / `--code=XXX` 只过滤**展示**，不改 `ok`；
- 字段与 `issue.code` 全表见 [`docs/tool-json.md`](docs/tool-json.md)。

## 9. 构建产物链：PCK、素材、部署

### 9.1 PCK 里只有本地化与 Spine

```
assets/localization/**  ─┐
assets/spine/**         ─┴─► build_pck.py ─► build/<角色>.pck ─► 游戏 mods/<角色>/
```

- **图片不进 PCK**，一律散文件（PCK 里的 `.ctex` 在 mod 环境加载不可靠）；
- PCK 内路径带 `<角色>/` 前缀；
- 是否重建看**内容哈希**（`build/<角色>.pck.inputs.json` 记录输入哈希），不看文件时间——
  git checkout 会改 mtime，用 mtime 会假阳性。

### 9.2 素材是三层结构

```
resources/            （源：原图、PSD、Spine、音频）
   │  --apply（跑派生脚本 + 重写清单）
   ▼
resources/png/derived、final-cards …   （派生：压缩卡图、缩放头像、遗物剪影）
   │  --deploy（按哈希增量复制）
   ▼
游戏 mods/<角色>/images|spine|audio    （部署）
```

- `assets_sync.py` 默认跑**三层检查**；`--source-only` 只看前两层（打包门禁用）；
- `--prune` 清掉游戏目录里没有来源的孤立文件（只动部署产物，不动 `resources/`）；
- 派生规则写在 `assets_sync.py` 的 `DERIVERS` 里，输入变了才重跑对应脚本。

### 9.3 为什么 PCK 不能入 git

`build/` 是**派生物**：内容完全由 `assets/` 决定。入库只会让每次重建都产生几百 KB 的二进制 diff，
而且容易误用旧包（真实事故：手工把新 PCK 拷进游戏目录，但 `build/` 里还是 16 天前的旧包，
打包脚本照打旧包，全程没有任何报错）。

## 10. 发版流程

### 10.1 顺序

```powershell
# 1) 出包（内部会先跑素材门禁 → 编译 → 重建/校验 PCK → 组 staging → 出 zip → 校验 zip 内 PCK 哈希）
powershell -File tools\package.ps1 -Character demo

# 2) 同步工坊工作区的 content\（上传前必须做）
python tools\sync_workshop.py -c demo --content

# 3) 一次性核对
python tools\release_check.py -c demo --expect v0.1.0
```

`release_check` 的**硬性项**（不过就别发）：manifest 版本 == `--expect`、git tag 指向 HEAD、
工作区干净、`dist/<角色>-<ver>.zip` 存在、zip 内 PCK 哈希 == `build/` 的 PCK、
zip 内 manifest 版本一致、PCK 与 `assets/` 内容一致、设计表没有 `待实装/待修改/待删除`。
**只警告**：有未标记条目、未推送、工坊工作区比 `build/` 旧。

> tag 要打在**最后一个提交之后**；打完 tag 再补 chore 会让 `release_check` 报「tag 没有指向 HEAD」。

### 10.2 上传创意工坊（需显式指令）

本仓库**不会自动上传**。上传走 `tools/sts2-mod-uploader/`（官方 ModUploader 封装），
且只在用户明确要求时执行。工坊条目 ID 记录在 `dist/workshop/<角色>/mod_id.txt`。

### 10.3 推送代码

```powershell
powershell -File tools\push.ps1                  # 框架仓库
powershell -File tools\push.ps1 -Character demo  # 角色仓库
```

令牌从 `.local/repo.json` 读，**推成功后自动置 null**，并提示撤销。脚本用一次性
`GIT_ASKPASS`，令牌不进命令行、不进 remote URL、不进日志。细节见 `docs/agent-workflow.md` §12.5。

### 10.4 代理

联网操作（push、GitHub API）前设置代理，值取自 `.dsh/proxy.json`：

```powershell
$env:HTTP_PROXY='http://127.0.0.1:6696'; $env:HTTPS_PROXY='http://127.0.0.1:6696'
$env:NO_PROXY='localhost,127.0.0.1,::1'
```

## 11. 新增一个角色要做什么

1. 建目录：`<角色>/mods-src/<角色>/{design,src,assets}`；
2. 四张设计表（至少要有标题行）；
3. `.csproj`：设置 `AssemblyName` / `RootNamespace`（**多个工具会读 RootNamespace**：
   `import_writing` 的命名空间、`hover_tips` 的 power 命名空间）；
4. `mod_manifest.json`：

   ```json
   {
     "id": "demo", "name": "Demo Character", "version": "0.1.0",
     "has_dll": true, "has_pck": false, "affects_gameplay": true,
     "min_game_version": "0.111.0",
     "dependencies": [{ "id": "BaseLib", "min_version": "3.4.5" }]
   }
   ```

5. 卡池：`src/Pools/*.cs` 里至少一个 `class XxxCardPool : CustomCardPoolModel`；
   卡牌的 `[Pool(typeof(XxxCardPool))]` 要与它一致（`hover_tips` 靠这个扫描卡牌）；
6. 角色入口（`CharacterModel` 子类）、初始遗物、初始卡组；
7. 角色专属文档放 `<角色>/docs/`，并在 `<角色>/README.md` 写清构建/发版步骤。

## 12. 把这套工具借到自己的项目

### 12.1 最小移植

只需要两个目录：

```
<你的工作区>/tools/      ← 拷整套（约 30 个脚本）
<你的工作区>/docs/       ← 至少拷 onboarding / workflow / card-spec-format / pitfalls / tool-json
```

工具**不依赖**本仓库的其它内容；`_charpaths` 通过 `<工作区>/<角色>/mods-src/<角色>` 找工程。

### 12.2 必须按自己的情况调整的地方

| 位置 | 现在写的是什么 | 你需要做什么 |
|---|---|---|
`_charpaths.py` / `.ps1`、各 `.ps1` 的 `$Character` 默认值 | `saria` | 改成你的角色名，或统一靠 `STS2_CHARACTER` / 显式 `-c` |
`assets_sync.py` 的 `card_renames` | 两条 saria 专用的卡图改名 | 删掉或改成你自己的 |
`assets_sync.py` 的 `DERIVERS` | `png/cards`、`png/new-cards`、`png/sundry`、`png/relics/...` | 按你的美术目录结构改 |
`assets_sync.py` 的 `deploy_map()` | 卡图→`images/portraits`、状态→`images/powers`… | 按你的运行时布局改 |
`assets_sync.py` / `build.ps1` / `.ps1` 里的游戏目录默认值 | `D:\SteamLibrary\...` | 改成你的路径，或设 `STS2_GAME_DIR` |
`package.ps1` 的图标清单（`prepare_icons.py` 的尺寸表） | 角色图/选人图/地图标记 | 按你的素材改 |

### 12.3 可以不用的部分

- `spine_*`、`prepare_vfx.py`、`sync_workshop.py`、`push.ps1`：与你的发布渠道/素材类型无关就删；
- `.dsh/`（MCP 配置）：那是给智能体做「游戏 API 反查」用的，不用智能体开发可以整目录删；
- `docs/modding-toolchain-audit.md`、`docs/spine-conversion.md`：历史记录，无工具依赖。

### 12.4 设计上的取舍（借鉴时要知道）

- **为什么校验器这么啰嗦**：因为有「表改了代码没改」这类静默漂移，只有逐项比对才抓得到；
- **为什么 JSON 信封是统一形状**：为了能用同一段脚本消费所有工具（见 `docs/tool-json.md`）；
- **为什么门禁分「阻断」和「只提示」**：阻断只留给「会出错/会发错包」的项，
  排版类问题不阻断，否则会拖慢发版；
- **为什么 `--json` 缺 `-c` 直接报错**：多仓库工作区里，静默用默认角色比报错危险。

## 13. 故障排查

| 现象 | 原因 | 做法 |
|---|---|---|
中文输出乱码 | Python 用 cp936 写 stdout | 设 `$env:PYTHONUTF8='1'` |
`--json` 输出被下游读成乱码 / `UnicodeDecodeError: byte 0xff` | PowerShell 5.1 的 `>` 写的是 **UTF-16** | 用 `--json-out <path>`，或 `Out-File -Encoding utf8`，或让下游直接读 stdout |
改了 `.ps1` 后语法错（`意外的标记`） | 文件丢了 **UTF-8 BOM**，PS 5.1 按 ANSI 解析 | 恢复 BOM，见 `docs/pitfalls.md` §13 |
「代码更新了、文本没变」 | PCK 没重建 / 手工拷了旧 PCK | `build_pck.py -c <角色>`；改用 `apply.ps1` |
卡图显示占位图 | 派生图没跑 / 没部署 | `assets_sync.py -c <角色> --apply --deploy` |
卡面显示 `{Xxx}` 原文 | 变量没声明 | 在 `AddExtraArgsToDescription` 里 `description.Add("Xxx", …)` |
卡面数值与实战不符 | 显示值与结算值不同源 | 用 `{CalculatedDamage}` + `CalculatedDamageVar`；`cardspec` 会 warn |
悬停看不到状态 | 缺 `ExtraHoverTips` | `hover_tips.py -c <角色>` |
打包被挡 | 素材有未 `--apply` 的漂移 | 按提示跑 `assets_sync.py --apply` |
部署被挡（PCK 过期） | PCK 与 `assets/` 不一致 | 先 `build_pck.py`，或用 `apply.ps1` |
`import_writing` 报找不到 `character-writing.md` | 该角色还没写文案源 | 属正常跳过（退出 0） |
派生脚本报缺少 Pillow | 解释器没装 Pillow | 装 `pillow`，或设 `STS2_PYTHON` |
推送时 GCM 报 `couldn't create signal pipe` | 沙箱里凭据管理器起不来 | 用 `tools/push.ps1`（走 `GIT_ASKPASS`），不要手敲 `git push` |

更细的踩坑记录（贴图、补丁内联、虚拟 `res://` 路径、能量图标等）见 [`docs/pitfalls.md`](docs/pitfalls.md)。

## 14. 工具速查表

### 编译 / 部署 / 打包

| 工具 | 作用 |
|---|---|
`build.ps1` | 只编译（把 dotnet 状态固定在 `.dotnet-home` / `.nuget`，适配沙箱） |
`apply.ps1` | 素材预检 → 编译 → 重建 PCK → 关游戏 → 部署 |
`deploy.ps1` | 只部署（dll/manifest/pck 按哈希增量 + 素材 `--deploy`） |
`package.ps1` | 出 `dist/<角色>/` 与 `<角色>-<ver>.zip`，内含门禁与 zip 内 PCK 校验 |
`build_pck.py` | 从 `assets/` 构建 PCK（内容哈希驱动，`--check` 只判断） |
`push.ps1` | 用一次性令牌推送，成功后把令牌置 null |

### 设计表 / 内容

| 工具 | 作用 |
|---|---|
`cardspec.py` | 四表解析 + 交叉校验（`--pending` / `--changed` / `--json`） |
`design_check.py` | 表↔代码文本形状、孤儿条目 |
`preflight.py` | 收尾五项呈现检查（默认不阻断，`--strict` 才非 0） |
`tag_implemented.py` | `待实装/待修改` → `已实装`（`--dry-run` 预览） |
`tag_status.py` | 给代码里已存在的条目补状态标记 |
`prune.py` | 删 `待删除`；`--retag` 只补未标记；`--force` 才覆盖 |
`sort_cards.py` / `sort_powers.py` | 按规则重排表 |
`normalize_text.py` | 去中文空格、补句号 |
`fix_sentence_breaks.py` | 非末句补 `<br>` 并同步代码 `\n`（`--apply` 写入、`--check` 只读） |
`gold_tags.py` | 给有悬停详情的词条加 `[gold]` |
`hover_tips.py` | 补 `ExtraHoverTips` |
`fill_templates.py` | 按配额补空样板 |
`card_ids.py` / `power_ids.py` | 生成「中文名 ↔ 类名 ↔ 源文件」对照表 |
`card_stats.py` | 刷新 `cards.md` 顶部配比表（`--check` / `--check-table`） |
`import_writing.py` | 把 `character-writing.md` 转成本地化 JSON + 对话数据表 |
`export_ancient_dialogue.py` | 导出原版先古对话供参考 |

### 素材 / 发布

| 工具 | 作用 |
|---|---|
`assets_sync.py` | 三层哈希清单：`--apply` / `--deploy` / `--prune` / `--source-only` / `--json` |
`prepare_final_cards.py` / `prepare_icons.py` / `prepare_vfx.py` / `prepare_relic_outlines.py` | 各派生脚本（由 `assets_sync` 按需调用） |
`spine_atlas_upgrade.py` | Spine 3.x `.atlas` → 4.x |
`sync_workshop.py` | `--lang` 生成 `workshop.json`；`--content` 同步发行物到工坊 `content/` |
`release_check.py` | 发版一致性检查 |

### 元工具

| 工具 | 作用 |
|---|---|
`_charpaths.py` / `.ps1` | 角色路径解析（改布局只改这里） |
`_jsonio.py` | JSON 信封 / issue / 退出码约定（写新工具时复用） |
`_deps.py` | 依赖检查（当前只有 Pillow） |
`_selftest.py` | 工具契约自查（`--json` 契约 + 文档 code 表同步） |

## 15. 文档索引

| 文档 | 讲什么 |
|---|---|
[`docs/onboarding.md`](docs/onboarding.md) | 新会话接管入口：地图 + 命令链 + 收尾自检 |
[`docs/agent-workflow.md`](docs/agent-workflow.md) | 协作规则：触发式工作、状态标记、版本号、提交、推送、工坊 |
[`docs/card-spec-format.md`](docs/card-spec-format.md) | 卡牌 / 状态 / 机制设计表怎么写，效果句式，悬停文案约定 |
[`docs/relic-spec-format.md`](docs/relic-spec-format.md) | 遗物设计表 |
[`docs/pitfalls.md`](docs/pitfalls.md) | 踩坑记录（补丁、贴图、路径、编码） |
[`docs/tool-json.md`](docs/tool-json.md) | `--json` 信封、issue 字段、`code` 全表、退出码 |
[`docs/spine-conversion.md`](docs/spine-conversion.md) | Spine 3.8 → 4.2 的转换记录 |
[`docs/modding-toolchain-audit.md`](docs/modding-toolchain-audit.md) | 早期工具链审计（历史文档，部分结论已被取代） |

---

## 许可

代码与文档以 [MIT](LICENSE) 发布。游戏本体与任何取自游戏的素材版权归 Mega Crit 所有，
本仓库不包含此类素材。
