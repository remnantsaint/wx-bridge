# wx-team-bridge

将普通微信群中的 @ 提问提交给 StaffDeck 团队项目领导，由团队成员分工执行，取得项目领导的最终汇总后回复原微信群。

本目录是独立的团队版，复用[单员工版](../single-agent/README.md)的微信数据库监听、桌面发送、发送确认及守护机制。微信操作通过 [wechatauto-replica](https://github.com/fanyuantaier/wechatauto-replica) 完成。本文中的“项目根目录”均指本目录 `team/`。

## 环境与安装

- Windows 10/11、Python 3.12 64 位；微信当前验证版本为 4.2.1.11。
- 能以管理员身份运行微信桥接，并保持微信登录、桌面未锁定且可交互。
- 一个有权使用目标团队及其员工的 StaffDeck 登录账号。

双击 `setup.bat`，自动创建本目录的 `.venv`、安装依赖，并仅在配置不存在时复制示例。也可在项目根目录执行：

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item config.example.json config.json
```

已有 `config.json` 时请保留，不要再覆盖。根目录的 truststore wheel 会由 requirements 自动安装，其他依赖需要联网下载。每台电脑应独立创建环境。

`setup.bat` 将安装临时文件固定到 `.venv/.install-tmp`、下载缓存固定到 `.venv/.pip-cache`，避免系统临时目录或缓存不可写造成安装停滞。设置仅对本次脚本生效，不修改系统环境变量。

## 配置网站与登录

编辑 `config.json`，`staffdeck.base_url` 填网站根地址，例如 `https://staffdeck.example.com`，不加 `/api/v1`。

### 方法一：用登录脚本获取访问令牌

双击 `login.bat`，或运行：

```powershell
.\.venv\Scripts\python.exe team_cli.py login
```

输入 `tenant_id`、网站登录用户名和密码。密码隐藏输入，不写入配置或磁盘。脚本调用 `/api/auth/login`，再用 `/api/auth/me` 校验身份，将访问令牌保存在本目录 `out/auth.json`，不会在终端打印令牌。

`tenant_id` 不是团队 ID。可由管理员提供，也可在浏览器登录时按 F12 → Network（网络）→ 找 `/api/auth/login` 请求 → 在请求载荷中查看 `tenant_id`。不要猜测租户 ID。

### 方法二：导入网页已有的访问令牌

适用于公司采用单点登录等场景：登录网页后，F12 → Network → 选择一个 `/api/enterprise/teams` 请求 → Request Headers → Authorization，复制 `Bearer` 后面的访问令牌，然后运行：

```powershell
.\.venv\Scripts\python.exe team_cli.py login --import-token
```

在隐藏输入提示里粘贴；输入完整 `Bearer ...` 也能识别。脚本会校验身份并识别租户 ID。不要把令牌作为命令行参数、截图或聊天消息发送。不要使用员工专属的 `sd_live_` API Key 代替登录令牌。

令牌到期后重新运行登录脚本。程序不保存登录密码，不自动模拟 SSO 或绕过服务端权限。运行中的结果轮询会读取新令牌；若切换为其他账号，应先停止桥接再重新启动。

## 选择团队

1. 双击 `list_teams.bat`，或执行 `python team_cli.py teams`（请使用本项目 `.venv` 的 Python）。
2. 将目标 `team_id` 填入配置，确保团队已设置项目领导。
3. 配置 `wechat.at_keywords` 后，按下文启动微信桥接。

列出团队只证明读取接口可用；成员的使用和执行权限仍由 StaffDeck 检查。

## 微信运行

设置 `wechat.at_keywords` 为其他群成员 @ 机器人时显示的名称，支持多个群昵称。无需逐个填写微信群名。

### 限制允许提问的人

在 `wechat` 中配置发送者允许名单：

```json
"sender_allowlist": {
  "enabled": true,
  "wxids": ["wxid_manager_example"]
}
```

`wxids` 填消息数据库中的发送者微信内部 ID，通常以 `wxid_` 开头，不是昵称、备注名或个人资料中可修改的微信号。只放经理的 ID，就只有经理的 @ 提问会提交团队；其他人不提交、不回复。此名单适用于机器人监听的所有群，账号改昵称不影响判断；自测消息也不能绕过名单。

不知道 ID 时，可先开启限制并将 `wxids` 留为 `[]`，让经理在群里 @ 机器人发送一句话，然后查看 `out/bridge.log` 中的 `[access-denied]`，按群名和提问者名称核对该行的 `wxid=`。确认身份后填入配置并重启。被拦截的提问不会补答，需要重新提问；名单开启且为空时不响应任何人。

新示例默认开启限制，名单为空；已有配置没有此字段时保留原来的不限制行为。显式设置 `enabled: false` 可恢复所有人提问。修改配置后用停止脚本停止，再重新启动；已经在 StaffDeck 执行的任务不会因此自动取消，但重启恢复的待发送回复会按新名单检查。

双击 `start_bridge.bat` 并允许管理员权限；后台没有 Python 窗口是正常现象。停止时双击 `stop_bridge.bat`。停止只针对本项目，正常退出不再重启，异常退出仍自动重试。

不要同时运行单员工版与团队版操作同一微信桌面。两者共用微信桥接的单实例端口 47321；团队版守护使用独立端口 47322，团队请求处理使用端口 47324。

## 会话、任务与恢复

- 本地按网站、租户、登录账号、团队、微信群和发送者微信 ID 绑定独立的团队 TL 会话；标题尽量显示“群名 · 提问者 · TL 对话”。
- 团队共享黑板与团队上下文仍由 StaffDeck 管理。独立会话不等于团队内部知识隔离；所有微信群提问均使用配置的同一个登录账号权限，微信 ID 不构成 StaffDeck 用户授权。
- 当前整体问答和发送串行排队；一个团队任务长时间执行时，后续问题会等待。本版不承诺高并发吞吐量。
- 有 `team_run_id` 的版本等待同一会话中匹配的 `team_synthesis=true` 最终消息，过滤其他运行的消息，不把“已安排任务”当成最终答复。
- 旧版仅返回任务 ID 时，逐个跟踪任务；全部完成后将对应报告交给原项目领导汇总。此兼容路径会额外调用一次项目领导。
- 轮询超时只结束一次等待窗口，桥接会继续等待同一任务，不重新派发。查询时临时网络中断或令牌失效会保留任务，重新登录后可以继续查询。
- 团队 POST 未提供客户端幂等契约。提交前会记录状态，若发送后连接中断或程序崩溃，标记为“提交结果未知”并要求站内人工核对，绝不盲目重发。此类情况当前没有自动修复功能，也不承诺严格一次执行。
- 成员等待补充信息、升级人工或执行失败时，返回清楚的处理提示。当前需要在 StaffDeck 站内补充和继续；不会自动把微信下一条消息当作任务补充，也不会在站内完成后主动补发该已返回提示的旧请求。
- `out/team_state.json` 保存任务、会话和已取到的答案；`out/pending_reply.json` 保存待发送回复。发送失败会重试并检查微信数据库，重启后尝试恢复，可能仍有极端重复或未确认情况。

## 文件与排查

`team_cli.py` 提供登录和团队列表；`team_client.py` 对接团队接口；`bridge.py` 监听微信群；`send_worker.py` 操作微信界面；`supervisor.py` 负责守护。`setup.bat`、`login.bat`、`list_teams.bat` 是安装与账号配置入口，`start_bridge.bat`、`stop_bridge.bat` 是运行入口。

日志在 `out/bridge.log`、`out/stdout.log`、`out/supervisor.log`。HTTP 401 时重新登录；HTTP 403 时检查账号对团队和员工的权限；接口格式不兼容时核对公司部署版本。认证失败不会自动切换到单员工 API，也不会禁用 TLS 验证。

`config.json`、`out/`（含账号访问令牌）、`tmp/`、`.venv/`、聊天数据和密钥缓存均只供本机使用，已加入 `.gitignore`。分享源码时使用示例配置；不要把运行目录整体公开上传。

## 接口依据

按 StaffDeck 原版的 `/api/auth/login`、`/api/auth/me`、`/api/enterprise/teams/{team_id}/tl/chat`、任务详情、团队会话消息及普通会话标题接口实现。参考 [团队接口源码](https://github.com/OpenBMB/StaffDeck/blob/main/backend/app/api/teams.py)、[登录接口](https://github.com/OpenBMB/StaffDeck/blob/main/backend/app/api/auth.py)、[最终汇总实现](https://github.com/OpenBMB/StaffDeck/blob/main/backend/app/teams/wakeup.py)。

不同版本的鉴权、任务字段或汇总机制可能需要适配。

## 来源与许可证

微信自动化依赖 wechatauto-replica，采用 Apache License 2.0；参考其 [许可证](https://github.com/fanyuantaier/wechatauto-replica/blob/main/LICENSE)。随包提供的 truststore 0.10.5 wheel 采用 MIT 许可证，原始许可证保留在 wheel 的 `truststore-0.10.5.dist-info/licenses/LICENSE`。本项目自有代码暂未指定开源许可证。本项目使用非官方个人微信自动化方式，存在客户端兼容、桌面状态和账号受限风险。
