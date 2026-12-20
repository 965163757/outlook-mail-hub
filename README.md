# Outlook OAuth2 Mail Hub

零外部依赖（Python 3.11+ 标准库）的 Outlook / Hotmail OAuth2 批量读信 **Web 面板 + HTTP REST API** 服务。直接兼容四段式账号文本（`email----password----client_id----refresh_token`），支持 **Microsoft Graph API** 与 **IMAP XOAUTH2** 自动双通道切换。

## 特性

- **现代 Web 邮箱界面**：三栏桌面端布局、浅色/深色双主题、账号即时搜索（快捷键 `/`）与分页、文件夹切换（收件箱 / 垃圾箱 / 已发送 / 全部）、HTML 富文本与纯文本阅读切换。
- **验证码自动提取**：自动从主题和正文解析常见验证码，列表与正文顶部提供一键复制。
- **完整 REST API**：支持按邮箱查邮件列表、查最新一封邮件、关键词过滤、临时传入单行账号查询、热重载与在线导入。
- **零第三方依赖**：纯 Python 3.11 标准库运行，开箱即用。

## 快速开始

1. 复制示例文件并填入你的 OAuth2 账号（`outlook.txt` 已被 `.gitignore` 忽略，不会提交到仓库）：

```bash
cp outlook.example.txt outlook.txt
```

2. 启动服务：

```bash
python server.py --host 127.0.0.1 --port 8787
```

3. 浏览器打开 `http://127.0.0.1:8787`。

可选参数：`--file <path>`（默认同目录 `outlook.txt`）、`--host`、`--port`、`--timeout`（默认 `20` 秒）。

## REST API 接口

| 方法 & 路径 | 说明 |
| --- | --- |
| `GET /api/health` | 健康检查与当前加载账号数 |
| `GET /api/accounts?q=&offset=0&limit=100` | 分页 / 关键词搜索已加载邮箱 |
| `GET /api/mail?email=<addr>&folder=inbox&limit=20&q=&protocol=auto` | 获取指定邮箱邮件列表（优先 Graph，失败回退 IMAP） |
| `GET /api/mail/latest?email=<addr>&folder=inbox&q=&protocol=auto` | 仅获取指定邮箱最新一封匹配邮件（附 `codes` 验证码列表） |
| `GET /api/accounts/<email>/messages?folder=inbox&limit=20` | REST 风格获取指定邮箱邮件列表 |
| `POST /api/mail` / `POST /api/mail/latest` | JSON 传参查询（支持传 `email` 或临时传 `account_line` / `client_id`+`refresh_token`） |
| `POST /api/accounts/reload` | 重新从 `outlook.txt` 加载账号 |
| `POST /api/accounts/import` | 批量导入四段式文本（`{"lines": "...", "persist": false}`） |

### 调用示例

```bash
# 拉取指定邮箱最新一封包含验证码的收件箱邮件
curl "http://127.0.0.1:8787/api/mail/latest?email=alice.demo@outlook.com&folder=inbox"

# 拉取最近 10 封含指定关键词的邮件
curl "http://127.0.0.1:8787/api/mail?email=alice.demo@outlook.com&limit=10&q=code"
```
