# agent_config.toml 与 Skill 查找共享模板

这是供仓库内及业务仓库新 skill 复用的配置发现与跨 Skill 查找模板，不是可单独安装的 skill，也不是运行时公共包。

本目录提供两类可复制资源：

- `scripts/agent_config.py`：`agent_config.toml` 配置发现/加载实现 + 跨 Skill 目录/脚本查找实现（要求 Python 3.13+）
- `agent_config.example.toml`：新 skill 的配置示例骨架

## 1. 配置文件（`agent_config.toml`）查找顺序

未显式指定配置文件时，`scripts/agent_config.py` 按以下顺序查找，命中第一个文件后停止：

1. 当前工作目录的 `agent_config.toml`
2. skill 根目录的 `agent_config.toml`
3. 从当前工作目录向上找到的最近 Git 根目录中的 `agent_config.toml`
4. 全局 `~/.agents/agent_config.toml`

显式传入 `path` 时只读取该文件。相对路径基于 `cwd`（默认为当前工作目录）解析；文件不存在时直接报错，避免静默忽略拼写错误。

## 2. 跨 Skill 查找与公共库复用

当一个业务 skill 需要复用其他 skill（例如 [`zrong/skills`](https://github.com/zrong/skills) 中的 `filebrowser`、`media-use`、`object-storage`）时，按场景采用以下两种标准方式，**严禁在代码中硬编码 `../../..` 或 `parents[N]` 等跨仓库磁盘相对路径**：

### 方式 A：Python 包级复用（推荐通过 `uv` + GitHub 子目录依赖）

如果当前 skill 在 Python 代码中直接 `import` 公共库（如 `filebrowser_transfer`），优先在 `scripts/pyproject.toml` 中通过 GitHub 链接声明依赖：

```toml
[project]
name = "my-skill"
version = "0.1.0"
requires-python = ">=3.13"
dependencies = [
    "filebrowser-transfer",
]

[tool.uv.sources]
filebrowser-transfer = { git = "https://github.com/zrong/skills.git", subdirectory = "filebrowser/scripts" }
```

### 方式 B：CLI 子进程编排调用（使用 `find_skill_scripts`）

如果当前 skill 通过子进程调用外部 skill 的 CLI（如 `uv run --project <scripts_dir> ...`），使用 `agent_config.find_skill_scripts(skill_name, marker="pyproject.toml")` 动态解析目标 `scripts/` 目录。查找优先级为：

1. 显式环境变量：`<SKILL_NAME>_SKILL_DIR`（例如 `FILEBROWSER_SKILL_DIR`、`OBJECT_STORAGE_SKILL_DIR`）
2. 当前工作目录挂载点：`<cwd>/.agents/skills/<name>`、`<cwd>/.claude/skills/<name>`、`<cwd>/skills/<name>`
3. 当前 Git 根目录挂载点：`<git_root>/.agents/skills/<name>`、`<git_root>/.claude/skills/<name>`、`<git_root>/skills/<name>`
4. 调用方传入 `skill_dir` 且其父目录名为 `skills` 时，检查同级 `<name>/scripts/`（包括 Hermes 独立安装）。
5. 用户全局挂载点（对应 `npx skills add https://github.com/zrong/skills -g`）：`~/.agents/skills/<name>`、`~/.claude/skills/<name>`

所有候选路径均自动跟随符号链接（`resolve()`）并校验 `marker`（默认为 `pyproject.toml`）存在。

## 3. 接入新 skill

将模板复制到新 skill 自己的 Python 包或 `scripts/` 目录中，例如：

```text
my-skill/
└── scripts/
    ├── my_skill/
    │   ├── __init__.py
    │   ├── agent_config.py   # 从本目录 scripts/agent_config.py 复制
    │   └── cli.py
    └── pyproject.toml        # 必须声明 requires-python = ">=3.13"
```

不要在 skill 运行时代码中直接导入仓库的 `shared` 目录。skill 可能被单独复制或安装到其他电脑，自带实现才能保持可移植。

同时将 `agent_config.example.toml` 复制到 skill 根目录，将 `[example-skill]` 替换为实际 skill 名称，并删除不适用的示例字段。这个文件只描述该 skill 支持的 section；用户可以将 section 合并进包含其他 skill 配置的项目级或全局文件。

典型调用：

```python
from pathlib import Path

from .agent_config import find_skill_scripts, load_section

SKILL_DIR = Path(__file__).resolve().parents[2]

config, config_path = load_section(
    "my-skill",
    SKILL_DIR,
    missing="raise",
)
fb_scripts = find_skill_scripts("filebrowser", skill_dir=SKILL_DIR)
```

配置可选时使用默认的 `missing="empty"`，没有找到文件会返回 `({}, None)`。配置是运行前提时使用 `missing="raise"`，并由 CLI 将 `ConfigNotFoundError` 转换为清晰的用户提示。

如果 CLI 提供 `--config`，将其值作为 `path` 传入。日志或 `doctor --json` 应报告实际命中的 `config_path`，但不得输出密钥值。

## 4. 鉴权字段

单个静态 API 密钥统一使用 `api_key`，环境变量名使用 `api_key_env`。服务称为 API token 的长期凭据也使用这两个本地字段。多服务配置应使用子表，每个服务有自己的 `api_key` / `api_key_env`。

保留第三方协议要求的 header、query 参数和 SDK 字段；例如本地 `api_key` 可发送为 Joplin 的 `token` query 参数。OAuth/session token、应用 ID/secret、密码、云厂商 AK/SK 使用其专用名称。

模板的直接密钥为空，环境变量名为占位值。代码应实现并记录读取优先级，缺少凭据时在请求前报错。字段改名应同步脚本、文档、测试和实际配置，并保留已有凭据值；旧名称应提示用户迁移。

## 5. SKILL.md 兜底说明

新 skill 的 `SKILL.md` 应包含类似说明：

```markdown
配置查找顺序为：当前工作目录、skill 目录、当前 Git 项目根目录、
`~/.agents/agent_config.toml`。也可以通过 `--config PATH` 显式指定；
显式路径不存在时应停止并提示用户修正。
```

配置示例文件应提示用户可将对应 TOML section 合并到项目级或全局配置中。示例只能包含占位值；含密钥的实际 `agent_config.toml` 不应提交到仓库。

## 6. 验证

模板仅使用 Python 3.13+ 标准库，使用 `uv` 运行测试：

```bash
uv run --python ">=3.13" python -m unittest discover -s shared/agent-config/scripts/tests -v
```

复制模板后，应在目标 skill 内保留针对查找优先级、全局兜底、显式路径、缺失策略和跨 Skill 查找的测试。
