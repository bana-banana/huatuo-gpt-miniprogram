// 将原始资料转换成患者能逐步阅读的内容；原始表头、编号和资料位置不进入摘要。
const INITIAL_ITEMS = 3;

function text(value) {
  if (value == null) return "";
  return String(value).replace(/\s+/g, " ").trim();
}

function clean(value) {
  return text(value)
    .replace(/（(?:EX|DX|E|G|C|P|O|M|S|F)\d+[A-Z\d-]*(?:[；;,、\s]+(?:EX|DX|E|G|C|P|O|M|S|F)\d+[A-Z\d-]*)*）/g, "")
    .replace(/\((?:EX|DX)\d+[A-Z\d-]*\)/g, "");
}

function short(value, limit) {
  const result = clean(value);
  return result.length > limit ? result.slice(0, limit - 1) + "…" : result;
}

function fields(row) {
  return row && row.fields && typeof row.fields === "object" ? row.fields : {};
}

function pick(row, names, pattern) {
  const f = fields(row);
  for (const name of names || []) {
    if (text(f[name])) return text(f[name]);
  }
  const key = pattern && Object.keys(f).find((name) => pattern.test(name) && text(f[name]));
  return key ? text(f[key]) : "";
}

function label(row) {
  return pick(row, ["病例／方案", "病症／方案", "病例及方案ID", "病例及方案", "方案／病种", "方案／病症", "病症／路线", "方案及病种", "病例ID与病种", "病症", "病例", "病种"]);
}

function displayLabel(value) {
  return clean(value).replace(/^[A-Z]+\d+(?:[-－]?[A-Z])?\s*/, "").replace(/^\d+[.、]\s*/, "");
}

function detail(list, name, value) {
  const result = clean(value);
  if (result && !list.some((entry) => entry.label === name && entry.text === result)) list.push({ label: name, text: result });
}

function fullIfShortened(list, name, value, limit) {
  if (clean(value).length > limit) detail(list, name, value);
}

function makeItem(row, index, view) {
  const details = view.details || [];
  return {
    key: [row.kind, row.source_file, row.source_sheet, row.source_row, index].join("-"),
    title: view.title || "就医资料",
    subtitle: view.subtitle || "",
    value: view.value || "",
    summary: view.summary || "",
    details,
    hasDetails: details.length > 0,
    expanded: false
  };
}

function section(id, title, items) {
  return {
    id, title, items,
    visibleCount: Math.min(INITIAL_ITEMS, items.length),
    totalCount: items.length,
    hiddenCount: Math.max(0, items.length - INITIAL_ITEMS),
    expanded: false
  };
}

function uniqueItems(rows, mapper, identity) {
  const seen = {};
  const items = [];
  rows.forEach((row, index) => {
    const item = mapper(row, index);
    if (!item) return;
    const key = identity ? identity(row, item) : [item.title, item.subtitle, item.value, item.summary].join("|");
    if (seen[key]) return;
    seen[key] = true;
    items.push(item);
  });
  return items;
}

function expertItem(row, index) {
  const name = pick(row, ["姓名", "专家姓名"]);
  if (!name) return null;
  const hospital = pick(row, ["医院"]);
  const clinic = pick(row, ["科室", "科室／方向", "院方科室／方向"]);
  const professional = pick(row, ["职称"], /职称/);
  const skill = pick(row, ["公开专业方向", "擅长方向摘要", "擅长方向", "擅长"]);
  const conciseTitle = (professional.match(/(?:主任医师|副主任医师|主治医师|医师|教授|副教授)/) || [""])[0];
  const details = [];
  fullIfShortened(details, "完整擅长方向", skill, 90);
  if (professional !== conciseTitle) detail(details, "职称与资料时间", professional);
  detail(details, "接诊与适用条件", pick(row, ["匹配限制", "匹配限制及需核事项", "使用条件"], /匹配限制|使用条件|核查边界/));
  detail(details, "预约方式", pick(row, ["预约渠道", "预约入口／方式", "预约渠道／需确认", "预约及需确认"]));
  detail(details, "简介", pick(row, ["个人简介"]));
  detail(details, "资料核验日期", pick(row, ["核验日期", "核查日期"]));
  return makeItem(row, index, {
    title: clean(name), subtitle: [hospital, clinic || row.department].filter(Boolean).join(" · "),
    value: conciseTitle, summary: short(skill || "公开擅长方向暂未列明，可核对医院介绍。", 90), details
  });
}

function numeric(value) {
  const raw = text(value).replace(/,/g, "");
  return /^\d+(?:\.\d+)?$/.test(raw) ? Number(raw) : null;
}

