# wx-bridge

将普通微信群中的 @ 提问转发给 StaffDeck 数字员工，并把回答发送回原群。

本目录是单员工版。需要由项目领导协调多个数字员工时，请使用[团队版](../team/README.md)。本文中的“项目根目录”均指本目录 `single-agent/`。

项目使用本地微信客户端自动化，适用于 Windows。它不是微信官方机器人接口，发送过程会操作微信窗口和剪贴板。

## 功能

- 自动发现群聊，无需逐个配置群名；仅处理群里的指定 @ 提问，不响应私聊。
- 按“数字员工 + 群 ID + 提问者微信 ID”隔离上下文，同一成员后续提问复用原会话。
- StaffDeck 会话标题使用“群名 · 微信昵称”，便于查找。
- 多群消息分别接收，问答和微信发送统一串行排队。
- 保存待发送回复和处理进度，支持失败重试及进程重启后恢复。
- 提供数字员工 Agent ID 查询脚本。

## 环境要求

- Windows 10/11，能够使用管理员权限启动机器人。
- Python 3.12.x（64 位）；当前验证版本为 3.12.2。
- 与 wechatauto-replica 兼容的 Windows 微信客户端；当前验证版本为 4.2.1.11。
- 可访问的 StaffDeck 服务，以及目标数字员工的 API Key。

微信客户端需要保持登录，所在 Windows 会话需保持可交互。锁屏、窗口焦点变化或客户端升级可能影响自动发送。

## 安装

