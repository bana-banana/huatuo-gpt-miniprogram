(function initBilling(root) {
  "use strict";

  function choice(id, record) {
    const today = new Date().toLocaleDateString("sv-SE", { timeZone: "Asia/Hong_Kong" });
    return {
      choice: id, quote: null, fields: {
        visit_date: today, hospital_id: record.journey.hospitalId || "",
        department_id: ""
      }
    };
  }

  function render(record, ctx) {
    const { t, escapeHTML: esc, state, currencyTools } = ctx;
    const x = value => esc(t(value));
    const { choice: id, fields: f, quote } = record.priceOptions;
    const rules = state.paymentRules;
    if (!rules) return '<p class="policy-note">' + x("政策资料暂不可用，仅显示原价。") + '</p>';
    const hcv = id === "hcv";
    const policy = rules[id];
    const org = policy?.providers[f.hospital_id];
    const hk = org?.region === "HK";
    const suffix = hk ? "hkd" : "rmb";
    const sign = hk ? "HK$" : "¥";
    const valid = quote?.status === "estimated";
    const fmt = n => currencyTools.formatNumber(n);
    const input = (key, title, type = "number", attr = "") => `
      <label class="bill-input">${x(title)}
        <input name="${key}" type="${type}" value="${esc(f[key] ?? "")}"
          ${type === "number" ? (attr.includes("min=") ? "" : 'min="0" ') + 'inputmode="decimal"' : ""} ${attr}>
      </label>`;
    const amount = (key, label, attr = "") => input(key, label, "number", 'step="0.01" '+attr);
    const check = (key, label) => `
      <label class="bill-check">
        <input type="checkbox" name="${key}" ${f[key] ? "checked" : ""}>
        <span>${x(label)}</span>
      </label>`;
    const select = (key, title, items) => `
      <label class="bill-input">${x(title)}
        <select name="${key}">
          <option value="">${x("请选择")}</option>
          ${items.map(([v,label]) => `<option value="${esc(v)}" ${v === f[key] ? "selected" : ""}>${x(label)}</option>`).join("")}
        </select>
      </label>`;
    const options = [
      ["hcv", `长者医疗券（年满${rules.hcv.age}岁）`, `从年满${rules.hcv.age}岁当年的 1 月 1 日起，可用现有券额及适用奖赏支付指定门诊费用。`],
      ["ha_pilot", "医管局病人先导计划", "限港大深圳医院指定覆诊，按共付额和本期剩余资助估算。"]
    ];
    const summary = `<div class="section-heading">
        <div><p class="eyebrow">${x("同次就诊不可叠加")}</p><h2>${x("优惠政策")}</h2></div>
        <button type="button" data-policy-id="none" class="bill-clear" ${id === "none" ? "disabled" : ""}>${x(id === "none" ? "全额自费" : "恢复自费")}</button>
      </div>
      <div class="policy-grid" aria-label="${x("本次选择一项政策")}">
        ${options.map(([v,title,note])=>`
          <button type="button" class="policy-option ${id === v ? "is-selected" : ""}" data-policy-id="${v}" aria-pressed="${id === v}">
            <span class="option-radio"></span>
            <span><strong>${x(title)}</strong><small>${x(note)}</small></span>
          </button>`).join("")}
      </div>`;
    if (!policy) return `<section class="content-card preferential-card">${summary}</section>`;
    const institutions = Object.entries(policy.providers).map(([key,p])=>[key,p.name]);
    if (!org && f.hospital_id && ctx.services.getHospital(f.hospital_id)) {
      institutions.unshift([f.hospital_id,ctx.services.getHospital(f.hospital_id).name + "（不适用）"]);
    }
    const note = hcv
      ? `可考虑使用长者医疗券，实际抵扣取决于账户现有余额和院方结算。每年发放的 HK$${fmt(policy.annual_hkd)} 不代表现有余额。基础券累计上限 HK$${fmt(policy.base_cap_hkd)}。`
      : `${policy.start} 至 ${policy.end}。普通合资格门诊每次自付首 ¥${policy.copay_rmb}，不足该金额按原价支付。资助不超过本期剩余额度，不能用医疗券补付。`;
    const eligibility = hcv ? `
        ${input("birth_year","出生年份（只填年份）","number",'step="1" min="1900" max="9999"')}
        ${check("has_valid_hkid_or_exemption","确认持有效香港身份证或豁免登记证明书")}
        <p>${x("不限永久居民。若签发身份证所依据的入境或逗留许可已失效，则不符合条件。")}</p>
        ${check("service_confirmed","已确认该科室及本次门诊服务可使用医疗券")}
      ` : `
        ${check("ha_followup_eligible","属于合资格病人，已有医管局指定专科或家庭医学覆诊预约")}
        ${check("ha_pilot_approved","已完成申请并获批")}
        ${check("service_confirmed","本次为预约对应科室的指定慢病覆诊")}
        ${check("ha_waiver_verified","可能享有费用豁免（须医管局核实，不自动免付）")}
      `;
    const pay = hcv ? `
        ${input("hcv_base_balance_hkd","当前基础券余额（HK$）","number",'step="1" max="'+policy.base_cap_hkd+'"')}
        ${hk ? "" : input("hcv_fx_hkd_per_rmb","就诊当月官方换算率（¥1 对应港元）","number",'step="0.001" min="0.001" max="100"')}
        ${check("use_max","尽量用券支付合规费用")}
        ${f.use_max ? "" : amount("hcv_requested_pay_"+suffix,"本次想用券支付（"+sign+"）")}
        ${org?.no_reward?.includes(f.department_id) ? "" : check("reward_eligible","已确认属于奖赏适用的指定基层医疗服务")}
        ${f.reward_eligible && !org?.no_reward?.includes(f.department_id) ? `
          ${input("hcv_reward_balance_hkd","现有未过期奖赏（HK$，不填按 0）","number",'step="1"')}
          ${amount("year_qualified_base_spend_hkd","本年此前合规基础券支出（HK$，选填）")}
          ${select("reward_received_this_year", "今年是否已获奖赏", [["yes","已获得"],["no","尚未获得"]])}
          <p>${x(`先用已有奖赏，再用基础券。同年指定服务的基础券支出满 HK$${fmt(policy.threshold_hkd)}，预计可获 HK$${policy.reward_hkd} 奖赏，每年一次，只供以后使用。`)}</p>` : ""}
      ` : amount("ha_subsidy_remaining_rmb","本期剩余资助（¥，上限 "+policy.annual_rmb+"）",'max="'+policy.annual_rmb+'"');
    const output = valid ? `
        <div class="bill-total">${x("预计现金自付")} <strong>${sign}${fmt(quote.cash)}</strong></div>
        <div>${x("完整自费价")} ${sign}${fmt(quote.original)}　${x(hcv ? "用券支付" : "本次资助")} ${sign}${fmt(hcv ? quote.voucher_payment : quote.subsidy_rmb)}</div>
        ${hcv ? `<div>${x("预计扣券")} HK$${fmt(quote.debit_hkd)}${x("（奖赏")} HK$${fmt(quote.reward_used_hkd)}${x("，基础券")} HK$${fmt(quote.base_used_hkd)}）</div>` : ""}`
      : quote?.original != null ? `<div>${x("完整自费价")} ${sign}${fmt(quote.original)}</div>` : "";
    return `<section class="content-card preferential-card">
      ${summary}
      <p class="policy-note">${x(note)}</p>
      <form id="billingForm" autocomplete="off">
        <h3>${x("按虚构账单试算")}</h3>
        <p>${x("可选填。此处单独试算虚构账单，不更改上方预算或行程。请勿填写真实个人资料。")}</p>
        ${input("visit_date","就诊日期","date")}
        ${select("hospital_id","就诊机构",institutions)}
        ${!org && f.hospital_id ? `<p role="status">${x("当前机构不在本计划名单内，不扣减费用。")}</p>` : ""}
        ${org ? `
          ${select("department_id","适用科室",org.departments.map(d=>[d,d]))}
          ${eligibility}
          <p>${x(hcv ? "住院、日间手术、预缴、单独购买药品或器材等请计入不适用费用。" : "偶发新病、住院、日间住院、急症、内窥镜、活检和 PET 等不适用。")}</p>
          ${amount("eligible_fee_"+suffix,"合规门诊费用（"+sign+"）")}
          ${amount("ineligible_fee_"+suffix,"不适用费用（"+sign+"，不填按 0）")}
          ${pay}
          <button class="primary-button" type="submit">${x("估算现金自付")}</button>` : ""}
        <div id="billResult" role="status" ${quote ? "" : "hidden"}>${output}<div>${x(quote?.message || "")}</div></div>
      </form>
    </section>`;
  }

  function payload(record) {
    const {choice,fields,visitType} = record.priceOptions;
    const data = {...fields,policy_choice:choice,visit_type:visitType};
    if (choice === "hcv") {
      if (!data.reward_received_this_year) delete data.reward_received_this_year;
      else data.reward_received_this_year = data.reward_received_this_year === "yes";
    }
    return data;
  }

  root.Billing = { render, choice, payload };
})(window);