function numberText(value) {
  return String(Math.round(value * 100) / 100).replace(/\B(?=(\d{3})+(?!\d))/g, ",");
}

function money(low, high, currency) {
  const a = numeric(low), b = numeric(high);
  const unit = /^(RMB|CNY|人民币|元)$/i.test(text(currency)) ? "元" : /^(HKD|港元|港币)$/i.test(text(currency)) ? "港元" : text(currency);
  if (a == null || b == null || a > b || !unit) return "费用待核";
  return (a === b ? numberText(a) : numberText(a) + "–" + numberText(b)) + " " + unit;
}

function costWindow(row) {
  return pick(row, ["方案及费用窗口", "所选流程及费用窗口", "方案与费用窗口", "所选路线及费用窗口", "所选全流程与数量", "所选方案及费用窗口", "本次方案及预算窗口", "费用窗口"], /(?:费用|预算)窗口/);
}

function priceBasis(row) {
  return pick(row, ["价格依据与未核项", "价格依据", "深圳价格依据／未核项", "价格依据与待核", "价格依据及待核", "价格依据／待核", "价格依据与缺口", "收费依据／待核"], /价格依据|收费依据/);
}

function servicePending(row) {
  const clinic = pick(row, ["建议科室", "科室建议"]);
  const limit = pick(row, [], /匹配.*限制|服务.*限制|接诊.*边界|可比条件/);
  return /未核|未取得|未找到|未查到/.test(clinic) || /未核.*(?:服务|路径)|未.*(?:匹配服务|服务匹配)/.test(limit);
}

function waitingSummary(value) {
  const lines = clean(value).replace(/([。；])/g, "$1\n").split(/\n|\s+(?=官网|本次|实时|未采|未核)/).filter(Boolean);
  const relevant = lines.filter((line) => /放号|轮候|等候|等待|排期|首诊日期|预约.{0,8}天|实时号源|开放窗口/.test(line));
  return short(relevant.length ? relevant.join(" ") : value, 105);
}

function costItem(row, index) {
  const currency = pick(row, ["币种"]) || row.currency;
  const low = pick(row, ["医疗合计低（原币）", "合计低（当地币）", "合计低（原币）", "全程医疗低"]);
  const high = pick(row, ["医疗合计高（原币）", "合计高（当地币）", "合计高（原币）", "全程医疗高"]);
  const converted = money(pick(row, ["折人民币低", "合计低（人民币）"]), pick(row, ["折人民币高", "合计高（人民币）"]), "RMB");
  const window = costWindow(row);
  const details = [];
  fullIfShortened(details, "方案与费用窗口", window, 95);
  if (converted !== "费用待核" && !/RMB|CNY|人民币/i.test(currency)) detail(details, "折合人民币参考", converted);
  detail(details, "费用依据与待核项", priceBasis(row));
  return makeItem(row, index, {
    title: pick(row, ["地区及就医路线", "地区与路线", "地区／服务类别", "地区／收费身份", "地区", "就医路线"]) || "费用参考路线",
    subtitle: displayLabel(label(row)), value: money(low, high, currency),
    summary: short(window || "费用窗口待核；请先确认所选诊疗方案。", 95), details
  });
}

function comparisonItem(row, index, purpose) {
  const hospital = pick(row, ["目标医院", "医院"]);
  if (!hospital) return null;
  const details = [];
  const caseName = displayLabel(label(row));
  if (servicePending(row)) {
    detail(details, "服务核实说明", pick(row, [], /匹配.*限制|服务.*限制|接诊.*边界|可比条件/));
    return makeItem(row, index, {
      title: hospital, subtitle: caseName,
      value: purpose === "cost" ? "费用待核" : "",
      summary: "本次资料未核实该院对应服务，请先向院方确认。", details
    });
  }
  if (purpose === "cost") {
    const value = money(pick(row, ["深圳参考低（人民币）", "深圳参考低（元）"]), pick(row, ["深圳参考高（人民币）", "深圳参考高（元）"]), "RMB");
    const window = costWindow(row) || pick(row, ["治疗范围"]);
    fullIfShortened(details, "方案与费用窗口", window, 90);
    detail(details, "价格依据与待核项", priceBasis(row) || "资料使用共用参考预算，待医院核实实际方案及报价。");
    detail(details, "适用条件", pick(row, ["匹配层级／限制", "服务匹配与限制", "方向与术式限制", "方向与接诊限制", "方向和接诊限制", "服务与适用限制", "接诊／路径边界", "可比条件"]));
    return makeItem(row, index, { title: hospital, subtitle: caseName, value, summary: short(window || "共用参考预算，需向医院核实；不能据此比较哪家实际更便宜。", 90), details });
  }
  const waiting = pick(row, ["预约与等待", "预约与等候", "预约和等待", "预约及时间"]);
  if (!waiting) return null;
  const summary = purpose === "waiting" ? waitingSummary(waiting) : short(waiting, 105);
  if (summary !== clean(waiting)) detail(details, "完整预约与等待说明", waiting);
  detail(details, "科室", pick(row, ["建议科室", "科室建议"]));
  detail(details, "适用条件", pick(row, ["接诊／路径边界", "可比条件", "服务匹配与限制", "方向与接诊限制"]));
  return makeItem(row, index, { title: hospital, subtitle: caseName, summary, details });
}

