# 通用版预发布

下载 `bili-archiver-windows-x64.zip`，完整解压后双击 `Start.bat`。无需安装 Python、FFmpeg 或 Deno。默认在本地打开网页管理。

Docker 用户下载源码 ZIP，复制 `.env.example` 为 `.env` 并设置登录密码，运行 `docker compose up -d --build`。

新增代理地址配置、机器人 Webhook 和大模型诊断模式。默认关闭外部排错，不依赖私人 NAS、Hermes 或固定代理服务。具体功能、限制、配置和验证边界见 README。

已完成 Linux 228 项回归、桌面/手机配置保存（密钥不回显）、24项配置布局状态和8项页面布局检查。便携 ZIP 的组件/程序结构、源码摘要、校验和与无用户数据检查通过。

发布工具补充支持手动创建的空仓库，创建仓库403会显示安全的权限提示；11项发布器专项回归通过。上传仍要求GitHub Token具备目标仓库写权限。

此版标记为预发布：Windows 原生启动和 Docker 构建需以 GitHub Actions 结果为准；本地 Linux 环境没有执行 Windows 程序或 Docker 构建。真实账号登录和下载结果仍受平台及网络环境影响。
