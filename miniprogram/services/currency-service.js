// 港币展示相关的小工具。
// 汇率本身由后端 /api/fx 统一维护（带缓存与降级），这里只做三件事：
//   1 校验它给过来的值，坏值不要拿来算钱；
//   2 换算与格式化；
//   3 拼一句能让用户看懂来源与日期的说明——医疗费用不能让人把参考汇率当结算价。
const DEFAULT_RATE = 1.18;

function normalizeCurrency(value) {
  return value === "HKD" ? "HKD" : "CNY";
}

function normalizeRate(value) {
  const rate = Number(value);
  return Number.isFinite(rate) && rate > 0 ? rate : DEFAULT_RATE;
}

// 把后端 / 配置里的汇率对象整成一个固定形状，缺字段就退回兜底值。
function normalizeFx(payload) {
  const source = payload || {};
  const state = ["live", "cached", "fallback"].indexOf(source.state) >= 0
    ? source.state
    : "fallback";
  return {
    cnyToHkd: normalizeRate(source.cnyToHkd),
    asOf: typeof source.asOf === "string" ? source.asOf : "",
    state,
    source: typeof source.source === "string" ? source.source : "",
    disclaimer: typeof source.disclaimer === "string" ? source.disclaimer : "",
    fromBackend: state !== "fallback"
  };
}

function convertAmount(value, currency, rate = DEFAULT_RATE) {
  const amount = Number(value);
  if (!Number.isFinite(amount)) return 0;
  const converted = normalizeCurrency(currency) === "HKD"
    ? amount * normalizeRate(rate)
    : amount;
  return Math.round(converted * 100) / 100;
}

function formatNumber(value) {
  const amount = Number(value);
  if (!Number.isFinite(amount)) return "0";
  const rounded = Math.round(amount * 100) / 100;
  const text = Number.isInteger(rounded)
    ? String(rounded)
    : rounded.toFixed(2).replace(/0+$/, "").replace(/\.$/, "");
  const [integer, decimal] = text.split(".");
  const grouped = integer.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  return decimal ? `${grouped}.${decimal}` : grouped;
}

// 汇率本身显示到 4 位小数（1.1761），最后面的 0 去掉。
function formatRate(value) {
  const rate = normalizeRate(value);
  return String(Math.round(rate * 10000) / 10000);
}

function getSymbol(currency) {
  return normalizeCurrency(currency) === "HKD" ? "HK$" : "¥";
}

function formatAmount(value, currency, rate = DEFAULT_RATE) {
  return `${getSymbol(currency)}${formatNumber(convertAmount(value, currency, rate))}`;
}

// 一句说明必须同时回答三件事：按什么系数算的、这个数什么时候的、能不能拿去结算。
// 「不用于结算」在任何状态下都不能省——这是医疗费用，省掉就等于把参考价说成了报价。
function buildRateNote(currency, rate = DEFAULT_RATE, fx = {}) {
  if (normalizeCurrency(currency) !== "HKD") {
    return "金额为人民币目录价，未做换算";
  }
  const meta = normalizeFx(Object.assign({ cnyToHkd: rate, state: "fallback" }, fx || {}));
  const head = `按 1 CNY ≈ ${formatRate(meta.cnyToHkd)} HKD 折算`;
  const day = meta.asOf ? `（${meta.asOf} ` : "（";
  if (meta.state === "live") {
    return `${head}${day}参考汇率，不用于结算）`;
  }
  if (meta.state === "cached") {
    return `${head}${day}缓存汇率，非实时，不用于结算）`;
  }
  return `${head}（本地兜底值，非实时，不用于结算）`;
}

module.exports = {
  DEFAULT_RATE,
  buildRateNote,
  convertAmount,
  formatAmount,
  formatNumber,
  formatRate,
  getSymbol,
  normalizeCurrency,
  normalizeFx,
  normalizeRate
};
