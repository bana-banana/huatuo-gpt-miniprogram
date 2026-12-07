const mockService = require("../../services/mock-service");
const localization = require("../../services/localization-service");
const currencyService = require("../../services/currency-service");
const hfa = require("../../utils/hfa-api");
const hfaService = require("../../services/hfa-service");
const runtime = require("../../config/runtime");

// 后端 0 秒档的《本院怎么收费》取不到时的兜底说明。只描述规则、不给金额。
const GUIDE_FALLBACK =
  "费用是按项目一项一项算的：挂号、检查、治疗、药品各自有价，做哪几项就算哪几项。" +
  "想查具体金额，在对话里说清项目就行，我按收费目录列出来。";

Page({
  data: {
    statusBarHeight: 20,
    language: "zh-Hans",
    ui: localization.getUI("pricing", "zh-Hans"),
    // estimate＝有账单，可以算金额；guide＝没有账单，只说明怎么收费、不给金额。
    mode: "estimate",
    guideText: "",
    // 说明态里唯一会出现的金额：本院目录里挂号与诊查费那几条单价。
    // 它们逐条来自目录（接口里带项目编码，但**只用于列表 key，不上屏显示**），
    // 不是估算、不是区间、也不是"示例价"。
    visitFee: { count: 0, note: "", items: [] },
    // loading｜ok｜empty｜unavailable
    visitFeeState: "loading",
    visitType: "general",
    visitTypes: [
      { label: "普通门诊", value: "general" },
      { label: "专科门诊", value: "specialist" },
      { label: "急诊", value: "emergency" }
    ],
    currency: "CNY",
    isCny: true,
    isHkd: false,
    currencySymbol: "¥",
    rateNote: "",
    estimateCaption: "人民币 · 虚构金额，不用于就医预算",
    pricingSource: "mock",
    pricing: mockService.getPricing("general")
  },

  onLoad() {
    const app = getApp();
    this.language = localization.getSavedLanguage();
    // 先用本地兜底汇率把页面画出来（断网、后端没开都能看），
    // 再向后端要一次真实汇率，拿到了刷新一遍；拿不到就继续用兜底值并在页面上标注。
    this.fx = this.localFx();
    const savedCurrency = currencyService.normalizeCurrency(
      wx.getStorageSync("currencyMode")
    );
    this.setData({
      statusBarHeight: app.globalData.statusBarHeight,
      language: this.language,
      currency: savedCurrency
    });
    this.refresh({ currency: savedCurrency });
    // 说明态也要汇率：挂号与诊查费是真实单价，港币切换在那一屏同样可用。
    this.loadFx();
    if (this.isGuideMode()) {
      this.loadGuide();
      this.loadVisitFee();
    }
  },

  onShow() {
    const savedLanguage = localization.getSavedLanguage();
    const savedCurrency = currencyService.normalizeCurrency(
      wx.getStorageSync("currencyMode")
    );
    if (savedLanguage !== this.language) {
      this.language = savedLanguage;
    }
    this.refresh({ currency: savedCurrency });
  },

  localFx() {
    return currencyService.normalizeFx(
      Object.assign({ state: "fallback" }, runtime.fx || {})
    );
  },

  // 汇率由后端统一给，前端不写死。失败不弹错误、不阻塞页面——用的是兜底值，
  // 只是说明文字会变成「本地兜底值，非实时」。
  loadFx() {
    if (runtime.mode !== "api") return;
    hfa.getFx().then(
      (data) => {
        this.fx = currencyService.normalizeFx(data);
        this.refresh({ currency: this.data.currency });
      },
      (error) => {
        this.fxError = (error && error.message) || "汇率获取失败";
      }
    );
  },

  // 有没有一份来自本院收费目录的账单？没有就进说明态。
  // 早先这里没有账单时会回落到 mock 里的 420~760 元——那是替医院编的价，
  // 患者一进页面就看见一个既不是本院、也不是任何目录的金额。
  isGuideMode() {
    if (runtime.mode !== "api") return false;
    const savedPrice = wx.getStorageSync("priceEstimate");
    return !(savedPrice && savedPrice.source === "api");
  },

  // 《本院怎么收费》整段由服务端给（0 秒档），拿不到才用本地兜底，绝不留白。
  loadGuide() {
    this.guideText = "";
    const apply = (text) => {
      this.guideText = text;
      this.refresh({ currency: this.data.currency });
    };
    hfaService.requestPricingGuide().then(
      (guide) => {
        if (this.guideUnloaded) return;
        apply(guide && guide.text ? guide.text : GUIDE_FALLBACK);
      },
      () => {
        if (this.guideUnloaded) return;
        apply(GUIDE_FALLBACK);
      }
    );
  },

  // 挂号与诊查费的单价档位（后端 /api/visit-fee，纯查表、0 秒、不调模型）。
  // 取不到就如实说取不到，不用任何本地数字顶上——这是医疗场景，编出来的金额比空着危险。
  loadVisitFee() {
    this.visitFeeState = "loading";
    const done = (state, data) => {
      if (this.guideUnloaded) return;
      this.visitFeeState = state;
      if (data) this.visitFee = data;
      this.refresh({ currency: this.data.currency });
    };
    hfaService.requestVisitFee().then(
      (data) => done(data && data.count > 0 ? "ok" : "empty", data),
      () => done("unavailable")
    );
  },

  refresh(options = {}) {
    const ui = localization.getUI("pricing", this.language);
    const savedCatalog = wx.getStorageSync("priceEstimate");
    const catalogMode = runtime.mode === "api" && savedCatalog && savedCatalog.source === "api" && savedCatalog.kind === "catalog";
    if (catalogMode || this.isGuideMode()) {
      const fee = catalogMode ? savedCatalog : this.visitFee || { count: 0, note: "", items: [] };
      // 说明态没有「这次看病大概多少钱」，但挂号与诊查费是真实的目录单价，
      // 港币切换在这里同样有意义，所以照样折算、照样给汇率说明。
      const currency = currencyService.normalizeCurrency(
        options.currency || this.data.currency
      );
      const fx = this.fx || this.localFx();
      const rate = currencyService.normalizeRate(fx.cnyToHkd);
      const symbol = currencyService.getSymbol(currency);
      this.setData({
        language: this.language,
        ui,
        mode: catalogMode ? "catalog" : "guide",
        // 服务端那段说明是简体；切到繁体时也要跟着转，否则标题是繁体、正文是简体。
        guideText: localization.translate(this.guideText || ui.guideLoadingText, this.language),
        // 档位名称同样来自服务端目录，同样要过一遍繁体；价格按当前币种折算。
        visitFee: localization.translateObject(
          {
            title: fee.title || "",
            count: fee.count || 0,
            note: fee.note || "",
            items: (fee.items || []).map((item) => {
              const low = currencyService.convertAmount(item.price, currency, rate);
              const high = currencyService.convertAmount(
                item.price_high == null ? item.price : item.price_high, currency, rate);
              return { ...item, price: low === high ? currencyService.formatNumber(low)
                : `${currencyService.formatNumber(low)}–${currencyService.formatNumber(high)}` };
            })
          },
          this.language
        ),
        visitFeeState: catalogMode ? "ok" : this.visitFeeState || "loading",
        currency,
        isCny: currency === "CNY",
        isHkd: currency === "HKD",
        currencySymbol: symbol,
        rateNote: localization.translate(
          currencyService.buildRateNote(currency, rate, fx),
          this.language
        ),
        // 说明态连数据里都不留金额，避免以后有人把它当真实价格渲染出来。
        pricing: { low: "", high: "", breakdown: [] }
      });
      return;
    }
    const savedPrice = wx.getStorageSync("priceEstimate");
    const useApiPrice = runtime.mode === "api" && savedPrice && savedPrice.source === "api";
    const visitType = options.visitType || this.data.visitType;
    const currency = currencyService.normalizeCurrency(
      options.currency || this.data.currency
    );
    const fx = this.fx || this.localFx();
    const rate = currencyService.normalizeRate(fx.cnyToHkd);
    const source = useApiPrice ? savedPrice : mockService.getPricing(visitType);
    const symbol = currencyService.getSymbol(currency);
    // 后端账单只有金额、没有现成的百分比；按金额占比推一个，条形图才不会全部满格。
    const totalLow = source.breakdown.reduce(
      (sum, item) => sum + (Number(item.low) || 0),
      0
    ) || 1;
    const converted = localization.translateObject(
      {
        low: currencyService.formatNumber(
          currencyService.convertAmount(source.low, currency, rate)
        ),
        high: currencyService.formatNumber(
          currencyService.convertAmount(source.high, currency, rate)
        ),
        note: source.note,
        omittedItems: source.omittedItems || [],
        alternatives: Boolean(source.alternatives),
        coveredCount: source.coveredCount || source.breakdown.length,
        unmatchedCount: source.unmatchedCount || 0,
        lowConfidence: Boolean(source.lowConfidence),
        breakdown: source.breakdown.map((item) => ({
          ...item,
          percent:
            typeof item.percent === "number"
              ? item.percent
              : Math.max(
                  6,
                  Math.round(((Number(item.low) || 0) / totalLow) * 100)
                ),
          amount:
            `${currencyService.formatAmount(item.low, currency, rate)}` +
            `–${currencyService.formatNumber(
              currencyService.convertAmount(item.high, currency, rate)
            )}`
        }))
      },
      this.language
    );

    this.setData({
      language: this.language,
      ui,
      mode: "estimate",
      visitType,
      visitTypes: [
        { label: ui.general, value: "general" },
        { label: ui.specialist, value: "specialist" },
        { label: ui.emergency, value: "emergency" }
      ],
      currency,
      isCny: currency === "CNY",
      isHkd: currency === "HKD",
      currencySymbol: symbol,
      rateNote: localization.translate(
        currencyService.buildRateNote(currency, rate, fx),
        this.language
      ),
      pricingSource: useApiPrice ? "api" : "mock",
      estimateCaption: useApiPrice
        ? currency === "HKD"
          ? ui.apiCaptionHkd
          : ui.apiCaptionCny
        : currency === "HKD"
          ? ui.estimateCaptionHkd
          : ui.estimateCaptionCny,
      pricing: converted
    });
  },

  selectVisitType(event) {
    const visitType = event.currentTarget.dataset.type;
    this.refresh({ visitType });
  },

  applyCurrency(currency) {
    wx.setStorageSync("currencyMode", currency);
    this.refresh({ currency });
    wx.showToast({
      title: currency === "HKD" ? "已切换港币" : "已切换人民币",
      icon: "none",
      duration: 1200
    });
  },

  switchToCny() {
    this.applyCurrency("CNY");
  },

  switchToHkd() {
    this.applyCurrency("HKD");
  },

  toggleLanguage() {
    this.language = this.language === "zh-Hant" ? "zh-Hans" : "zh-Hant";
    localization.saveLanguage(this.language);
    this.refresh({ currency: this.data.currency });
  },

  goBack() {
    wx.navigateBack();
  },

  returnToChat() {
    const pages = getCurrentPages();
    const delta = Math.min(2, Math.max(1, pages.length - 1));
    wx.navigateBack({ delta });
  },

  onUnload() {
    // 说明文案是异步要来的；页面已经退了就不要再 setData。
    this.guideUnloaded = true;
  }
});
