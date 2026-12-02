# bili-archiver · 视频资料归档工具

自托管的 Bilibili / YouTube 视频归档工具。支持 Docker 常驻服务和 **Windows x64 解压即用便携版**，在电脑、平板或手机浏览器中管理下载任务。

重点是保存可用的高画质原片，以及后续可检索、可阅读的资料：字幕、封面、简介、评论、弹幕、章节和下载清单。

## 功能与特性

| 功能 | 说明 |
|---|---|
| 画质优先 | 默认优先最高已解析分辨率、帧率，再考虑编码偏好；检测到平台跳过部分格式时会提示并停止视频下载，用户可明确允许降档 |
| 下载后验证 | 用 FFprobe 核对尺寸、帧率和音轨；视频/音频独立下载，默认无损合并。源数据缺失、版权限制或平台没有开放的格式无法凭空补全 |
| B站登录 | 网页显示二维码，用 Bilibili App 扫码；大会员画质取决于本人账号权限 |
| 多平台 | B站、YouTube 为主要支持平台；Twitter/X、TikTok、抖音提供单条视频试用接入，受平台和网络变化影响 |
| 分P与批量 | 先解析再勾选；支持 B站分P、UP主/合集/收藏夹/稍后再看，YouTube 频道和播放列表 |
| 归档订阅 | 保存来源，定期检查新视频；第一次扫描建立基线，自动下载需主动启用；发现条目、入队和完成状态分开保存 |
| 独立队列 | 各平台分别设置下载并发；合并/处理使用独立本地队列，不占网络下载名额 |
| 恢复与续传 | 有限次数自动重试、过期地址重新解析、同档格式恢复；B站续传校验 Content-Range，避免错位拼接 |
| 资料保存 | 字幕 SRT/VTT/TXT、封面、简介和元数据；B站弹幕 XML/ASS、评论 JSON/CSV/HTML；YouTube 可保存字幕、评论和直播聊天记录，具体可用性以平台返回为准 |
| 字幕阅读 | 已下载字幕阅读、搜索、导出 Markdown；从字幕时间戳或章节跳转本地预览 |
| 网页预览 | 原片不变；按需生成省带宽预览片段。普通 CPU 路径可用，Linux AMD VAAPI 为可选进阶配置 |
| 成品与存储 | 文件名含标题/视频ID/分P；检查重复归档；目录白名单、空间门槛、移除记录与删除文件分开处理 |
| 多端界面 | 中文响应式网页；浅色/暗色/跟随系统；后台解析、分页搜索、重连保留输入 |
| 可选排错接口 | 默认只保留日志和工单；可选择机器人 Webhook、OpenAI 兼容模型诊断或文件工单，不依赖特定 NAS 或 Hermes |

## Windows：解压、双击、使用

1. 从 **GitHub Releases** 下载 `bili-archiver-windows-x64.zip`，完整解压到有写权限的目录，例如 `D:\Apps\bili-archiver`。
2. 双击 **`Start.bat`**，程序会启动本机服务并打开 `http://127.0.0.1:8791`。保留启动窗口；按 `Ctrl+C` 停止。
3. 默认 `data/` 保存任务、账号和设置，`downloads/` 保存成品。升级时先退出旧版本，保留这两个目录和自己的 `config.json`。
4. 在网页“设置”下方的 **代理与外部排错** 卡片中填写代理和可选的诊断接口。

便携版包含 Python、FFmpeg/FFprobe、Deno 和 Python 依赖，首次启动不需要安装 Python、Docker 或联网下载运行时。Windows 10/11 x64；暂不提供 32位/ARM 原生版。端口占用会明确提示，不会自动关闭其它程序。

需要修改端口或目录时，将 `config.example.json` 复制为 `config.json` 后修改。绝对路径中的反斜线须转义，或直接用 `D:/Videos`：

```json
{
  "BA_HOST": "127.0.0.1",
  "BA_PORT": "8791",
  "BA_DOWNLOAD_DIR": "D:/Videos",
  "BA_ALLOWED_ROOTS": "D:/Videos;E:/Archive",
  "BA_AUTO_UPDATE": "0"
}
```

本机回环模式可免网页登录密码；如需手机访问，设 `BA_HOST=0.0.0.0` 并设置 `BA_WEB_USER` / `BA_WEB_PASSWORD`，访问电脑的局域网地址。Windows 防火墙也须允许该端口。公网使用建议部署在自己管理的 HTTPS 反代之后。

## Docker

需要 Docker Engine / Docker Desktop 和 Compose v2：

```sh
cp .env.example .env
# 编辑 .env，设置 BA_WEB_PASSWORD
docker compose up -d --build
```

打开 `http://127.0.0.1:8791`，使用 `.env` 中的账号密码登录。查看状态：

```sh
docker compose ps
docker compose logs --tail=100 app
```

