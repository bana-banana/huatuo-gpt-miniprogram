(function initMedicalWebApp() {
  "use strict";

  const webServices = window.WebServices;
  const webViews = window.WebViews;
  const workspace = document.querySelector("#workspace");
  const desktopNav = document.querySelector("#desktopNav");
  const toastNode = document.querySelector("#toast");

  if (!webServices || !webViews || !workspace) {
    if (workspace) workspace.textContent = "网页资源加载失败，请刷新后重试。";
    return;
  }

  const { createServices, currency: currencyTools, getUI, translate, translateObject } = webServices;
  const services = createServices(window.HFA_WEB_CONFIG || {});
  const primaryScreens = ["chat", "records", "record"];
  const recordTabs = ["diagnosis", "pricing", "preparation", "journey"];
  const EXCHANGE_RATE = services.getExchangeRate().cnyToHkd;
  const DEMO_ORIGIN = { latitude: 22.304, longitude: 114.165 };

  function readStorage(key) {
    try {
      return window.localStorage.getItem(key);
    } catch {
      return null;
    }
  }

  function writeStorage(key, value) {
    try {
      if (value === null || value === undefined) {
        window.localStorage.removeItem(key);
      } else {
        window.localStorage.setItem(key, value);
      }
    } catch {
      // Storage is optional; the prototype still works in private browsing modes.
    }
  }

  function createDefaultPreparation() {
    return { checklist: {} };
  }

  function createDefaultJourney() {
    return {
      confirmed: false,
      hospitalId: "",
      hospital: null,
      routeMode: "hsr",
      route: null,
      transportCost: null,
      tripStatus: "not_started",
      hospitalStepIndex: 0
    };
  }

  function createDefaultPriceOptions(currency = "CNY") {
    return {
      visitType: "general",
      insuranceId: "self",
      policyIds: [],
      currency: currencyTools.normalizeCurrency(currency)
    };
  }

  function normalizeRecord(raw) {
    if (!raw || typeof raw !== "object") return null;
    const triage =
      raw.triage && Array.isArray(raw.triage.summary) && Array.isArray(raw.triage.actions)
        ? raw.triage
        : services.getDefaultTriage();
    const createdAt = raw.createdAt || new Date().toISOString();
    const journeyDefaults = createDefaultJourney();
    const sourceJourney = raw.journey && typeof raw.journey === "object" ? raw.journey : {};
    const sourcePreparation =
      raw.preparation && typeof raw.preparation === "object" ? raw.preparation : {};
    const legacyChecklist =
      sourceJourney.checklist && typeof sourceJourney.checklist === "object"
        ? sourceJourney.checklist
        : {};
    const priceDefaults = createDefaultPriceOptions("CNY");
    const sourcePrice = raw.priceOptions && typeof raw.priceOptions === "object" ? raw.priceOptions : {};
    return {
      id: String(raw.id || `record-${Date.now()}`),
      title: String(raw.title || triage.summary[0] || "问诊记录"),
      createdAt,
      updatedAt: raw.updatedAt || createdAt,
      triage,
      consultationAnswers:
        raw.consultationAnswers && typeof raw.consultationAnswers === "object"
          ? raw.consultationAnswers
          : {},
      messages: Array.isArray(raw.messages)
        ? raw.messages
            .filter((message) => message && (message.role === "user" || message.role === "assistant"))
            .slice(-30)
            .map((message) => ({
              role: message.role,
              text: String(message.text || "")
            }))
        : [],
      priceOptions: {
        ...priceDefaults,
        ...sourcePrice,
        currency: currencyTools.normalizeCurrency(sourcePrice.currency),
        policyIds: services.normalizePolicyIds(sourcePrice.policyIds)
      },
      backendPrice:
        raw.backendPrice && raw.backendPrice.source === "api" ? raw.backendPrice : null,
      backendPriceInput: String(raw.backendPriceInput || ""),
      preparation: {
        checklist:
          sourcePreparation.checklist && typeof sourcePreparation.checklist === "object"
            ? { ...sourcePreparation.checklist }
            : { ...legacyChecklist }
      },
      journey: {
        ...journeyDefaults,
        ...sourceJourney,
        hospitalStepIndex: Math.max(0, Math.min(5, Number(sourceJourney.hospitalStepIndex) || 0))
      }
    };
  }

  function parseLocation() {
    const hash = window.location.hash || "";
    const recordMatch = /^#\/record\/([^/]+)(?:\/(diagnosis|pricing|preparation|journey))?$/i.exec(hash);
    if (recordMatch) {
      const tab = (recordMatch[2] || "diagnosis").toLowerCase();
      return {
        screen: "record",
        recordId: decodeURIComponent(recordMatch[1]),
        recordTab: recordTabs.includes(tab) ? tab : "diagnosis"
      };
    }
    const legacy = {
      diagnosis: "diagnosis",
      pricing: "pricing",
      crossborder: "preparation",
      hospitals: "journey"
    };
    const legacyMatch = /^#\/(diagnosis|pricing|crossborder|hospitals)$/i.exec(hash);
    if (legacyMatch) {
      const tab = legacy[legacyMatch[1].toLowerCase()];
      return { screen: "record", recordId: "__active__", recordTab: tab };
    }
    const simple = /^#\/([a-z]+)$/i.exec(hash);
    const candidate = simple ? simple[1].toLowerCase() : "chat";
    if (primaryScreens.includes(candidate)) {
      return { screen: candidate, recordId: "", recordTab: "diagnosis" };
    }
    return { screen: "chat", recordId: "", recordTab: "diagnosis" };
  }

  function escapeHTML(value) {
    return String(value === null || value === undefined ? "" : value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  const initialLocation = parseLocation();
  if (initialLocation.screen === "record") initialLocation.screen = "records";
  const state = {
    screen: initialLocation.screen,
    recordId: "",
    recordTab: "diagnosis",
    activeRecordId: "",
    records: [],
    recordsQuery: "",
    modal: null,
    showConversation: false,
    pricingRecordId: "",
    language: readStorage("previewLanguage") === "zh-Hant" ? "zh-Hant" : "zh-Hans",
    currency: currencyTools.normalizeCurrency(readStorage("previewCurrency")),
    messages: [],
    nextMessageId: 1,
    stage: "intro",
    triageInput: {},
    triage: services.getDefaultTriage(),
    priceEstimate: null,
    visitType: "general",
    inputValue: "",
    modelProvider: "",
    modelId: "",
    backendState: "connecting",
    backendMessage: "",
    typing: false,
    processing: false,
    waitText: "",
    conversationToken: 0,
    routeWorkspace: {
      recordId: "",
      origin: null,
      locationState: "idle",
      routeState: "idle",
      routesById: {},
      routeToken: 0
    },
    waitTimers: []
  };

  let toastTimer = null;
  const privacy = window.createPrivacyCenter({
    state, services, t, escapeHTML, resetConversation, showToast, refresh: render
  });

  function t(text) {
    return translate(text, state.language);
  }

  function uiPage(page) {
    return getUI(page, state.language);
  }

  function backendText() {
    const app = uiPage("app");
    const label = state.modelProvider === "deepseek"
      ? (state.modelId === "deepseek-v4-pro" ? "DeepSeek Pro" : "DeepSeek Flash")
      : "GPT";
    return t({
      connecting: app.connecting,
      ready: label + " · 已配置",
      degraded: label + " · 待配置",
      unavailable: label + " · 暂不可用",
      down: "本机服务未连接"
    }[state.backendState] || app.connecting);
  }

  function statusIcon(name) {
    const icons = {
      chat: '<path d="M5 6.5h14v9H9l-4 3v-12Z"/><path d="M9 10h6M9 13h4"/>',
      records: '<path d="M6 4h12v16H6z"/><path d="M9 9h6M9 13h6M9 17h4"/>'
    };
    return `<svg viewBox="0 0 24 24" aria-hidden="true">${icons[name] || ""}</svg>`;
  }

  function sortRecords() {
    state.records.sort((a, b) => String(b.updatedAt).localeCompare(String(a.updatedAt)));
  }

  function getRecord(id = state.recordId) {
    return state.records.find((record) => record.id === id) || null;
  }

  function getActiveRecord() {
    return getRecord(state.activeRecordId);
  }

  function touchRecord(record) {
    if (!record) return null;
    record.updatedAt = new Date().toISOString();
    sortRecords();
    return record;
  }

  function updateRecord(id, mutator) {
    const record = getRecord(id);
    if (!record) return null;
    mutator(record);
    return touchRecord(record);
  }

  function setActiveRecord(id) {
    state.activeRecordId = id || "";
  }

  function compactMessages(messages) {
    return (messages || [])
      .filter((message) => message && (message.role === "user" || message.role === "assistant"))
      .slice(-30)
      .map((message) => ({
        role: message.role,
        text: String(message.text || "")
      }));
  }

  function createRecordFromConsultation(triage) {
    const current = getActiveRecord();
    if (current) {
      current.triage = triage;
      current.messages = compactMessages(state.messages);
      current.title = String(triage.summary[0] || triage.department).slice(0, 18);
      return touchRecord(current);
    }
    const now = new Date().toISOString();
    const titleSource =
      (triage.summary && triage.summary[0]) ||
      state.triageInput.symptom ||
      triage.department ||
      "问诊记录";
    const record = normalizeRecord({
      id: crypto.randomUUID(),
      title: titleSource.length > 18 ? `${titleSource.slice(0, 18)}…` : titleSource,
      createdAt: now,
      updatedAt: now,
      triage,
      consultationAnswers: { ...state.triageInput },
      messages: compactMessages(state.messages),
      priceOptions: createDefaultPriceOptions(state.currency),
      journey: createDefaultJourney()
    });
    state.records.unshift(record);
    sortRecords();
    // A response can arrive while the user is viewing a different record.
    setActiveRecord(record.id);
    return record;
  }

  function deleteRecord(id) {
    const index = state.records.findIndex(record => record.id === id);
    if (index === -1) return;
    state.records.splice(index, 1);
    if (id === state.activeRecordId) {
      privacy.closeConversation("已删除这条记录，当前对话已结束。", { screen: "records" });
      return;
    }
    state.recordsQuery = "";
    goTo("records");
    showToast("已删除这条问诊记录。");
  }

  function replaceLocation(screen, recordId = "", tab = "diagnosis") {
    let hash = `#/${screen}`;
    if (screen === "record") {
      hash = `#/record/${encodeURIComponent(recordId)}/${tab}`;
    }
    window.history.replaceState({ screen, recordId, tab }, "", hash);
  }

  function recordJourneyProgress(record) {
    const journey = record.journey || createDefaultJourney();
    if (!journey.confirmed) return 0;
    const departureDone = Object.values(record.preparation?.checklist || {}).filter(Boolean).length;
    const travelCount = journey.tripStatus === "arrived" ? 2 : journey.tripStatus === "started" ? 1 : 0;
    const hospitalCount = Math.min(6, Number(journey.hospitalStepIndex) || 0);
    return departureDone + travelCount + hospitalCount;
  }

  function recordStatusMeta(record) {
    const recordsUI = uiPage("records");
    const journey = record.journey || createDefaultJourney();
    if (journey.confirmed && journey.hospitalStepIndex >= 6) {
      return { label: recordsUI.journeyDone, className: "is-done" };
    }
    if (journey.confirmed) {
      return { label: recordsUI.journeyActive, className: "is-active" };
    }
    if (journey.hospitalId) {
      return { label: recordsUI.journeyReady, className: "is-planned" };
    }
    const options = record.priceOptions || createDefaultPriceOptions();
    if (
      (options.insuranceId && options.insuranceId !== "self") ||
      (options.policyIds && options.policyIds.length) ||
      record.backendPrice
    ) {
      return { label: recordsUI.priced, className: "is-priced" };
    }
    return { label: recordsUI.diagnosed, className: "is-diagnosed" };
  }

  function resetRouteWorkspaceForRecord(recordId) {
    state.routeWorkspace = {
      recordId: recordId || "",
      origin: null,
      locationState: "idle",
      routeState: "idle",
      routesById: {},
      routeToken: (state.routeWorkspace?.routeToken || 0) + 1
    };
  }

  function renderNavigation() {
    if (!desktopNav) return;
    const nav = uiPage("nav");
    const items = ["chat", "records"];
    const activeItem = state.screen === "chat" ? "chat" : "records";
    desktopNav.innerHTML = `
      <div class="desktop-brand">
        <div class="brand-mark" aria-hidden="true"><span></span><span></span></div>
        <div>
          <strong>${escapeHTML(t("深港医助"))}</strong>
          <span>${escapeHTML(t("跨境就医网页版"))}</span>
        </div>
      </div>
      <nav class="desktop-nav-list" aria-label="${escapeHTML(nav.label)}">
        ${items.map((item) => `
          <button
            type="button"
            class="desktop-nav-item ${activeItem === item ? "is-active" : ""}"
            data-nav="${item}"
            ${activeItem === item ? 'aria-current="page"' : ""}
          >
            ${statusIcon(item)}
            <span>${escapeHTML(nav[item])}</span>
            ${item === "records" && state.records.length ? `<span class="nav-count">${state.records.length}</span>` : ""}
          </button>`).join("")}
      </nav>
      <div class="desktop-nav-footer">
        <div class="mode-badge" data-nav-mode>
          <span class="online-dot ${state.backendState !== "ready" ? "is-offline" : ""}"></span>
          <span>${escapeHTML(backendText())}</span>
        </div>
        <p>${escapeHTML(nav.footer)}</p>
      </div>
    `;
  }

  function updateBackendStatusDOM() {
    renderNavigation();
    workspace.querySelectorAll("[data-backend-status]").forEach((node) => {
      node.textContent = backendText();
      node.previousElementSibling?.classList.toggle("is-offline", state.backendState !== "ready");
    });
  }

  function captureScroll() {
    const page = workspace.querySelector(".page-scroll");
    const chat = workspace.querySelector("#chatViewport");
    return {
      screen: workspace.querySelector(".screen")?.id || "",
      pageTop: page ? page.scrollTop : 0,
      chatTop: chat ? chat.scrollTop : 0
    };
  }

  function render(options = {}) {
    const previous = captureScroll();
    workspace.innerHTML = renderScreen();
    if (state.modal) {
      workspace.insertAdjacentHTML("beforeend", webViews.renderModal(viewContext()));
    }
    if (options.enter) {
      const activeScreen = workspace.querySelector(".screen");
      if (activeScreen) activeScreen.classList.add("is-entering");
    }
    renderNavigation();

    const targetId = `screen-${state.screen}`;
    if (state.screen === "chat") {
      const chatViewport = workspace.querySelector("#chatViewport");
      if (chatViewport) {
        if (options.scrollBottom) {
          chatViewport.scrollTop = chatViewport.scrollHeight;
        } else if (!options.resetScroll && previous.screen === targetId) {
          chatViewport.scrollTop = previous.chatTop;
        }
      }
    } else {
      const page = workspace.querySelector(".page-scroll");
      if (page && !options.resetScroll && previous.screen === targetId) {
        page.scrollTop = previous.pageTop;
      }
    }

    if (options.focusInput || options.focusSelector) {
      const input = workspace.querySelector(options.focusSelector || "#messageInput");
      if (input) {
        input.focus();
        const length = input.value.length;
        if (typeof input.setSelectionRange === "function") {
          input.setSelectionRange(length, length);
        }
      }
    }
  }

  function renderScreen() {
    if (state.screen === "records") return webViews.renderRecords(viewContext());
    if (state.screen === "record") return webViews.renderRecord(viewContext());
    return renderChat();
  }

  function viewContext() {
    return {
      state,
      services,
      currencyTools,
      EXCHANGE_RATE,
      t,
      uiPage,
      escapeHTML,
      translateObject,
      getRecord,
      recordStatusMeta,
      recordJourneyProgress,
      renderLanguageButton
    };
  }

  function renderLanguageButton() {
    const targetLanguage = state.language === "zh-Hant" ? "zh-Hans" : "zh-Hant";
    return `
      <button
        class="language-button"
        type="button"
        data-language-toggle
        aria-label="${escapeHTML(t(targetLanguage === "zh-Hant" ? "切换为繁体中文" : "切换为简体中文"))}"
      >${state.language === "zh-Hant" ? "简" : "繁"}</button>
    `;
  }

  function renderMessage(message) {
    const assistant = message.role === "assistant";
    const options = Array.isArray(message.options) ? message.options : [];
    const disabled = state.typing || state.processing ? "disabled" : "";
    const optionMarkup = options.length
      ? `
        <div class="inline-actions">
          ${options
            .map(
              (option) => `
                <button
                  class="reply-chip"
                  type="button"
                  data-option-action="${escapeHTML(option.action)}"
                  data-payload="${escapeHTML(option.payload || "")}"
                  data-label="${escapeHTML(t(option.label))}"
                  ${disabled}
                >${escapeHTML(t(option.label))}</button>`
            )
            .join("")}
        </div>`
      : "";
    let teaser = "";
    if (message.result) {
      const chat = uiPage("chat");
      const triage = translateObject(state.triage, state.language);
      teaser = `
        <div class="result-teaser">
          <strong>${escapeHTML(triage.title)}</strong>
          <p>${escapeHTML(triage.department)} · ${escapeHTML(triage.visitWindow)}</p>
          <button class="teaser-button" type="button" data-option-action="view_result" data-label="${escapeHTML(chat.viewResult)}" ${disabled}>
            ${escapeHTML(chat.viewResult)}
          </button>
        </div>
      `;
    }
    return `
      <div class="message ${assistant ? "assistant" : "user"}">
        ${assistant ? '<div class="message-avatar">AI</div>' : ""}
        <div class="bubble">
          <span class="message-text">${escapeHTML(t(message.text))}</span>
          ${optionMarkup}
          ${teaser}
        </div>
      </div>
    `;
  }

  function renderChat() {
    const chat = uiPage("chat");
    const disabled = state.typing || state.processing ? "disabled" : "";
    const typingVisible = state.typing || state.processing;
    const waitText = state.processing ? t(state.waitText) : "";
    const inputDisabled = state.processing ? "disabled" : "";
    return `
      <section class="screen is-active" id="screen-chat" aria-labelledby="chat-title">
        <header class="topbar">
          <div class="brand-mark" aria-hidden="true"><span></span><span></span></div>
          <div class="header-copy">
            <h1 id="chat-title">${escapeHTML(chat.brand)}</h1>
            <p><span class="online-dot ${state.backendState !== "ready" ? "is-offline" : ""}"></span><span data-backend-status>${escapeHTML(backendText())}</span></p>
          </div>
          <div class="topbar-actions">
            ${renderLanguageButton()}
            <button class="icon-button new-chat-button" id="resetChat" type="button" data-action="restart-consultation" aria-label="${escapeHTML(chat.reset)}" title="${escapeHTML(chat.reset)}">
              <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12h14M12 5v14"/></svg>
              <span>${escapeHTML(chat.reset)}</span>
            </button>
          </div>
        </header>

        <div class="chat-viewport" id="chatViewport">
          <section class="intro-panel">
            <div class="cross-border-route">
              <span>${escapeHTML(chat.routeFrom)}</span><span class="route-arrow">→</span><span>${escapeHTML(chat.routeTo)}</span>
            </div>
            <p class="eyebrow">${escapeHTML(chat.eyebrow)}</p>
            <h2>${escapeHTML(chat.introLine1)}<br />${escapeHTML(chat.introLine2)}</h2>
            <div class="intro-orbit" aria-hidden="true"><span class="orbit-ring"></span><span class="orbit-pill">AI</span></div>
            <p class="intro-copy">${escapeHTML(chat.introCopy)}</p>
          </section>

          <div class="chat-messages" id="chatMessages" aria-live="polite">
            ${state.messages.map(renderMessage).join("")}
          </div>
          <div class="typing ${typingVisible ? "is-visible" : ""}" id="typingIndicator" aria-label="${escapeHTML(chat.typing)}">
            <span></span><span></span><span></span>
            <span class="wait-text" id="waitText">${escapeHTML(waitText)}</span>
          </div>
        </div>

        <footer class="composer-wrap">
          <div class="privacy-strip">
            <button type="button" data-privacy>${privacy.shield}${escapeHTML(t("隐私保护"))}</button>
            <span>${escapeHTML(t(services.authorized() ? "本次已授权 · 15 分钟未提交即清除" :
              state.records.length ? "记录暂存本页 · 15 分钟未提交即清除" :
              privacy.hasLegacy() ? "旧版缓存可在此清除" : "临时问诊 · 首次发送前需授权"))}</span>
          </div>
                <div class="quick-starts" id="quickStarts">
                  <button type="button" data-starter="headache" ${disabled}>${escapeHTML(chat.starterHeadache)}</button>
                  <button type="button" data-starter="chest" ${disabled}>${escapeHTML(chat.starterChest)}</button>
                  <button type="button" data-go="records">${escapeHTML(uiPage("nav").records)}</button>
                </div>
                <form class="composer" id="composer">
                  <input
                    id="messageInput"
                    type="text"
                    maxlength="500" spellcheck="false" autocorrect="off"
                    autocomplete="off"
                    value="${escapeHTML(state.inputValue)}"
                    placeholder="${escapeHTML(chat.inputPlaceholder)}"
                    aria-label="${escapeHTML(chat.inputLabel)}"
                    ${inputDisabled}
                  />
                  <button class="send-button" type="submit" aria-label="${escapeHTML(chat.send)}" ${inputDisabled}>
                    <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 19V5M7 10l5-5 5 5"/></svg>
                  </button>
                </form>
          <p class="safe-note">${escapeHTML(chat.safety)}</p>
        </footer>
      </section>
    `;
  }

  function showToast(text, duration = 1800) {
    if (!toastNode) return;
    if (toastTimer) clearTimeout(toastTimer);
    toastNode.textContent = t(text);
    toastNode.classList.add("is-visible");
    toastTimer = setTimeout(() => {
      toastNode.classList.remove("is-visible");
    }, duration);
  }

  function goTo(name, options = {}) {
    resetRouteWorkspaceForRecord("");
    state.modal = null;
    if (name === "record" || recordTabs.includes(name)) {
      const tab = recordTabs.includes(name) ? name : options.tab || "diagnosis";
      const requestedId = options.recordId || state.recordId || state.activeRecordId;
      const record = getRecord(requestedId);
      if (!record) {
        goTo("records");
        return;
      }
      const recordChanged = state.recordId !== record.id;
      state.screen = "record";
      state.recordId = record.id;
      state.recordTab = recordTabs.includes(tab) ? tab : "diagnosis";
      state.showConversation = false;
      if (recordChanged || state.routeWorkspace.recordId !== record.id) {
        resetRouteWorkspaceForRecord(record.id);
      }
      window.history.pushState(
        { screen: "record", recordId: record.id, tab: state.recordTab },
        "",
        `#/record/${encodeURIComponent(record.id)}/${state.recordTab}`
      );
      render({ resetScroll: true, enter: true });
      return;
    }
    if (name !== "chat" && name !== "records") return;
    if (state.screen !== name) {
      state.screen = name;
      state.recordId = "";
      window.history.pushState({ screen: name, recordId: "", tab: "diagnosis" }, "", `#/${name}`);
    }
    render({ resetScroll: true, enter: true });
  }

  function syncFromLocation() {
    const next = parseLocation();
    const nextRecordId =
      next.recordId === "__active__"
        ? state.activeRecordId || state.records[0]?.id || ""
        : next.recordId;
    if (next.screen === "record" && !getRecord(nextRecordId)) {
      state.screen = "records";
      state.recordId = "";
      replaceLocation("records");
      render({ resetScroll: true, enter: true });
      return;
    }
    resetRouteWorkspaceForRecord("");
    state.modal = null;
    state.screen = next.screen;
    state.recordId = nextRecordId;
    state.recordTab = next.recordTab;
    state.showConversation = false;
    if (next.screen === "record" && state.routeWorkspace.recordId !== nextRecordId) {
      resetRouteWorkspaceForRecord(nextRecordId);
    }
    render({ resetScroll: true, enter: true });
  }

  function addMessage(role, text, options = [], extra = {}) {
    const message = {
      id: state.nextMessageId++,
      role,
      text,
      options,
      ...extra
    };
    state.messages.push(message);
    return message;
  }

  function appendMessage(role, text, options = [], extra = {}, renderNow = true) {
    const message = addMessage(role, text, options, extra);
    if (renderNow) render({ scrollBottom: true });
    return message.id;
  }

  function initializeGreeting() {
    state.messages = [];
    state.nextMessageId = 1;
    addMessage(
      "assistant",
      "你好，我是深港医助。我可以帮你整理症状、判断就医紧急程度和选择科室。请用虚构信息试用，不要填写姓名、电话或证件号。"
    );
    addMessage(
      "assistant",
      "请先告诉我，你目前哪里不舒服？",
      [{ label: "头痛、发热", action: "headache" }]
    );
  }

  function handleChoice(action) {
    if (state.typing || state.processing) return;
    if (action === "headache") return sendText("头痛、发热");
    if (action === "view_result" && getActiveRecord()) {
      goTo("record", { recordId: state.activeRecordId, tab: "diagnosis" });
    }
  }

  function clearWaitTimers() {
    state.waitTimers.forEach((timer) => clearTimeout(timer));
    state.waitTimers = [];
  }

  function scheduleWaitMessages(initialText) {
    clearWaitTimers();
    const chat = uiPage("chat");
    const entries = [
      [3500, chat.waitSecond],
      [8000, chat.waitLong],
      [18000, chat.waitSummary]
    ];
    state.waitTimers = entries.map(([delay, text]) =>
      setTimeout(() => {
        if (!state.processing) return;
        state.waitText = text;
        const node = workspace.querySelector("#waitText");
        if (node) node.textContent = t(text);
      }, delay)
    );
    state.waitText = initialText;
  }

  function startProcessing(initialText) {
    state.processing = true;
    state.typing = true;
    scheduleWaitMessages(initialText);
    render({ scrollBottom: true });
  }

  function settleProcessing(token) {
    if (token !== state.conversationToken) return false;
    clearWaitTimers();
    state.processing = false;
    state.typing = false;
    state.waitText = "";
    return true;
  }

  function handleBackendError(error, token) {
    if (!settleProcessing(token)) return;
    if (error.code === "CONSENT_EXPIRED") return privacy.closeConversation(error.message);
    const message = error.message || "请求失败，请稍后重试。";
    addMessage("assistant", message);
    render({ scrollBottom: true });
    if (error.code?.startsWith("MODEL_")) checkBackend();
  }

  function sendText(text) {
    if (state.processing || state.pricingRecordId || privacy.sensitive(text)) return;
    privacy.authorize(() => {
      state.inputValue = "";
      const token = state.conversationToken;
      appendMessage("user", text, [], {}, false);
      startProcessing(uiPage("chat").waitInitial);
      services.sendTriage({ text }).then((data) => {
        if (!settleProcessing(token)) return;
        if (data.view) {
          state.triage = data.view;
          addMessage("assistant", data.reply, [], { result: true });
          const record = createRecordFromConsultation(data.view);
          if (state.screen === "chat") {
            state.modal = { type: "diagnosis-ready", recordId: record.id };
          } else if (!state.modal) {
            showToast("初诊小结已生成，可在「问诊记录」查看。");
          }
        } else {
          addMessage("assistant", data.reply);
        }
        render({ scrollBottom: true });
      }).catch(error => handleBackendError(error, token));
    });
  }

  function estimateBackendProject(recordId, text) {
    const record = getRecord(recordId);
    const projectText = String(text || "").trim();
    if (!record || !projectText || state.pricingRecordId) return;
    if (state.processing || privacy.sensitive(projectText)) return;
    privacy.authorize(() => queryLocalPrice(record, projectText));
  }

  function queryLocalPrice(record, projectText) {
    const token = state.conversationToken;
    state.pricingRecordId = record.id;
    record.priceDraft = projectText;
    render();
    services
      .requestPrice({ text: projectText })
      .then((data) => {
        if (state.conversationToken !== token) return;
        state.pricingRecordId = "";
        if (!getRecord(record.id)) return render();
        if (data.phase !== "plan" || !data.view) {
          render();
          if (state.recordId === record.id) showToast(data.reply || "还需要补充就诊项目。", 2600);
          return;
        }
        updateRecord(record.id, (target) => {
          target.backendPrice = data.view;
          target.backendPriceInput = projectText;
        });
        render();
        if (state.recordId === record.id) showToast("示例清单已添加到本页临时记录", 2200);
      })
      .catch((error) => {
        if (state.conversationToken !== token) return;
        if (error.code === "CONSENT_EXPIRED") return privacy.closeConversation(error.message);
        state.pricingRecordId = "";
        render();
        if (state.recordId === record.id) showToast((error && error.message) || "费用清单生成失败", 2800);
      });
  }

  function resetConversation({ leaving = false, screen = "chat" } = {}) {
    clearWaitTimers();
    clearTimeout(toastTimer);
    toastNode.textContent = "";
    toastNode.classList.remove("is-visible");
    state.conversationToken += 1;
    state.screen = screen;
    state.visitType = "general";
    state.priceEstimate = null;
    state.recordsQuery = "";
    state.triageInput = {};
    state.triage = services.getDefaultTriage();
    state.recordId = "";
    state.recordTab = "diagnosis";
    state.modal = null;
    state.showConversation = false;
    state.pricingRecordId = "";
    setActiveRecord("");
    state.inputValue = "";
    state.processing = false;
    state.typing = false;
    state.waitText = "";
    resetRouteWorkspaceForRecord("");
    initializeGreeting();
    if (!leaving) replaceLocation(screen);
    render({ resetScroll: true });
  }

  function checkBackend() {
    services.health().then(data => {
      if (!["openai", "deepseek"].includes(data.model_provider) || data.privacy_version !== privacy.version) {
        state.backendState = "down";
        state.backendMessage = "隐私提示已更新，请刷新本页或重新启动服务。";
        updateBackendStatusDOM();
        return;
      }
      if (state.modelProvider && state.modelProvider !== data.model_provider) {
        privacy.end("模型服务已变更，请重新确认授权。");
      }
      state.modelProvider = data.model_provider;
      state.modelId = data.model_id;
      state.backendState = data.ready === true ? "ready"
        : data.code === "MODEL_CONFIG_ERROR" ? "degraded" : "unavailable";
      state.backendMessage = data.message || "";
      updateBackendStatusDOM();
    }).catch(() => {
      state.backendState = "down";
      state.backendMessage = "请通过本机启动入口打开深港医助。";
      updateBackendStatusDOM();
    });
  }

  async function copyChecklist() {
    const ui = uiPage("crossborder");
    const record = getRecord(state.recordId);
    if (!record) return;
    const checked = (record.preparation && record.preparation.checklist) || {};
    const items = [
      ["documents", ui.idItem],
      ["appointment", ui.appointmentItem],
      ["records", ui.recordsItem],
      ["payment", ui.paymentItem],
      ["return", ui.returnItem]
    ].map(([id, label]) => ({ label, done: Boolean(checked[id]) }));
    const lines = items.map((item) => `${item.done ? "✓" : "○"} ${item.label}`);
    lines.push("", ui.disclaimer);
    const text = lines.join("\n");
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(text);
      } else {
        const textarea = document.createElement("textarea");
        textarea.value = text;
        textarea.setAttribute("readonly", "");
        textarea.style.position = "fixed";
        textarea.style.opacity = "0";
        document.body.appendChild(textarea);
        textarea.select();
        const copied = document.execCommand("copy");
        textarea.remove();
        if (!copied) throw new Error("copy failed");
      }
      showToast(ui.copied);
    } catch {
      showToast(ui.copyFailed, 2600);
    }
  }

  function locateUser() {
    const record = getRecord(state.recordId);
    if (!record) return;
    if (state.routeWorkspace.recordId !== record.id) resetRouteWorkspaceForRecord(record.id);
    const workspaceState = state.routeWorkspace;
    if (workspaceState.locationState === "loading") return;
    const ui = uiPage("journey");
    if (!navigator.geolocation) {
      workspaceState.locationState = "denied";
      render();
      showToast(ui.locationDenied);
      return;
    }
    workspaceState.locationState = "loading";
    render();
    navigator.geolocation.getCurrentPosition(
      (position) => {
        if (state.routeWorkspace !== workspaceState || workspaceState.locationState !== "loading") return;
        const origin = {
          latitude: Number(position.coords.latitude.toFixed(2)),
          longitude: Number(position.coords.longitude.toFixed(2))
        };
        workspaceState.origin = origin;
        workspaceState.locationState = "ready";
        loadRoutes({ origin, mode: record.journey.routeMode });
      },
      () => {
        if (state.routeWorkspace !== workspaceState || workspaceState.locationState !== "loading") return;
        workspaceState.origin = null;
        workspaceState.routesById = {};
        workspaceState.locationState = "denied";
        workspaceState.routeState = "idle";
        render();
      },
      { enableHighAccuracy: false, timeout: 10000, maximumAge: 60000 }
    );
  }

  function useDemoLocation() {
    const record = getRecord(state.recordId);
    if (!record) return;
    if (state.routeWorkspace.recordId !== record.id) resetRouteWorkspaceForRecord(record.id);
    state.routeWorkspace.origin = { ...DEMO_ORIGIN };
    state.routeWorkspace.locationState = "ready";
    loadRoutes({ origin: state.routeWorkspace.origin, mode: record.journey.routeMode });
  }

  function loadRoutes({ origin, mode } = {}) {
    const record = getRecord(state.recordId);
    if (!record) return Promise.resolve();
    if (state.routeWorkspace.recordId !== record.id) resetRouteWorkspaceForRecord(record.id);
    const workspaceState = state.routeWorkspace;
    const originPoint = origin || workspaceState.origin;
    const routeMode = mode || record.journey.routeMode || "hsr";
    if (!originPoint) {
      workspaceState.routeState = "idle";
      render();
      return Promise.resolve();
    }
    const token = ++workspaceState.routeToken;
    workspaceState.origin = originPoint;
    workspaceState.routeState = "loading";
    render();
    return services
      .calculateRoutes({ origin: originPoint, mode: routeMode })
      .then((result) => {
        if (workspaceState !== state.routeWorkspace || token !== workspaceState.routeToken) return;
        const nextRoutes = {};
        result.routes.forEach((route) => {
          nextRoutes[route.id] = route;
        });
        workspaceState.routesById = nextRoutes;
        workspaceState.routeState = result.provider === "demo" ? "demo" : "ready";
        render();
      })
      .catch(() => {
        if (workspaceState !== state.routeWorkspace || token !== workspaceState.routeToken) return;
        workspaceState.routesById = {};
        workspaceState.routeState = "unavailable";
        render();
      });
  }

  function selectJourneyHospital(id) {
    const hospital = services.getHospital(id);
    const record = getRecord(state.recordId);
    if (!hospital || !record) return;
    updateRecord(record.id, (target) => {
      target.journey.hospitalId = hospital.id;
      target.journey.hospital = hospital;
    });
    render();
  }

  function selectJourneyMode(mode) {
    const record = getRecord(state.recordId);
    if (!record || !["hsr", "border"].includes(mode)) return;
    updateRecord(record.id, (target) => {
      target.journey.routeMode = mode;
    });
    if (state.routeWorkspace.recordId === record.id && state.routeWorkspace.origin) {
      loadRoutes({ origin: state.routeWorkspace.origin, mode });
    } else {
      render();
    }
  }

  function toggleJourneyCheck(id) {
    const record = getRecord(state.recordId);
    if (!record) return;
    updateRecord(record.id, (target) => {
      const checklist = target.preparation.checklist;
      const next = !checklist[id];
      checklist[id] = next;
      if (!next && target.journey.tripStatus === "ready") {
        target.journey.tripStatus = "not_started";
      }
    });
    render();
  }

  function completeDeparture() {
    const record = getRecord(state.recordId);
    if (!record) return;
    const doneCount = Object.values(record.preparation.checklist || {}).filter(Boolean).length;
    if (doneCount < 5) return;
    updateRecord(record.id, (target) => {
      if (target.journey.tripStatus === "not_started") {
        target.journey.tripStatus = "ready";
      }
    });
    render();
    requestAnimationFrame(() => {
      const cards = workspace.querySelectorAll(".timeline-card");
      if (cards[1]) cards[1].scrollIntoView({ block: "start", behavior: "smooth" });
    });
  }

  function startTravel() {
    const record = getRecord(state.recordId);
    if (!record || record.journey.tripStatus !== "ready") return;
    updateRecord(record.id, (target) => {
      target.journey.tripStatus = "started";
    });
    render();
  }

  function arriveHospital() {
    const record = getRecord(state.recordId);
    if (!record || record.journey.tripStatus !== "started") return;
    updateRecord(record.id, (target) => {
      target.journey.tripStatus = "arrived";
    });
    render();
    requestAnimationFrame(() => {
      const cards = workspace.querySelectorAll(".timeline-card");
      if (cards[2]) cards[2].scrollIntoView({ block: "start", behavior: "smooth" });
    });
  }

  function completeHospitalStep() {
    const record = getRecord(state.recordId);
    const steps = uiPage("journey").hospitalSteps || [];
    if (!record || record.journey.tripStatus !== "arrived") return;
    if (record.journey.hospitalStepIndex >= steps.length) return;
    updateRecord(record.id, (target) => {
      target.journey.hospitalStepIndex = Math.min(
        steps.length,
        Number(target.journey.hospitalStepIndex) + 1
      );
    });
    render();
  }

  function changeJourneySetup() {
    const record = getRecord(state.recordId);
    if (!record) return;
    updateRecord(record.id, (target) => {
      target.journey.confirmed = false;
      target.journey.route = null;
      target.journey.transportCost = null;
      target.journey.tripStatus = "not_started";
      target.journey.hospitalStepIndex = 0;
    });
    render({ resetScroll: true });
  }

  function confirmJourneySetup() {
    const record = getRecord(state.recordId);
    if (!record || state.routeWorkspace.recordId !== record.id) return;
    const routesById = state.routeWorkspace.routesById || {};
    const availableIds = Object.keys(routesById).filter(
      (id) => routesById[id] && routesById[id].available
    );
    if (!availableIds.length) return;
    const selectedId = availableIds.includes(record.journey.hospitalId)
      ? record.journey.hospitalId
      : availableIds.sort(
          (a, b) => routesById[a].durationMin - routesById[b].durationMin
        )[0];
    const hospital = services.getHospital(selectedId);
    const route = routesById[selectedId];
    const transportCost = services.estimateRoute({
      hospital,
      mode: record.journey.routeMode,
      route,
      exchangeRate: EXCHANGE_RATE
    });
    updateRecord(record.id, (target) => {
      target.journey.hospitalId = selectedId;
      target.journey.hospital = hospital;
      target.journey.route = { ...route };
      target.journey.transportCost = transportCost;
      target.journey.confirmed = true;
      target.journey.tripStatus = "not_started";
      target.journey.hospitalStepIndex = 0;
    });
    render({ resetScroll: true });
    showToast("医院与出行方案已确认，跟随式就医助手已开启", 2200);
  }

  function toggleLanguage() {
    state.language = state.language === "zh-Hant" ? "zh-Hans" : "zh-Hant";
    writeStorage("previewLanguage", state.language);
    render();
  }

  function onWorkspaceClick(event) {
    const target = event.target instanceof Element ? event.target : null;
    if (!target) return;

    const navButton = target.closest("[data-nav]");
    if (navButton) {
      goTo(navButton.dataset.nav);
      return;
    }

    const modalButton = target.closest("[data-modal-action]");
    if (modalButton) {
      const action = modalButton.dataset.modalAction;
      if (action === "stay") {
        state.modal = null;
        render();
      } else if (action === "open-record") {
        const recordId = modalButton.dataset.recordId;
        const tab = modalButton.dataset.recordTab || "diagnosis";
        state.modal = null;
        goTo("record", { recordId, tab });
      } else if (action === "confirm-delete") {
        deleteRecord(modalButton.dataset.recordId);
      }
      return;
    }

    const languageButton = target.closest("[data-language-toggle]");
    if (languageButton) {
      toggleLanguage();
      return;
    }

    const goButton = target.closest("[data-go]");
    if (goButton) {
      goTo(goButton.dataset.go);
      return;
    }

    const openRecordButton = target.closest("[data-open-record]");
    if (openRecordButton) {
      goTo("record", {
        recordId: openRecordButton.dataset.openRecord,
        tab: openRecordButton.dataset.recordTab || "diagnosis"
      });
      return;
    }

    const recordTabButton = target.closest("[data-record-tab]");
    if (recordTabButton) {
      goTo("record", {
        recordId: recordTabButton.dataset.recordId || state.recordId,
        tab: recordTabButton.dataset.recordTab
      });
      return;
    }

    const starter = target.closest("[data-starter]");
    if (starter) {
      if (state.typing || state.processing) return;
      const value = starter.dataset.starter;
      if (value === "headache") sendText("头痛、发热");
      if (value === "chest") sendText("胸闷、心悸");
      return;
    }

    const option = target.closest("[data-option-action]");
    if (option) {
      handleChoice(option.dataset.optionAction, option.dataset.payload || "", option.dataset.label || "");
      return;
    }

    const currencyButton = target.closest("[data-currency]");
    if (currencyButton) {
      state.currency = currencyTools.normalizeCurrency(currencyButton.dataset.currency);
      writeStorage("previewCurrency", state.currency);
      const record = getRecord(state.recordId);
      if (record) {
        updateRecord(record.id, (targetRecord) => {
          targetRecord.priceOptions.currency = state.currency;
        });
      }
      render();
      showToast(state.currency === "HKD" ? "已切换港币" : "已切换人民币", 1200);
      return;
    }

    const visitTypeButton = target.closest("[data-visit-type]");
    if (visitTypeButton) {
      state.visitType = visitTypeButton.dataset.visitType;
      const record = getRecord(state.recordId);
      if (record) {
        updateRecord(record.id, (targetRecord) => {
          targetRecord.priceOptions.visitType = state.visitType;
          targetRecord.priceOptions.currency = state.currency;
        });
      }
      render();
      return;
    }

    const insuranceButton = target.closest("[data-insurance-id]");
    if (insuranceButton) {
      const record = getRecord(state.recordId);
      if (!record) return;
      updateRecord(record.id, (targetRecord) => {
        targetRecord.priceOptions.insuranceId = services.normalizeInsuranceId(
          insuranceButton.dataset.insuranceId
        );
      });
      render();
      return;
    }

    const policyButton = target.closest("[data-policy-id]");
    if (policyButton) {
      const record = getRecord(state.recordId);
      if (!record) return;
      const policyId = policyButton.dataset.policyId;
      updateRecord(record.id, (targetRecord) => {
        const current = new Set(targetRecord.priceOptions.policyIds || []);
        if (current.has(policyId)) current.delete(policyId);
        else current.add(policyId);
        targetRecord.priceOptions.policyIds = services.normalizePolicyIds([...current]);
      });
      render();
      return;
    }

    const projectExample = target.closest("[data-project-example]");
    if (projectExample) {
      const value = projectExample.dataset.projectExample;
      estimateBackendProject(state.recordId, value);
      return;
    }

    const journeyHospital = target.closest("[data-journey-hospital]");
    if (journeyHospital) {
      selectJourneyHospital(journeyHospital.dataset.journeyHospital);
      return;
    }

    const journeyMode = target.closest("[data-journey-mode]");
    if (journeyMode) {
      selectJourneyMode(journeyMode.dataset.journeyMode);
      return;
    }

    const journeyCheck = target.closest("[data-journey-check-id]");
    if (journeyCheck) {
      toggleJourneyCheck(journeyCheck.dataset.journeyCheckId);
      return;
    }

    const actionButton = target.closest("[data-action]");
    if (!actionButton) return;
    const action = actionButton.dataset.action;
    if (action === "toggle-conversation") {
      state.showConversation = !state.showConversation;
      render();
    } else if (action === "restart-consultation") {
      privacy.restart();
    } else if (action === "prompt-delete-record") {
      state.modal = {
        type: "delete-record",
        recordId: actionButton.dataset.recordId
      };
      render();
    } else if (action === "estimate-project") {
      estimateBackendProject(state.recordId, workspace.querySelector("#priceProjectInput")?.value);
    } else if (action === "copy-preparation") {
      copyChecklist();
    } else if (action === "journey-locate") {
      privacy.location(locateUser, useDemoLocation);
    } else if (action === "journey-demo-location") {
      useDemoLocation();
    } else if (action === "confirm-journey") {
      confirmJourneySetup();
    } else if (action === "change-journey-setup") {
      changeJourneySetup();
    } else if (action === "complete-departure") {
      completeDeparture();
    } else if (action === "start-travel") {
      startTravel();
    } else if (action === "arrive-hospital") {
      arriveHospital();
    } else if (action === "complete-hospital-step") {
      completeHospitalStep();
    }
  }

  function onWorkspaceInput(event) {
    privacy.watchDraft();
    const target = event.target;
    if (target && target.id === "messageInput") {
      state.inputValue = target.value;
    } else if (target && target.id === "recordsSearch") {
      state.recordsQuery = target.value;
      const query = state.recordsQuery.trim().toLowerCase();
      let visible = 0;
      workspace.querySelectorAll("[data-record-card]").forEach((card) => {
        const matched = !query || String(card.dataset.search || "").includes(query);
        card.classList.toggle("is-hidden", !matched);
        if (matched) visible += 1;
      });
      const empty = workspace.querySelector("#recordsSearchEmpty");
      if (empty) empty.classList.toggle("is-visible", visible === 0);
    } else if (target && target.id === "priceProjectInput") {
      const record = getRecord();
      if (record) record.priceDraft = target.value;
    }
  }

  function onWorkspaceSubmit(event) {
    if (!event.target || event.target.id !== "composer") return;
    event.preventDefault();
    if (state.processing || state.typing) return;
    const text = state.inputValue.trim();
    if (!text) return;
    sendText(text);
  }

  function onWorkspaceKeydown(event) {
    const target = event.target;
    if (
      target &&
      target.id === "priceProjectInput" &&
      event.key === "Enter" &&
      !event.isComposing
    ) {
      event.preventDefault();
      estimateBackendProject(state.recordId, target.value);
    }
  }

  function onDesktopNavClick(event) {
    const button = event.target instanceof Element ? event.target.closest("[data-nav]") : null;
    if (button) goTo(button.dataset.nav);
  }

  workspace.addEventListener("click", onWorkspaceClick);
  workspace.addEventListener("input", onWorkspaceInput);
  workspace.addEventListener("keydown", onWorkspaceKeydown);
  workspace.addEventListener("submit", onWorkspaceSubmit);
  if (desktopNav) desktopNav.addEventListener("click", onDesktopNavClick);
  window.addEventListener("hashchange", syncFromLocation);
  window.addEventListener("popstate", syncFromLocation);

  if (
    !window.location.hash ||
    state.screen === "record" ||
    /^#\/(diagnosis|pricing|crossborder|hospitals)$/i.test(window.location.hash)
  ) {
    replaceLocation(state.screen, state.recordId, state.recordTab);
  }
  if (state.screen === "record") {
    resetRouteWorkspaceForRecord(state.recordId);
  }
  initializeGreeting();
  render({ resetScroll: true, enter: true });
  checkBackend();
})();
