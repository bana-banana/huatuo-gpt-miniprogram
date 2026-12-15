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

  function readJSON(key, fallback) {
    const raw = readStorage(key);
    if (!raw) return fallback;
    try {
      return JSON.parse(raw);
    } catch {
      return fallback;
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
      const storedId = readStorage("activeRecordId");
      return { screen: "record", recordId: storedId || "__active__", recordTab: tab };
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

  const storedRecords = readJSON("consultationRecords", []);
  const records = Array.isArray(storedRecords)
    ? storedRecords.map(normalizeRecord).filter(Boolean)
    : [];
  const initialLocation = parseLocation();
  const storedActiveRecordId = readStorage("activeRecordId");
  const resolvedRecordId =
    initialLocation.recordId === "__active__"
      ? records.some((record) => record.id === storedActiveRecordId)
        ? storedActiveRecordId
        : records[0]?.id || ""
      : initialLocation.recordId;
  if (initialLocation.screen === "record" && !records.some((record) => record.id === resolvedRecordId)) {
    initialLocation.screen = records.length ? "records" : "chat";
  }

  const state = {
    screen: initialLocation.screen,
    recordId: resolvedRecordId,
    recordTab: initialLocation.recordTab,
    activeRecordId: records.some((record) => record.id === storedActiveRecordId)
      ? storedActiveRecordId
      : "",
    records,
    recordsQuery: "",
    modal: null,
    showConversation: false,
    pricingProjectInput: "",
    priceProcessing: false,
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
    inputMode: "text",
    voiceLanguage: readStorage("voiceLanguageMode") === "mandarin" ? "mandarin" : "yue",
    voice: {
      recording: false,
      busy: false,
      seconds: 0,
      startAt: 0,
      statusKey: "",
      statusText: "",
      transcript: "",
      session: 0
    },
    backendState: services.isApiMode() ? "connecting" : "mock",
    typing: false,
    processing: false,
    waitText: "",
    conversationToken: 0,
    sessionId: services.createSessionId(),
    turnCount: 0,
    routeWorkspace: {
      recordId: "",
      origin: null,
      locationState: "idle",
      routeState: "idle",
      routesById: {},
      routeToken: 0
    },
    pendingTimers: [],
    waitTimers: []
  };

  let voiceTimer = null;
  let toastTimer = null;
  let mediaRecorder = null;
  let mediaStream = null;
  let voiceChunks = [];
  let voiceCanceled = false;

  function t(text) {
    return translate(text, state.language);
  }

  function uiPage(page) {
    return getUI(page, state.language);
  }

  function backendText() {
    const app = uiPage("app");
    const map = {
      mock: app.mockStatus,
      connecting: app.connecting,
      ready: app.backendReady,
      degraded: app.backendDegraded,
      down: app.backendDown
    };
    return map[state.backendState] || app.connecting;
  }

  function statusIcon(name) {
    const icons = {
      chat: '<path d="M5 6.5h14v9H9l-4 3v-12Z"/><path d="M9 10h6M9 13h4"/>',
      records: '<path d="M6 4h12v16H6z"/><path d="M9 9h6M9 13h6M9 17h4"/>'
    };
    return `<svg viewBox="0 0 24 24" aria-hidden="true">${icons[name] || ""}</svg>`;
  }

  function persistRecords() {
    state.records.sort((a, b) => String(b.updatedAt).localeCompare(String(a.updatedAt)));
    writeStorage("consultationRecords", JSON.stringify(state.records));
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
    persistRecords();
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
    writeStorage("activeRecordId", state.activeRecordId);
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
    const now = new Date().toISOString();
    const titleSource =
      (triage.summary && triage.summary[0]) ||
      state.triageInput.symptom ||
      triage.department ||
      "问诊记录";
    const record = normalizeRecord({
      id: `record-${Date.now()}-${Math.random().toString(16).slice(2, 6)}`,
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
    persistRecords();
    setActiveRecord(record.id);
    state.recordId = record.id;
    state.recordTab = "diagnosis";
    return record;
  }

  function deleteRecord(id) {
    const index = state.records.findIndex((record) => record.id === id);
    if (index === -1) return;
    state.records.splice(index, 1);
    if (state.activeRecordId === id) setActiveRecord("");
    persistRecords();
    state.modal = null;
    if (state.screen === "record") {
      state.recordId = state.records[0]?.id || "";
      state.screen = state.records.length ? "records" : "chat";
      replaceLocation(state.screen, state.recordId, "diagnosis");
    }
    render({ resetScroll: true, enter: true });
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
          <span class="online-dot ${state.backendState === "down" ? "is-offline" : ""}"></span>
          <span>${escapeHTML(
            state.backendState === "mock"
              ? nav.modeDemo
              : state.backendState === "ready" || state.backendState === "degraded"
                ? nav.modeApi
                : t(backendText())
          )}</span>
        </div>
        <p>${escapeHTML(nav.footer)}</p>
      </div>
    `;
  }

  function updateBackendStatusDOM() {
    renderNavigation();
    workspace.querySelectorAll("[data-backend-status]").forEach((node) => {
      node.textContent = backendText();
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

  function renderSubpageHeader({ overline, title, backTarget, backLabel }) {
    return `
      <header class="subpage-header">
        <button class="back-button" type="button" data-go="${backTarget}" aria-label="${escapeHTML(backLabel)}">‹</button>
        <div class="header-center">
          <span>${escapeHTML(overline)}</span>
          <h1 id="${state.screen}-title">${escapeHTML(title)}</h1>
        </div>
        ${renderLanguageButton()}
      </header>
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

  function voiceStatusText() {
    const chat = uiPage("chat");
    if (state.voice.statusKey && chat[state.voice.statusKey]) return chat[state.voice.statusKey];
    return t(state.voice.statusText);
  }

  function renderVoicePanel(chat) {
    const cancelOrStartDisabled = state.voice.busy || state.processing ? "disabled" : "";
    const status = voiceStatusText();
    const talkLabel = state.voice.recording ? chat.releaseStop : chat.holdToTalk;
    const transcript = state.voice.transcript;
    return `
      <div class="voice-mode">
        <div class="voice-toolbar">
          <div class="voice-languages" role="group" aria-label="${escapeHTML(chat.modeVoice)}">
            <button class="voice-language-button ${state.voiceLanguage === "yue" ? "is-selected" : ""}" type="button" data-action="voice-yue" ${state.voice.busy ? "disabled" : ""}>${escapeHTML(chat.voiceCantonese)}</button>
            <button class="voice-language-button ${state.voiceLanguage === "mandarin" ? "is-selected" : ""}" type="button" data-action="voice-mandarin" ${state.voice.busy ? "disabled" : ""}>${escapeHTML(chat.voiceMandarin)}</button>
          </div>
          <span class="voice-duration ${state.voice.recording ? "is-visible" : ""}" id="voiceDuration">${state.voice.seconds}s</span>
        </div>
        <button
          class="talk-button ${state.voice.recording ? "is-recording" : ""}"
          type="button"
          data-action="voice-toggle"
          ${cancelOrStartDisabled}
        >
          <span class="mic-icon" aria-hidden="true"><span class="mic-capsule"></span><span class="mic-stand"></span></span>
          <span class="talk-label">${escapeHTML(talkLabel)}</span>
        </button>
        <p class="voice-status ${status ? "is-visible" : ""}">${escapeHTML(status)}</p>
        ${
          transcript
            ? `
              <div class="voice-transcript">
                <span class="voice-transcript-title">${escapeHTML(chat.voiceResultTitle)}</span>
                <span class="voice-transcript-text">${escapeHTML(t(transcript))}</span>
                <div class="voice-actions">
                  <button class="voice-retry-button" type="button" data-action="voice-retry">${escapeHTML(chat.voiceRetry)}</button>
                  <button class="voice-send-button" type="button" data-action="voice-confirm" ${state.processing ? "disabled" : ""}>${escapeHTML(chat.voiceSend)}</button>
                </div>
              </div>`
            : ""
        }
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
            <p><span class="online-dot ${state.backendState === "down" ? "is-offline" : ""}"></span><span data-backend-status>${escapeHTML(backendText())}</span></p>
          </div>
          <div class="topbar-actions">
            <button class="icon-button records-button" type="button" data-go="records" aria-label="${escapeHTML(chat.records)}" title="${escapeHTML(chat.records)}">
              <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 4h12v16H6zM9 9h6M9 13h6M9 17h4"/></svg>
              ${state.records.length ? `<span class="record-count">${state.records.length}</span>` : ""}
            </button>
            ${renderLanguageButton()}
            <button class="icon-button" id="resetChat" type="button" data-action="reset" aria-label="${escapeHTML(chat.reset)}">
              <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 4v6h6M20 20v-6h-6M5.6 15a7 7 0 0 0 11.8 2M18.4 9A7 7 0 0 0 6.6 7"/></svg>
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
          <div class="input-mode-tabs" role="group" aria-label="${escapeHTML(chat.inputLabel)}">
            <button class="input-mode-button ${state.inputMode === "text" ? "is-selected" : ""}" type="button" data-action="text-mode">${escapeHTML(chat.modeKeyboard)}</button>
            <button class="input-mode-button ${state.inputMode === "voice" ? "is-selected" : ""}" type="button" data-action="voice-mode">${escapeHTML(chat.modeVoice)}</button>
          </div>
          ${
            state.inputMode === "text"
              ? `
                <div class="quick-starts" id="quickStarts">
                  <button type="button" data-starter="headache" ${disabled}>${escapeHTML(chat.starterHeadache)}</button>
                  <button type="button" data-starter="chest" ${disabled}>${escapeHTML(chat.starterChest)}</button>
                  <button type="button" data-starter="records" ${disabled}>${escapeHTML(chat.starterRecords)}</button>
                </div>
                <form class="composer" id="composer">
                  <button class="add-button" type="button" aria-label="${escapeHTML(chat.add)}" title="${escapeHTML(chat.add)}">
                    <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg>
                  </button>
                  <input
                    id="messageInput"
                    type="text"
                    maxlength="120"
                    autocomplete="off"
                    value="${escapeHTML(state.inputValue)}"
                    placeholder="${escapeHTML(chat.inputPlaceholder)}"
                    aria-label="${escapeHTML(chat.inputLabel)}"
                    ${inputDisabled}
                  />
                  <button class="send-button" type="submit" aria-label="${escapeHTML(chat.send)}" ${inputDisabled}>
                    <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 19V5M7 10l5-5 5 5"/></svg>
                  </button>
                </form>`
              : renderVoicePanel(chat)
          }
          <p class="safe-note">${escapeHTML(chat.safety)}</p>
        </footer>
      </section>
    `;
  }

  function renderDiagnosis() {
    const ui = uiPage("diagnosis");
    const result = translateObject(state.triage, state.language);
    const actions = Array.isArray(result.actions) ? result.actions : [];
    const summary = Array.isArray(result.summary) ? result.summary : [];
    const riskFlags = Array.isArray(result.riskFlags) ? result.riskFlags : [];
    const isApiResult = state.triage.source === "api";
    return `
      <section class="screen is-active" id="screen-diagnosis" aria-labelledby="diagnosis-title">
        ${renderSubpageHeader({
          overline: ui.overline,
          title: ui.title,
          backTarget: "chat",
          backLabel: ui.back
        })}
        <div class="page-scroll">
          ${
            riskFlags.length
              ? `
                <div class="risk-banner">
                  <strong>${escapeHTML(ui.riskBannerTitle)}</strong>
                  <p>${escapeHTML(result.description)}</p>
                </div>`
              : ""
          }
          <section class="triage-card ${state.triage.level === "urgent" ? "is-urgent" : ""}" id="triageCard">
            <div class="triage-topline">
              <span class="status-symbol"></span>
              <p>${escapeHTML(ui.currentAdvice)}</p>
              <span class="demo-pill">${escapeHTML(isApiResult ? ui.realResult : ui.demoResult)}</span>
            </div>
            <h2>${escapeHTML(result.title)}</h2>
            <p>${escapeHTML(result.description)}</p>
            <div class="triage-facts">
              <div><span>${escapeHTML(ui.department)}</span><strong>${escapeHTML(result.department)}</strong></div>
              <div><span>${escapeHTML(ui.visitWindow)}</span><strong>${escapeHTML(result.visitWindow)}</strong></div>
            </div>
          </section>
          ${
            state.triage.lowConfidence
              ? `<p class="confidence-note">${escapeHTML(ui.lowConfidence)}</p>`
              : ""
          }
          ${
            isApiResult && Number(state.triage.elapsedSec) > 0
              ? `<p class="response-meta">${escapeHTML(ui.elapsedPrefix)} ${escapeHTML(state.triage.elapsedSec)} ${escapeHTML(ui.elapsedSuffix)}</p>`
              : ""
          }
          <section class="content-card">
            <div class="section-heading">
              <div><p class="eyebrow">${escapeHTML(ui.summaryEyebrow)}</p><h2>${escapeHTML(ui.summaryTitle)}</h2></div>
              <span class="step-count">${summary.length} ${escapeHTML(ui.items)}</span>
            </div>
            <ul class="summary-list">
              ${summary.map((item) => `<li>${escapeHTML(item)}</li>`).join("")}
            </ul>
          </section>
          <section class="content-card">
            <div class="section-heading">
              <div><p class="eyebrow">${escapeHTML(ui.actionEyebrow)}</p><h2>${escapeHTML(ui.actionTitle)}</h2></div>
            </div>
            <ol class="action-list">
              ${actions.map((item) => `<li>${escapeHTML(item)}</li>`).join("")}
            </ol>
          </section>
          <aside class="warning-note">
            <strong>${escapeHTML(ui.warningTitle)}</strong>
            <p>${escapeHTML(ui.warningCopy)}</p>
          </aside>
        </div>
        <footer class="page-actions">
          <button class="secondary-button" type="button" data-go="chat">${escapeHTML(ui.addSymptoms)}</button>
          <button class="primary-button" type="button" data-go="pricing">${escapeHTML(ui.viewPricing)}</button>
        </footer>
      </section>
    `;
  }

  function renderPricing() {
    const ui = uiPage("pricing");
    const apiPrice = state.priceEstimate && state.priceEstimate.source === "api"
      ? state.priceEstimate
      : null;
    const source = apiPrice || services.getPricing(state.visitType);
    const currency = state.currency;
    const symbol = currencyTools.getSymbol(currency);
    const lowText = currencyTools.formatNumber(
      currencyTools.convertAmount(source.low, currency, EXCHANGE_RATE)
    );
    const highText = currencyTools.formatNumber(
      currencyTools.convertAmount(source.high, currency, EXCHANGE_RATE)
    );
    const localLow = services.getPricing(state.visitType).low;
    const institution = t(
      (state.selectedHospital && state.selectedHospital.shortName) || ui.institution
    );
    const caption = apiPrice
      ? currency === "HKD"
        ? ui.apiCaptionHkd
        : ui.apiCaptionCny
      : currency === "HKD"
        ? ui.estimateCaptionHkd
        : ui.estimateCaptionCny;
    const rateNote = t(currencyTools.buildRateNote(currency, EXCHANGE_RATE));
    const breakdownSource = translateObject(source.breakdown || [], state.language);
    const totalHigh = Number(source.high) || 1;
    const defaultHigh = Number(localLow && services.getPricing(state.visitType).high) || totalHigh;
    const visitTypes = [
      { label: ui.general, value: "general" },
      { label: ui.specialist, value: "specialist" },
      { label: ui.emergency, value: "emergency" }
    ];

    return `
      <section class="screen is-active" id="screen-pricing" aria-labelledby="pricing-title">
        ${renderSubpageHeader({
          overline: institution,
          title: ui.title,
          backTarget: "diagnosis",
          backLabel: ui.back
        })}
        <div class="page-scroll pricing-scroll">
          <section class="estimate-hero">
            <span class="demo-pill light">${escapeHTML(apiPrice ? ui.backendEstimate : ui.demoEstimate)}</span>
            <p>${escapeHTML(ui.estimateLabel)}</p>
            <div class="price-range">
              <span id="currencySymbol">${escapeHTML(symbol)}</span>
              <strong id="priceLow">${escapeHTML(lowText)}</strong>
              <span class="range-dash">–</span>
              <strong id="priceHigh">${escapeHTML(highText)}</strong>
            </div>
            <p class="estimate-caption">${escapeHTML(caption)}</p>
            <div class="currency-switch" role="group" aria-label="${escapeHTML(t("选择币种"))}">
              <button class="${currency === "CNY" ? "is-selected" : ""}" type="button" data-currency="CNY">${escapeHTML(ui.currencyCny)}</button>
              <button class="${currency === "HKD" ? "is-selected" : ""}" type="button" data-currency="HKD">${escapeHTML(ui.currencyHkd)}</button>
            </div>
            <p class="rate-note">${escapeHTML(rateNote)}</p>
          </section>

          ${
            state.selectedHospital
              ? `
                <section class="hospital-context">
                  <div>
                    <span class="hospital-context-label">${escapeHTML(ui.selectedHospitalPrefix)}</span>
                    <strong class="hospital-context-name">${escapeHTML(t(state.selectedHospital.name))}</strong>
                  </div>
                  <span class="hospital-context-note">${escapeHTML(ui.hospitalPriceNote)}</span>
                </section>`
              : ""
          }
          ${
            apiPrice
              ? `
                <div class="backend-summary">
                  <span>${escapeHTML(ui.coveredPrefix)} ${escapeHTML(source.coveredCount)} ${escapeHTML(ui.coveredSuffix)}</span>
                  <span>${escapeHTML(ui.unmatchedPrefix)} ${escapeHTML(source.unmatchedCount)} ${escapeHTML(ui.unmatchedSuffix)}</span>
                </div>`
              : ""
          }
          ${
            apiPrice && source.lowConfidence
              ? `<p class="confidence-note">${escapeHTML(ui.lowConfidence)}</p>`
              : ""
          }
          ${
            !apiPrice && services.isApiMode()
              ? `
                <section class="api-hint-card">
                  <p>${escapeHTML(ui.apiHint)}</p>
                  <button type="button" class="secondary-button compact-button" data-go="chat">${escapeHTML(ui.goChat)}</button>
                </section>`
              : ""
          }
          ${
            !apiPrice
              ? `
                <section class="visit-type-card">
                  <div class="section-heading compact">
                    <div><p class="eyebrow">${escapeHTML(ui.adjustEyebrow)}</p><h2>${escapeHTML(ui.visitTypeTitle)}</h2></div>
                  </div>
                  <div class="segment-control" id="visitTypes" role="group" aria-label="${escapeHTML(ui.visitTypeTitle)}">
                    ${visitTypes
                      .map(
                        (item) => `
                          <button class="${state.visitType === item.value ? "is-selected" : ""}" type="button" data-visit-type="${item.value}">
                            ${escapeHTML(item.label)}
                          </button>`
                      )
                      .join("")}
                  </div>
                  <p class="selection-note">${escapeHTML(t(source.note))}</p>
                </section>`
              : ""
          }
          <section class="content-card">
            <div class="section-heading">
              <div><p class="eyebrow">${escapeHTML(ui.breakdownEyebrow)}</p><h2>${escapeHTML(ui.breakdownTitle)}</h2></div>
              <span class="updated-label">${escapeHTML(apiPrice ? ui.apiData : ui.demoData)}</span>
            </div>
            <div class="breakdown">
              ${
                breakdownSource.length
                  ? breakdownSource
                      .map((item) => {
                        const low = currencyTools.formatNumber(
                          currencyTools.convertAmount(item.low, currency, EXCHANGE_RATE)
                        );
                        const high = currencyTools.formatNumber(
                          currencyTools.convertAmount(item.high, currency, EXCHANGE_RATE)
                        );
                        const percent = apiPrice
                          ? Math.max(8, Math.min(100, Math.round((Number(item.high) / totalHigh) * 100)))
                          : Math.max(8, Math.min(100, Number(item.percent) || 20));
                        return `
                          <div class="breakdown-row">
                            <span class="breakdown-label">${escapeHTML(item.label)}</span>
                            <span class="breakdown-amount">${escapeHTML(symbol)}${escapeHTML(low)}–${escapeHTML(high)}</span>
                            <div class="breakdown-bar"><span style="width: ${percent}%"></span></div>
                          </div>`;
                      })
                      .join("")
                  : `<p class="empty-note">${escapeHTML(ui.noBreakdown)}</p>`
              }
            </div>
          </section>
          <section class="content-card policy-card">
            <div class="policy-icon" aria-hidden="true">i</div>
            <div>
              <h2>${escapeHTML(ui.policyTitle)}</h2>
              <p>${escapeHTML(ui.policyText)}</p>
            </div>
          </section>
        </div>
        <footer class="page-actions single">
          <button class="primary-button" type="button" data-go="chat">${escapeHTML(ui.saveReturn)}</button>
        </footer>
      </section>
    `;
  }

  function checklistItems(ui) {
    return [
      { id: "documents", label: ui.idItem, hint: ui.idHint },
      { id: "appointment", label: ui.appointmentItem, hint: ui.appointmentHint },
      { id: "records", label: ui.recordsItem, hint: ui.recordsHint },
      { id: "payment", label: ui.paymentItem, hint: ui.paymentHint },
      { id: "return", label: ui.returnItem, hint: ui.returnHint }
    ].map((item) => ({ ...item, done: Boolean(state.checklist[item.id]) }));
  }

  function renderCrossborder() {
    const ui = uiPage("crossborder");
    const items = checklistItems(ui);
    const completedCount = items.filter((item) => item.done).length;
    const progressPercent = Math.round((completedCount / items.length) * 100);
    const differences = [
      { index: "01", title: ui.currencyTitle, copy: ui.currencyCopy },
      { index: "02", title: ui.languageTitle, copy: ui.languageCopy },
      { index: "03", title: ui.recordTitle, copy: ui.recordCopy },
      { index: "04", title: ui.followupTitle, copy: ui.followupCopy }
    ];
    return `
      <section class="screen is-active" id="screen-crossborder" aria-labelledby="crossborder-title">
        ${renderSubpageHeader({
          overline: ui.overline,
          title: ui.title,
          backTarget: "chat",
          backLabel: ui.back
        })}
        <div class="page-scroll">
          <section class="route-hero">
            <p class="eyebrow">${escapeHTML(ui.eyebrow)}</p>
            <h2>${escapeHTML(ui.heroTitle)}</h2>
            <p class="hero-copy">${escapeHTML(ui.heroCopy)}</p>
            <div class="hero-actions">
              <button class="hero-action-button" type="button" data-go="hospitals">${escapeHTML(ui.hospitalButton)} →</button>
              <button class="hero-action-button" type="button" data-go="pricing">${escapeHTML(ui.pricingButton)}</button>
            </div>
            <div class="journey-track" aria-hidden="true">
              <div class="journey-point"><span class="journey-dot is-start"></span><span class="journey-label">${escapeHTML(ui.fromLabel)}</span></div>
              <span class="journey-line"></span>
              <div class="journey-point"><span class="journey-dot"></span><span class="journey-label">${escapeHTML(ui.toLabel)}</span></div>
              <span class="journey-line"></span>
              <div class="journey-point"><span class="journey-dot is-return"></span><span class="journey-label">${escapeHTML(ui.returnLabel)}</span></div>
            </div>
            <div class="progress-panel">
              <div class="progress-copy"><span>${escapeHTML(ui.progressLabel)}</span><span>${completedCount} / ${items.length}</span></div>
              <div class="progress-track"><span class="progress-fill" style="width: ${progressPercent}%"></span></div>
            </div>
          </section>
          <section class="checklist-section">
            <div class="section-heading">
              <div><p class="eyebrow">${escapeHTML(ui.eyebrow)}</p><h2>${escapeHTML(ui.checklistTitle)}</h2></div>
              <span class="progress-badge">${progressPercent}%</span>
            </div>
            <div class="check-list">
              ${items
                .map(
                  (item) => `
                    <button class="check-row ${item.done ? "is-done" : ""}" type="button" data-check-id="${item.id}" aria-pressed="${item.done}">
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
          <section class="difference-section">
            <div class="section-heading"><div><p class="eyebrow">${escapeHTML(ui.overline)}</p><h2>${escapeHTML(ui.differencesTitle)}</h2></div></div>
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
        </div>
        <footer class="page-actions">
          <button class="secondary-button" type="button" data-action="copy-checklist">${escapeHTML(ui.copyButton)}</button>
          <button class="primary-button" type="button" data-go="chat">${escapeHTML(ui.chatButton)}</button>
        </footer>
      </section>
    `;
  }

  function getHospitalRows(ui) {
    const rows = services.getHospitals().map((hospital) => {
      const route = state.route.routesById[hospital.id];
      const available = Boolean(route && route.available);
      return {
        ...hospital,
        route,
        available,
        distanceText: available ? `${route.distanceKm.toFixed(1)} km` : ui.distancePending,
        durationText: available ? `${route.durationMin} ${ui.durationSuffix}` : ""
      };
    });
    if (state.route.origin && Object.keys(state.route.routesById).length) {
      rows.sort((a, b) => {
        if (!a.available) return 1;
        if (!b.available) return -1;
        return a.route.durationMin - b.route.durationMin;
      });
    }
    return rows;
  }

  function renderHospitals() {
    const ui = uiPage("hospitals");
    const rows = getHospitalRows(ui);
    const savedId = state.selectedHospital && state.selectedHospital.id;
    const selected = rows.find((item) => item.id === savedId) || rows[0];
    const selectedId = selected ? selected.id : "";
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
    const routeEstimate = selected
      ? translateObject(
          services.estimateRoute({
            hospital: selected,
            mode: state.route.mode,
            route: selected.route,
            exchangeRate: EXCHANGE_RATE
          }),
          state.language
        )
      : null;
    const locationText = locationMap[state.route.locationState] || ui.locationIdle;
    const routeText = routeMap[state.route.routeState] || ui.distancePending;
    const locationButtonLabel =
      state.route.locationState === "idle" || state.route.locationState === "denied"
        ? ui.locationButton
        : state.route.locationState === "loading"
          ? ui.locationLoading
          : ui.locationRefresh;

    return `
      <section class="screen is-active" id="screen-hospitals" aria-labelledby="hospitals-title">
        ${renderSubpageHeader({
          overline: ui.overline,
          title: ui.title,
          backTarget: "crossborder",
          backLabel: ui.back
        })}
        <div class="page-scroll">
          <section class="location-card">
            <div class="location-copy">
              <p class="section-kicker">${escapeHTML(ui.locationTitle)}</p>
              <strong class="location-status">${escapeHTML(locationText)}</strong>
              <span class="route-status">${escapeHTML(routeText)}</span>
              <span class="location-note">${escapeHTML(ui.privacyNote)}</span>
            </div>
            <div class="location-actions">
              <button class="location-button" type="button" data-action="locate" ${state.route.locationState === "loading" ? "disabled" : ""}>${escapeHTML(locationButtonLabel)}</button>
              ${
                !state.route.origin
                  ? `<button class="location-demo-button" type="button" data-action="demo-location">${escapeHTML(ui.demoLocationButton)}</button>`
                  : ""
              }
            </div>
          </section>
          <section class="content-section">
            <div class="section-heading">
              <div><p class="section-kicker">${escapeHTML(ui.overline)}</p><h2>${escapeHTML(ui.hospitalListTitle)}</h2></div>
              <span class="count-badge">${rows.length}</span>
            </div>
            <div class="hospital-list">
              ${rows
                .map(
                  (item) => `
                    <button class="hospital-row ${item.id === selectedId ? "is-selected" : ""}" type="button" data-hospital-id="${item.id}" aria-pressed="${item.id === selectedId}">
                      <span class="hospital-main">
                        <strong class="hospital-name">${escapeHTML(t(item.name))}</strong>
                        <span class="hospital-meta">${escapeHTML(t(item.district))} · ${escapeHTML(t(item.stationName))} / ${escapeHTML(t(item.borderName))}</span>
                      </span>
                      <span class="hospital-side">
                        <span class="distance">${escapeHTML(item.distanceText)}</span>
                        ${item.durationText ? `<span class="duration">${escapeHTML(item.durationText)}</span>` : ""}
                        <span class="select-label">${escapeHTML(item.id === selectedId ? ui.hospitalSelected : ui.hospitalSelect)}</span>
                      </span>
                    </button>`
                )
                .join("")}
            </div>
            <p class="data-note">${escapeHTML(ui.hospitalDataNote)}</p>
          </section>
          <section class="content-section route-section">
            <div class="section-heading">
              <div><p class="section-kicker">${escapeHTML(ui.overline)}</p><h2>${escapeHTML(ui.routeTitle)}</h2></div>
            </div>
            <div class="route-switch" role="group" aria-label="${escapeHTML(ui.routeTitle)}">
              <button class="${state.route.mode === "hsr" ? "is-selected" : ""}" type="button" data-route-mode="hsr">${escapeHTML(ui.hsrMode)}</button>
              <button class="${state.route.mode === "border" ? "is-selected" : ""}" type="button" data-route-mode="border">${escapeHTML(ui.borderMode)}</button>
            </div>
            <p class="route-note">${escapeHTML(state.route.mode === "hsr" ? ui.hsrFareHint : ui.costNote)}</p>
          </section>
          ${
            routeEstimate
              ? `
                <section class="cost-card">
                  <p class="section-kicker">${escapeHTML(ui.costTitle)}</p>
                  <div class="cost-total"><span>HK$</span><strong>${escapeHTML(routeEstimate.low)}–${escapeHTML(routeEstimate.high)}</strong></div>
                  <span class="cost-unit">${escapeHTML(ui.costPerPerson)}</span>
                  <div class="cost-breakdown">
                    ${routeEstimate.rows
                      .map(
                        (row) => `<div class="cost-row"><span>${escapeHTML(row.label)}</span><strong>${escapeHTML(row.amount)}</strong></div>`
                      )
                      .join("")}
                  </div>
                  <p class="cost-note">${escapeHTML(ui.costNote)}</p>
                </section>`
              : ""
          }
        </div>
        <footer class="page-actions single">
          <button class="primary-button" type="button" data-action="hospitals-pricing">${escapeHTML(ui.pricingButton)}</button>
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
    if (state.voice.recording) cancelVoiceRecording();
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
      if (name === "records") state.recordId = "";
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
    if (state.voice.recording) cancelVoiceRecording();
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
      "你好，我是深港医助。我会先帮你梳理症状并生成初诊小结；这次问诊的费用测算和后续就医助手都会保存在同一条问诊记录里。"
    );
    addMessage(
      "assistant",
      "请先告诉我，你目前哪里不舒服？",
      [
        { label: "头痛、发热", action: "headache" },
        { label: "查看问诊记录", action: "records" }
      ]
    );
  }

  function clearTrackedTimers(listName) {
    const list = state[listName] || [];
    list.forEach((timer) => clearTimeout(timer));
    state[listName] = [];
  }

  function trackTimeout(callback, delay, listName = "pendingTimers") {
    const timer = setTimeout(() => {
      state[listName] = state[listName].filter((item) => item !== timer);
      callback();
    }, delay);
    state[listName].push(timer);
    return timer;
  }

  function assistantSay(text, options = [], extra = {}, delay = 360) {
    const token = state.conversationToken;
    state.typing = true;
    render({ scrollBottom: true });
    trackTimeout(() => {
      if (token !== state.conversationToken) return;
      state.typing = false;
      appendMessage("assistant", text, options, extra, true);
    }, delay);
  }

  function showTypingThen(callback, delay = 420) {
    const token = state.conversationToken;
    state.typing = true;
    render({ scrollBottom: true });
    trackTimeout(() => {
      if (token !== state.conversationToken) return;
      state.typing = false;
      callback();
    }, delay);
  }

  function startTriage(symptom = "头痛、发热") {
    state.stage = "duration";
    state.triageInput = { symptom };
    state.triageInput.symptom = symptom;
    appendMessage("user", symptom);
    assistantSay("了解。为了判断就医紧迫度，这个症状持续多久了？", [
      { label: "1 天内", action: "duration", payload: "1天内" },
      { label: "1-3 天", action: "duration", payload: "1-3天" },
      { label: "3 天以上", action: "duration", payload: "3天以上" }
    ]);
  }

  function askRedFlags() {
    state.stage = "redFlags";
    assistantSay("有没有以下任一情况？", [
      { label: "没有", action: "red_flag", payload: "未发现紧急危险信号" },
      { label: "高热不退", action: "red_flag", payload: "高热不退" },
      { label: "呼吸困难", action: "red_flag", payload: "呼吸困难" }
    ]);
  }

  function askHistory() {
    state.stage = "history";
    assistantSay("最后确认一下，是否有高血压、糖尿病等基础病，或处于孕期？", [
      { label: "无基础病", action: "history", payload: "无基础病" },
      { label: "有慢病", action: "history", payload: "有慢病" },
      { label: "孕期/儿童", action: "history", payload: "孕期/儿童" }
    ]);
  }

  function finishTriage() {
    state.stage = "complete";
    const result = services.createTriage(state.triageInput);
    state.triage = result;
    showTypingThen(() => {
      addMessage(
        "assistant",
        result.level === "urgent"
          ? "你提到的危险信号需要尽快处理。我已经整理出一份就医建议，请优先选择急诊。"
          : "信息已经整理好了。建议今日内线下评估，我已经为你生成初诊小结。"
      );
      addMessage("assistant", "初诊小结已生成。", [], { result: true });
      const record = createRecordFromConsultation(result);
      state.modal = { type: "diagnosis-ready", recordId: record.id };
      render({ scrollBottom: true });
    }, 440);
  }

  function isPriceIntent(text) {
    return /费用|費用|价格|價格|预算|預算|多少钱|多少錢|自费|自費|补牙|補牙/.test(text);
  }

  function handleChoice(action, payload, label) {
    if (state.typing || state.processing) return;

    if (action === "records") {
      goTo("records");
      return;
    }

    if (action === "headache") {
      if (services.isApiMode()) {
        state.turnCount += 1;
        sendBackendTriage("头痛、发热", false);
      } else {
        startTriage("头痛、发热");
      }
      return;
    }

    if (action === "open_pricing") {
      if (getActiveRecord()) {
        goTo("record", { recordId: state.activeRecordId, tab: "pricing" });
      } else {
        goTo("records");
      }
      return;
    }

    if (action === "view_result") {
      if (getActiveRecord()) {
        goTo("record", { recordId: state.activeRecordId, tab: "diagnosis" });
      } else {
        goTo("records");
      }
      return;
    }

    if (action === "start_triage") {
      const symptom = state.triageInput.symptom || "头痛、发热";
      if (services.isApiMode()) {
        state.turnCount += 1;
        sendBackendTriage(symptom, false);
      } else {
        startTriage(symptom);
      }
      return;
    }

    if (action === "duration") {
      if (state.stage !== "duration") return;
      appendMessage("user", payload);
      state.triageInput.duration = payload;
      askRedFlags();
      return;
    }

    if (action === "red_flag") {
      if (state.stage !== "redFlags") return;
      appendMessage("user", payload);
      state.triageInput.redFlags = payload;
      askHistory();
      return;
    }

    if (action === "history") {
      if (state.stage !== "history") return;
      appendMessage("user", payload);
      state.triageInput.history = payload;
      finishTriage();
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
    if (token !== state.conversationToken) return;
    clearWaitTimers();
    state.processing = false;
    state.typing = false;
    state.waitText = "";
    const message = error && error.message ? error.message : "请求失败，请稍后重试";
    addMessage(
      "assistant",
      `${message}。如果刚才等待较久，请先不要连续重试。`
    );
    render({ scrollBottom: true });
    showToast(message, 2600);
  }

  function sendBackendTriage(text, forceSummary = false) {
    if (state.processing) return;
    const token = state.conversationToken;
    const chat = uiPage("chat");
    appendMessage("user", text, [], {}, false);
    startProcessing(chat.waitInitial);
    services
      .sendTriage({
        sessionId: state.sessionId,
        text,
        forceSummary
      })
      .then((data) => {
        if (!settleProcessing(token)) return;
        if (data.view) {
          state.triage = data.view;
          state.stage = "complete";
          addMessage(
            "assistant",
            data.view.riskFlags.length
              ? "初诊小结已生成，检测到需要优先处理的风险信号。"
              : "初诊小结已生成，请查看结构化建议。"
          );
          addMessage("assistant", "初诊小结已生成。", [], { result: true });
          const record = createRecordFromConsultation(data.view);
          state.modal = { type: "diagnosis-ready", recordId: record.id };
        } else {
          addMessage("assistant", data.reply || "后端已返回结果，请查看。");
        }
        render({ scrollBottom: true });
      })
      .catch((error) => handleBackendError(error, token));
  }

  function estimateBackendProject(recordId, text) {
    const record = getRecord(recordId);
    const projectText = String(text || "").trim();
    if (!record || !projectText || state.priceProcessing) return;
    state.priceProcessing = true;
    state.pricingProjectInput = projectText;
    render();
    services
      .requestPrice({
        text: projectText,
        payCondition: "自费",
        forcePlan: true
      })
      .then((data) => {
        state.priceProcessing = false;
        if (data.phase !== "plan" || !data.view) {
          render();
          showToast(data.reply || "还需要补充就诊项目。", 2600);
          return;
        }
        updateRecord(record.id, (target) => {
          target.backendPrice = data.view;
          target.backendPriceInput = projectText;
        });
        render();
        showToast("后端费用清单已生成，并归入本次问诊记录", 2200);
      })
      .catch((error) => {
        state.priceProcessing = false;
        render();
        showToast((error && error.message) || "费用清单生成失败", 2800);
      });
  }

  function sendText(text) {
    const existingRecord = getActiveRecord();
    if (isPriceIntent(text)) {
      appendMessage("user", text);
      if (existingRecord) {
        assistantSay("这次问诊的费用会在对应档案中测算，并叠加医保和优惠政策。", [
          { label: "查看费用预估", action: "open_pricing" }
        ]);
      } else {
        assistantSay("费用测算会归档到某次问诊记录中。我们先完成初诊，再在结果里查看医保、优惠和自付金额。", [
          { label: "开始初诊", action: "start_triage" },
          { label: "查看问诊记录", action: "records" }
        ]);
      }
      return;
    }

    if (services.isApiMode()) {
      state.turnCount += 1;
      sendBackendTriage(text, state.turnCount >= 3);
      return;
    }

    if (state.stage === "intro") {
      startTriage(text);
      return;
    }

    if (state.stage === "duration") {
      appendMessage("user", text);
      state.triageInput.duration = text;
      askRedFlags();
      return;
    }

    appendMessage("user", text);
    assistantSay("这次问诊已经形成存档。如需重新描述症状，可以点击右上角重新开始；也可以直接查看本次记录。", [
      { label: "查看问诊记录", action: "records" }
    ]);
  }

  function resetChat() {
    cancelVoiceRecording(false);
    clearTrackedTimers("pendingTimers");
    clearWaitTimers();
    state.conversationToken += 1;
    state.stage = "intro";
    state.triageInput = {};
    state.triage = services.getDefaultTriage();
    state.priceEstimate = null;
    state.visitType = "general";
    state.recordId = "";
    state.modal = null;
    state.showConversation = false;
    state.priceProcessing = false;
    setActiveRecord("");
    state.sessionId = services.createSessionId();
    state.turnCount = 0;
    state.inputValue = "";
    state.inputMode = "text";
    state.processing = false;
    state.typing = false;
    state.waitText = "";
    state.voice = {
      recording: false,
      busy: false,
      seconds: 0,
      startAt: 0,
      statusKey: "",
      statusText: "",
      transcript: "",
      session: state.voice.session + 1
    };
    writeStorage("diagnosisResult", null);
    writeStorage("priceEstimate", null);
    initializeGreeting();
    render({ scrollBottom: true });
  }

  function checkBackend() {
    if (!services.isApiMode()) return;
    services
      .health()
      .then((data) => {
        const degraded =
          data.ready === false ||
          data.model_service === "down" ||
          data.model === "down";
        state.backendState = degraded ? "degraded" : "ready";
        updateBackendStatusDOM();
      })
      .catch(() => {
        state.backendState = "down";
        updateBackendStatusDOM();
      });
  }

  function stopVoiceTimer() {
    if (voiceTimer) clearInterval(voiceTimer);
    voiceTimer = null;
  }

  function startVoiceTimer() {
    stopVoiceTimer();
    state.voice.startAt = Date.now();
    state.voice.seconds = 0;
    voiceTimer = setInterval(() => {
      if (!state.voice.recording) return;
      state.voice.seconds = Math.min(
        60,
        Math.floor((Date.now() - state.voice.startAt) / 1000)
      );
      const duration = workspace.querySelector("#voiceDuration");
      if (duration) duration.textContent = `${state.voice.seconds}s`;
      if (state.voice.seconds >= 60) stopVoiceRecording();
    }, 250);
  }

  function cleanupMediaStream() {
    if (mediaStream) {
      mediaStream.getTracks().forEach((track) => track.stop());
    }
    mediaStream = null;
    mediaRecorder = null;
    voiceChunks = [];
  }

  function cancelVoiceRecording(shouldRender = false) {
    const session = state.voice.session + 1;
    voiceCanceled = true;
    stopVoiceTimer();
    if (mediaRecorder && mediaRecorder.state !== "inactive") {
      try {
        mediaRecorder.stop();
      } catch {
        // Ignore a recorder that has already stopped.
      }
    }
    cleanupMediaStream();
    state.voice.session = session;
    state.voice.recording = false;
    state.voice.busy = false;
    state.voice.seconds = 0;
    state.voice.statusKey = "";
    state.voice.statusText = "";
    if (shouldRender) render({ scrollBottom: true });
  }

  function applyVoiceResult(result, token, session) {
    if (token !== state.conversationToken || session !== state.voice.session) return;
    state.voice.busy = false;
    state.voice.recording = false;
    state.voice.statusKey = result.mock ? "voiceDemo" : "voiceRecognized";
    state.voice.statusText = "";
    state.voice.transcript = result.text;
    render({ scrollBottom: true });
  }

  function handleVoiceFailure(error, token, session, fallbackKey) {
    if (token !== state.conversationToken || session !== state.voice.session) return;
    state.voice.busy = false;
    state.voice.recording = false;
    if (fallbackKey && !error) {
      state.voice.statusKey = fallbackKey;
      state.voice.statusText = "";
    } else {
      state.voice.statusKey = "";
      state.voice.statusText = (error && error.message) || uiPage("chat").voiceFailed;
    }
    render({ scrollBottom: true });
  }

  function stopMockVoice() {
    const elapsed = Date.now() - state.voice.startAt;
    const token = state.conversationToken;
    const session = state.voice.session;
    stopVoiceTimer();
    state.voice.recording = false;
    state.voice.seconds = 0;
    if (elapsed < 500) {
      state.voice.statusKey = "voiceTooShort";
      state.voice.statusText = "";
      render({ scrollBottom: true });
      return;
    }
    state.voice.busy = true;
    state.voice.statusKey = "voiceRecognizing";
    state.voice.statusText = "";
    render({ scrollBottom: true });
    services
      .transcribeVoice({
        language: state.voiceLanguage === "yue" ? "yue-Hant-HK" : "zh-CN"
      })
      .then((result) => {
        if (!result.text) {
          handleVoiceFailure(new Error(uiPage("chat").voiceNoSpeech), token, session);
          return;
        }
        applyVoiceResult(result, token, session);
      })
      .catch((error) => handleVoiceFailure(error, token, session));
  }

  function stopApiVoice() {
    stopVoiceTimer();
    state.voice.recording = false;
    state.voice.seconds = 0;
    state.voice.busy = true;
    state.voice.statusKey = "voiceRecognizing";
    state.voice.statusText = "";
    render({ scrollBottom: true });
    if (mediaRecorder && mediaRecorder.state !== "inactive") {
      mediaRecorder.stop();
      return;
    }
    cleanupMediaStream();
    handleVoiceFailure(null, state.conversationToken, state.voice.session);
  }

  function handleApiVoiceStopped(token, session) {
    const elapsed = Date.now() - state.voice.startAt;
    const mimeType =
      (mediaRecorder && mediaRecorder.mimeType) ||
      (voiceChunks[0] && voiceChunks[0].type) ||
      "audio/webm";
    const blob = new Blob(voiceChunks, { type: mimeType });
    cleanupMediaStream();
    if (voiceCanceled || session !== state.voice.session || token !== state.conversationToken) return;
    if (elapsed < 500) {
      handleVoiceFailure(null, token, session, "voiceTooShort");
      return;
    }
    const extension = mimeType.includes("mp4")
      ? "m4a"
      : mimeType.includes("ogg")
        ? "ogg"
        : "webm";
    const language = state.voiceLanguage === "yue" ? "yue-Hant-HK" : "zh-CN";
    services
      .transcribeVoice({
        blob,
        language,
        filename: `voice-recording.${extension}`
      })
      .then((result) => {
        if (!result.text) throw new Error(uiPage("chat").voiceNoSpeech);
        applyVoiceResult(result, token, session);
      })
      .catch((error) => handleVoiceFailure(error, token, session));
  }

  async function startVoiceRecording() {
    const chat = uiPage("chat");
    const token = state.conversationToken;
    const session = state.voice.session + 1;
    state.voice.session = session;
    state.voice.transcript = "";
    state.voice.statusText = "";
    voiceCanceled = false;

    if (!services.isApiMode()) {
      state.voice.recording = true;
      state.voice.busy = false;
      state.voice.statusKey = "voiceListening";
      startVoiceTimer();
      render({ scrollBottom: true });
      return;
    }

    if (
      !navigator.mediaDevices ||
      !navigator.mediaDevices.getUserMedia ||
      typeof MediaRecorder === "undefined"
    ) {
      state.voice.statusKey = "voiceUnsupported";
      state.voice.statusText = "";
      render({ scrollBottom: true });
      return;
    }

    state.voice.busy = true;
    state.voice.statusKey = "voiceListening";
    state.voice.statusText = "";
    render({ scrollBottom: true });

    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: { channelCount: 1, sampleRate: 16000 }
      });
      if (session !== state.voice.session || token !== state.conversationToken) {
        stream.getTracks().forEach((track) => track.stop());
        return;
      }
      mediaStream = stream;
      voiceChunks = [];
      const preferredTypes = [
        "audio/webm;codecs=opus",
        "audio/webm",
        "audio/mp4",
        "audio/ogg;codecs=opus"
      ];
      const supportedType = preferredTypes.find(
        (type) => typeof MediaRecorder.isTypeSupported === "function" && MediaRecorder.isTypeSupported(type)
      );
      mediaRecorder = supportedType
        ? new MediaRecorder(mediaStream, { mimeType: supportedType })
        : new MediaRecorder(mediaStream);
      mediaRecorder.addEventListener("dataavailable", (event) => {
        if (event.data && event.data.size > 0) voiceChunks.push(event.data);
      });
      mediaRecorder.addEventListener("stop", () => {
        handleApiVoiceStopped(token, session);
      });
      mediaRecorder.addEventListener("error", (event) => {
        const error = event.error || new Error(chat.voiceFailed);
        cleanupMediaStream();
        handleVoiceFailure(error, token, session);
      });
      mediaRecorder.start();
      state.voice.recording = true;
      state.voice.busy = false;
      state.voice.statusKey = "voiceListening";
      startVoiceTimer();
      render({ scrollBottom: true });
    } catch (error) {
      cleanupMediaStream();
      const denied = error && /denied|permission|NotAllowed/i.test(error.name || error.message || "");
      handleVoiceFailure(
        denied ? null : error,
        token,
        session,
        denied ? "voicePermissionDenied" : ""
      );
    }
  }

  function stopVoiceRecording() {
    if (services.isApiMode()) {
      stopApiVoice();
    } else {
      stopMockVoice();
    }
  }

  function toggleVoiceRecording() {
    if (state.voice.busy || state.processing) return;
    if (state.voice.recording) {
      stopVoiceRecording();
    } else {
      startVoiceRecording();
    }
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
        const origin = {
          latitude: position.coords.latitude,
          longitude: position.coords.longitude
        };
        workspaceState.origin = origin;
        workspaceState.locationState = "ready";
        loadRoutes({ origin, mode: record.journey.routeMode });
      },
      () => {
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
        if (token !== workspaceState.routeToken) return;
        const nextRoutes = {};
        result.routes.forEach((route) => {
          nextRoutes[route.id] = route;
        });
        workspaceState.routesById = nextRoutes;
        workspaceState.routeState = result.provider === "demo" ? "demo" : "ready";
        render();
      })
      .catch(() => {
        if (token !== workspaceState.routeToken) return;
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
      if (value === "headache") {
        if (services.isApiMode()) {
          state.turnCount += 1;
          sendBackendTriage("头痛、发热", false);
        } else {
          startTriage("头痛、发热");
        }
      } else if (value === "chest") {
        if (services.isApiMode()) {
          state.turnCount += 1;
          sendBackendTriage("胸闷、心悸", false);
        } else {
          startTriage("胸闷、心悸");
        }
      } else if (value === "records") {
        goTo("records");
      }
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
      state.pricingProjectInput = value;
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
    if (action === "reset") {
      resetChat();
    } else if (action === "text-mode") {
      if (state.voice.recording || state.voice.busy) cancelVoiceRecording(false);
      state.inputMode = "text";
      render({ focusInput: true });
    } else if (action === "voice-mode") {
      if (state.processing) return;
      state.inputMode = "voice";
      render();
    } else if (action === "voice-yue") {
      if (state.voice.busy) return;
      state.voiceLanguage = "yue";
      writeStorage("voiceLanguageMode", "yue");
      state.voice.transcript = "";
      state.voice.statusKey = "";
      state.voice.statusText = "";
      render();
    } else if (action === "voice-mandarin") {
      if (state.voice.busy) return;
      state.voiceLanguage = "mandarin";
      writeStorage("voiceLanguageMode", "mandarin");
      state.voice.transcript = "";
      state.voice.statusKey = "";
      state.voice.statusText = "";
      render();
    } else if (action === "voice-toggle") {
      toggleVoiceRecording();
    } else if (action === "voice-retry") {
      state.voice.transcript = "";
      state.voice.statusKey = "";
      state.voice.statusText = "";
      render();
    } else if (action === "voice-confirm") {
      const text = state.voice.transcript.trim();
      if (!text || state.processing) return;
      state.voice.transcript = "";
      state.voice.statusKey = "";
      state.voice.statusText = "";
      state.inputMode = "text";
      sendText(text);
    } else if (action === "toggle-conversation") {
      state.showConversation = !state.showConversation;
      render();
    } else if (action === "restart-consultation") {
      goTo("chat");
      resetChat();
    } else if (action === "prompt-delete-record") {
      state.modal = {
        type: "delete-record",
        recordId: actionButton.dataset.recordId
      };
      render();
    } else if (action === "estimate-project") {
      estimateBackendProject(state.recordId, state.pricingProjectInput);
    } else if (action === "copy-preparation") {
      copyChecklist();
    } else if (action === "journey-locate") {
      locateUser();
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
      state.pricingProjectInput = target.value;
    }
  }

  function onWorkspaceSubmit(event) {
    if (!event.target || event.target.id !== "composer") return;
    event.preventDefault();
    if (state.processing || state.typing) return;
    const text = state.inputValue.trim();
    if (!text) return;
    state.inputValue = "";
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
      estimateBackendProject(state.recordId, state.pricingProjectInput);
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
