# -*- coding: utf-8 -*-
"""HFA 后端网关包（成员4 / 项目组 负责部分）。

模块划分：
    config          统一配置
    llm_client      OpenAI GPT / DeepSeek 客户端（超时 / 错误分类）
    prompt_builder  Prompt 上下文组装（基础 Prompt + 检索知识库 + JSON Schema）
    json_extract    非结构化文本转 JSON（分层兜底解析）
    kb              本地知识库检索（可替换为向量检索）
    fee_table       费用表加载 / 匹配 / 汇总（价格数据校准）
    triage          病情初诊流水线（多轮对话 + 风险规则兜底）
    price           价格预测流水线（模型出清单 → 查表 → 汇总）
    server          HTTP API 网关
"""
__version__ = "1.0.0"
