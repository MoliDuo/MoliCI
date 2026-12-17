# MoliCI

MoliDuo 的集中 CI。业务仓库保持私有，检查、自动合并和镜像构建都由本仓库的 [ci 工作流](https://github.com/MoliDuo/MoliCI/actions/workflows/queue.yml) 执行。流程在私有 GHCR 镜像和提交状态处结束。

## 开发者怎么用

从 GitHub 最新的 `main` 创建新分支，正常推送即可。分支名无需特定前缀。**推送新分支就表示准备自动合并**。暂存工作时把最新提交标题写成 `WIP: ...`。已经有 PR 时，请把 PR 改成草稿或在 PR 标题前写 `WIP:`。

```sh
# 在业务仓库中执行，github 指向 GitHub。直接从 GitHub 克隆时通常用 origin。
git fetch github main
git switch -c fix/example github/main
# 提交后
git push -u github HEAD
```

1. MoliCI 每 10 分钟扫描一次，GitHub 的计划任务可能延迟。每个项目一次处理一个 PR，不同项目可以并行。发现新分支时用最新提交的标题和正文开 PR。已有 PR 会保留人工编辑的标题和描述。
2. 在私有 PR 查看 `MoliCI / ci-gate`。检查使用 GitHub 生成的临时合并提交，先核对它的两个父提交，再执行历史密钥扫描、更新日志校验、`npm ci` 和 `npm run check`。
3. 检查通过后，独立任务重新读取 PR、审查意见、基线和文件树，按受测分支提交号发起 squash merge。GitHub 的合并接口锁定分支头。基线在请求期间仍可能被其他写入改变，合并后再核对父提交和文件树，发现不一致会阻止发布。请避免手工改写 `main`。
4. 合并后重新拉取准确的 `main` 提交，重复检查，构建并验证生产镜像。MoliCashier 还要验证前端包体积、数据库迁移、对象存储、`/healthz` 版本和浏览器冒烟测试。通过后直接推送这一份镜像，标签为完整的合并提交号。
5. 在私有合并提交查看 `MoliCI / image`。成功状态中记录 `ghcr.io/moliduo/项目镜像名@sha256:...`。发布失败时合并已完成，修复后可重新验证。首次发布时的空镜像 `visibility-check` 仅用来验证包的可见性。

接入时已有的分支名一直排除。已关闭未合并的 PR 不会被重新打开。只处理同仓库、目标为 `main` 的非草稿 PR。自动排除 Dependabot、Renovate、GitHub 合并队列分支和其他机器人创建的 PR。修改业务仓库 `.github/workflows` 的 PR 需要人工处理。请用新分支开展下一项工作。

## 接入一个项目

从 MoliCI 目录执行一次，参数只填仓库名。需要登录有权限管理 MoliCI Actions 变量和读取该项目的 GitHub CLI。

```sh
python3 scripts/enroll.py MoliCashier
```

命令检查仓库是否私有、默认分支是否为 `main`、是否允许 squash merge，自动生成镜像名并对存量分支名取哈希，更新 MoliCI 仓库变量 `PROJECTS`。重复执行不会重新计算排除清单。移除项目时从该变量的 JSON 数组移除对应项。正在运行的工作流需要单独取消。

通用模板面向含有 `.nvmrc`、`package-lock.json`、`npm run check` 和 `Dockerfile` 的项目。镜像构建接收 `VERSION` 参数。若仓库提供 `scripts/ci/smoke.sh`，则用 Bash 调用它，两个参数分别是本地镜像名和提交号。含有 `changelog.json` 的项目会校验格式及用户可见变更。其他技术栈、专用数据库或额外测试应先补齐对应模板。接入命令不会关闭项目中原有的工作流。

## 手动触发与重试

在 [Actions](https://github.com/MoliDuo/MoliCI/actions/workflows/queue.yml) 选择 Run workflow，或使用以下命令。失败的同一版本不会在下次轮询反复重试。推送新提交或编辑 PR 标题及正文会重新检查。

```sh
# 立即扫描
gh workflow run queue.yml -R MoliDuo/MoliCI -f project=MoliCashier
# 重试失败或被阻止的 PR
gh workflow run queue.yml -R MoliDuo/MoliCI -f project=MoliCashier -F retry=true
# 重新验证并发布当前 main，跳过 PR 合并
gh workflow run queue.yml -R MoliDuo/MoliCI -f project=MoliCashier -F release=true
```

## 权限和隐私

- 专用 GitHub App 在组织内安装一次。需要 Contents、Pull requests、Commit statuses 读写权限。仓库变量 `APP_CLIENT_ID` 和 `APP_SLUG` 标识该 App。私钥仅放在限 `main` 的 `ci` 环境密钥 `APP_PRIVATE_KEY`，不要把它放在业务仓库。
- 每个任务申请仅对当前项目有效的临时令牌。检查和构建仅用只读令牌获取代码，凭据不写入 Git 配置。合并任务独立运行，不执行业务代码。推送 GHCR 使用 MoliCI 工作流本身的 Packages 权限。
- MoliCI 公开。项目名、工作流、运行时间和步骤可见。原始构建输出被丢弃，不上传源码、测试附件或依赖缓存。只接入信任所有写入者的项目。能写入的代码仍可能主动外发信息。保护 MoliCI 的写权限，切勿为外部 PR 接入特权工作流。GitHub 提醒[给公开仓库授权私有包可能影响 fork 的访问范围](https://docs.github.com/en/packages/learn-github-packages/configuring-a-packages-access-control-and-visibility)。
- [计划任务](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule)可能延迟，公开仓库长期无活动时可能停用。排查时先检查工作流是否启用、App 安装范围和环境密钥，再在可信环境复现失败步骤。

## 本地检查

```sh
actionlint
shellcheck scripts/*.sh
PYTHONPATH=scripts python3 -m unittest discover -s tests
```
