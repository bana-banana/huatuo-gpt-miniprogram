# 华佗 GPT · 深港医助

**2026-12-20 网页版**包含[深港医助网页](web/)、[本机 Python 网关](backend/)和 [Windows 启动入口](启动深港医助.cmd)。启动时选择 OpenAI GPT 或 DeepSeek，一次启动只连接所选服务，已停用原华佗模型。**试用请仅使用虚构资料。** 分诊结果只作就医参考，不能替代面诊。紧急情况在香港拨 999，在内地拨 120。

原[微信小程序](miniprogram/)独立保留。用微信开发者工具导入该目录即可运行默认的离线演示。它的旧 API 与新版网页网关不兼容；如需维护旧接口，可查阅[上一版源码和配置说明](https://github.com/bana-banana/huatuo-gpt-miniprogram/tree/afa311c60632ff32bec6a3a153d5829a3b69f986)。

## 在 Windows 上启动

下载仓库 ZIP 后先完整解压，保留 `web/` 和 `backend/` 的相对位置。不要直接打开 `web/index.html`。

1. 双击本目录的 **[启动深港医助.cmd](启动深港医助.cmd)**。需要可从命令行使用的 Python 3.10 或更高版本，无须安装第三方依赖。
2. 在本机启动窗口选择：**1 = OpenAI GPT**（直接回车），**2 = DeepSeek Flash**（`deepseek-flash`），**3 = DeepSeek Pro**（`deepseek-v4-pro`）。选择后按回车。DeepSeek 两个型号使用同一种 [DeepSeek 开放平台密钥](https://platform.deepseek.com/api_keys)，按[官方价格](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/)分别计费。
3. **首次使用时**，在对应服务的“API 密钥”提示处粘贴密钥并按回车，输入不会显示。验证成功后自动加密保存到当前用户在本机的 Windows 凭据管理器。**以后选择对应服务即可复用**。DeepSeek Flash 和 Pro 共用一把密钥，OpenAI 单独保存。选 GPT 时，模型名称直接回车使用 [gpt-6.1-terra](https://developers.openai.com/api/docs/models/gpt-6.1-terra)，也可指定兼容的 GPT 型号。
4. 保留启动窗口，使用**自动打开的新页面**。如果浏览器没有自动打开，复制窗口显示的本机网址。默认使用 127.0.0.1:8000；端口占用时自动换用空闲端口，旧预览页不会接入刚输入的密钥。
5. 可以用虚构的“头痛”“两天”“28 岁”逐轮试用。第一次发送需分别同意健康信息处理和向当前所选服务传输。结束时在隐私保护中心清空本页，回到启动窗口按 Ctrl+C 退出。

点击右上角 **＋ 新对话** 会结束当前会话和授权，保留本页已生成的记录。电脑端从左侧进入“问诊记录”，窄屏从输入框上方进入。单条删除只作用于所选记录。刷新浏览器、关闭页面或 15 分钟未提交会清除本页记录。

“已配置”表示已向所选服务核对模型访问权限，实际生成还需可用额度和生成权限。问诊可能多次调用模型进行理解、追问和复核。若余额不足或调用失败，网关会返回错误，不会切换到另一家服务。选 **0** 可跳过读取密钥，仅预览界面。首次输入密钥时留空也可预览。

切换服务请先撤回并清空，停止启动窗口后重新启动。页面会显示所选模型，隐私提示和授权跟随本次选择。授权和问诊上下文不会在服务间复用。

## 管理本机密钥

在启动菜单选 **4**，再选 **1** 可更换并启动，选 **2** 可删除指定服务的本机密钥。新密钥需通过模型访问检查才会替换旧值。删除本机密钥不会注销服务商的密钥或停止已运行的进程。需要立即停止使用时请同时关闭旧启动窗口。

凭据保存在当前 Windows 用户的“凭据管理器 → Windows 凭据 → 普通凭据”中，名称以 `ShenGangMedicalAssistant/` 开头。项目和网页中不保存密钥。若系统凭据存储不可用，启动器会提示仅本次使用。

## 数据与范围

- [隐私与授权说明](docs/privacy.md)列明收集项目、使用目的、接收方、时间限制、撤回与旧缓存处理。
- [网页版](web/README.md)与后端同源运行。仅支持本机试用，未做公网账户体系或临床有效性验证。
- [随附目录](backend/knowledge/README.md)包含公开预约资料；费用目录只有两条虚构样例。路线、医保和优惠均为演示。
- [后端规则复用与验证](docs/backend-reuse.md)说明科室、紧急度和回复复核的处理方式。[原模型资料](docs/training-data.md)只用于追溯历史。

## 开发核对

进入 `backend` 目录，运行 `python -X utf8 -m unittest discover -s tests -v`。测试使用虚构输入和模拟 OpenAI 和 DeepSeek 响应，不需要密钥，也不证明真实模型的生成效果。推荐使用私密输入入口。开发时直接运行 `python -X utf8 -m hfa_gateway.server` 不读取 Windows 凭据，使用以下进程环境变量，凭据只读取所选服务对应的一项：

| HFA_PROVIDER | 密钥变量 | 可选模型变量 | 默认模型 |
| --- | --- | --- | --- |
| openai（默认） | OPENAI_API_KEY | HFA_OPENAI_MODEL | gpt-6.1-terra |
| deepseek | DEEPSEEK_API_KEY | HFA_DEEPSEEK_MODEL | deepseek-flash |

协作规则见 [CONTRIBUTING.md](CONTRIBUTING.md)。