- 默认只发布本机端口；要局域网访问，将 `.env` 中 `BA_BIND_ADDRESS` 改为 `0.0.0.0`。
- 默认 `./data`、`./downloads` 为宿主机目录；可用 `BA_DOWNLOADS_HOST` 指向其它磁盘，容器内统一显示 `/downloads`。
- 不使用任何写死的 NAS IP、共享路径、Docker 镜像镜像站或私人事件目录。
- 更新：保留 `.env`、`data/` 和下载目录，拉取代码后重新运行构建命令。应用版本和下载内核版本分开显示。

## 代理：只需要填写地址

在网页设置填写，例如：

```text
http://127.0.0.1:7890
socks5h://127.0.0.1:1080
http://username:password@proxy.example.com:8080
```

也可使用 `BA_PROXY` 环境变量作为初始值。含用户名/密码的代理地址会在配置查询中隐藏，留空输入保持旧值，勾选“清除代理”才删除。

**Docker 内的 `127.0.0.1` 是容器自身**。代理在宿主机时通常填 `http://host.docker.internal:7890`；Linux Compose 已配置 host-gateway。代理必须允许容器连接。

YouTube 使用配置代理；X/TikTok 默认先直连、网络失败时使用代理；B站和抖音默认国内直连，B站部分列表枚举可在网络错误后回退代理。普通代理模式不需要 Ninja Token。已有 Ninja 用户可额外配置管理 API/Token，见[配置说明](docs/configuration.md)。

## 自动排错：机器人还是大模型？

两种都支持，按用途选，**不是启动必需项**：

| 模式 | 需要填写 | 实际行为 |
|---|---|---|
| 关闭（默认） | 无 | 自动重试和日志正常工作；失败工单留在本地 |
| 机器人 Webhook | URL、可选 Bearer Token | 把脱敏工单 POST 给你自己的机器人/运维服务，按它的回执显示进度 |
| 大模型诊断 | OpenAI 兼容 Base URL、模型ID、API Key | 请求 `/chat/completions`，显示原因分析和建议；不会执行命令或自动改系统 |
| 文件工单 | 无 API 参数 | 写入 `data/support/outbox/`；可供 Hermes 或其它本地机器人适配器读取 |

单纯填写大模型 Key 不会让模型获得服务器操作权限。若需要机器人实际修复，应由你控制的 Webhook 服务实施，再回报结果；只有下载任务真正完成才会标为成功。接口结构、重试幂等键和回执见[排错接口](docs/troubleshooting-api.md)。

配置保存在 `data/connections.json`，与源码独立。接口查询只显示 Key 是否已保存；Git 忽略 `data/`、`.env`、`config.json`、Cookie 和数据库。工单只发送错误摘要、最近12条脱敏日志、公开视频链接、资源状态，不发送登录 Cookie、代理凭据或整个文件目录。

## 常用流程

1. **账号**：B站扫码；YouTube/社交平台需要登录时上传对应站点 Netscape 格式 `cookies.txt`。账号状态与平台访问限制分别显示。
2. **下载**：粘贴链接 → 后台解析 → 核对标题、分P和画质 → 勾选要保存的资料 → 提交。
3. **批量/订阅**：从账号/合集入口读取列表并勾选；长期追踪使用归档订阅。
4. **任务**：查看下载/本地处理阶段，失败后只补失败资源；不会重下已完成的资源。
5. **使用资料**：点击成品下载、网页预览、字幕阅读或章节跳转。

## 开发与验证

Python 3.11+（发布便携包使用 3.13），FFmpeg/FFprobe、Deno 位于 PATH：

```sh
python -m venv .venv
# 激活虚拟环境后
python -m pip install -r requirements.txt
python launcher.py
python -m unittest discover -s tests
```

Windows ZIP 的构建入口为 `python scripts/build_windows.py`；依赖来源与 SHA-256 写入包内 `COMPONENTS.json`。GitHub Actions 提供 Windows 启动/测试与便携包构建流程。**具体实测范围见 [发布验证](docs/verification.md)，不把 Linux 上组装 ZIP 等同于 Windows 已现场运行。**

## 限制和项目边界

- 不绕过 DRM、付费权限、会员资格、地区或账号限制；请只下载有权保存的内容。
- “最高画质”是当前账号/平台接口实际可见的格式集合；平台处理未完成、签名/令牌缺失时会提示，不能保证取得平台隐藏的格式。
- YouTube 可能要求 JS runtime、有效 Cookie 或 PO Token 服务；Deno 已随便携包/容器提供，PO Token 服务可选配置，默认不要求运行额外容器。
- X 多视频帖、图文、直播等不是此版的完整归档范围；社交平台为试用接入。
- 本项目不是视频笔记 AI 总结器；字幕阅读与导出不等于语义总结。
- Windows 默认软件预览；Linux VAAPI/温控只在显式配置时启用。不会假设用户拥有某一型号 NAS 或显卡。

## 许可证与第三方组件

项目自身代码使用 MIT；第三方组件保留各自许可证，见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。Windows 包内附 Python 及依赖的许可证、FFmpeg 许可证和来源记录；FFmpeg 为独立命令行组件。
