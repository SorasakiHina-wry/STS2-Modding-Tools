# STS2 多角色 Mod 工作台（通用框架）

这是「Slay the Spire 2」多角色 mod 的**通用框架仓库**：只放**跨角色共用**的文档与工具，
不包含任何角色内容。每个角色是工作区里一个**独立 git 仓库**，互不干扰。

> **第一次来？先读 [`TUTORIAL.md`](TUTORIAL.md)**——那是从零到发版的完整教程（含环境、命令、故障排查、
> 以及「想把工具借到自己项目要改哪里」）。要接手现有角色开发，读 [`docs/onboarding.md`](docs/onboarding.md)。

## 仓库内容

| 目录 | 内容 |
|---|---|
| `TUTORIAL.md` | 详细教程：从空目录到发版，以及移植/裁剪指南 |
| `docs/` | 通用文档：新会话入口（`onboarding.md`）、协作约定（`agent-workflow.md`）、卡牌/遗物设计表格式（`card-spec-format.md`、`relic-spec-format.md`）、踩坑记录（`pitfalls.md`）、工具 JSON 输出约定（`tool-json.md`）、工具链审计（`modding-toolchain-audit.md`）、Spine 转换记录（`spine-conversion.md`） |
| `tools/` | 共享工具：编译/部署/打包（`build`、`apply`、`deploy`、`package`）、PCK 构建（`build_pck.py`）、设计表校验（`cardspec.py`、`design_check.py`、`preflight.py`）、素材三层清单（`assets_sync.py`）、发版检查（`release_check.py`）、推送（`push.ps1`）、`--json` 契约自查（`_jsonio.py`、`_selftest.py`）等 |

## 快速开始

```powershell
cd D:\STS2
$env:PYTHONUTF8='1'
D:\STS2\.python312\python.exe tools\cardspec.py -c saria      # 设计表校验
powershell -ExecutionPolicy Bypass -File tools\apply.ps1 -Character saria   # 编译 + 部署
powershell -ExecutionPolicy Bypass -File tools\package.ps1 -Character saria # 打包发版
```

## 工作区布局

```
STS2/                       本仓库（框架）
├─ TUTORIAL.md              教程
├─ docs/                    通用文档
├─ tools/                   共享工具
├─ <角色名>/                 每个角色一个独立仓库，例如：
│  ├─ saria/                ← 成品角色（工程 + 资源 + 专属文档）
│  └─ talulah/              ← 另一个角色（同构骨架）
├─ dist/                    构建产物（不入任何仓库）
│  ├─ <角色名>/              可直接放进游戏 mods 的目录
│  ├─ <角色名>-<version>.zip
│  └─ workshop/<角色名>/      工坊工作区（workshop.json、封面、content/）
└─ reference-vanilla/       从游戏导出的原版参考素材（不入库）
```

单个角色仓库的结构：

```
<角色名>/
├─ mods-src/<角色名>/       工程：design / src / assets / build / lib / csproj / mod_manifest.json
├─ resources/               美术与 Spine 素材（只入库派生/压缩后的自制素材）
├─ docs/                    该角色专属文档（补丁清单、发版流程等）
├─ .gitignore
└─ README.md
```

## 环境要求

- **.NET 9 SDK**（编译 mod）
- 游戏 **Slay the Spire 2**（默认 `D:\SteamLibrary\steamapps\common\Slay the Spire 2`，
  可用环境变量 `STS2_GAME_DIR` 或 `-p:Sts2GameDir=` 覆盖）
- **Python 3.10+**：工作区自带 `.python312\python.exe`，**已装 Pillow**；
  用别的解释器时需自己装 Pillow，或用环境变量 `STS2_PYTHON` 指过去
- 运行游戏需要 **BaseLib**（Steam 创意工坊依赖；编译用工程 `lib/` 里 vendor 的 `BaseLib.dll`）

## 工具约定

- **选角色**：Python 用 `-c <角色>`，PowerShell 用 `-Character <角色>`；
  默认值来自环境变量 `STS2_CHARACTER`，再退到 `saria`。**多角色工作区请永远显式传参**。
- **路径解析**集中在 `tools/_charpaths.py` / `tools/_charpaths.ps1`（改布局只改这两处）。
- **机器读输出**用 `--json`（`--json=issues` 最常用，`--json-out` 可让工具自己写 UTF-8 文件），
  信封与 `issue.code` 全表见 [`docs/tool-json.md`](docs/tool-json.md)。
- **编码**：`tools/*.ps1` 必须保留 UTF-8 BOM（PowerShell 5.1 按 ANSI 解析无 BOM 文件）；
  Python 侧建议 `$env:PYTHONUTF8='1'`。详见 [`docs/pitfalls.md`](docs/pitfalls.md) §13。

## 许可

代码与文档以 [MIT](LICENSE) 发布。

游戏本体与任何取自游戏的素材版权归 Mega Crit 所有，本框架不包含此类素材。
