App({
  globalData: {
    statusBarHeight: 20
  },

  onLaunch() {
    const windowInfo = wx.getWindowInfo ? wx.getWindowInfo() : wx.getSystemInfoSync();
    this.globalData.statusBarHeight = windowInfo.statusBarHeight || 20;
  }
});
