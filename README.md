# MoliCI

MoliDuo 的集中 CI。业务仓库保持私有，检查、自动合并和镜像构建都由本仓库的 [ci 工作流](https://github.com/MoliDuo/MoliCI/actions/workflows/queue.yml) 执行。服务通过后输出私有 GHCR 镜像。客户端和规范库通过后回写主分支状态。

## 开发者怎么用

从 GitHub 最新的 `main` 创建新分支，正常推送即可。分支名无需特定前缀。**推送新分支就表示准备自动合并**。暂存工作时把最新提交标题写成 `WIP: ...`。已经有 PR 时，请把 PR 改成草稿或在 PR 标题前写 `WIP:`。

```sh
# 在业务仓库中执行，origin 指向 GitHub。
git fetch origin main
git switch -c fix/example origin/main
# 提交后
git push -u origin HEAD
```

1. 业务仓库的 `Notify MoliCI` 在推送后立即请求 MoliCI 检查该项目。它不拉代码或执行测试。GitHub 分配运行器和同一项目的队列可能带来等待。另有每小时一次的漏报补查。每个项目一次处理一个 PR，不同项目可以并行。发现新分支时用最新提交的标题和正文开 PR。已有 PR 会保留人工编辑的标题和描述。
2. 在私有 PR 查看 `MoliCI / ci-gate`。检查使用 GitHub 生成的临时合并提交，先核对它的两个父提交，再执行历史密钥扫描、更新日志校验和对应平台的检查。
3. 检查通过后，独立任务重新读取 PR、审查意见、基线和文件树，按受测分支提交号发起 squash merge。GitHub 的合并接口锁定分支头。基线在请求期间仍可能被其他写入改变，合并后再核对父提交和文件树，发现不一致会阻止发布。请避免手工改写 `main`。
4. 合并后重新拉取准确的 `main` 提交，重复检查，构建并验证生产镜像。MoliCashier 还要验证前端包体积、数据库迁移、对象存储、`/healthz` 版本和浏览器冒烟测试。通过后直接推送这一份镜像，标签为完整的合并提交号。
5. 在私有合并提交查看 `MoliCI / image`。成功状态中记录 `ghcr.io/moliduo/项目镜像名@sha256:...`。发布失败时合并已完成，修复后可重新验证。首次发布时的空镜像 `visibility-check` 仅用来验证包的可见性。

接入时已有的分支名一直排除。已关闭未合并的 PR 不会被重新打开。只处理同仓库、目标为 `main` 的非草稿 PR。自动排除 Dependabot、Renovate、GitHub 合并队列分支和其他机器人创建的 PR。修改业务仓库 `.github/workflows` 的 PR 需要人工处理。例外仅限接入分支新增与模板逐字节匹配的通知文件，和按项目核准摘要的签名发布文件。签名流程也可以单独接入。请用新分支开展下一项工作。

## 接入一个项目

在 [projects.json](projects.json) 的数组中增加一个仓库名，将改动合入 MoliCI 的 `main`。例如，接入第二个可信项目时，可将数组改为下面这样。

```json
["MoliCashier", "MoliTodo"]
```

[Sync projects](https://github.com/MoliDuo/MoliCI/actions/workflows/enroll.yml) 会检查仓库是否私有、默认分支是否为 `main`、是否允许 squash merge。首次接入时，它将存量分支名的哈希自动保存到 `baselines/`，再向业务仓库写入通知密钥，并在 `ci/install-molici-notify` 分支添加 [通知工作流](templates/notify.yml)。推送该文件会触发第一次通知。MoliCI 创建 PR，验证并合并后，后续从这个版本的 `main` 新建的分支就会自动发送通知。

已存在但内容不同的通知文件不会被自动覆盖。同名分支保留给接入流程。重复同步不会重算存量分支清单。移除项目时从清单中删除其名字，并撤销其仓库密钥和通知文件。正在运行的任务需单独取消。移除项目后应轮换共享令牌。

通用模板面向含有 `.nvmrc`、`package-lock.json`、`npm run check` 和 `Dockerfile` 的项目。镜像构建接收 `VERSION` 参数。新服务应提供 `scripts/ci/smoke.sh`，由 Bash 调用，两个参数分别是本地镜像名和提交号。已迁移的服务复用私有仓库中原有的镜像验证命令，无需连接旧平台。含有 `changelog.json` 的项目会校验格式及用户可见变更。其他技术栈、专用数据库或额外测试应先补齐对应模板。接入流程不会关闭项目中原有的工作流。

## 客户端和规范库

MoliMac、MoliSwitch 在 macOS 26 托管机上运行 Swift 检查并验证临时签名包。CashierHelper 在 Linux 上测试发布工具，运行 Gradle 单元测试、lint 和未签名构建。MoliSpec 运行工具和设计资产检查。这四个项目均以 `MoliCI / main` 回报合并后检查结果，不推送容器。客户端正式签名在各自的私有仓库执行，仅在主分支对应提交通过后进行。手动运行客户端 Signed release 仅演练签名。

## 手动触发与重试

在 [Actions](https://github.com/MoliDuo/MoliCI/actions/workflows/queue.yml) 选择 Run workflow，或使用以下命令。失败的同一版本不会在下次扫描反复重试。推送新提交或编辑 PR 标题及正文会重新检查。

```sh
# 立即扫描
gh workflow run queue.yml -R MoliDuo/MoliCI -f project=MoliCashier
# 重试失败或被阻止的 PR
gh workflow run queue.yml -R MoliDuo/MoliCI -f project=MoliCashier -F retry=true
# 重新验证并发布当前 main，跳过 PR 合并
gh workflow run queue.yml -R MoliDuo/MoliCI -f project=MoliCashier -F release=true
```

## 通知密钥

通知使用仅限 **MoliDuo/MoliCI** 的细粒度 Token，授予 Actions 读写和默认 Metadata 读取。原始值只需在 MoliCI 的 `ci` 环境密钥 `MOLICI_NOTIFY` 设置一次。同步任务用各仓库的公开密钥加密后，写入对应仓库的同名 Actions Secret。GitHub App 私钥不会分发。通知只携带项目名，MoliCI 重新从清单和 GitHub API 读取受信任配置及真实分支状态。

密钥有独立副本。到期前生成新的 Token，更新环境密钥，手动运行 **Sync projects**，确认成功后撤销旧 Token。仅传入项目名就能触发检查，但该 Token 的 GitHub 权限还可管理 MoliCI 的工作流运行。只允许受信任的仓库写入者使用它。

## 权限和隐私

- 专用 GitHub App 在组织内安装一次。需要 Contents、Pull requests、Commit statuses、Secrets 和 Workflows 读写权限。仓库变量 `APP_CLIENT_ID` 和 `APP_SLUG` 标识该 App。私钥仅放在限 `main` 的 `ci` 环境密钥 `APP_PRIVATE_KEY`，不要把它放在业务仓库。
- 每个任务申请仅对当前项目有效的临时令牌。检查和构建仅用只读令牌获取代码，凭据不写入 Git 配置。合并任务独立运行，不执行业务代码。推送 GHCR 使用 MoliCI 工作流本身的 Packages 权限。
- MoliCI 公开。项目名、工作流、运行时间和步骤可见。原始构建输出被丢弃，不上传源码、测试附件或依赖缓存。只接入信任所有写入者的项目。能写入的代码仍可能主动外发信息。保护 MoliCI 的写权限，切勿为外部 PR 接入特权工作流。GitHub 提醒[给公开仓库授权私有包可能影响 fork 的访问范围](https://docs.github.com/en/packages/learn-github-packages/configuring-a-packages-access-control-and-visibility)。
- [计划任务](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule)可能延迟，公开仓库长期无活动时可能停用。排查时先检查工作流是否启用、App 安装范围和环境密钥，再在可信环境复现失败步骤。

## 本地检查

```sh
actionlint
actionlint templates/notify.yml
shellcheck scripts/*.sh
PYTHONPATH=scripts python3 -m unittest discover -s tests
```