function waitingItem(row, index) {
  const details = [];
  const surgery = pick(row, ["手术"]);
  const network = pick(row, ["公布的旧联网名称", "旧联网", "联网（旧口径）"]);
  const medianKey = Object.keys(fields(row)).find((name) => /中位/.test(name) && /（周）/.test(name) && !/折|约|半紧急/.test(name));
  const p90Key = Object.keys(fields(row)).find((name) => /P90|第90|90百分位/.test(name) && /（周）/.test(name));
  const median = medianKey ? numeric(fields(row)[medianKey]) : null;
  const p90 = p90Key ? numeric(fields(row)[p90Key]) : null;
  const low = numeric(pick(row, ["历史低（月）"])), high = numeric(pick(row, ["历史高（月）"]));
  const period = (row.section_notes || []).filter((entry) => /20\d{2}/.test(text(entry))).join("；");
  detail(details, "统计期间与口径", period || pick(row, ["统计日期"]));
  detail(details, "适用范围", pick(row, ["适用范围", "统计对象", "统计人群", "适用人群"]));
  if (p90 != null) detail(details, "第90百分位", p90 + " 周；不是最长等待，也不代表个人排期。");
  detail(details, "使用限制", pick(row, ["使用限制", "不代表什么", "不等于什么", "统计阶段不同", "适用限制", "读数限制"]));
  detail(details, "个人预约", pick(row, ["个人预约", "个人安排", "个人日期", "个人排期"]));
  Object.keys(fields(row)).filter((name) => /中位|P90|第90/.test(name) && /（月）/.test(name) && !/折|约/.test(name)).forEach((name) => detail(details, name, text(fields(row)[name]) + " 个月"));
  const historicSurgery = surgery && low != null && high != null;
  return makeItem(row, index, {
    title: historicSurgery ? surgery : network || row.department || "等待时间参考",
    subtitle: historicSurgery ? "香港 · 历史手术预计范围" : [pick(row, ["科别及人群"]) || row.department, "香港 · 稳定新症首诊"].filter(Boolean).join(" · "),
    value: historicSurgery ? low + "–" + high + " 个月" : median != null ? "首诊中位 " + median + " 周" : "等待时间待核",
    summary: historicSurgery ? "历史预计范围，不能作为当前手术排期；不与首诊等待直接相加。" : "历史统计，个人排期以院方接收后的通知为准。", details
  });
}

function appointmentItem(row, index, waitingOnly) {
  const hospital = pick(row, ["医院", "深圳医院"]);
  const step = pick(row, ["地区／步骤", "地区／环节", "环节", "步骤", "步骤／主题", "入口名称"]);
  const person = pick(row, ["专家"]);
  const action = pick(row, ["怎么做", "怎样预约／办理", "怎么预约或处理", "如何预约", "怎么安排", "如何安排", "怎么办理", "如何办理", "预约／办理方式", "预约操作与其他方式", "预约渠道与科室", "预约渠道与亚专科", "预约渠道", "预约渠道及科室", "预约方式与科室", "办理说明"]);
  const wait = pick(row, ["等待或安排", "等待口径", "等待／排期", "等待／服务边界", "时间证据／边界", "等待／效率", "等待／排期口径", "等待及排期口径", "已核时间信息", "时间边界", "已核时间及边界", "已核时间与边界", "等待与服务边界", "等待及服务边界", "预约放号与实际排队边界"]);
  if ((!hospital && !step) || !(waitingOnly ? wait : action)) return null;
  const summary = waitingOnly ? wait : action;
  const details = [];
  fullIfShortened(details, waitingOnly ? "完整等待说明" : "完整预约步骤", summary, 110);
  if (!waitingOnly) detail(details, "预约与时间", wait);
  detail(details, "需要准备", pick(row, ["证件及资料", "需要准备", "身份及资料", "资料准备", "准备资料", "身份及资料准备", "资料与证件", "资料及证件", "所需准备", "身份建档和资料", "资料及建档", "身份与资料", "证件与资料"]));
  detail(details, "到诊安排", pick(row, ["到诊流程", "到诊后流程", "到诊／后续流程", "到诊／治疗流程"]));
  detail(details, "接诊与登记条件", pick(row, ["儿童特别事项", "接诊、院区及香港居民登记提示", "适用限制", "身份登记及接诊提示", "服务边界"]));
  detail(details, "官方微信", pick(row, ["官方微信名称"]));
  return makeItem(row, index, {
    title: hospital || displayLabel(step), subtitle: [hospital && person ? person : hospital ? step : pick(row, ["地区"]), row.department === "通用" ? "" : row.department].filter(Boolean).join(" · "),
    summary: short(summary, 110), details
  });
}

