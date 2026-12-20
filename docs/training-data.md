# 模型训练数据来源（历史版本）

> 以下为原项目的追溯记录。本地网页网关现使用 OpenAI GPT 或 DeepSeek，不加载下列权重或训练数据。

华佗 GPT 小程序的本地后端使用已发布的 HuatuoGPT2-7B 量化权重进行推理。根据项目交付记录，本团队做的是提示词、会话逻辑、查表、分诊和联调，没有发现小程序项目另行训练或微调模型的记录，也没有发现本项目自有训练集。运行时读取的[业务知识资料](../backend/knowledge/README.md)和联调用例不属于训练集。

## 上游公开数据

[HuatuoGPT-II 官方仓库](https://github.com/FreedomIntelligence/HuatuoGPT-II/blob/88ddf9abc77651e108a2f5abbe38789c8e33efa7/README.md)和[论文](https://arxiv.org/abs/2311.09774)介绍了模型的医学适配。上游 README 的 2024-06-24 发布记录列出了以下两套数据。条目数量和许可取自对应数据卡，不是本项目统计的患者人数。

| 数据集 | 条目数 | 数据卡标注许可 | 固定版本与原始文件 |
| --- | ---: | --- | --- |
| [HuatuoGPT2 医学预训练指令](https://huggingface.co/datasets/FreedomIntelligence/HuatuoGPT2-Pretraining-Instruction) | 5,286,308 | Apache-2.0 | [版本 `f5da14b`，8 个 JSON 文件](https://huggingface.co/datasets/FreedomIntelligence/HuatuoGPT2-Pretraining-Instruction/tree/f5da14b8a742233fc8f9627e5a8b5e9f4efeb8be/data) |
| [HuatuoGPT2 GPT-4 监督微调指令](https://huggingface.co/datasets/FreedomIntelligence/HuatuoGPT2-SFT-GPT4-140K) | 142,248 | Apache-2.0 | [版本 `4077ffa`，1 个 JSON 文件](https://huggingface.co/datasets/FreedomIntelligence/HuatuoGPT2-SFT-GPT4-140K/tree/4077ffaeb123e49b8b8a0283f42957a5570a52ce) |

上游将 HuatuoGPT2-7B 建立在 Baichuan2-7B-Base 之上。以上链接覆盖上游列出的 HuatuoGPT2 医学适配数据，不能据此声称包含 Baichuan2 的完整底座训练语料。两套原始文件约 8.06 GB，由作者在官方数据仓库分发；本 GitHub 仓库只保存出处和版本索引，没有镜像语料或收录患者问诊记录。
