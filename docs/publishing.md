# 发布维护说明

本项目附带纯 Python GitHub API 发布器，不依赖 Git/gh。普通用户下载使用不需要 GitHub Key。

维护者先执行：

```sh
python scripts/check_source.py
python scripts/build_windows.py
python scripts/verify_windows.py
python scripts/package_source.py
```

在环境变量 `GITHUB_API_8845` 中提供 Token，或传入只在本机保存的 `.env`：

```sh
python scripts/publish_github.py --env-file /path/to/private.env
```

需要账号创建公开仓库、Contents 写入、Workflows 写入和 Release 上传权限。Fine-grained Token 使用 API 创建仓库涉及 **Administration: write** 及正确的仓库访问范围；仅能读取账号身份不代表可创建仓库。

如果 `POST /user/repos` 返回403，可在 GitHub 页面创建同名的 **Public** 仓库，再继续使用原发布命令。空仓库和勾选初始化 README 的仓库均可；发布器只在确认没有任何提交时初始化 README，不会重置非空仓库的分支。

在 https://github.com/settings/personal-access-tokens 编辑保存为 `GITHUB_API_8845` 的 Token，确认 Resource owner 是本人账号，Repository access 包含新建仓库，Repository permissions 中 **Contents** 和 **Workflows** 均为 **Read and write**。使用已有仓库的这条路径不需要另外开放创建/删除仓库权限。Classic PAT 对公开仓库至少需要 `public_repo` 和 `workflow`。不要把 Token 发到聊天；若重新生成，将新值只写到私有 `.env` 后再运行。

403也可能是账号策略或限流。发布器仅打印已识别的 GitHub 错误类别与权限/限流提示头，不打印原始响应、Token 或请求认证头；未打印的错误原因不能凭状态码判定。

发布器先核对源文件白名单及 `dist/SOURCE-MANIFEST.json`，随后使用 Token 所属账号的 `bili-archiver` 仓库，提交源码并上传带校验和的预发布版本。可通过 `--repository` 换名字，通过 `--check-only` 只检查身份和本地包。

不改变已有私有仓库的可见性，不强推分支，不覆盖同名但摘要不同的附件或指向不同提交的版本标签。失败后可以再次执行，已存在且一致的文件/附件会复用。**更改源码后应使用新版本标签发布，不原地覆盖已有发行包。**

发布成功写入本地 `dist/PUBLISH-RESULT.json`，包含仓库 URL、Release URL 和提交。Token 不写入报告、源码或日志。Windows 原生启动及 Docker 构建结果在 GitHub Actions 中查看；上传成功不等于这些 CI 作业通过。