function clinicalItem(row, index) {
  const name = displayLabel(label(row));
  if (!name) return null;
  // 部分症状单元格末尾混入“本例呼吸平稳”等模拟状态，不投射到当前患者。
  const symptoms = pick(row, ["常见症状", "典型发病症状", "典型症状", "症状表现", "症状"])
    .replace(/[；;。]?\s*(?:本例|本次|该例|模拟情景).*$/, "");
  const details = [];
  fullIfShortened(details, "常见症状", symptoms, 100);
  detail(details, "必要评估与检查", pick(row, [], /必要.*(?:评估|检查)|建议科室及必要/));
  detail(details, "诊疗流程", pick(row, ["治疗与后续流程", "治疗及窗口边界", "治疗全流程与窗口", "所选就诊／治疗流程", "所选流程（C／S含义见主表）", "治疗与后续步骤", "治疗及后续流程"]));
  detail(details, "需要及时就医的变化", pick(row, [], /及时.*(?:处理|评估)|不宜.*等待|不宜等/));
  detail(details, "适用条件", pick(row, ["科室与适用条件", "就诊科室及治疗条件"]));
  return makeItem(row, index, { title: name, subtitle: row.department || "", summary: short(symptoms || "可展开查看资料中的评估与诊疗原则。", 100), details });
}

function feeItem(row, index) {
  const name = pick(row, ["项目名称", "项目", "名称", "流程环节", "就医环节"]);
  if (!name) return null;
  let low = pick(row, ["费用低（原币）", "费用低", "低费用", "低单价（当地币）", "低单价（人民币）", "低单价（港元）", "低单价", "最低价"]);
  let high = pick(row, ["费用高（原币）", "费用高", "高费用", "高单价（当地币）", "高单价（人民币）", "高单价（港元）", "高单价", "最高价"]);
  const price = pick(row, ["价格"]);
  // 目录的最高价 0 是待核标记，不能把“23 元”显示成“23–0 元”。
  if (numeric(price) > 0 && (!(numeric(low) > 0) || !(numeric(high) > 0))) low = high = price;
  if (/零值待核/.test(text(row.price_type)) && (numeric(low) === 0 || numeric(high) === 0)) low = high = "";
  const currency = pick(row, ["币种"]) || row.currency || (pick(row, ["低单价（港元）"]) ? "HKD" : pick(row, ["低单价（人民币）"]) ? "RMB" : "");
  const details = [];
  detail(details, "纳入条件", pick(row, [], /纳入.*条件|重复.*排除|重复.*边界|项目内涵/));
  detail(details, "数量", [pick(row, ["数量低", "低数量"]), pick(row, ["数量高", "高数量"])].filter(Boolean).join("–"));
  const value = !currency && numeric(low) != null && numeric(high) != null ? (low === high ? numberText(numeric(low)) : numberText(numeric(low)) + "–" + numberText(numeric(high))) + "（币种待核）" : money(low, high, currency);
  return makeItem(row, index, { title: clean(name), subtitle: pick(row, ["医院", "地区", "路线"]), value, summary: pick(row, ["单位", "计价单位"]), details });
}

function fallbackReply(reply) {
  return String(reply || "").split(/\r?\n/)
    .filter((line) => !/资料位置[：:]|来源[：:]|^\s*[•●]|^\s*\d+[.、]\s/.test(line))
    .map((line) => clean(line)).filter(Boolean).slice(0, 2).join("\n");
}

