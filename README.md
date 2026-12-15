# 华佗 GPT · 深港医助

**新版网页前端（2026-12-15）在 [`web/`](web/)，原微信小程序仍在 [`miniprogram/`](miniprogram/)。** 两个前端各有自己的入口和配置，请分别运行和维护。

| 前端 | 如何打开 | 配置文件 |
| --- | --- | --- |
| [深港医助网页版](web/README.md) | 用浏览器预览 `web/index.html` | `web/runtime-config.js` |
| [微信小程序](miniprogram/) | 用微信开发者工具导入 `miniprogram/` | `miniprogram/config/runtime.js` |

仓库还包含 [Python 网关](backend/)、演示数据及[可公开查阅的深港就医资料](backend/knowledge/README.md)。请勿用真实个人或健康资料联调。

小程序接入已发布的 HuatuoGPT2-7B 模型进行推理，项目记录未显示本团队另外训练或微调模型。参见[训练数据来源](docs/training-data.md)，其中列出上游公开的两个数据集及其版本。

## 预览微信小程序

1. 克隆本仓库，用微信开发者工具导入 `miniprogram/` 目录，选择测试号，或使用你有权限的 AppID。仓库不会带入原项目的 AppID 和开发者本机设置。
2. 点击「编译」。默认使用本地演示数据，不需要启动 Python 网关或下载模型。

## 联调网关

网关使用 Python 3.10+ 的标准库。在仓库根目录运行：

```sh
cd backend
python -m hfa_gateway.server
```

打开 `http://127.0.0.1:8090/api/fee-table` 可核对随附的两条虚构费用。默认只监听本机，模型关闭；`/api/health` 会返回 HTTP 503，响应中的 `gateway: "ok"` 表示网关已启动，`ready: false` 表示模型尚未就绪。随附的两条普通门诊预约规则可供启用模型后的预约资料查询使用；医院入口和官方收费出处可直接在[资料页](backend/knowledge/README.md)查看。

小程序要走本机网关时，把 `miniprogram/config/runtime.js` 的 `mode` 改为 `"api"`，并在微信开发者工具的本地设置里为这次联调关闭合法域名校验。真机和正式版需要配置微信认可的 HTTPS 域名。`127.0.0.1` 仅指当前运行设备，不能用手机访问电脑的本机地址。

启动网关前设置 `HFA_ENABLE_MODEL=1` 才会启用模型请求。本地华佗模型服务需提供 `/health`、`/v1/chat/completions`、`/v1/models` 和 `/props`，并使用别名 `HuatuoGPT2-7B-Q4_K`。默认模型地址为 `http://127.0.0.1:8080`，可用 `HFA_LLM_BASE` 修改。`HFA_MODEL_DIR` 指向独立模型目录；身份检查会核对该目录下的 `models/HuatuoGPT2-7B-Q4_K.gguf`。旧接口需要的基础提示词也由组员在此目录的 `prompts/` 自行放置。

原项目的院方目录和内部整理表单独交接。将获授权的资料保存在仓库外，用 `HFA_KNOWLEDGE_DIR` 指向该目录，并保留 `backend/knowledge/` 所示的文件结构。连接模型或替换知识库后，先用虚构输入检查效果。

## 接口入口

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| GET | `/api/health` | 网关和模型状态 |
| POST | `/api/triage/chat` | 多轮对话；需接入模型 |
| GET | `/api/fee-table` | 费用目录 |
| GET | `/api/visit-fee` | 挂号与诊查费档位 |
| GET | `/api/cross-border?q=…` | 跨境资料查询；需另配知识数据 |

仓库为组内研发原型。部署到公网前需要另行处理用户身份验证、数据保护和临床复核。

## 一起改

参见 [共创说明](CONTRIBUTING.md)。合适的第一批任务是核对小程序演示流程、补齐接口示例，以及核对各类数据的来源与使用权限。当前仓库未添加开源许可；如需公开发布，请先与项目组确认授权。
