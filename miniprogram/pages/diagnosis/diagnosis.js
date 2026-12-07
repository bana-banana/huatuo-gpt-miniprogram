const mockService = require("../../services/mock-service");
const localization = require("../../services/localization-service");

const runtime = require("../../config/runtime");

Page({
  data: {
    statusBarHeight: 20,
    demoMode: runtime.mode !== "api",
    language: "zh-Hans",
    ui: localization.getUI("diagnosis", "zh-Hans"),
    result: mockService.getDefaultTriage(runtime.mode !== "api")
  },

  onLoad() {
    const app = getApp();
    this.language = localization.getSavedLanguage();
    this.setData({
      statusBarHeight: app.globalData.statusBarHeight,
      language: this.language
    });
    this.refresh();
  },

  onShow() {
    const savedLanguage = localization.getSavedLanguage();
    if (savedLanguage !== this.language) {
      this.language = savedLanguage;
    }
    this.refresh();
  },

  refresh() {
    const saved = wx.getStorageSync("diagnosisResult");
    const source = (!this.data.demoMode && saved) || mockService.getDefaultTriage(this.data.demoMode);
    const decorated = {
      ...source,
      riskFlags: Array.isArray(source.riskFlags) ? source.riskFlags : [],
      lowConfidence: Boolean(source.lowConfidence),
      elapsedSec: Number(source.elapsedSec || 0),
      actions: source.actions.map((text, index) => ({
        index: String(index + 1).padStart(2, "0"),
        text
      }))
    };
    this.setData({
      language: this.language,
      ui: localization.getUI("diagnosis", this.language),
      result: localization.translateObject(decorated, this.language)
    });
  },

  toggleLanguage() {
    this.language = this.language === "zh-Hant" ? "zh-Hans" : "zh-Hant";
    localization.saveLanguage(this.language);
    this.refresh();
  },

  goBack() {
    wx.navigateBack();
  }
});
