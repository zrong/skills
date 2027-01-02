# Docker 与系统服务

docker 检查服务端版本、数据根、容器状态与 Compose 项目。images 检查本地镜像标识。services 查看失败单元和运行容器。`logs --item 单元名` 仅取 journal 元数据，不返回消息。`service --item 单元名 --action status` 查询 systemd，指定 `--compose /绝对目录` 查询 Compose。变更可用 start、stop、restart，systemd 还支持 reload。事先核对项目、挂载、镜像、回退版本和流量。执行后重新检查进程与业务健康。

## Compose 版本检查 SDK

消费方在自己的脚本调用 `server_core.compose_release.check_cli(service=默认服务名, image=官方镜像仓库, repo=上游GitHub仓库, suffix=稳定版后缀)` 并用返回值退出。仓库和版本规则由消费方固定，禁止直接使用外部输入。调用方按 `agent_config.find_skill_scripts` 查找本 Skill 并以其 scripts 作为 uv 项目运行消费脚本，普通 API 不依赖此环境。

- 参数为 `--inventory FILE --host NAME --stack DIR --non-interactive`。可选 `--purpose`（默认 default）、`--service`（覆盖 Compose 服务名）、`--current-only`（不访问上游）。DIR 是清单 app 根下单层目录。沿用清单 SSH 身份和严格主机密钥检查，禁止手填 SSH 目标替代清单。
- 远端要求 Linux 或 NAS、Python 3、Docker 和支持 JSON 配置的 Compose。每个服务限一个容器，使用官方镜像名加版本标签或已声明的浮动标签，读取运行镜像的 OCI 版本标签，比较配置、容器和镜像。无健康检查报告 none。拒绝未知版本、非稳定版、目录或服务不符、容器未运行及健康异常。
- 控制端需 curl。仅向固定 GitHub 发布页发送 HEAD，验证首跳属于相同仓库的稳定版标签。退出 0 的 JSON 包含 current、image、image_id、floating、health、status，查上游时另含 latest。up_to_date 表示版本相等，update_available 表示有新版，ahead 表示当前较新，current_only 未查上游。退出 1 的 stage 为 inventory、instance、companion 或 upstream，退出 2 表示参数错误。异常不回显远端正文。
- 不能由版本相等推断摘要相同、镜像已发布或应用可用。涉及变更前由服务 Skill 复查镜像摘要、授权、数据与恢复条件。离线验证见 `scripts/tests/test_compose_release.py`。

服务适配器通过 channels 指定浮动标签，默认 latest 和 stable。仅对支持两段版本的项目启用 short=True，比较时补零。companion=(服务名, 镜像仓库) 要求检查同目录的配套容器，版本不一致或缺失即停止。需要专有实例保护的服务可自行核验当前版本，再调用 latest_release(repo, suffix) 和 compare_release(current, latest)。

## 离线镜像中转

目标主机无法直接拉取时，在控制端确认可信仓库、目标平台、正式版本和该平台的清单摘要。使用私有清单中的单台 Linux 主机或 NAS，确保清单的 tmp 目录已存在且两端有足够空间。控制端与目标端都需要 Docker，目标端需要 Python 3.8+。下列参数由调用方给出。

```bash
uv run --project "$S" python -m server_core.image_transfer --non-interactive \
  --inventory "$INV" --host "$HOST" --purpose "$PURPOSE" \
  --repository "$REPO" --tag "$VERSION" --digest "$DIGEST" --platform "$PLATFORM"
```

- 默认只解析清单和参数，输出 plan。获得镜像变更授权后追加 `--apply` 使用控制端已有的摘要引用。需要联网拉取时另外追加 `--pull`。没有 `--apply` 时不会拉取或连接主机。
- 支持 linux/amd64 和 linux/arm64、数字或 v 加数字开头的版本标签、无端口仓库名。摘要格式为 sha256 加冒号和 64 位小写十六进制数。先用可信发布源核对平台清单，不要把多架构索引、镜像配置或传输包的摘要混用。
- 本地按镜像 ID 导出无标签归档。压缩后经清单 SSH 传送，核对传输 SHA-256、平台、配置和有序文件系统层。containerd 返回清单 ID 时重导出核对配置。目标标签内容一致返回 unchanged，冲突即失败。不要并发改同一标签。
- 退出 0 表示预览或导入完成，1 表示失败，2 表示参数缺失。导入失败可能留下无标签镜像，未经授权不清理。不会更新 Compose 或重启服务。切换前仍需核实实际镜像 ID 和业务版本。
