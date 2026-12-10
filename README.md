# wx-bridge

将普通微信群中的 @ 提问接入 StaffDeck，并将回答发送回原群。仓库提供两个可独立部署的版本。

## 选择版本

- [单员工版（single-agent）](single-agent/README.md)：连接一个数字员工，使用该员工的 API Key 和 Agent ID。
- [团队版（team）](team/README.md)：连接一个 StaffDeck 团队，使用网站账号的访问令牌和 Team ID，由项目领导分配任务并汇总回复。

```text
wx-bridge/
├── single-agent/    单员工版源码、配置模板和运行脚本
├── team/            团队版源码、配置模板和运行脚本
└── README.md
```

## 安装与运行

两个版本均适用于 Windows 10/11、Python 3.12（64 位），依赖本机微信客户端。进入所选版本目录后，按对应 README 安装依赖、填写配置并启动。

```powershell
git clone https://github.com/remnantsaint/wx-bridge.git
cd wx-bridge
```

使用单员工版时进入 `single-agent`；使用团队版时进入 `team`，按其文档运行 `setup.bat`、登录并选择团队。

每个版本的目录都是独立项目目录，文档中的“项目根目录”指所选版本的目录。两者分别使用自己的 `config.json`、`.venv/` 和 `out/`；不要同时操作同一个微信桌面。

原先直接位于仓库根目录的单员工版文件现已移动到 `single-agent/`。已有部署在更新前请先停止程序，保留原配置及运行状态，再按新的目录位置部署；虚拟环境应在目标位置重新创建。

## 配置与运行数据

仓库仅提供 `config.example.json`。真实配置、API Key、登录令牌、聊天记录、微信密钥缓存、虚拟环境和日志已加入 Git 忽略规则，均应留在使用者本机。

## 来源与限制

微信操作依赖 [wechatauto-replica](https://github.com/fanyuantaier/wechatauto-replica)，使用 Apache License 2.0。随各版本提供的 truststore wheel 使用 MIT 许可证，许可证文本保留在 wheel 内。自有代码暂未指定开源许可证；详细来源与说明见各版本 README。

本项目使用非官方个人微信自动化，发送过程会操作微信窗口和剪贴板。Windows 桌面需保持可交互，存在客户端兼容和账号受限风险。