function presentProjectData(raw, response) {
  const hit = raw.hit || {};
  const rows = (Array.isArray(raw.rows) ? raw.rows : []).filter((row) => row && typeof row === "object");
  const purposes = Array.isArray(hit.purposes) ? hit.purposes : [];
  const wants = (purpose) => purposes.indexOf(purpose) !== -1;
  const focus = text(hit.subject || (hit.departments || []).join("、"));
  const titles = [];
  if (wants("expert")) titles.push("专家擅长");
  if (wants("cost")) titles.push("费用");
  if (wants("appointment")) titles.push("预约");
  if (wants("waiting")) titles.push("等待");
  if (wants("clinical")) titles.push("症状与诊疗");
  const title = titles.length ? (focus ? focus + " · " : "") + titles.join("与") + (wants("expert") && titles.length === 1 ? "" : "参考") : (focus ? focus + " · 就医参考" : "参考资料");
  const result = { title, intro: "", notices: [], sections: [], sourcesRequested: wants("source") };
  const costClarification = wants("cost") && !hit.subject && (hit.hospitals || []).length && !(hit.departments || []).length;
  if (costClarification) {
    result.intro = "可以查询" + hit.hospitals.join("、") + "的费用。请补充病种或具体检查、治疗项目，并说明要比较首诊、保守治疗还是手术全程。";
    return result;
  }
  if (!rows.length && !wants("source")) {
    result.intro = fallbackReply(response.reply) || "请补充病种、医院或具体项目，我再帮您查找。";
    return result;
  }
  let selected = rows;
  let example = "";
  if (wants("cost") && !hit.subject) {
    const first = rows.find((row) => row.kind === "comparison" && label(row)) || rows.find((row) => row.kind === "cost" && label(row));
    if (first) {
      example = label(first);
      selected = rows.filter((row) => !["cost", "comparison"].includes(row.kind) || label(row) === example);
    }
  }
  const pool = (kind) => selected.filter((row) => row.kind === kind);
  const comparisons = pool("comparison").filter((row) => !servicePending(row)).concat(pool("comparison").filter(servicePending));
  const add = (id, title, items) => { if (items.length) result.sections.push(section(id, title, items)); };
  if (wants("expert")) {
    add("experts", "专家与擅长方向", uniqueItems(pool("expert"), expertItem, (row) => [pick(row, ["医院"]), pick(row, ["姓名", "专家姓名"]), pick(row, ["科室", "科室／方向", "院方科室／方向"])].join("|")));
    if (pool("expert").length) result.notices.push("按公开擅长方向整理，接诊年龄、院区和号型以医院官方预约为准。");
  }
  if (wants("cost")) {
    add("cost-routes", "就医路线费用参考", uniqueItems(pool("cost"), costItem));
    add("hospital-costs", "医院费用参考", uniqueItems(comparisons, (row, index) => comparisonItem(row, index, "cost")));
    add("fee-items", "收费项目", uniqueItems(pool("fee_item"), feeItem));
    result.notices.push("参考预算，实际费用以院方为准。各院共用预算不代表实际报价，不能据此判断哪家更便宜。");
  }
  if (wants("waiting")) {
    add("waiting", "历史等待时间", uniqueItems(pool("waiting"), waitingItem));
    add("hospital-waiting", "医院预约与等待", uniqueItems(comparisons, (row, index) => comparisonItem(row, index, "waiting")));
    // 已有等待数据时不重复铺开整套预约流程；没有可用等待统计才用安排说明作答。
    if (!wants("appointment") && !result.sections.some((entry) => entry.id === "waiting" || entry.id === "hospital-waiting")) {
      add("waiting-arrangements", "预约与安排", uniqueItems(pool("appointment"), (row, index) => appointmentItem(row, index, true)));
    }
  }
  if (wants("appointment")) {
    add("appointment", "预约方式", uniqueItems(pool("appointment").concat(pool("guide")), (row, index) => appointmentItem(row, index, false)));
    if (!wants("waiting")) add("hospital-appointment", "医院预约方式", uniqueItems(comparisons, (row, index) => comparisonItem(row, index, "appointment")));
  }
  if (wants("waiting") || wants("appointment")) result.notices.push("未连接实时号源；放号窗口、历史首诊等待和手术排期分别计算。");
  if (wants("clinical")) {
    add("clinical", "症状与诊疗参考", uniqueItems(pool("clinical"), clinicalItem));
    result.notices.push("资料用于了解常见症状与诊疗原则，不能据此确定个人诊断。");
  }
  if (example) result.intro = "先以“" + displayLabel(example) + "”的同一方案比较。您也可以指定病种或治疗方式。";
  else if (result.sections.length) result.intro = "";
  else if (wants("source")) result.intro = "以下是本次资料的来源。";
  else result.intro = fallbackReply(response.reply) || "暂未找到可展示的对应记录，请补充病种、医院或项目。";
  return result;
}

module.exports = { presentProjectData };
