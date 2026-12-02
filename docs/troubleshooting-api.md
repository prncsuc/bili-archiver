# 可选排错接口

自动重试完成后，未解决任务生成持久化故障工单。默认关闭外部发送。每个工单有唯一 `task-<ID>-<随机ID>`；重试任务关闭旧工单。数据库中部分旧字段仍叫 `hermes_*`，只是兼容命名，不要求安装 Hermes。

## Webhook 请求

`POST <配置的Webhook URL>`，`Content-Type: application/json`；配置 Token 时使用 `Authorization: Bearer ...`。`Idempotency-Key` 为 `工单ID:revision`，接收端须去重；网络失败最多自动发送3次，间隔逐次增加，可在任务详情手动重新发送。

```json
{
  "schema": 1,
  "id": "task-12-0123456789abcdef",
  "revision": 1,
  "task_id": 12,
  "platform": "youtube",
  "category": "access_403",
  "source": "https://www.youtube.com/watch?v=VIDEO_ID",
  "state": "open",
  "errors": ["HTTP Error 403"],
  "recent_logs": [{"ts": 0, "message": "已隐藏资源链接"}],
  "successful_resources": ["cover"]
}
```

接收端返回2xx和可选 JSON：

```json
{"state":"dispatched","summary":"工单已接收，等待排查"}
```

`state` 可为 `dispatched`（接收）、`agent_finished`（诊断结束）、`dispatch_failed`（失败）。发送成功只说明接口接收，不代表视频已经修复。Discord/飞书等消息机器人不一定接受这个工单结构，需要一个适配服务将它转换为相应消息格式。

## 异步回执

使用应用网页同等的 Basic 认证调用：

`POST /api/repairs/<工单ID>/receipt`

```json
{"state":"agent_finished","summary":"已检查上游访问限制，建议更新本平台Cookie后重试"}
```

回执只更新排错状态，不能直接把任务标记为成功。重试走已有 `POST /api/tasks/<ID>/retry` 接口；读取 `GET /api/tasks/<ID>` 的真实任务状态确认结果。不要将应用认证密码发送给大模型。若不需要回调，可由应用定期状态页查看 Webhook 首次返回的接收状态。

## 模型模式

调用 `<Base URL>/chat/completions`，非流式 OpenAI 兼容协议。发送上面的脱敏工单，响应 `choices[0].message.content` 作为文本展示。模型只给建议；不执行 shell、不删除文件、不降低画质、不自动关闭故障。日志中恶意内容被视为不可信输入。费用按你配置的模型服务计费，默认不启用。

## 文件模式

工单写入 `data/support/outbox/<ID>.json`，供可选本地机器人读取。回执可通过上述 HTTP 接口写回。旧 NAS 的宿主机派单脚本不是通用版的运行依赖，不会自动安装 cron 或扫描宿主机凭据。
