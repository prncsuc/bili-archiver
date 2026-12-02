# 更新记录

## 20261201.1 · 通用配置与 Windows 便携版

- 以现有视频归档服务为基础整理公开发行版。
- Docker 使用相对路径和用户配置，去掉私人 NAS、代理和事件目录默认值。
- 独立代理/排错连接配置页；支持 HTTP/SOCKS5 地址，普通代理无需 Ninja。
- 可选 Webhook、OpenAI 兼容模型诊断、文件工单；密钥不回显，建议不执行，任务成功由下载流程确认。
- Windows 便携 ZIP 包含 Python、FFmpeg/FFprobe、Deno 和依赖；双击 Start.bat 打开本地网页。
- Windows 路径和播放器 socket 兼容；保留画质/FPS约束、续传、队列、收藏/订阅和字幕阅读。
- 公开版本为预发布；Windows 原生验证和平台下载实测以 CI/发行说明为准。
