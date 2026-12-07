const runtime = require("../config/runtime");
const api = require("../utils/hfa-api");
const projectPresenter = require("./project-presenter");

function isApiMode() {
  return runtime.mode === "api";
}

function createSessionId() {
  return `wx-${Date.now()}-${Math.random().toString(16).slice(2, 8)}`;
}

function textList(value) {
  if (!value) return [];
  const raw = Array.isArray(value) ? value : [value];
  return raw.filter(Boolean).flatMap((value) => {
    let text = String(value).replace(/\\+[rnt]/g, "\n");
    if (text.includes("[")) text = text.slice(text.indexOf("[") + 1).split("]")[0];
    return text
      .replace(/["'“”‘’]\s*,\s*["'“”‘’]/g, "；")
      .replace(/\s*\+\s*/g, "；")
      .replace(/[\\"'“”‘’\[\]{}]/g, "")
      .split(/[；;。\r\n\t]+/)
      .map((item) => item.trim())
      .map((item) => item.replace(/^[，,\s]+|[，,\s]+$/g, ""))
      .filter((item) => item && !/prompt|hfa|system|病情初诊|系统提示|^#|```/i.test(item));
  });
}

function numberValue(value) {
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : 0;
}

// 后端「摘要整理不出来」时给的原文，前端不该把它当成一条摘要显示。
const SUMMARY_INSUFFICIENT = "信息不足，暂时无法整理出病情摘要";

function mapTriage(data) {
  const json = data.json || {};
  const urgency = json["就诊紧急度"] || "建议尽快就医（1~3 天内）";
  const riskText = textList(json["风险提示"]).join("；");
  const rawDept = Array.isArray(json["建议科室"])
    ? json["建议科室"].filter(Boolean).join(" / ")
    : String(json["建议科室"] || "").trim();
  // 科室为空时**不能自己补一个**。原来兜底写成「全科 / 内科」，于是
  // 「脸上长痘了 想去刷酸」这种本院目录里没有对应科室的主诉，屏幕上会直接显示
  // 「全科 / 内科」——那是在替医院编一个科室。现在如实显示「暂未确定」，
  // 具体怎么挂号让患者看后端的【建议科室】提示（会指向分诊台）。
  const department = rawDept || "暂未确定";
  const departmentUncertain = !rawDept;
  const riskFlags = Array.isArray(data.risk_flags) ? data.risk_flags : [];
  // 紧急度只认后端给的「就诊紧急度」这一句。
  // 原写法把 riskFlags 非空也算成急诊，结果实测出现「标题：建议尽快就医（1~3 天内）」＋
  // 「预计就诊：立即」自相矛盾——因为低危风险词也会进 risk_flags。
  // 真正该升级成急诊的（胸痛、气促等）后端已经改成「立即急诊/拨打 120」了，前端不必再加一层。
  const urgent = /立即|急诊|120/.test(urgency);
  const routine = /常规/.test(urgency);
  // ★ 2026-11-07 修正：「症状摘要」只放**病情摘要**。
  // 原写法把「病情摘要 + 风险提示 + 就诊提示」拼成这一栏，于是三轮无关输入也显示
  // 「症状摘要 6 项」，逐条是「携带身份证件」「未发现明显高危信号」「科室说明:内科：负责…」
  // ——一条症状都没有（用户截图实测）。风险提示已由 description 展示，就诊提示已由
  // actions 展示，这里不能再重复占位。
  const summary = textList(json["病情摘要"]).filter((item) => item !== SUMMARY_INSUFFICIENT);
  const summaryUncertain = summary.length === 0;

  return {
    presentation: data.presentation || "",
    reply: data.reply || "",
    level: urgent ? "urgent" : routine ? "routine" : "soon",
    title: urgency,
    description:
      riskText ||
      (urgent
        ? "当前信息提示需要尽快线下处理。"
        : "建议结合线下医生判断安排就诊。"),
    department,
    departmentUncertain,
    visitWindow: urgent ? "立即" : routine ? "常规门诊" : "1~3 天内",
    summary,
    summaryUncertain,
    actions: textList(json["就诊提示"]),
    riskFlags,
    lowConfidence: Boolean(data.low_confidence),
    elapsedSec: data.elapsed_sec || 0,
    source: "api"
  };
}

function mapPrice(data) {
  const bill = data.bill || {};
  const details = Array.isArray(bill["明细"]) ? bill["明细"].filter((item) => item && typeof item === "object") : [];
  const total = bill["合计"] || {};
  const breakdown = details.map((item) => ({
    // 后端未命中的行，名字放在「项目」这个键里（本地项目名称为空）。
    // 少了这一支，前端会把模型说过的项目名丢掉，只显示「未命名项目」——用户看不出少了什么。
    label:
      item["本地项目名称"] ||
      item["项目"] ||
      item["项目名称"] ||
      item["名称"] ||
      "未命名项目",
    low: numberValue(item["小计下限"]),
    high: numberValue(item["小计上限"]),
    status: item["状态"] || "",
    quantity: item["数量"] || 1,
    unit: item["单位"] || ""
  }));
  const fallbackLow = breakdown.reduce((sum, item) => sum + item.low, 0);
  const fallbackHigh = breakdown.reduce((sum, item) => sum + item.high, 0);
  const unmatchedCount = numberValue(total["未命中项目数"] ?? details.filter((item) => item["小计下限"] == null).length);
  const coveredCount = numberValue(total["覆盖项目数"] ?? (breakdown.length - unmatchedCount));
  const noPrices = breakdown.length === 0 || unmatchedCount === breakdown.length || coveredCount === 0;

  return {
    source: "api",
    presentation: data.presentation || "",
    phase: noPrices ? "ask" : data.phase,
    reply: noPrices ? "这几项收费目录里都没查到价格，可以说得更具体一些（部位、颗数、单侧还是双侧），我再查一遍。" : data.reply || "",
    low: numberValue(total["下限"]) || fallbackLow,
    high: numberValue(total["上限"]) || fallbackHigh,
    note: "费用按收费目录整理，实际以结算为准。",
    breakdown,
    unmatched: Array.isArray(bill["未命中"]) ? bill["未命中"] : [],
    coveredCount,
    unmatchedCount,
    lowConfidence: noPrices || Boolean(data.low_confidence),
    elapsedSec: data.elapsed_sec || 0
  };
}

function sendTriage({ sessionId, text, forceSummary }) {
  return api
    .triageChat({ sessionId, text, forceSummary })
    .then(mapConversationResponse);
}

function mapProjectData(data) {
  if (data.presentation === "reviewed_reply") return null;
  const raw = data.project_data || (data.hit && data.hit.kind === "project_data" ? data : null);
  if (!raw || typeof raw !== "object") return null;
  const sourceRows = Array.isArray(raw.sources) ? raw.sources : [];
  const seen = {};
  const sources = sourceRows.filter((item) => item && typeof item === "object")
    .flatMap((item, index) => {
      const fields = item.fields && typeof item.fields === "object" ? item.fields : {};
      const findField = (pattern) => {
        const key = Object.keys(fields).find((name) => pattern.test(name) && fields[name] != null && fields[name] !== "");
        return key ? fields[key] : "";
      };
      const localId = String(item.id || item.source_id || findField(/编号|編號|来源ID|來源ID/) || index + 1);
      const id = item.source_namespace && !localId.includes(":") ? `${item.source_namespace}:${localId}` : localId;
      const title = String(item.title || item.name || item.description || findField(/名称|名稱|标题|標題|资料|資料/) || findField(/^来源$|^來源$/) || id);
      const location = [item.workbook || item.file || item.source_file, item.sheet || item.source_sheet,
        (item.row || item.source_row) ? `第 ${item.row || item.source_row} 行` : ""].filter(Boolean).join(" · ");
      const checkedAt = String(item.checked_at || item.verified_at || item.checked_date || findField(/核验|核驗|查阅|查閱|核实|核實|日期/) || "");
      const period = String(findField(/时间口径|時間口徑|统计期间|統計期間/) || "");
      // 同一来源行可能含多个官方链接；保留超链接目标和单元格 URL。
      const linkValues = [item.url, item.href].concat(item.urls || [], item.links || [], item.hyperlinks || [], Object.values(fields));
      const foundUrls = linkValues.flatMap((value) => {
        if (value && typeof value === "object") value = value.url || value.target || value.href || "";
        return String(value || "").match(/https?:\/\/[^\s<>"'，；）)]+/gi) || [];
      });
      const urls = [...new Set(foundUrls)];
      return (urls.length ? urls : [""]).map((url, linkIndex) => ({ id, title, url, checkedAt, period, location, key: `${index}-${linkIndex}` }));
    })
    .filter((item) => {
      const key = `${item.id}|${item.url}|${item.location}`;
      if (seen[key]) return false;
      seen[key] = true;
      return true;
    });
  return {
    title: String(raw.title || ((raw.hit && raw.hit.departments || []).join("、") + "就医资料查询")),
    asOf: String(raw.as_of || raw.updated_at || (String(raw.version || "").match(/^\d{4}-\d{2}-\d{2}/) || [""])[0]),
    sources,
    sourceCount: sources.length,
    ...projectPresenter.presentProjectData(raw, data)
  };
}

function mapConversationResponse(data) {
  const mapped = data.phase === "summary"
    ? { ...data, view: mapTriage(data) }
    : mapPriceResponse(data);
  return { ...mapped, projectView: mapProjectData(data) };
}

function queryProjectData({ sessionId, text }) {
  return api.queryProjectData({ sessionId, text }).then(mapConversationResponse);
}

// 两个入口可能返回同一张目录账单，使用同一套映射和零覆盖保护。
function mapPriceResponse(data) {
  if (data.presentation === "reviewed_reply") {
    return { ...data, view: mapReviewedCatalog(data) || mapReviewedPrice(data) };
  }
  const view = data.phase === "plan" ? mapPrice(data) : null;
  if (view && view.phase === "ask") {
    return { ...data, phase: "ask", reply: view.reply, low_confidence: true, view: null };
  }
  return { ...data, view };
}

// 挂号目录是逐项单价，不是可相加的账单；保留数值供币种切换。
function mapReviewedCatalog(data) {
  const catalog = data.registration_fee_catalog;
  if (!data.semantic_review || data.semantic_review.approved !== true ||
      !catalog || catalog.currency !== "CNY" || !catalog.source ||
      !Array.isArray(catalog.items) || !catalog.items.length) return null;
  const valid = catalog.items.every((item) => item && item.code && item.name && item.unit &&
    typeof item.price === "number" && Number.isFinite(item.price) && item.price > 0 &&
    typeof item.price_high === "number" && Number.isFinite(item.price_high) &&
    item.price_high >= item.price);
  if (!valid) return null;
  return {
    source: "api",
    kind: "catalog",
    currency: "CNY",
    title: "挂号价格目录",
    count: catalog.items.length,
    note: `来源：${catalog.source}。以下为各项目参考单价，不同条目不能直接相加，也不是就诊总费用；具体号别和实际收费以目标医院为准。`,
    items: catalog.items.map((item) => ({
      code: String(item.code), name: String(item.name),
      price: item.price, price_high: item.price_high,
      unit: String(item.unit), group: String(item.group || ""), note: String(item.note || "")
    }))
  };
}

// 只为本轮通过审核的目录账单提供详情，不从回复文字中提取或推算价格。
function mapReviewedPrice(data) {
  if (data.phase !== "plan" || !data.semantic_review ||
      data.semantic_review.approved !== true || !data.bill) return null;
  const details = Array.isArray(data.bill["明细"]) ? data.bill["明细"] : [];
  const priced = details.filter((item) => item &&
    typeof item["小计下限"] === "number" && Number.isFinite(item["小计下限"]) &&
    typeof item["小计上限"] === "number" && Number.isFinite(item["小计上限"]) &&
    item["小计下限"] > 0 && item["小计上限"] >= item["小计下限"]);
  const total = data.bill["合计"] || {};
  if (!priced.length || !Number.isFinite(total["下限"]) ||
      !Number.isFinite(total["上限"]) || total["下限"] <= 0 ||
      total["上限"] < total["下限"]) return null;
  const view = mapPrice({ ...data, bill: {
    ...data.bill,
    "明细": priced,
    "合计": { ...total, "覆盖项目数": priced.length, "未命中项目数": 0 }
  } });
  const omittedItems = details.filter((item) => !priced.includes(item)).map((item) =>
    item && (item["项目"] || item["本地项目名称"] || item["项目名称"]) || "未定价项目");
  // 后端的备选项目范围不能相加；保留其审核后的合计口径。
  return {
    ...view,
    low: total["下限"],
    high: total["上限"],
    omittedItems,
    alternatives: Array.isArray(data.plan) && data.plan.length > 0 &&
      data.plan.every((item) => item["是否必需"] === "备选"),
    note: omittedItems.length
      ? "仅含已查到价格的项目，未定价项目未计入；完整费用以实际结算为准。"
      : view.note
  };
}

function requestPrice({ sessionId, text, payCondition, forcePlan }) {
  return api
    .estimatePrice({ sessionId, text, payCondition, forcePlan })
    .then(mapConversationResponse);
}

// 还没有具体项目时的「本院怎么收费」说明。
// 后端对「想了解就诊费用」这类没有点名项目的问题，走 catalog_generic_guide，0 秒回一段
// 现成的说明（费用按项目计价、一次就诊由哪三块组成、怎么问才能查到具体项目）。
// 这段话由服务端维护，前端不再自己编一份，两边口径就不会分叉。
function requestPricingGuide() {
  return api
    .estimatePrice({ text: "想了解就诊费用", payCondition: "自费", forcePlan: true })
    .then((data) => ({
      text: String(data.reply || "").trim(),
      strategy: String(data.strategy || ""),
      phase: String(data.phase || "")
    }));
}

// 挂号与诊查费的单价档位。没有就诊清单时，费用页展示的就是这几笔。
// 后端把"目录里真实存在的哪几条"这件事也一起做了（哪个筛查规则、剔掉了哪些），
// 前端只负责显示——两边各写一套筛选规则迟早会分叉。
function requestVisitFee() {
  return api.getVisitFee().then(mapVisitFee);
}

function mapVisitFee(data) {
  const items = (Array.isArray(data && data.items) ? data.items : []).map((it) => ({
    code: String(it.code || ""),
    name: String(it.name || ""),
    // 目录价多是整数，但不能假设：54.05 这类要原样显示，所以只是去掉多余的 0。
    price: priceText(it.price),
    unit: String(it.unit || "次"),
    group: String(it.group || ""),
    note: String(it.note || "")
  }));
  return {
    title: String((data && data.title) || "挂号与诊查费"),
    note: String((data && data.note) || ""),
    count: items.length,
    items
  };
}

function priceText(value) {
  const n = Number(value);
  if (!isFinite(n)) return "";
  return String(Math.round(n * 100) / 100);
}

function transcribeVoice({ filePath, language }) {
  if (!isApiMode()) {
    return Promise.reject(new Error("离线演示不录制或上传语音"));
  }

  return api.transcribeVoice({ filePath, language }).then((data) => ({
    text: String(data.text || "").trim(),
    language: data.language || language,
    confidence: data.confidence,
    durationSec: data.duration_sec,
    mock: false
  }));
}

module.exports = {
  createSessionId,
  health: api.health,
  isApiMode,
  listBases: api.listBases,
  mapPrice,
  mapProjectData,
  mapTriage,
  mapVisitFee,
  probe: api.probe,
  requestPrice,
  requestPricingGuide,
  requestVisitFee,
  queryProjectData,
  searchProjectData: api.searchProjectData,
  getProjectCatalog: api.getProjectCatalog,
  sendTriage,
  transcribeVoice
};
