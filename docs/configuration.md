# 配置

环境变量提供启动默认值；普通偏好写入 `data/settings.json`，连接配置写入 `data/connections.json`。连接配置页保存的值优先于环境默认值。修改启动项后重启服务。

| 配置 | 默认/用途 |
|---|---|
| BA_HOST | 本机源码/Windows 默认 `127.0.0.1`；Docker `0.0.0.0` |
| BA_PORT | 8791 |
| BA_WEB_USER / BA_WEB_PASSWORD | 网页 Basic 认证；监听非本机地址时必须有密码 |
| BA_DATA_DIR | 运行数据目录；Windows 默认解压目录/data，Docker /data |
| BA_DOWNLOAD_DIR | 成品目录；Windows 默认解压目录/downloads，Docker /downloads |
| BA_ALLOWED_ROOTS | 允许写入/浏览的根目录；Linux 冒号分隔，Windows 分号分隔；默认仅下载目录 |
| BA_MOUNT_GUARDS | 可选的受保护共享根目录，使用相同分隔符；共享为空时拒绝写入，避免挂载掉线误写 |
| BA_MIN_FREE_GB | 发布入口默认2GB，可在网页修改 |
| BA_PROXY | HTTP/HTTPS/SOCKS5/SOCKS5H 代理地址，空为直连 |
| BA_REPAIR_MODE | off / webhook / llm / file |
| BA_REPAIR_WEBHOOK / BA_REPAIR_WEBHOOK_TOKEN | 自建机器人地址与可选令牌 |
| BA_LLM_BASE_URL / BA_LLM_MODEL / BA_LLM_API_KEY | OpenAI 兼容接口；Base URL 一般以 /v1 结尾 |
| BA_POT_URL | 可选 bgutil PO Token 服务地址；provider 插件已内置，服务本身需另行部署 |
| BA_AUTO_UPDATE | 发布默认0；1允许应用在空闲时更新下载内核，依赖pip及外网；Windows launcher 支持退出码3后重启 |
| BA_UPDATE_HOURS | 自动检查间隔，默认12小时 |
| BA_NINJA_API / BA_NINJA_TOKEN | 可选 Ninja 管理器适配，普通代理无需配置 |
| BA_NINJA_IDLE_STOP | 只停止本服务启动的 Ninja 内核，默认300秒空闲 |
| BA_EVENTS_FILE | 可选本地事件文件路径，不设置时保存在 data/events.json |
| BA_PREVIEW_RENDER | Linux AMD VAAPI 可选 render 节点；不设置使用软件预览 |

代理、Webhook、模型服务应使用你信任的地址。修改代理时如果尚有活跃解析/下载，接口返回409，待任务空闲后再保存。保存新连接配置不会重新发送已完成的模型请求；需要时在失败任务详情点“重新发送诊断工单”。

备份 `data/`、下载目录、`.env` 或 `config.json`。`data/` 含账号凭据，不上传到公开仓库。Windows 在便携包中修改配置，建议避开 Program Files 等只读目录。
