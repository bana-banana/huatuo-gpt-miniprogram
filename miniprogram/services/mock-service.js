// 全部为人工构造的界面示例，不包含患者数据、医疗意见或医院价格。
const pricingCatalog = {
  general: { low: 10, high: 20 },
  specialist: { low: 20, high: 30 },
  emergency: { low: 30, high: 40 }
};

function getPricing(visitType) {
  const range = pricingCatalog[visitType] || pricingCatalog.general;
  return {
    ...range,
    note: "虚构金额，仅用于展示界面和币种切换。",
    breakdown: [{ label: "虚构项目 A", ...range, percent: 100 }]
  };
}

function getDefaultTriage(demo = true) {
  return {
    source: "mock",
    level: "routine",
    title: demo ? "小结界面示例" : "暂无初诊结果",
    description: demo ? "以下为界面占位内容，不构成分诊建议。" : "返回对话页面后可继续咨询。",
    department: "—",
    visitWindow: "—",
    summary: demo ? ["示例字段 A", "示例字段 B"] : [],
    summaryUncertain: !demo,
    actions: [],
    riskFlags: [],
    lowConfidence: false,
    elapsedSec: 0
  };
}

module.exports = { getPricing, getDefaultTriage };