下载或克隆仓库后，在项目根目录打开 PowerShell：

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item config.example.json config.json
```

如果已有 config.json，请保留原配置，不要重复用示例覆盖。每台电脑应单独创建虚拟环境，不要直接复制其他电脑的 .venv 或微信密钥缓存。

每台新电脑或虚拟机都需要安装项目依赖。根目录随仓库提供 `truststore-0.10.5-py3-none-any.whl`，`requirements.txt` 会直接从该文件安装证书校验组件，无需单独下载或手动安装它。其他依赖仍需联网下载。请在项目根目录执行上述命令，并保留这个 wheel 文件。

## 配置

编辑 config.json：

```json
{
  "wechat": {
    "at_keywords": ["数字员工"],
    "self_test_prefix": "",
    "interval": 1.0
  },
  "staffdeck": {
    "base_url": "https://staffdeck.example.com/api/v1",
    "api_key": "YOUR_STAFFDECK_API_KEY",
    "agent_id": "agent_your_agent_id"
  }
}
```

- `wechat.at_keywords`：需要响应的 @ 名称，可以配置多个。群昵称与账号昵称不同时，应填写实际被 @ 的名称。
- `wechat.self_test_prefix`：本账号自测消息前缀，留空表示关闭。正常群成员仍需 @ 机器人。
- `wechat.interval`：消息数据库轮询间隔，单位为秒。
- `staffdeck.base_url`：StaffDeck API 地址，通常以 `/api/v1` 结尾。
- `staffdeck.api_key`：目标数字员工的 API Key，不是微信密钥，也不是网站登录密码。
- `staffdeck.agent_id`：该数字员工的标识。可按下文查询，再填回配置。

无需填写群名。机器人自动发现当前微信账号可读取的群聊，每 30 秒刷新一次群列表。

### 查询 Agent ID

先配置 base_url 和数字员工的 api_key，agent_id 可暂时留空。双击 list_agents.bat，或执行：

```powershell
.\.venv\Scripts\python.exe list_agents.py
```

脚本显示员工名称、Agent ID 和状态，星号表示当前配置使用的员工。查询范围受密钥权限限制，员工专属密钥通常只对应其授权员工；不能将结果理解为网站全部员工。

可选参数：

```powershell
.\.venv\Scripts\python.exe list_agents.py --json
.\.venv\Scripts\python.exe list_agents.py --config "other-config.json"
```

查询脚本只读，不修改配置、不输出密钥，也不要求登录微信。

### HTTPS 证书校验

StaffDeck 请求通过 truststore 使用操作系统原生证书校验；在 Windows 上由 CryptoAPI 构建证书链、获取缺少的中间证书，并保留证书及域名验证。该设置仅作用于 StaffDeck 客户端。

新电脑或虚拟机迁移后，务必使用 `.\.venv\Scripts\python.exe -m pip install -r requirements.txt` 给项目环境安装依赖。仅安装到全局 Python 不会补全 `.venv` 的依赖。

若浏览器可以访问而脚本提示 `CERTIFICATE_VERIFY_FAILED`，先更新项目代码和依赖，再用 `list_agents.py` 验证。若仍然失败，检查系统时间、Python 与浏览器的代理设置，以及 Windows 是否信任所需 CA；公司代理使用的 CA 应由公司 IT 提供。不要通过关闭证书校验或改用 HTTP 处理该错误。

## 运行

### 启动

1. 启动微信并完成登录验证，确认机器人账号已加入需要服务的群。
2. 双击 start_bridge.bat，根据系统提示授予管理员权限。
3. 在群里 @ 配置的名称并提问。

启动脚本会自动定位自身所在目录，不要求固定盘符或文件夹。后台启动后没有控制台窗口是正常现象，可查看 out/bridge.log 和 out/supervisor.log。

需要观察控制台输出时，在项目根目录打开管理员 PowerShell：

```powershell
.\.venv\Scripts\python.exe supervisor.py
```

supervisor.py 只在桥接进程异常退出后自动重试；正常退出或按 Ctrl+C 停止后不再重启。重复启动不会创建多个守护实例。当前未配置开机自启。

### 停止

双击 stop_bridge.bat 并按系统提示授予管理员权限。停止脚本会先通知守护进程停止，并回收本项目的桥接和发送子进程，不会结束其他 Python 程序。再次运行 start_bridge.bat 才会恢复。

关闭启动脚本的提示窗口不会停止后台服务；需要停止时请使用 stop_bridge.bat。在任务管理器里强制结束 bridge.py 会被视为异常退出，守护进程仍会重启它。停止会保留会话、处理进度和待发送回复，正在处理的回复可能在下次启动后继续发送。

## 会话与消息处理

- 会话身份由群 ID 和发送者微信 ID 决定，昵称仅用于显示，重名或改名不会改变会话身份。
- 同一个人在不同群里的上下文分别保存；新建的成员独立会话不会继承旧的群共享历史。
- 标题优先使用群名和微信昵称，取不到昵称时回退微信 ID。标题在首次建会话时提交，后续改名是否更新历史标题取决于 StaffDeck。
- 只将符合触发规则的提问及数字员工回答传入会话，不会自动把群内全部闲聊作为上下文。
- 首次发现群聊时从启动附近的最新进度开始，不批量回复旧历史；重启时继续已保存的处理进度。
- 回复仍发在原群内，群成员可见。独立上下文不等同于私聊，也不替代业务接口的身份和权限校验。

## 文件说明

```text
bridge.py             群发现、消息监听、独立会话及发送队列
staffdeck_client.py    StaffDeck API 客户端
send_worker.py        独立的微信发送子进程
supervisor.py         守护和失败重启
start_bridge.bat      后台启动入口
stop_bridge.bat       仅停止本项目的入口
list_agents.py        查询授权员工名称与 Agent ID
list_agents.bat       查询脚本的双击入口
config.example.json   不含真实凭据的配置模板
requirements.txt      Python 包依赖
truststore-0.10.5-py3-none-any.whl  随仓库提供的证书校验组件安装包
.gitignore            本机配置与运行数据的 Git 忽略规则
```

以下内容在本机配置或运行时生成，不应提交到仓库：

- `config.json`：真实 API 地址、员工密钥及运行配置。
- `.venv/`：本机 Python 虚拟环境。
- `out/`：日志、消息处理进度、待发送回复和诊断文件。
- `tmp/`：数据库工作副本和微信密钥缓存。
- `wechatauto_logs/`：上游库的运行日志。

out/pending_reply.json 存在时表示有回复尚未确认完成。程序会保留回答并重试，重启后也会尝试恢复；不要在待发送期间删除此文件或处理进度。

## 已知限制

- 收消息通过本地数据库，发消息仍依赖微信桌面界面，会影响该桌面的正常操作。
- 问答与发送串行处理，消息集中到达时可能排队较久，目前不承诺高并发吞吐量。
- 客户端变更、桌面状态和数据库写入延迟可能造成发送失败或确认超时。重试前会检查发送记录，以减少重复发送，但不保证所有异常下都能做到不丢不重。
- 手机验证、微信掉线、重新登录或密钥变化可能需要人工处理。
- 本项目采用非官方自动化方式，存在账号受限风险，不提供稳定性或账号安全保证。

## 发布注意事项

仓库提供 .gitignore 排除真实配置、虚拟环境、日志、聊天数据和密钥缓存。提交前仍需检查待提交内容，尤其不要把整个运行目录作为压缩包或 Release 附件上传。

.gitignore 不会自动移除已被 Git 跟踪的文件，也不会清除历史提交中的凭据。公开示例应使用 config.example.json 中的占位值，不应包含真实密钥、账号信息或本机绝对路径。

## 来源与许可证

本项目通过 [wechatauto-replica](https://github.com/fanyuantaier/wechatauto-replica) 的接口完成微信消息读取和桌面发送。该库是面向微信 4.x、兼容 wxauto 风格接口的开源实现；当前验证版本为 1.3.0.3。感谢上游作者及贡献者。

本仓库实现的是 StaffDeck 桥接、多群发现、成员会话隔离、标题生成及发送恢复逻辑，微信数据库读取和 UIA/OCR 发送能力来自上游依赖。

wechatauto-replica 使用 [Apache License 2.0](https://github.com/fanyuantaier/wechatauto-replica/blob/main/LICENSE)。分发该依赖的源码、修改版或打包程序时，应遵循上游许可证，保留适用的许可证、版权和 NOTICE 声明，并标明对上游文件的修改。

本项目自有代码尚未指定开源许可证；上游依赖的许可证不自动成为本项目的许可证。本项目与腾讯、微信及上游作者无官方隶属或背书关系。

仓库另附 [truststore 0.10.5](https://pypi.org/project/truststore/0.10.5/) 官方 wheel，使用 MIT 许可证；原始版权及许可证文本保留在 wheel 内的 `truststore-0.10.5.dist-info/licenses/LICENSE`。
