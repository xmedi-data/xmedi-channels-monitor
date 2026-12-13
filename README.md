# xmedi-channels-monitor · 视频号作品监控

定时监控指定微信视频号的作品更新，新作品自动归档到 SQLite，并可通过 Webhook、Server酱或邮件推送通知。

数据来自 [极媒数据](https://www.xmedi.cn) 开放 API（微信视频号数据接口），按次计费、成功才扣费。

## 解决什么问题

- 需要持续跟踪一批视频号（竞品、达人 KOL、客户账号）的发布动态，不想人工刷。
- 新作品需要落到自己的数据库里做归档，后续做数据分析或接入 AI 流程。
- 作品发布后想第一时间收到通知（Webhook / 微信 / 邮件）。

## 运行效果

以下为本机真实运行输出（监控「人民日报」）：

```
2026-12-13 15:31:14 INFO 账户余额：500 分
2026-12-13 15:31:17 INFO 「人民日报」发现 15 条新作品

视频号「人民日报」发布新作品
标题：……
发布时间：2026-12-13T07:07:24Z
数据：点赞 17 / 评论 1 / 收藏 32 / 转发 14
作品 ID：15075550327114369156

2026-12-13 15:31:17 INFO 本轮完成：新作品 15 条，费用 0 分，错误 0 个
```

第二轮（同一批作品已在库里）：

```
2026-12-13 15:31:26 INFO 「人民日报」无新作品（检查 15 条）
2026-12-13 15:31:26 INFO 本轮完成：新作品 0 条，费用 0 分，错误 0 个
```

真实接口返回示例见 [examples/](examples/)。

## 支持平台

本仓库专注**微信视频号**。公众号文章监控见姊妹仓库 [xmedi-wechat-monitor](https://github.com/xmedi-data/xmedi-wechat-monitor)；抖音/小红书等平台数据接口见[极媒 API 目录](https://www.xmedi.cn/catalog)。

## 架构

```
cron/计划任务/常驻进程
        │
        ▼
   monitor.py ──► xmedi_client.py ──► 极媒 API（api.xmedi.cn）
        │                                    │
        ▼                                    │ 按次计费
   storage.py（SQLite 去重/归档）             │ 成功才扣费
        │                                    │
        ▼                                    │
   notify.py（Webhook / Server酱 / 邮件）◄───┘
```

调用的极媒接口：

| 用途 | 接口 | 说明 |
| --- | --- | --- |
| 搜索视频号 | `wechat.channels.search` | 按关键词搜号，返回候选 channel_id 与昵称，首次配置时用 |
| 解析视频号 | `wechat.channels.resolve` | 用分享短链 / sph 短号获取 channel_id（不支持按昵称反查） |
| 账号信息 | `wechat.channels.profile` | 昵称、粉丝数等 |
| 作品列表 | `wechat.channels.feeds` | 每轮监控调用，返回里直接带点赞/评论/收藏/转发数 |
| 余额查询 | `account.balance` | 免费，启动时自检 |

互动数说明：作品列表接口的返回里已包含 `like_num` / `comment_num` / `fav_num` / `forward_num`（实测与逐条拉取 `feeds/metrics` 的数值一致），程序入库时一并保存，**不需要再为每条作品额外调用接口**。需要注意这是拉列表时刻的快照，不会随后续涨跌自动更新。

## 安装

要求 Python 3.8+，仅一个依赖 PyYAML。

```bash
git clone https://github.com/xmedi-data/xmedi-channels-monitor.git
cd xmedi-channels-monitor
pip install -r requirements.txt
```

## 配置

1. 在 [xmedi.cn](https://www.xmedi.cn) 注册并创建 API Key（控制台：https://www.xmedi.cn/console）。
2. 设置环境变量（Key 不写入任何文件）：

```bash
# Windows PowerShell
$env:XMEDI_API_KEY = "xm_live_..."
# macOS / Linux
export XMEDI_API_KEY="xm_live_..."
```

3. 复制 `config.example.yaml` 为 `config.yaml`，填入要监控的视频号。

不知道视频号的 `channel_id`？两种办法：

```bash
# 只知道名字：按关键词搜，从候选里挑（昵称可能重名）
python monitor.py --search "视频号名称"

# 手里有分享短链或 sph 短号：直接解析，结果唯一
python monitor.py --resolve "https://weixin.qq.com/sph/xxxxxx"
```

会打印 `channel_id`（finder username，`v2_` 开头、`@finder` 结尾），复制进 `config.yaml` 即可。解析接口不支持按昵称反查，按名字找号请用 `--search`。

## 运行

```bash
# 持续运行（按 config.yaml 的 interval_minutes 轮询，默认 30 分钟）
python monitor.py

# 只跑一轮（配合 cron / Windows 计划任务）
python monitor.py --once
```

## 定时运行

**Linux cron**（每 30 分钟）：

```
*/30 * * * * cd /opt/xmedi-channels-monitor && XMEDI_API_KEY=xm_live_... /usr/bin/python3 monitor.py --once >> monitor.log 2>&1
```

**Windows 计划任务**：程序 `python.exe`，参数 `monitor.py --once`，起始位置填仓库目录，触发器按需设置；在系统环境变量中配置 `XMEDI_API_KEY`。

## 错误处理与日志

- 单账号失败不影响其他账号，错误计数写入日志。
- 余额不足（`INSUFFICIENT_BALANCE`）时监控主动停止并提示充值，避免无效轮询——失败调用不扣费。
- 通知发送失败只记警告，不影响归档。`notified=1` 表示「通知流程已执行」，不代表消息一定送达。
- 每轮处理顺序：先落库，后通知。作品先写入 SQLite，通知失败不影响归档。
- 所有作品落库前以 `feed_id`（object_id）去重，重复轮询不会产生重复记录或重复通知。

## 使用限制

- 每次接口调用按次计费，费用见响应 `meta.cost_fen`（单位：分）；价格以[官网](https://www.xmedi.cn)为准。
- 作品列表接口返回视频号近期作品，监控粒度受轮询间隔影响，高频需求请调小 `interval_minutes` 并注意成本。
- 仅采集公开内容，请遵守相关平台规则与法律法规。

## 相关链接

- 极媒数据官网：https://www.xmedi.cn
- API 文档：https://www.xmedi.cn/docs
- 视频号数据 API 介绍：https://www.xmedi.cn/catalog/channels
- MCP / AI Agent 接入：https://github.com/xmedi-data/xmedi-mcp

## 许可证

MIT，见 [LICENSE](LICENSE)。
