const localization = require("../../services/localization-service");
const hfa = require("../../services/hfa-service");

Page({
  data: {
    statusBarHeight: 20,
    demoMode: !hfa.isApiMode(),
    language: "zh-Hans",
    ui: localization.getUI("chat", "zh-Hans"),
    messages: [],
    inputValue: "",
    inputMode: "text",
    voiceLanguage: "yue",
    voiceRecording: false,
    voiceBusy: false,
    voiceStatus: "",
    voiceSeconds: 0,
    voiceTranscript: "",
    typing: false,
    processing: false,
    waitText: "",
    backendStatus: "",
    scrollIntoView: "",
    triageTitle: "",
    department: "",
    visitWindow: ""
  },

  onLoad() {
    const app = getApp();
    this.language = localization.getSavedLanguage();
    const savedVoiceLanguage = wx.getStorageSync("voiceLanguageMode");
    const voiceLanguage = savedVoiceLanguage === "mandarin" ? "mandarin" : "yue";
    this.setData({
      statusBarHeight: app.globalData.statusBarHeight,
      language: this.language,
      voiceLanguage
    });
    this.nextId = 1;
    this.lastTriageResult = null;
    this.lastSummaryFingerprint = "";
    this.answering = false;
    this.processing = false;
    this.pageUnloaded = false;
    this.turnCount = 0;
    this.waitTimers = [];
    this.voiceTimers = [];
    this.backendState = hfa.isApiMode() ? "connecting" : "demo";
    if (hfa.isApiMode()) {
      this.initVoiceRecorder();
      this.checkBackend();
    }
    this.resetChat();
  },

  onShow() {
    const savedLanguage = localization.getSavedLanguage();
    if (savedLanguage !== this.language) {
      this.language = savedLanguage;
      this.refreshLanguage();
    }
  },

  resetChat() {
    this.cancelCurrentRecording();
    this.lastTriageResult = null;
    this.lastSummaryFingerprint = "";
    this.answering = false;
    this.processing = false;
    this.turnCount = 0;
    this.sessionId = hfa.createSessionId();
    this.conversationContext = null;
    this.projectQueryActive = false;
    this.conversationToken = (this.conversationToken || 0) + 1;
    this.clearWaitTimers();
    wx.removeStorageSync("diagnosisResult");
    wx.removeStorageSync("priceEstimate");
    wx.removeStorageSync("lastTriageRaw");
    wx.removeStorageSync("lastPriceRaw");
    this.nextId = 1;
    this.sourceMessages = [
      {
        id: this.nextId++,
        role: "assistant",
        text: hfa.isApiMode()
          ? "你好，我是深港医助。\n请告诉我哪里不舒服、持续多久，以及患者的年龄。"
          : "当前为离线演示，仅展示界面。请勿填入个人或真实病情资料。",
        options: hfa.isApiMode() ? [] : this.demoOptions()
      }
    ];
    this.setData({
      inputValue: "",
      typing: false,
      processing: false,
      waitText: "",
      voiceTranscript: "",
      voiceStatus: ""
    });
    this.refreshLanguage();
    this.scrollToLatest();
  },

  scrollToLatest(id) {
    this.setData({ scrollIntoView: id ? `message-${id}` : "typing-indicator" });
  },

  appendMessage(role, text, options = [], extra = {}) {
    const report = extra.resultView || (extra.result ? this.lastTriageResult : null);
    const message = {
      id: this.nextId++,
      role,
      text,
      options,
      ...extra,
      resultView: report ? {
        title: report.title || "",
        department: report.department || "",
        visitWindow: report.visitWindow || ""
      } : null
    };
    this.sourceMessages.push(message);
    this.syncMessages();
    this.scrollToLatest(message.id);
    return message.id;
  },

  localizeMessage(message) {
    return {
      ...message,
      text: localization.translate(message.text, this.language),
      paragraphs: localization.translate(message.text || "", this.language).split(/\n\s*\n/).filter(Boolean),
      resultView: message.resultView ? localization.translateObject(message.resultView, this.language) : null,
      project: message.project ? {
        ...localization.translateObject(message.project, this.language),
        sections: (message.project.sections || []).map((section) => ({
          ...section,
          title: localization.translate(section.title, this.language),
          items: section.items.map((entry) => ({
            ...localization.translateObject(entry, this.language), key: entry.key
          }))
        })),
        sources: message.project.sources.map((source) => ({
          ...source,
          title: localization.translate(source.title, this.language)
        }))
      } : null,
      options: (message.options || []).map((option) => ({
        ...option,
        label: localization.translate(option.label, this.language)
      }))
    };
  },

  syncMessages() {
    this.setData({
      language: this.language,
      ui: localization.getUI("chat", this.language),
      messages: this.sourceMessages.map((message) => this.localizeMessage(message)),
      typing: false
    });
  },

  refreshLanguage() {
    if (!this.sourceMessages) return;
    this.syncMessages();
    if (this.lastTriageResult) {
      const result = localization.translateObject(this.lastTriageResult, this.language);
      this.setData({
        triageTitle: result.title,
        department: result.department,
        visitWindow: result.visitWindow
      });
    }
    this.updateBackendStatus();
  },

  toggleLanguage() {
    this.language = this.language === "zh-Hant" ? "zh-Hans" : "zh-Hant";
    localization.saveLanguage(this.language);
    this.refreshLanguage();
  },

  checkBackend() {
    // 网关活着但本地模型没启动时，网关会返回 503。
    // 这两种情况要分开显示，否则用户会以为是自己网络断了。
    hfa
      .probe()
      .then((state) => {
        this.backendState = !state.gateway ? "down" : state.model ? "ready" : "modeldown";
        this.updateBackendStatus();
      })
      .catch(() => {
        this.backendState = "down";
        this.updateBackendStatus();
      });
  },

  updateBackendStatus() {
    if (!this.backendState) {
      this.setData({ backendStatus: "" });
      return;
    }
    const statusMap = {
      demo: "离线演示",
      connecting: "正在连接服务",
      ready: "服务正常",
      modeldown: "AI 正在准备，请稍候",
      down: "服务暂时不可用"
    };
    this.setData({
      backendStatus: localization.translate(statusMap[this.backendState], this.language)
    });
  },

  showTyping(callback, delay = 650) {
    this.answering = true;
    this.setData({ typing: true });
    this.scrollToLatest();
    setTimeout(() => {
      try {
        callback();
      } finally {
        this.answering = false;
        this.setData({ typing: false });
        this.scrollToLatest();
      }
    }, delay);
  },

  assistantSay(text, options = [], extra = {}) {
    this.showTyping(() => this.appendMessage("assistant", text, options, extra));
  },

  onInput(event) {
    this.setData({ inputValue: event.detail.value });
  },

  onSend() {
    const text = this.data.inputValue.trim();
    if (!text || this.answering || this.processing) return;
    this.setData({ inputValue: "" });
    this.sendText(text);
  },

  sendText(text) {
    if (hfa.isApiMode()) {
      // All patient text reaches the same contextual model pipeline.
      this.turnCount += 1;
      return this.sendBackendTriage(text, false);
    }

    this.assistantSay("离线演示不分析输入。可以打开下面的页面示例。", this.demoOptions());
  },

  demoOptions() {
    return [
      { label: "查看小结示例", action: "view_result" },
      { label: "查看费用示例", action: "open_pricing" }
    ];
  },

  initVoiceRecorder() {
    if (!wx.getRecorderManager) {
      this.setData({ voiceStatus: "当前环境不支持录音" });
      return;
    }

    this.recorderManager = wx.getRecorderManager();
    this.recorderManager.onStop((result) => {
      this.handleVoiceStop(result);
    });
    this.recorderManager.onError((error) => {
      this.clearVoiceTimers();
      this.recorderActive = false;
      this.setData({
        voiceRecording: false,
        voiceBusy: false,
        voiceSeconds: 0,
        voiceStatus: error.errMsg || "录音失败，请检查麦克风权限"
      });
    });
  },

  switchToTextMode() {
    if (this.data.voiceBusy && this.recorderActive) {
      this.cancelCurrentRecording();
    }
    this.setData({
      inputMode: "text",
      voiceRecording: false,
      voiceSeconds: 0
    });
  },

  switchToVoiceMode() {
    if (!hfa.isApiMode() || this.processing) return;
    this.setData({
      inputMode: "voice",
      voiceStatus: "",
      voiceTranscript: ""
    });
  },

  selectCantonese() {
    if (this.data.voiceBusy) return;
    wx.setStorageSync("voiceLanguageMode", "yue");
    this.setData({
      voiceLanguage: "yue",
      voiceStatus: "",
      voiceTranscript: ""
    });
  },

  selectMandarin() {
    if (this.data.voiceBusy) return;
    wx.setStorageSync("voiceLanguageMode", "mandarin");
    this.setData({
      voiceLanguage: "mandarin",
      voiceStatus: "",
      voiceTranscript: ""
    });
  },

  ensureRecordPermission() {
    if (!wx.getSetting) return Promise.resolve();
    return new Promise((resolve, reject) => {
      wx.getSetting({
        success: (settings) => {
          if (settings.authSetting && settings.authSetting["scope.record"]) {
            resolve();
            return;
          }
          wx.authorize({
            scope: "scope.record",
            success: resolve,
            fail: () => {
              wx.showModal({
                title: this.data.ui.voicePermissionDenied,
                content: "请在设置中允许麦克风权限后重试。",
                confirmText: "去设置",
                success: (result) => {
                  if (result.confirm && wx.openSetting) wx.openSetting();
                }
              });
              reject(new Error(this.data.ui.voicePermissionDenied));
            }
          });
        },
        fail: reject
      });
    });
  },

  onVoiceTouchStart() {
    if (this.processing || this.data.voiceBusy) return;
    this.voicePressed = true;
    this.ensureRecordPermission()
      .then(() => {
        if (!this.voicePressed) return;
        this.beginVoiceRecording();
      })
      .catch((error) => {
        this.voicePressed = false;
        this.setData({
          voiceBusy: false,
          voiceRecording: false,
          voiceStatus: error.message || this.data.ui.voicePermissionDenied
        });
      });
  },

  beginVoiceRecording() {
    if (!this.recorderManager) {
      wx.showToast({ title: "当前环境不支持录音", icon: "none" });
      return;
    }

    this.clearVoiceTimers();
    this.voiceCanceled = false;
    this.recorderActive = true;
    this.voiceStartAt = Date.now();
    this.setData({
      voiceRecording: true,
      voiceBusy: true,
      voiceSeconds: 0,
      voiceTranscript: "",
      voiceStatus: this.data.ui.voiceListening
    });
    this.voiceTimers.push(
      setInterval(() => {
        if (!this.recorderActive) return;
        this.setData({
          voiceSeconds: Math.min(
            60,
            Math.floor((Date.now() - this.voiceStartAt) / 1000)
          )
        });
      }, 1000)
    );

    try {
      this.recorderManager.start({
        duration: 60000,
        sampleRate: 16000,
        numberOfChannels: 1,
        encodeBitRate: 48000,
        format: "mp3"
      });
    } catch (error) {
      this.recorderActive = false;
      this.clearVoiceTimers();
      this.setData({
        voiceRecording: false,
        voiceBusy: false,
        voiceStatus: "无法启动录音，请检查麦克风权限"
      });
    }
  },

  onVoiceTouchEnd() {
    this.voicePressed = false;
    if (this.recorderActive && this.recorderManager) {
      this.recorderManager.stop();
    }
  },

  onVoiceTouchCancel() {
    this.voicePressed = false;
    this.voiceCanceled = true;
    if (this.recorderActive && this.recorderManager) {
      this.recorderManager.stop();
    }
  },

  cancelCurrentRecording() {
    this.voicePressed = false;
    if (this.recorderActive && this.recorderManager) {
      this.voiceCanceled = true;
      this.recorderManager.stop();
    }
  },

  clearVoiceTimers() {
    (this.voiceTimers || []).forEach((timer) => clearInterval(timer));
    this.voiceTimers = [];
  },

  handleVoiceStop(result) {
    this.clearVoiceTimers();
    if (this.pageUnloaded) return;
    const duration = Number(result.duration) || Date.now() - (this.voiceStartAt || Date.now());
    const wasCanceled = this.voiceCanceled;
    this.recorderActive = false;
    this.voiceCanceled = false;
    this.setData({
      voiceRecording: false,
      voiceSeconds: 0
    });

    if (wasCanceled) {
      this.setData({ voiceBusy: false, voiceStatus: "" });
      return;
    }
    if (duration < 500) {
      this.setData({
        voiceBusy: false,
        voiceStatus: this.data.ui.voiceTooShort
      });
      return;
    }
    this.transcribeRecordedVoice(result.tempFilePath);
  },

  transcribeRecordedVoice(filePath) {
    if (!filePath) {
      this.setData({
        voiceBusy: false,
        voiceStatus: "没有取得录音文件，请重试"
      });
      return;
    }

    const backendLanguage =
      this.data.voiceLanguage === "yue" ? "yue-Hant-HK" : "zh-CN";
    this.setData({
      voiceBusy: true,
      voiceStatus: this.data.ui.voiceRecognizing
    });

    hfa
      .transcribeVoice({ filePath, language: backendLanguage })
      .then((result) => {
        if (!result.text) throw new Error("没有识别到清晰的语音，请重试");
        this.setData({
          voiceBusy: false,
          voiceTranscript: result.text,
          voiceStatus: result.mock ? this.data.ui.voiceDemo : this.data.ui.voiceRecognized
        });
      })
      .catch((error) => {
        this.setData({
          voiceBusy: false,
          voiceStatus: error.message || "语音识别失败，请重试"
        });
      });
  },

  onVoiceRetry() {
    if (this.data.voiceBusy) return;
    this.setData({
      voiceTranscript: "",
      voiceStatus: ""
    });
  },

  onVoiceConfirm() {
    const text = this.data.voiceTranscript.trim();
    if (!text || this.processing) return;
    this.setData({
      voiceTranscript: "",
      voiceStatus: ""
    });
    this.sendText(text);
  },

  onOptionTap(event) {
    if (this.answering || this.processing) return;
    const data = event.currentTarget.dataset;
    const action = data.action;
    const payload = data.payload;
    const label = data.label;

    if (hfa.isApiMode() && action === "project_query") {
      this.sendBackendProjectData(payload || label);
      return;
    }

    if (hfa.isApiMode() && action === "pricing") {
      this.sendBackendPrice("想了解就诊费用，自费");
      return;
    }

    if (action === "open_pricing") {
      // 每个入口对应当时的账单，后续查价不能覆盖旧消息里的明细。
      const message = this.sourceMessages.find((item) => item.id === Number(data.id));
      if (message && message.priceEstimate) {
        wx.setStorageSync("priceEstimate", message.priceEstimate);
      }
      wx.navigateTo({ url: "/pages/pricing/pricing" });
      return;
    }

    if (action === "view_result") {
      wx.navigateTo({ url: "/pages/diagnosis/diagnosis" });
      return;
    }

  },

  scheduleWaitMessages() {
    this.clearWaitTimers();
    this.setData({
      processing: true,
      waitText: "正在整理病情…"
    });
    const messages = [
      [3500, "正在核对本地就诊信息…"],
      [8000, "还在整理，请稍候"],
      [18000, "模型正在完成小结，请不要重复提交"]
    ];
    this.waitTimers = messages.map(([delay, text]) =>
      setTimeout(() => {
        if (this.processing) this.setData({ waitText: text });
      }, delay)
    );
    const token = this.conversationToken;
    this.waitTimers.push(setTimeout(() => {
      if (!this.processing || token !== this.conversationToken) return;
      // 作废迟到的回包，避免覆盖重试后的结果或复位新请求。
      this.conversationToken += 1;
      this.finishProcessing();
      const latestUser = [...(this.sourceMessages || [])].reverse().find((message) => message.role === "user");
      this.handleBackendError({ code: "TIMEOUT" }, latestUser && latestUser.text);
    }, 610000));
  },

  clearWaitTimers() {
    (this.waitTimers || []).forEach((timer) => clearTimeout(timer));
    this.waitTimers = [];
  },

  finishProcessing() {
    this.processing = false;
    this.clearWaitTimers();
    this.setData({ processing: false, waitText: "", typing: false });
  },

  handleBackendError(error, submittedText) {
    // A failed backend review is a service failure, not unclear patient wording.
    // Do not echo patient text or expose internal model/audit details here.
    const code = String((error && error.code) || "UNKNOWN");
    console.warn("[hfa] request failed", { code, requestId: (error && error.requestId) || "" });
    let guidance = "这次处理未完成，请稍后重新发送。";
    let toast = "处理未完成，请重试";
    if (/^MODEL_|^SERVICE_UNAVAILABLE$/.test(code)) {
      guidance = "模型服务暂时无法完成回复，请稍后重新发送。";
      toast = "模型服务暂不可用";
    } else if (/^(SEMANTIC_|REPORT_|CLINICAL_|SCOPE_)/.test(code)) {
      guidance = "这条信息暂未完成核对，之前已确认的问诊信息仍保留，请稍后重新发送。";
      toast = "信息核对未完成";
    }
    switch (error && error.code) {
      case "BUSY":
        guidance = "服务正在处理前一条消息，请稍等片刻后重新发送这句话。";
        toast = "请稍等片刻再发送";
        break;
      case "TIMEOUT":
        guidance = "这条消息仍在等待回复，请稍等片刻后重新发送。";
        toast = "等待较久，请重新发送";
        break;
      case "NETWORK_ERROR":
        guidance = "连接暂时中断，请检查网络后重新发送这句话。";
        toast = "请检查网络后重新发送";
        break;
      case "UNAUTHORIZED":
        guidance = "服务连接需要重新确认，请重新打开页面后发送这句话。";
        toast = "请重新打开页面";
        break;
    }
    this.appendMessage("assistant", guidance);
    wx.showToast({ title: toast, icon: "none", duration: 2800 });
  },

  async runBackendRequest(text, request, onOk, waitText) {
    if (this.processing) return;
    this.processing = true;
    const token = this.conversationToken = (this.conversationToken || 0) + 1;
    try {
      this.appendMessage("user", text);
      this.scheduleWaitMessages();
      if (waitText) this.setData({ waitText });
      const data = await request();
      if (token !== this.conversationToken || this.pageUnloaded) return;
      if (!data || typeof data !== "object") throw new Error("没有取得完整结果，请重新问一次");
      this.conversationContext = data.conversation || null;
      onOk(data);
    } catch (error) {
      if (token === this.conversationToken && !this.pageUnloaded) {
        try {
          this.handleBackendError(error, text);
        } catch (displayError) {
          // 显示错误本身失败也不能留下 rejected 链或锁死输入。
          console.error("无法显示请求错误", displayError);
        }
      }
    } finally {
      if (token === this.conversationToken && !this.pageUnloaded) this.finishProcessing();
    }
  },

  sendBackendTriage(text, forceSummary = false) {
    return this.runBackendRequest(text, () => hfa.sendTriage({
        sessionId: this.sessionId,
        text,
        forceSummary
      }),
        (data) => {
          if (this.showReviewedResponse(data)) return;
      if (this.showBackendProjectData(data)) return;
            this.projectQueryActive = false;
          // 小结后的统一入口也能返回目录账单，和查价入口共用展示逻辑。
          if (data.phase === "plan") {
            this.showBackendPrice(data);
            return;
          }
          if (data.phase === "ask") {
            this.appendMessage("assistant", data.reply || "请继续补充症状信息。");
            return;
          }

          if (data.phase === "summary" && data.view) {
            this.projectQueryActive = false;
            this.lastTriageResult = data.view;
            wx.setStorageSync("diagnosisResult", data.view);

            const displayResult = localization.translateObject(data.view, this.language);
            this.setData({
              triageTitle: displayResult.title || "请查看就医建议",
              department: displayResult.department || this.data.ui.departmentUnknown,
              visitWindow: displayResult.visitWindow || "请结合线下评估"
            });
            // 结论没变就不重复挂一张一样的卡（后端已经会拦，这里是双保险）。
            const fingerprint = [
              displayResult.department || "",
              displayResult.visitWindow || "",
              displayResult.title || "",
              JSON.stringify(displayResult.summary || [])
            ].join("|");
            if (fingerprint && fingerprint === this.lastSummaryFingerprint) {
              this.appendMessage("assistant", "小结没有变化，还是刚才那份。");
              return;
            }
            this.lastSummaryFingerprint = fingerprint;
            // 一条气泡，不再同一句话讲两遍。
            // 后端重出小结时会在 reply 开头写一句「按你说的…改成了…」，
            // 那句必须显示——让患者看得见自己的话被采纳了。
            const note = String(data.reply || "").split("\n\n")[0].trim();
            const text = note.startsWith("按你说的")
              ? note
              : (Array.isArray(data.view.riskFlags) && data.view.riskFlags.length
                ? "初诊小结已生成，检测到需要优先处理的风险信号。"
              : "已整理好就医建议，请查看。");
            this.appendMessage("assistant", text, [], { result: true });
            return;
          }

          this.appendMessage("assistant", data.reply || "已经整理好了，请查看。");
        });
  },

  sendBackendPrice(text) {
    // 有目录候选时保留后端的会话解析；强制规划会跳过「第一个 / 全部」的选择规则。
    const hasPriceCandidates = !!(this.conversationContext &&
      Array.isArray(this.conversationContext.candidates) &&
      this.conversationContext.candidates.length);
    return this.runBackendRequest(text, () => hfa.requestPrice({
        sessionId: this.sessionId,
        text,
        payCondition: "自费",
        forcePlan: !hasPriceCandidates
      }),
        (data) => this.showBackendPrice(data), "正在估算费用…");
  },

  showBackendPrice(data) {
          if (this.showReviewedResponse(data)) return;
      if (this.showBackendProjectData(data)) return;
          this.projectQueryActive = false;
          if (data.phase !== "plan" || !data.view) {
            this.appendMessage("assistant", data.reply || "还需要补充就诊项目。");
            return;
          }
          const breakdown = Array.isArray(data.view.breakdown) ? data.view.breakdown : [];
          if (!breakdown.length || data.view.unmatchedCount === breakdown.length) {
            wx.removeStorageSync("priceEstimate");
            this.appendMessage("assistant", breakdown.length
              ? "这几项收费目录里都没查到价格，可以说得更具体一些，我再查一遍。"
              : "暂时没有查到可用的费用项目，请补充具体项目名称。");
            return;
          }
          wx.setStorageSync("priceEstimate", data.view);

          // 2026-11-08 用户反馈「不需要展示匹配精确程度」：原来这里会追一句
          // 「，另有 N 项未匹配价格」——那是把系统跟收费目录的比对数报给患者，
          // 患者既看不懂也不需要知道；缺的那几项在上一条回复里已经说清了。
          this.appendMessage(
            "assistant",
              data.conversation && data.reply ? data.reply : `已整理 ${breakdown.length} 项费用。`, [
            { label: "查看费用明细", action: "open_pricing" }
          ]);
  },

  sendBackendProjectData(text) {
    return this.runBackendRequest(text, () => hfa.queryProjectData({
      sessionId: this.sessionId,
      text
    }), (data) => {
      if (this.showReviewedResponse(data)) return;
      if (this.showBackendProjectData(data)) return;
        this.projectQueryActive = false;
      // 统一入口可以因当前危险症状返回分诊；保留小结，不把它当作资料卡。
      if (data.phase === "summary" && data.view) {
        this.projectQueryActive = false;
        this.lastTriageResult = data.view;
        wx.setStorageSync("diagnosisResult", data.view);
        const result = localization.translateObject(data.view, this.language);
        this.setData({
          triageTitle: result.title,
          department: result.department,
          visitWindow: result.visitWindow
        });
        this.appendMessage("assistant", data.reply || "请优先查看就医建议。", [], { result: true });
        return;
      }
      if (data.phase === "plan") {
        this.showBackendPrice(data);
        return;
      }
      this.appendMessage("assistant", data.reply || "请补充科室、病种或医院名称，我再查对应资料。");
    }, "正在核对就医资料与来源…");
  },

  showReviewedResponse(data) {
    if (data.presentation !== "reviewed_reply") return false;
    this.projectQueryActive = false;
    let extra = {};
    let options = [];
    if (data.phase === "summary" && data.view) {
      this.lastTriageResult = data.view;
      wx.setStorageSync("diagnosisResult", data.view);

      const result = localization.translateObject(data.view, this.language);
      this.setData({
        triageTitle: result.title,
        department: result.department,
        visitWindow: result.visitWindow
      });
      extra = { result: true };
    }
    if (data.view && data.view.source === "api" && data.view.kind === "catalog" &&
        data.semantic_review && data.semantic_review.approved === true && data.view.items.length) {
      const catalog = data.view;
      wx.setStorageSync("priceEstimate", catalog);
      extra = { ...extra, priceEstimate: catalog };
      options = [{ label: "查看价格目录", action: "open_pricing" }];
    } else if (data.phase === "plan" && data.view && data.view.source === "api" &&
        data.semantic_review && data.semantic_review.approved === true &&
        data.view.coveredCount > 0 && data.view.breakdown.length) {
      const { raw, ...estimate } = data.view;
      wx.setStorageSync("priceEstimate", estimate);

      extra = { ...extra, priceEstimate: estimate };
      options = [{ label: "查看费用明细", action: "open_pricing" }];
    }
    // 每条入口保留当时的目录或账单，不用之后的报价覆盖旧消息。
    this.appendMessage("assistant", String(data.reply || ""), options, extra);
    return true;
  },

  showBackendProjectData(data) {
    if (!data.projectView) return false;
    this.projectQueryActive = true;
      this.appendMessage("assistant", data.projectView.intro || "", [], {
        project: data.projectView, sourcesExpanded: Boolean(data.projectView.sourcesRequested)
      });
    return true;
  },

    onMoreProjectItems(event) {
      const data = event.currentTarget.dataset;
      const message = this.sourceMessages.find((item) => item.id === Number(data.id));
      const section = message && message.project.sections.find((item) => item.id === data.section);
      if (!section) return;
      section.visibleCount = Math.min(section.totalCount, section.visibleCount + 3);
      section.hiddenCount = section.totalCount - section.visibleCount;
      this.syncMessages();
    },

    onCollapseProjectItems(event) {
      const data = event.currentTarget.dataset;
      const message = this.sourceMessages.find((item) => item.id === Number(data.id));
      const section = message && message.project.sections.find((item) => item.id === data.section);
      if (!section) return;
      section.visibleCount = Math.min(3, section.totalCount);
      section.hiddenCount = section.totalCount - section.visibleCount;
      this.syncMessages();
    },

    onToggleProjectDetail(event) {
      const data = event.currentTarget.dataset;
      const message = this.sourceMessages.find((item) => item.id === Number(data.id));
      const section = message && message.project.sections.find((item) => item.id === data.section);
      const entry = section && section.items.find((item) => item.key === data.key);
      if (!entry) return;
      entry.detailsExpanded = !entry.detailsExpanded;
      this.syncMessages();
    },

  onToggleProjectSources(event) {
    const id = Number(event.currentTarget.dataset.id);
    const message = this.sourceMessages.find((item) => item.id === id);
    if (!message || !message.project) return;
    message.sourcesExpanded = !message.sourcesExpanded;
    this.syncMessages();
  },

  onCopyProjectSource(event) {
    const url = String(event.currentTarget.dataset.url || "");
    if (!/^https?:\/\/[^\s]+$/i.test(url)) return;
    wx.setClipboardData({ data: url });
  },

  onHide() {
    this.cancelCurrentRecording();
  },

  onUnload() {
    this.pageUnloaded = true;
    this.conversationToken += 1;
    this.processing = false;
    this.clearWaitTimers();
    this.clearVoiceTimers();
    if (this.recorderActive && this.recorderManager) {
      this.voiceCanceled = true;
      this.recorderManager.stop();
    }
  }
});
