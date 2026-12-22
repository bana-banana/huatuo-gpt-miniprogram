(function initRecordViews(root) {
  "use strict";

  const urgentNotice = "请立即前往就近的急诊科，香港拨 999、内地拨 120，不要等待跨境就诊。";

  function formatDateTime(iso, language) {
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return "";
    return new Intl.DateTimeFormat(language === "zh-Hant" ? "zh-HK" : "zh-CN", {
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      hour12: false
    }).format(date);
  }

  function formatRange(values, symbol, currencyTools) {
    return `${symbol}${currencyTools.formatNumber(values.low)}–${currencyTools.formatNumber(values.high)}`;
  }

  function calculateRecordPrice(record, ctx) {
    const options = record.triage.level === "urgent"
      ? { ...record.priceOptions, visitType: "emergency", insuranceId: "self", policyIds: [] }
      : record.priceOptions;
    const source = ctx.services.getPricing(options.visitType);
    const estimate = ctx.services.calculatePolicyEstimate({
      source,
      insuranceId: options.insuranceId,
      policyIds: options.policyIds,
      currency: options.currency,
      exchangeRate: ctx.EXCHANGE_RATE
    });
    return { source, estimate, options };
  }

  function renderModal(ctx) {
    const { state, t, escapeHTML, getRecord } = ctx;
    if (!state.modal) return "";
    if (state.modal.type === "diagnosis-ready") {
      const record = getRecord(state.modal.recordId);
      const triage = record ? ctx.translateObject(record.triage, state.language) : null;
      const urgent = triage?.level === "urgent";
      return `
        <div class="modal-backdrop" role="presentation">
          <section class="modal-card diagnosis-modal${urgent ? " is-urgent" : ""}" role="dialog" aria-modal="true" aria-labelledby="result-modal-title">
            <h2 id="result-modal-title">${escapeHTML(t("初诊结果"))}</h2>
            ${
              triage
                ? `
                  <div class="modal-result-summary">
                    <strong>${escapeHTML(triage.department)} · ${escapeHTML(urgent ? t("立即就医") : triage.title)}</strong>
                    <p>${escapeHTML(urgent ? triage.description || t(urgentNotice)
                      : t("查看完整小结后，可预估费用、准备就诊资料并选择医院。"))}</p>
                  </div>`
                : ""
            }
            <p class="modal-copy">${escapeHTML(t("以上为初步分诊建议，不能替代医生面诊。"))}</p>
            <div class="modal-actions">
              <button class="secondary-button" type="button" data-modal-action="stay">${escapeHTML(t("继续对话"))}</button>
              <button class="primary-button" type="button" data-modal-action="open-record" data-record-id="${escapeHTML(state.modal.recordId)}" data-record-tab="diagnosis">${escapeHTML(t("查看完整小结"))}</button>
            </div>
            <button class="modal-close" type="button" data-modal-action="stay" aria-label="${escapeHTML(t("关闭"))}">×</button>
          </section>
        </div>
      `;
    }
    if (state.modal.type === "delete-record") {
      return `
        <div class="modal-backdrop" role="presentation">
          <section class="modal-card modal-danger" role="dialog" aria-modal="true" aria-labelledby="delete-modal-title">
            <div class="modal-warning-mark" aria-hidden="true">!</div>
            <p class="eyebrow">${escapeHTML(t("删除问诊记录"))}</p>
            <h2 id="delete-modal-title">${escapeHTML(t("删除这条问诊记录？"))}</h2>
            <p class="modal-copy">${escapeHTML(t(state.modal.recordId === state.activeRecordId
              ? "这条记录及其费用和行程将被删除，当前对话和授权也会结束。其他记录会保留。"
              : "只删除这条记录及其对话摘要、费用和行程。其他记录和当前对话不受影响。"))}</p>
            <div class="modal-actions">
              <button class="secondary-button" type="button" data-modal-action="stay">${escapeHTML(t("取消"))}</button>
              <button class="danger-button" type="button" data-modal-action="confirm-delete" data-record-id="${escapeHTML(state.modal.recordId)}">${escapeHTML(t("确认删除"))}</button>
            </div>
            <button class="modal-close" type="button" data-modal-action="stay" aria-label="${escapeHTML(t("关闭"))}">×</button>
          </section>
        </div>
      `;
    }
    return "";
  }

  function renderRecords(ctx) {
    const { state, t, uiPage, escapeHTML, services, getRecord } = ctx;
    const ui = uiPage("records");
    const nav = uiPage("nav");
    const query = state.recordsQuery.trim().toLowerCase();
    const recordItems = [...state.records].sort((a, b) =>
      String(b.updatedAt).localeCompare(String(a.updatedAt))
    );
    let visibleCount = 0;
    const cards = recordItems
      .map((record) => {
        const status = ctx.recordStatusMeta(record);
        const triage = ctx.translateObject(record.triage, state.language);
        const { estimate, options } = calculateRecordPrice(record, ctx);
        const symbol = ctx.currencyTools.getSymbol(options.currency);
        const hospitalName = triage.level !== "urgent" && record.journey && record.journey.hospital
          ? t(record.journey.hospital.shortName || record.journey.hospital.name)
          : "";
        const searchText = [
          record.title,
          triage.title,
          triage.department,
          ...(triage.summary || []),
          hospitalName,
          record.updatedAt,
          formatDateTime(record.updatedAt, state.language)
        ]
          .join(" ")
          .toLowerCase();
        const matched = !query || searchText.includes(query);
        if (matched) visibleCount += 1;
        const journeyProgress = ctx.recordJourneyProgress(record);
        const showJourney = record.journey && record.journey.confirmed;
        return `
          <article class="record-card ${matched ? "" : "is-hidden"}" data-record-card data-search="${escapeHTML(searchText)}">
            <button class="record-card-main" type="button" data-open-record="${escapeHTML(record.id)}" data-record-tab="diagnosis">
              <span class="record-card-topline">
                <span class="record-status ${status.className}">${escapeHTML(status.label)}</span>
                <time>${escapeHTML(formatDateTime(record.updatedAt, state.language))}</time>
              </span>
              <strong class="record-card-title">${escapeHTML(t(record.title))}</strong>
              <span class="record-card-meta">${escapeHTML(triage.title)} · ${escapeHTML(triage.department)}</span>
              ${triage.level === "urgent" ? "" : `<span class="record-card-tags">
                <span>${escapeHTML(t("个人自付"))} ${escapeHTML(formatRange(estimate.display.selfPay, symbol, ctx.currencyTools))}</span>
                ${
                  hospitalName
                    ? `<span>${escapeHTML(hospitalName)}</span>`
                    : ""
                }
                ${
                  showJourney
                    ? `<span>${escapeHTML(t("就医进度"))} ${journeyProgress}/13</span>`
                    : ""
                }
              </span>`}
            </button>
            <div class="record-card-actions">
              <button type="button" data-open-record="${escapeHTML(record.id)}" data-record-tab="diagnosis">${escapeHTML(ui.openRecord)}</button>
              <button type="button" data-open-record="${escapeHTML(record.id)}" data-record-tab="journey">${escapeHTML(triage.level === "urgent" ? t("急诊指引") : ui.continueJourney)}</button>
              <button class="record-delete-link" type="button" data-action="prompt-delete-record" data-record-id="${escapeHTML(record.id)}">${escapeHTML(t("删除"))}</button>
            </div>
          </article>
        `;
      })
      .join("");

    return `
      <section class="screen is-active" id="screen-records" aria-labelledby="records-title">
        <header class="subpage-header">
          <button class="back-button" type="button" data-go="chat" aria-label="${escapeHTML(ui.back)}">‹</button>
          <div class="header-center">
            <span>${escapeHTML(ui.overline)}</span>
            <h1 id="records-title">${escapeHTML(ui.title)}</h1>
          </div>
          <div class="record-tools"><button type="button" class="privacy-mini" data-privacy>${ctx.escapeHTML(ctx.t("隐私"))}</button>${ctx.renderLanguageButton()}</div>
        </header>
        <div class="page-scroll records-scroll">
          <section class="records-intro">
            <div class="records-intro-copy">
              <p class="eyebrow">${escapeHTML(ui.overline)}</p>
              <h2>${escapeHTML(t("问诊历史"))}</h2>
              <p>${escapeHTML(t("新对话会保留已有小结、费用和就医进度。15 分钟未提交、刷新浏览器或关闭网页后清除。"))}</p>
            </div>
            <div class="records-count">
              <strong>${state.records.length}</strong>
              <span>${escapeHTML(ui.countSuffix)}</span>
            </div>
          </section>
          <label class="records-search">
            <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="6.5"/><path d="m16 16 4 4"/></svg>
            <input id="recordsSearch" type="search" value="${escapeHTML(state.recordsQuery)}" placeholder="${escapeHTML(ui.searchPlaceholder)}" aria-label="${escapeHTML(ui.searchPlaceholder)}" autocomplete="off" />
          </label>
          ${
            state.records.length
              ? `
                <div class="records-list" id="recordsList">${cards}</div>
                <div class="empty-state records-empty ${visibleCount ? "" : "is-visible"}" id="recordsSearchEmpty">
                  <div class="empty-state-icon" aria-hidden="true">⌕</div>
                  <strong>${escapeHTML(ui.searchEmptyTitle)}</strong>
                  <p>${escapeHTML(ui.searchEmptyCopy)}</p>
                  <button class="secondary-button" type="button" data-go="chat">${escapeHTML(ui.startConsultation)}</button>
                </div>`
              : `
                <div class="empty-state">
                  <div class="empty-state-icon" aria-hidden="true">＋</div>
                  <strong>${escapeHTML(ui.emptyTitle)}</strong>
                  <p>${escapeHTML(ui.emptyCopy)}</p>
                  <button class="primary-button" type="button" data-go="chat">${escapeHTML(ui.startConsultation)}</button>
                </div>`
          }
          <p class="records-archive-note">${escapeHTML(ui.archiveNote)}</p>
        </div>
      </section>
    `;
  }

  function renderRecordHeader(record, ctx, uiRecord) {
    const { state, escapeHTML } = ctx;
    return `
      <header class="subpage-header record-header">
        <button class="back-button" type="button" data-go="records" aria-label="${escapeHTML(uiRecord.backToRecords)}">‹</button>
        <div class="header-center">
          <span>${escapeHTML(uiRecord.overline)}</span>
          <h1 id="record-title">${escapeHTML(ctx.t(record.title))}</h1>
        </div>
        <div class="record-tools"><button type="button" class="privacy-mini" data-privacy>${ctx.escapeHTML(ctx.t("隐私"))}</button>${ctx.renderLanguageButton()}</div>
      </header>
    `;
  }

  function renderRecordTabs(record, ctx, uiRecord) {
    const { state, escapeHTML } = ctx;
    const tabs = record.triage.level === "urgent" ? [
      ["diagnosis", uiRecord.diagnosisTab],
      ["journey", uiRecord.journeyTab],
      ["preparation", uiRecord.preparationTab],
      ["pricing", uiRecord.pricingTab]
    ] : [
      ["diagnosis", uiRecord.diagnosisTab],
      ["pricing", uiRecord.pricingTab],
      ["preparation", uiRecord.preparationTab],
      ["journey", uiRecord.journeyTab]
    ];
    return `
      <nav class="record-tabs" aria-label="${escapeHTML(uiRecord.tabsLabel)}">
        ${tabs
          .map(
            ([tab, label]) => `
              <button
                type="button"
                class="${state.recordTab === tab ? "is-selected" : ""}"
                data-record-tab="${tab}"
                data-record-id="${escapeHTML(record.id)}"
                ${state.recordTab === tab ? 'aria-current="page"' : ""}
              >${escapeHTML(label)}</button>`
          )
          .join("")}
      </nav>
    `;
  }

  function renderDiagnosisTab(record, ctx) {
    const { state, uiPage, escapeHTML, t } = ctx;
    const ui = uiPage("diagnosis");
    const result = ctx.translateObject(record.triage, state.language);
    const actions = Array.isArray(result.actions) ? result.actions : [];
    const summary = Array.isArray(result.summary) ? result.summary : [];
    const urgent = result.level === "urgent";
    const isApiResult = record.triage.source === "api";
    const messages = record.messages || [];
    const answers = record.consultationAnswers || {};
    const answerRows = [
      [t("症状"), answers.symptom],
      [t("持续时间"), answers.duration],
      [t("危险信号"), answers.redFlags],
      [t("基础情况"), answers.history]
    ].filter(([, value]) => value);
    return `
      <section class="triage-card ${urgent ? "is-urgent" : ""}" id="triageCard" ${urgent ? 'role="alert"' : ""}>
        <div class="triage-topline">
          <span class="status-symbol"></span>
          <p>${escapeHTML(ui.currentAdvice)}</p>
          <span class="demo-pill">${escapeHTML(isApiResult ? ui.realResult : ui.demoResult)}</span>
        </div>
        <h2>${escapeHTML(urgent ? t("请立即前往就近的急诊科") : result.title)}</h2>
        ${urgent || !isApiResult ? `<p>${escapeHTML(urgent && record.triage.description === urgentNotice
          ? t("请按所在地区联系急救服务，不要等待跨境就诊。") : result.description)}</p>` : ""}
        ${urgent ? emergencyNumbers(ctx) : `<div class="triage-facts">
          <div><span>${escapeHTML(ui.department)}</span><strong>${escapeHTML(result.department)}</strong></div>
          <div><span>${escapeHTML(ui.visitWindow)}</span><strong>${escapeHTML(result.visitWindow)}</strong></div>
        </div>`}
      </section>
      ${
        record.triage.lowConfidence
          ? `<p class="confidence-note">${escapeHTML(ui.lowConfidence)}</p>`
          : ""
      }
      ${
        isApiResult && Number(record.triage.elapsedSec) > 0
          ? `<p class="response-meta">${escapeHTML(ui.elapsedPrefix)} ${escapeHTML(record.triage.elapsedSec)} ${escapeHTML(ui.elapsedSuffix)}</p>`
          : ""
      }
      ${summary.length ? `<section class="content-card symptom-card">
        <div class="section-heading"><h2>${escapeHTML(ui.summaryTitle)}</h2></div>
        <p>${escapeHTML(summary.join("；"))}</p>
      </section>` : ""}
      ${actions.length ? `<section class="content-card visit-notes">
        <div class="section-heading"><h2>${escapeHTML(ui.actionTitle)}</h2></div>
        <ul class="summary-list">
          ${actions.map((item) => `<li>${escapeHTML(item)}</li>`).join("")}
        </ul>
      </section>` : ""}
      <section class="content-card consultation-archive-card">
        <div class="section-heading">
          <div>
            <p class="eyebrow">${escapeHTML(t("问诊信息"))}</p>
            <h2>${escapeHTML(ctx.uiPage("record").consultationSnapshot)}</h2>
          </div>
          <button class="text-link-button" type="button" data-action="toggle-conversation">
            ${escapeHTML(state.showConversation ? ctx.uiPage("record").hideConversation : ctx.uiPage("record").showConversation)}
          </button>
        </div>
        ${
          answerRows.length
            ? `<dl class="consultation-answers">${answerRows
                .map(
                  ([key, value]) => `<div><dt>${escapeHTML(key)}</dt><dd>${escapeHTML(t(value))}</dd></div>`
                )
                .join("")}</dl>`
            : ""
        }
        ${
          state.showConversation
            ? `
              <div class="conversation-snapshot">
                ${messages.length
                  ? messages
                      .map(
                        (message) => `
                          <div class="snapshot-message ${message.role}">
                            <span>${escapeHTML(message.role === "assistant" ? "AI" : t("我"))}</span>
                            <p>${escapeHTML(t(message.text))}</p>
                          </div>`
                      )
                      .join("")
                  : `<p class="empty-note">${escapeHTML(t("本次问诊没有可展示的对话文本。"))}</p>`}
              </div>`
            : ""
        }
      </section>
      ${urgent ? "" : `<aside class="warning-note">
        <p>${escapeHTML(isApiResult && result.description ? result.description : ui.warningCopy)}</p>
      </aside>`}
      <p class="record-saved-note">${escapeHTML(ctx.uiPage("record").savedNote)}</p>
    `;
  }

  function renderPricingTab(record, ctx) {
    const { state, uiPage, escapeHTML, t, services, currencyTools } = ctx;
    const ui = uiPage("pricing");
    const { source, estimate, options } = calculateRecordPrice(record, ctx);
    const currency = options.currency;
    const symbol = currencyTools.getSymbol(currency);
    const insurancePlans = ctx.translateObject(services.insurancePlans, state.language);
    const policies = ctx.translateObject(services.preferentialPolicies, state.language);
    const chosenInsurance =
      insurancePlans.find((plan) => plan.id === options.insuranceId) || insurancePlans[0];
    const rows = ctx.translateObject(estimate.rows, state.language);
    const urgent = record.triage.level === "urgent";
    const hospital = !urgent && record.journey && record.journey.hospital;
    const visitTypes = [
      ["general", ui.general],
      ["specialist", ui.specialist],
      ["emergency", ui.emergency]
    ];
    const selfPayRange = formatRange(estimate.display.selfPay, symbol, currencyTools);
    const originalRange = formatRange(estimate.display.original, symbol, currencyTools);
    const insuranceRange = formatRange(estimate.display.insuranceSupport, symbol, currencyTools);
    const discountRange = formatRange(estimate.display.policyDiscount, symbol, currencyTools);
    const rateNote = t(currencyTools.buildRateNote(currency, ctx.EXCHANGE_RATE));
    return `
      <section class="estimate-hero pricing-hero">
        <span class="demo-pill light">${escapeHTML(ui.demoEstimate)}</span>
        <p>${escapeHTML(urgent ? t("深圳急诊费用示例") : ui.estimateLabel)}</p>
        <div class="price-range">
          <span id="currencySymbol">${escapeHTML(symbol)}</span>
          <strong id="priceLow">${escapeHTML(currencyTools.formatNumber(estimate.display.selfPay.low))}</strong>
          <span class="range-dash">–</span>
          <strong id="priceHigh">${escapeHTML(currencyTools.formatNumber(estimate.display.selfPay.high))}</strong>
        </div>
        <p class="estimate-caption">${escapeHTML(urgent ? t("虚构金额，仅演示费用构成，不适用于香港急症室。实际费用以就诊医院结算为准。") : ui.policyCaption)}</p>
        <div class="currency-switch" role="group" aria-label="${escapeHTML(t("选择币种"))}">
          <button class="${currency === "CNY" ? "is-selected" : ""}" type="button" data-currency="CNY">${escapeHTML(ui.currencyCny)}</button>
          <button class="${currency === "HKD" ? "is-selected" : ""}" type="button" data-currency="HKD">${escapeHTML(ui.currencyHkd)}</button>
        </div>
        <p class="rate-note">${escapeHTML(rateNote)}</p>
      </section>

      ${
        hospital
          ? `
            <section class="hospital-context">
              <div>
                <span class="hospital-context-label">${escapeHTML(t("关联医院"))}</span>
                <strong class="hospital-context-name">${escapeHTML(t(hospital.name))}</strong>
              </div>
              <span class="hospital-context-note">${escapeHTML(ui.hospitalPriceNote)}</span>
            </section>`
          : ""
      }

      ${urgent ? "" : `<section class="content-card policy-summary-card">
        <div class="section-heading">
          <div><p class="eyebrow">${escapeHTML(ui.summaryEyebrow)}</p><h2>${escapeHTML(ui.summaryTitle)}</h2></div>
          <span class="updated-label">${escapeHTML(t("演示测算"))}</span>
        </div>
        <div class="policy-summary-grid">
          <div><span>${escapeHTML(ui.catalogPrice)}</span><strong>${escapeHTML(originalRange)}</strong></div>
          <div><span>${escapeHTML(ui.insuranceSupport)}</span><strong class="is-saving">− ${escapeHTML(insuranceRange)}</strong></div>
          <div><span>${escapeHTML(ui.policyDiscount)}</span><strong class="is-saving">− ${escapeHTML(discountRange)}</strong></div>
          <div class="is-total"><span>${escapeHTML(ui.selfPay)}</span><strong>${escapeHTML(selfPayRange)}</strong></div>
        </div>
      </section>

      <section class="visit-type-card">
        <div class="section-heading compact">
          <div><p class="eyebrow">${escapeHTML(ui.adjustEyebrow)}</p><h2>${escapeHTML(ui.visitTypeTitle)}</h2></div>
        </div>
        <div class="segment-control" id="visitTypes" role="group" aria-label="${escapeHTML(ui.visitTypeTitle)}">
          ${visitTypes
            .map(
              ([value, label]) => `
                <button class="${options.visitType === value ? "is-selected" : ""}" type="button" data-visit-type="${value}">
                  ${escapeHTML(label)}
                </button>`
            )
            .join("")}
        </div>
        <p class="selection-note">${escapeHTML(t(source.note))}</p>
      </section>

      <section class="content-card insurance-card">
        <div class="section-heading">
          <div><p class="eyebrow">${escapeHTML(ui.insuranceEyebrow)}</p><h2>${escapeHTML(ui.insuranceTitle)}</h2></div>
          <span class="demo-pill soft">${escapeHTML(t("演示"))}</span>
        </div>
        <div class="insurance-grid" role="radiogroup" aria-label="${escapeHTML(ui.insuranceTitle)}">
          ${insurancePlans
            .map(
              (plan) => `
                <button
                  type="button"
                  role="radio"
                  aria-checked="${options.insuranceId === plan.id}"
                  class="insurance-option ${options.insuranceId === plan.id ? "is-selected" : ""}"
                  data-insurance-id="${plan.id}"
                >
                  <span class="option-radio"></span>
                  <span><strong>${escapeHTML(plan.name)}</strong><small>${escapeHTML(t(plan.note))}</small></span>
                </button>`
            )
            .join("")}
        </div>
        <p class="policy-note"><strong>${escapeHTML(ui.insuranceNotePrefix)}：</strong>${escapeHTML(t(chosenInsurance.note))}</p>
      </section>

      <section class="content-card preferential-card">
        <div class="section-heading">
          <div><p class="eyebrow">${escapeHTML(ui.policiesEyebrow)}</p><h2>${escapeHTML(ui.policiesTitle)}</h2></div>
          <span class="step-count">${options.policyIds.length} ${escapeHTML(t("项已选"))}</span>
        </div>
        <div class="policy-grid">
          ${policies
            .map(
              (policy) => `
                <button
                  type="button"
                  class="policy-option ${options.policyIds.includes(policy.id) ? "is-selected" : ""}"
                  data-policy-id="${policy.id}"
                  aria-pressed="${options.policyIds.includes(policy.id)}"
                >
                  <span class="option-check">${options.policyIds.includes(policy.id) ? "✓" : ""}</span>
                  <span><strong>${escapeHTML(policy.name)}</strong><small>${escapeHTML(policy.description)}</small></span>
                </button>`
            )
            .join("")}
        </div>
      </section>`}

      <section class="content-card">
        <div class="section-heading">
          <div><p class="eyebrow">${escapeHTML(ui.breakdownEyebrow)}</p><h2>${escapeHTML(urgent ? t("急诊项目明细") : ui.breakdownTitle)}</h2></div>
          <span class="updated-label">${escapeHTML(ui.demoData)}</span>
        </div>
        <div class="breakdown policy-breakdown">
          ${
            rows.length
              ? rows
                  .map((item) => {
                    const catalogText = `${symbol}${currencyTools.formatNumber(item.originalLowDisplay)}–${currencyTools.formatNumber(item.originalHighDisplay)}`;
                    if (urgent) return `<div class="breakdown-row policy-breakdown-row">
                      <div class="policy-breakdown-copy"><span class="breakdown-label">${escapeHTML(item.label)}</span>
                      <strong class="breakdown-amount">${escapeHTML(catalogText)}</strong></div>
                    </div>`;
                    const selfPayText = `${symbol}${currencyTools.formatNumber(item.selfPayLowDisplay)}–${currencyTools.formatNumber(item.selfPayHighDisplay)}`;
                    const ratio =
                      item.originalHigh > 0
                        ? Math.max(4, Math.min(100, Math.round((item.selfPayHigh / item.originalHigh) * 100)))
                        : 0;
                    return `
                      <div class="breakdown-row policy-breakdown-row">
                        <div class="policy-breakdown-copy">
                          <span class="breakdown-label">${escapeHTML(item.label)}</span>
                          <span class="catalog-amount"><small>${escapeHTML(ui.catalogPrice)}</small> ${escapeHTML(catalogText)}</span>
                          <span class="breakdown-amount"><small>${escapeHTML(ui.breakdownSelfPay)}</small> ${escapeHTML(selfPayText)}</span>
                        </div>
                        <div class="breakdown-bar"><span style="width: ${ratio}%"></span></div>
                      </div>`;
                  })
                  .join("")
              : `<p class="empty-note">${escapeHTML(ui.noBreakdown)}</p>`
          }
        </div>
      </section>

      ${urgent ? "" : `<section class="content-card policy-card">
        <div class="policy-icon" aria-hidden="true">i</div>
        <div>
          <h2>${escapeHTML(ui.policyTitle)}</h2>
          <p>${escapeHTML(ui.demoPolicyNote)}</p>
        </div>
      </section>`}
    `;
  }

  function journeyChecklistItems(ui) {
    return [
      ["documents", ui.idItem, ui.idHint],
      ["appointment", ui.appointmentItem, ui.appointmentHint],
      ["records", ui.recordsItem, ui.recordsHint],
      ["payment", ui.paymentItem, ui.paymentHint],
      ["return", ui.returnItem, ui.returnHint]
    ];
  }

  function journeyHospitalRows(record, ctx, ui) {
    const workspace = ctx.state.routeWorkspace;
    const routesById =
      workspace.recordId === record.id && workspace.routesById ? workspace.routesById : {};
    const rows = ctx.services.getHospitals().map((hospital) => {
      const route = routesById[hospital.id];
      const available = Boolean(route && route.available);
      return {
        ...hospital,
        route,
        available,
        distanceText: available ? `${route.distanceKm.toFixed(1)} km` : ui.distancePending,
        durationText: available ? `${route.durationMin} ${ui.durationSuffix}` : ""
      };
    });
    if (Object.keys(routesById).length) {
      rows.sort((a, b) => {
        if (!a.available) return 1;
        if (!b.available) return -1;
        return a.route.durationMin - b.route.durationMin;
      });
    }
    const selectedId = record.journey.hospitalId || (rows[0] && rows[0].id) || "";
    const selected = rows.find((item) => item.id === selectedId) || rows[0];
    return { rows, selected, routesById };
  }

  function renderJourneySetup(record, ctx, ui) {
    const { state, t, escapeHTML, services, currencyTools } = ctx;
    const workspace = state.routeWorkspace;
    const isWorkspaceForRecord = workspace.recordId === record.id;
    const { rows, selected } = journeyHospitalRows(record, ctx, ui);
    const routeMode = record.journey.routeMode || "hsr";
    const routeEstimate = selected
      ? ctx.translateObject(
          services.estimateRoute({
            hospital: selected,
            mode: routeMode,
            route: selected.route,
            exchangeRate: ctx.EXCHANGE_RATE
          }),
          state.language
        )
      : null;
    const locationState = isWorkspaceForRecord ? workspace.locationState : "idle";
    const routeState = isWorkspaceForRecord ? workspace.routeState : "idle";
    const locationMap = {
      idle: ui.locationIdle,
      loading: ui.locationLoading,
      ready: ui.locationReady,
      denied: ui.locationDenied
    };
    const routeMap = {
      idle: ui.distancePending,
      loading: ui.routeLoading,
      ready: ui.routeReady,
      demo: ui.routeDemo,
      unavailable: ui.routeUnavailable
    };
    const locationButtonLabel =
      ["idle", "example", "denied"].includes(locationState)
        ? ui.locationButton
        : locationState === "loading"
          ? ui.locationLoading
          : ui.locationRefresh;
    return `
      <section class="journey-setup-hero">
        <p class="eyebrow">${escapeHTML(t("建议科室"))}　${escapeHTML(t(record.triage.department))}</p>
        <h2>${escapeHTML(ui.setupTitle)}</h2>
        <p>${escapeHTML(ui.setupCopy)}</p>
      </section>

      <section class="content-card location-card journey-location-card">
        <div class="location-copy">
          <p class="section-kicker">${escapeHTML(ui.locationTitle)}</p>
          <strong class="location-status">${escapeHTML(locationMap[locationState] || ui.locationIdle)}</strong>
          <span class="route-status" role="status">${escapeHTML(routeMap[routeState] || ui.distancePending)}</span>
        </div>
        <div class="location-actions">
          <button class="location-button" type="button" data-action="journey-locate" ${locationState === "loading" ? "disabled" : ""}>${escapeHTML(locationButtonLabel)}</button>
          ${locationState === "ready" ? `<button class="location-demo-button" type="button" data-action="journey-demo-location">${escapeHTML(ui.demoLocationButton)}</button>` : ""}
        </div>
      </section>

      <section class="content-card journey-step-card">
        <div class="section-heading">
          <div><p class="eyebrow">${escapeHTML(ui.setupEyebrow)}</p><h2>${escapeHTML(ui.chooseHospitalTitle)}</h2></div>
          <span class="count-badge">${rows.length}</span>
        </div>
        <div class="hospital-list">
          ${rows
            .map(
              (item) => `
                <button class="hospital-row ${item.id === selected.id ? "is-selected" : ""}" type="button" data-journey-hospital="${item.id}" aria-pressed="${item.id === selected.id}">
                  <span class="hospital-main">
                    <strong class="hospital-name">${escapeHTML(t(item.name))}</strong>
                    <span class="hospital-meta">${escapeHTML(t(item.district))} · ${escapeHTML(t(item.stationName))} / ${escapeHTML(t(item.borderName))}</span>
                  </span>
                  <span class="hospital-side">
                    <span class="distance">${escapeHTML(item.distanceText)}</span>
                    ${item.durationText ? `<span class="duration">${escapeHTML(item.durationText)}</span>` : ""}
                    <span class="select-label">${escapeHTML(item.id === selected.id ? ui.hospitalSelected : ui.hospitalSelect)}</span>
                  </span>
                </button>`
            )
            .join("")}
        </div>
      </section>

      <section class="content-card journey-step-card">
        <div class="section-heading">
          <div><p class="eyebrow">${escapeHTML(ui.setupEyebrow)}</p><h2>${escapeHTML(ui.routeTitle)}</h2></div>
        </div>
        <div class="route-switch" role="group" aria-label="${escapeHTML(ui.routeTitle)}">
          <button class="${routeMode === "hsr" ? "is-selected" : ""}" aria-pressed="${routeMode === "hsr"}" type="button" data-journey-mode="hsr">${escapeHTML(ui.hsrMode)}</button>
          <button class="${routeMode === "border" ? "is-selected" : ""}" aria-pressed="${routeMode === "border"}" type="button" data-journey-mode="border">${escapeHTML(ui.borderMode)}</button>
        </div>
        <p class="route-note">${escapeHTML(routeMode === "hsr" ? ui.hsrFareHint : ui.transportCostNote)}</p>
      </section>

      ${
        routeEstimate
          ? `
            <section class="cost-card journey-cost-card">
              <p class="section-kicker">${escapeHTML(ui.transportCostTitle)}</p>
              <div class="cost-total"><span>HK$</span><strong>${escapeHTML(routeEstimate.low)}–${escapeHTML(routeEstimate.high)}</strong></div>
              <span class="cost-unit">${escapeHTML(ui.transportCostPerPerson)}</span>
              <div class="cost-breakdown">
                ${routeEstimate.rows
                  .map((row) => `<div class="cost-row"><span>${escapeHTML(row.label)}</span><strong>${escapeHTML(row.amount)}</strong></div>`)
                  .join("")}
              </div>
              <p class="cost-note">${escapeHTML(ui.transportCostNote)}</p>
            </section>`
          : ""
      }

    `;
  }

  function renderJourneyAssistant(record, ctx, ui) {
    const { state, t, escapeHTML, services, currencyTools } = ctx;
    const journey = record.journey;
    const hospital = journey.hospital || services.getHospital(journey.hospitalId);
    const preparationChecklist =
      (record.preparation && record.preparation.checklist) || {};
    const checklist = journeyChecklistItems(ui).map(([id, label, hint]) => ({
      id,
      label,
      hint,
      done: Boolean(preparationChecklist[id])
    }));
    const departureDone = checklist.filter((item) => item.done).length;
    const travelCount = journey.tripStatus === "arrived" ? 2 : journey.tripStatus === "started" ? 1 : 0;
    const hospitalSteps = Array.isArray(ui.hospitalSteps) ? ui.hospitalSteps : [];
    const stepIndex = Math.min(hospitalSteps.length, Number(journey.hospitalStepIndex) || 0);
    const totalSteps = checklist.length + 2 + hospitalSteps.length;
    const completedSteps = departureDone + travelCount + Math.min(hospitalSteps.length, stepIndex);
    const progressPercent = totalSteps ? Math.round((completedSteps / totalSteps) * 100) : 0;
    const allDone = departureDone === checklist.length && journey.tripStatus === "arrived" && stepIndex >= hospitalSteps.length;
    let assistantMessage = ui.departureTip;
    if (allDone) {
      assistantMessage = ui.allDone;
    } else if (departureDone === checklist.length) {
      if (journey.tripStatus === "not_started") assistantMessage = t("五项已勾选，请确认已带齐，再查看行程。");
      else if (journey.tripStatus === "ready") assistantMessage = t("请核对行程，出发时点击“标记为已出发”。");
      else if (journey.tripStatus === "started") assistantMessage = ui.travelTip;
      else if (journey.tripStatus === "arrived") {
        const current = hospitalSteps[stepIndex];
        assistantMessage = current ? current.hint : ui.allDone;
      }
    } else if (journey.tripStatus === "started") {
      assistantMessage = ui.travelTip;
    } else if (journey.tripStatus === "arrived") {
      const current = hospitalSteps[stepIndex];
      assistantMessage = current ? current.hint : ui.allDone;
    }
    const transportCost = journey.transportCost;
    const route = journey.route;
    const modeLabel = journey.routeMode === "border" ? ui.borderMode : ui.hsrMode;
    const hospitalName = hospital ? t(hospital.name) : t("已选医院");
    const routeSummary = route && route.summary
      ? t(route.summary)
      : route
        ? `${t(journey.exampleOrigin ? "香港西九龙（示例）" : "定位起点")} → ${t(journey.routeMode === "border" ? hospital.borderName : hospital.stationName)} → ${hospitalName} · ${route.distanceKm} km`
        : "";
    return `
      <section class="companion-card">
        <div class="companion-head">
          <div class="companion-avatar" aria-hidden="true">AI</div>
          <div>
            <p class="eyebrow">${escapeHTML(ui.setupEyebrow)}</p>
            <h2>${escapeHTML(ui.assistantTitle)}</h2>
            <span>${escapeHTML(t("建议科室"))}：${escapeHTML(t(record.triage.department))}</span>
          </div>
        </div>
        <div class="companion-now">
          <span>${escapeHTML(ui.nowLabel)}</span>
          <p>${escapeHTML(assistantMessage)}</p>
        </div>
        <div class="companion-progress">
          <div class="progress-copy">
            <span>${escapeHTML(ui.progressLabel)}</span>
            <strong>${completedSteps} / ${totalSteps}</strong>
          </div>
          <div class="progress-track"><span class="progress-fill" style="width: ${progressPercent}%"></span></div>
        </div>
        <div class="companion-context">
          <span>${escapeHTML(hospitalName)}</span>
          <span>${escapeHTML(modeLabel)}</span>
          <span>${escapeHTML(ui.confirmed)}</span>
        </div>
        <button class="text-link-button companion-change" type="button" data-action="change-journey-setup">${escapeHTML(ui.changeSetup)}</button>
      </section>

      <section class="timeline-card ${departureDone === checklist.length ? "is-complete" : "is-current"}">
        <div class="timeline-card-head">
          <div class="timeline-index">01</div>
          <div><p class="eyebrow">${escapeHTML(departureDone === checklist.length ? ui.departureDone : ui.departurePending)}</p><h2>${escapeHTML(ui.departureTitle)}</h2><span>${escapeHTML(ui.departureSubtitle)}</span></div>
          <strong class="timeline-count">${departureDone}/${checklist.length}</strong>
        </div>
        <div class="journey-checklist">
          ${checklist
            .map(
              (item) => `
                <button class="check-row ${item.done ? "is-done" : ""}" type="button" data-journey-check-id="${item.id}" aria-pressed="${item.done}" ${["started", "arrived"].includes(journey.tripStatus) ? "disabled" : ""}>
                  <span class="check-circle">${item.done ? "✓" : ""}</span>
                  <span class="check-copy">
                    <span class="check-label">${escapeHTML(item.label)}</span>
                    <span class="check-state">${escapeHTML(item.done ? ui.completed : item.hint)}</span>
                  </span>
                </button>`
            )
            .join("")}
        </div>
      </section>

      <section class="timeline-card ${journey.tripStatus === "arrived" ? "is-complete" : departureDone === checklist.length ? "is-current" : "is-locked"}">
        <div class="timeline-card-head">
          <div class="timeline-index">02</div>
          <div><p class="eyebrow">${escapeHTML(ui.routeSummary)}</p><h2>${escapeHTML(ui.travelTitle)}</h2><span>${escapeHTML(ui.travelSubtitle)}</span></div>
          <strong class="timeline-count">${travelCount}/2</strong>
        </div>
        ${
          departureDone < checklist.length
            ? `<p class="timeline-locked-copy">${escapeHTML(ui.departurePending)}</p>`
            : `
              <div class="travel-plan-card">
                <div class="travel-plan-top">
                  <strong>${escapeHTML(hospitalName)}</strong>
                  <span class="travel-status ${journey.tripStatus}">${escapeHTML(
                    journey.tripStatus === "arrived"
                      ? ui.travelArrived
                      : journey.tripStatus === "started"
                        ? ui.travelStarted
                        : ui.travelPending
                  )}</span>
                </div>
                <p>${escapeHTML(routeSummary)}</p>
                <p>${escapeHTML(ui.routeDemo)}</p>
                <div class="travel-plan-stats">
                  <div><span>${escapeHTML(ui.travelDuration)}</span><strong>${route ? `${route.durationMin} ${ui.durationSuffix}` : "—"}</strong></div>
                  <div><span>${escapeHTML(ui.travelCost)}</span><strong>${transportCost ? `HK$${escapeHTML(transportCost.low)}–${escapeHTML(transportCost.high)}` : "—"}</strong></div>
                </div>
              </div>
              ${
                transportCost && Array.isArray(transportCost.rows)
                  ? `
                    <div class="travel-cost-detail">
                      ${transportCost.rows
                        .map((row) => `<div><span>${escapeHTML(t(row.label))}</span><strong>${escapeHTML(row.amount)}</strong></div>`)
                        .join("")}
                    </div>`
                  : ""
              }
              ${journey.tripStatus === "arrived" ? `<div class="timeline-done-strip">✓ ${escapeHTML(ui.travelArrived)}</div>` : ""}`
        }
      </section>

      <section class="timeline-card ${allDone ? "is-complete" : journey.tripStatus === "arrived" ? "is-current" : "is-locked"}">
        <div class="timeline-card-head">
          <div class="timeline-index">03</div>
          <div><p class="eyebrow">${escapeHTML(journey.tripStatus === "arrived" ? ui.travelArrived : ui.hospitalPending)}</p><h2>${escapeHTML(ui.hospitalTitle)}</h2><span>${escapeHTML(ui.hospitalSubtitle)}</span></div>
          <strong class="timeline-count">${Math.min(stepIndex, hospitalSteps.length)}/${hospitalSteps.length}</strong>
        </div>
        ${
          journey.tripStatus !== "arrived"
            ? `<p class="timeline-locked-copy">${escapeHTML(ui.hospitalWaitingTip)}</p>`
            : `
              <div class="hospital-flow">
                ${hospitalSteps
                  .map((step, index) => {
                    const done = index < stepIndex;
                    const current = index === stepIndex;
                    return `
                      <div class="hospital-flow-step ${done ? "is-done" : current ? "is-current" : ""}">
                        <span class="flow-step-dot">${done ? "✓" : String(index + 1).padStart(2, "0")}</span>
                        <div>
                          <strong>${escapeHTML(step.title)}</strong>
                          <p>${escapeHTML(step.hint)}</p>
                          <small>${escapeHTML(done ? ui.completed : current ? ui.current : ui.upcoming)}</small>
                        </div>
                      </div>`;
                  })
                  .join("")}
              </div>
              ${
                stepIndex < hospitalSteps.length
                  ? ""
                  : `<div class="timeline-done-strip">✓ ${escapeHTML(ui.allDone)}</div>`
              }`
        }
      </section>
    `;
  }

  function renderJourneyTab(record, ctx) {
    const ui = ctx.uiPage("journey");
    if (!record.journey.confirmed) {
      return renderJourneySetup(record, ctx, ui);
    }
    return renderJourneyAssistant(record, ctx, ui);
  }

  function journeyAction(record, ctx) {
    const { state, t, escapeHTML } = ctx;
    const ui = ctx.uiPage("journey");
    const action = (key, label, disabled = false) =>
      `<button class="primary-button" type="button" data-action="${key}" ${disabled ? "disabled" : ""}>${escapeHTML(label)}</button>`;
    const journey = record.journey;
    if (!journey.confirmed) {
      const plan = state.routeWorkspace;
      if (plan.locationState === "loading") return action("journey-demo-location", ui.demoLocationButton);
      if (plan.routeState === "loading") return action("confirm-journey", ui.routeLoading, true);
      const { selected } = journeyHospitalRows(record, ctx, ui);
      if (!selected?.available) return action("journey-demo-location", t("重试示例路线"));
      return action("confirm-journey", ui.confirmSetup);
    }
    const pending = journeyChecklistItems(ui).filter(([id]) => !record.preparation.checklist[id]);
    if (pending.length) return action("next-preparation", t("核对剩余") + " " + pending.length + " " + t("项"));
    if (journey.tripStatus === "not_started") return action("complete-departure", ui.departureNext);
    if (journey.tripStatus === "ready") return action("start-travel", ui.startTravel);
    if (journey.tripStatus === "started") return action("arrive-hospital", ui.arriveHospital);
    const step = ui.hospitalSteps[journey.hospitalStepIndex];
    if (step) return action("complete-hospital-step", t("完成") + " · " + step.title);
    return `<button class="primary-button" type="button" data-go="records">${escapeHTML(ctx.uiPage("record").backToRecords)}</button>`;
  }

  function renderPreparationTab(record, ctx) {
    const { state, escapeHTML, t } = ctx;
    const ui = ctx.uiPage("crossborder");
    const checklistState = (record.preparation && record.preparation.checklist) || {};
    const items = journeyChecklistItems(ui).map(([id, label, hint]) => ({
      id,
      label,
      hint,
      done: Boolean(checklistState[id])
    }));
    const completedCount = items.filter((item) => item.done).length;
    const progressPercent = Math.round((completedCount / items.length) * 100);
    const differences = [
      { index: "01", title: ui.currencyTitle, copy: ui.currencyCopy },
      { index: "02", title: ui.languageTitle, copy: ui.languageCopy },
      { index: "03", title: ui.recordTitle, copy: ui.recordCopy },
      { index: "04", title: ui.followupTitle, copy: ui.followupCopy }
    ];
    return `
      <section class="route-hero preparation-hero">
        <p class="eyebrow">${escapeHTML(ui.eyebrow)}</p>
        <h2>${escapeHTML(t(record.triage.department))} · ${escapeHTML(t("出行准备"))}</h2>
        <p class="hero-copy">${escapeHTML(ui.heroCopy)}</p>
        <div class="hero-actions">
          <button class="hero-action-button" type="button" data-action="copy-preparation">${escapeHTML(ui.copyButton)}</button>
        </div>
        <div class="progress-panel">
          <div class="progress-copy">
            <span>${escapeHTML(ui.progressLabel)}</span>
            <span>${completedCount} / ${items.length}</span>
          </div>
          <div class="progress-track"><span class="progress-fill" style="width: ${progressPercent}%"></span></div>
        </div>
      </section>

      <section class="content-card preparation-sync-card">
        <div class="policy-icon" aria-hidden="true">↗</div>
        <div>
          <h2>${escapeHTML(ui.syncTitle)}</h2>
          <p>${escapeHTML(["started", "arrived"].includes(record.journey.tripStatus)
            ? t("已标记出发，清单已锁定。可在就医助手查看行程。") : ui.syncCopy)}</p>
        </div>
      </section>

      <section class="checklist-section preparation-checklist">
        <div class="section-heading">
          <div>
            <p class="eyebrow">${escapeHTML(ui.eyebrow)}</p>
            <h2>${escapeHTML(ui.checklistTitle)}</h2>
          </div>
          <span class="progress-badge">${progressPercent}%</span>
        </div>
        <div class="check-list">
          ${items
            .map(
              (item) => `
                <button class="check-row ${item.done ? "is-done" : ""}" type="button" data-journey-check-id="${item.id}" aria-pressed="${item.done}" ${["started", "arrived"].includes(record.journey.tripStatus) ? "disabled" : ""}>
                  <span class="check-circle">${item.done ? "✓" : ""}</span>
                  <span class="check-copy">
                    <span class="check-label">${escapeHTML(item.label)}</span>
                    <span class="check-state">${escapeHTML(item.done ? ui.completed : item.hint)}</span>
                  </span>
                </button>`
            )
            .join("")}
        </div>
        <p class="checklist-note">${escapeHTML(ui.checklistNote)}</p>
      </section>

      <section class="difference-section preparation-differences">
        <div class="section-heading">
          <div>
            <p class="eyebrow">${escapeHTML(ui.overline)}</p>
            <h2>${escapeHTML(ui.differencesTitle)}</h2>
          </div>
        </div>
        <div class="difference-grid">
          ${differences
            .map(
              (item) => `
                <article class="difference-item">
                  <span class="difference-index">${item.index}</span>
                  <strong>${escapeHTML(item.title)}</strong>
                  <p>${escapeHTML(item.copy)}</p>
                </article>`
            )
            .join("")}
        </div>
      </section>
      <p class="disclaimer">${escapeHTML(ui.disclaimer)}</p>
    `;
  }

  function emergencyNumbers({ t, escapeHTML }) {
    return `<div class="urgent-numbers">
      <a href="tel:999">${escapeHTML(t("香港急救"))} <strong>999</strong></a>
      <a href="tel:120">${escapeHTML(t("内地急救"))} <strong>120</strong></a>
    </div>`;
  }

  function urgentGuide(record, ctx) {
    const { escapeHTML, t } = ctx;
    const text = value => escapeHTML(t(value));
    const { step, items } = record.urgentGuide;
    const facts = record.triage.summary.join("；");
    const stages = [
      ["联系急救", "先说明所在位置", "告知接线员所在地区、街道、楼层或附近地标，以及可回拨的电话号码。再说明患者的症状、意识和呼吸情况。"],
      ["等候救援", "保持电话畅通", "按接线员指示操作。如有其他人在场，可请其到入口接应。患者情况发生变化时，立即告知急救人员。"],
      ["到院分诊", "向分诊人员说明病情", "说明症状何时开始、期间有何变化，以及已知过敏史和近期用药。候诊期间如症状加重，请立即告知分诊人员。"]
    ];
    const callout = `<section class="risk-banner" role="alert">
      <strong>${text("请立即前往就近的急诊科")}</strong>
      <p>${text("香港拨 999，内地拨 120。请勿因准备资料或跨境出行延误就医。")}</p>
    </section>`;
    const button = (tab, label, primary = false) =>
      `<button type="button" class="${primary ? "primary" : "secondary"}-button" data-record-tab="${tab}">${text(label)}</button>`;
    const guide = button("journey", "查看急诊指引", true);
    const back = button("diagnosis", "返回初诊结果");
    switch (ctx.state.recordTab) {
      case "journey": {
        const [, heading, copy] = stages[step];
        const next = step === 2 ? button("preparation", "查看随身资料", true)
          : `<button type="button" class="primary-button" data-action="urgent-step" data-step="${step+1}">${text(step === 0 ? "已联系急救" : "已到达急诊")}</button>`;
        return {
          content: `<section class="triage-card is-urgent" role="alert">
              <div class="triage-topline"><span class="status-symbol"></span><p>${text("急诊就医助手")}</p></div>
              <h2>${text("就近求助，无需跨境")}</h2>
              ${emergencyNumbers(ctx)}
            </section>
            <section class="content-card urgent-stage">
              <nav aria-label="${text("急诊阶段")}">
                ${stages.map(([label], i) => `<button type="button" data-action="urgent-step" data-step="${i}" ${step === i ? 'aria-current="step"' : ""}>
                  <span>${i+1}</span>${text(label)}</button>`).join("")}
              </nav>
              <h2 tabindex="-1" id="urgentStageTitle">${text(heading)}</h2>
              <p>${text(copy)}</p>
              ${facts ? `<div class="urgent-handover"><strong>${text("可向医护人员出示")}</strong><p>${text(facts)}</p></div>` : ""}
            </section>`,
          actions: back + next
        };
      }
      case "preparation": {
        const rows = [
          ["identity", "患者身份证明或就诊卡", "如在手边，可供到院登记使用。"],
          ["medicine", "正在使用的药物及过敏记录", "可出示药盒、处方照片或用药清单。"],
          ["reports", "近期检查报告及相关病历", "可直接出示已有的电子报告。"]
        ];
        return {
          content: callout + `<section class="content-card urgent-supplies">
            <h2>${text("随身资料（选带）")}</h2>
            <p>${text("仅在不耽误救治的情况下由陪同人员准备，无需全部勾选。")}</p>
            ${rows.map(([id, label, hint]) => `<button type="button" class="check-row ${items[id] ? "is-done" : ""}"
              data-action="urgent-item" data-item="${id}" aria-pressed="${Boolean(items[id])}">
              <span class="check-circle" aria-hidden="true">${items[id] ? "✓" : ""}</span>
              <span class="check-copy"><strong class="check-label">${text(label)}</strong>
              <span class="check-state">${text(hint)}</span></span>
            </button>`).join("")}
          </section>`,
          actions: back + guide
        };
      }
      case "pricing":
        return { content: callout + renderPricingTab(record, ctx), actions: back + guide };
      default:
        return {
          content: renderDiagnosisTab(record, ctx),
          actions: `<button class="secondary-button" type="button" data-go="chat">${text("返回对话")}</button>` + guide
        };
    }
  }

  function renderRecord(ctx) {
    const { state, t, uiPage, escapeHTML, getRecord } = ctx;
    const record = getRecord(state.recordId);
    const uiRecord = uiPage("record");
    if (!record) {
      return `
        <section class="screen is-active" id="screen-record">
          <header class="subpage-header">
            <button class="back-button" type="button" data-go="records" aria-label="${escapeHTML(uiRecord.backToRecords)}">‹</button>
            <div class="header-center"><span>${escapeHTML(uiRecord.overline)}</span><h1 id="record-title">${escapeHTML(uiRecord.noRecordTitle)}</h1></div>
            <div class="record-tools"><button type="button" class="privacy-mini" data-privacy>${ctx.escapeHTML(ctx.t("隐私"))}</button>${ctx.renderLanguageButton()}</div>
          </header>
          <div class="page-scroll">
            <div class="empty-state">
              <div class="empty-state-icon" aria-hidden="true">?</div>
              <strong>${escapeHTML(uiRecord.noRecordTitle)}</strong>
              <p>${escapeHTML(uiRecord.noRecordCopy)}</p>
              <button class="primary-button" type="button" data-go="records">${escapeHTML(uiRecord.backToRecords)}</button>
            </div>
          </div>
        </section>
      `;
    }
    const status = ctx.recordStatusMeta(record);
    const emergency = record.triage.level === "urgent" ? urgentGuide(record, ctx) : null;
    const content = emergency
        ? emergency.content
        : state.recordTab === "pricing"
        ? renderPricingTab(record, ctx)
        : state.recordTab === "preparation"
          ? renderPreparationTab(record, ctx)
          : state.recordTab === "journey"
            ? renderJourneyTab(record, ctx)
            : renderDiagnosisTab(record, ctx);
    const actions = emergency
        ? emergency.actions
      : state.recordTab === "diagnosis"
        ? `
          <button class="secondary-button" type="button" data-action="restart-consultation">${escapeHTML(uiRecord.restart)}</button>
          <button class="primary-button" type="button" data-record-tab="pricing" data-record-id="${escapeHTML(record.id)}">${escapeHTML(uiRecord.nextPricing)}</button>`
        : state.recordTab === "pricing"
          ? `
            <button class="secondary-button" type="button" data-record-tab="diagnosis" data-record-id="${escapeHTML(record.id)}">${escapeHTML(uiRecord.backDiagnosis)}</button>
            <button class="primary-button" type="button" data-record-tab="preparation" data-record-id="${escapeHTML(record.id)}">${escapeHTML(uiRecord.nextPreparation)}</button>`
          : state.recordTab === "preparation"
            ? `
            <button class="secondary-button" type="button" data-record-tab="pricing" data-record-id="${escapeHTML(record.id)}">${escapeHTML(uiRecord.backPricing)}</button>
            <button class="primary-button" type="button" data-record-tab="journey" data-record-id="${escapeHTML(record.id)}">${escapeHTML(record.journey.confirmed ? ctx.uiPage("records").continueJourney : uiRecord.nextJourney)}</button>`
          : `
            <button class="secondary-button" type="button" data-record-tab="preparation" data-record-id="${escapeHTML(record.id)}">${escapeHTML(uiRecord.backPreparation)}</button>
            ${journeyAction(record, ctx)}`;
    return `
      <section class="screen is-active" id="screen-record" aria-labelledby="record-title" data-record-screen="${escapeHTML(record.id)}">
        ${renderRecordHeader(record, ctx, uiRecord)}
        ${renderRecordTabs(record, ctx, uiRecord)}
        <div class="page-scroll record-scroll record-tab-${state.recordTab}">
          <div class="record-context-strip">
            <span class="record-status ${status.className}">${escapeHTML(status.label)}</span>
            <span>${escapeHTML(uiRecord.updatedPrefix)} ${escapeHTML(formatDateTime(record.updatedAt, state.language))}</span>
            <button type="button" class="record-delete-link" data-action="prompt-delete-record" data-record-id="${escapeHTML(record.id)}">${escapeHTML(uiRecord.deleteRecord)}</button>
          </div>
          ${content}
        </div>
        <footer class="page-actions">${actions}</footer>
      </section>
    `;
  }

  root.WebViews = {
    calculateRecordPrice,
    formatDateTime,
    journeyChecklistItems,
    journeyHospitalRows,
    renderJourneySetup,
    renderModal,
    renderRecord,
    renderRecords
  };
})(window);
