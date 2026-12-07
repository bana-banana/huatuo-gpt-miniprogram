const uiCopy = {
  chat: {
    brand: "深港医助",
    status: "在线",
    reset: "重新开始",
    eyebrow: "跨境就医 · 初诊分流",
    introLine1: "先了解症状，",
    introLine2: "再决定下一步。",
    introCopy: "从哪里不舒服开始，慢慢说就好。",
    starterPricing: "查费用",
    starterPrepare: "就医准备",
    starterCompare: "医院对比",
    starterExperts: "专家擅长",
    starterBooking: "预约等待",
    projectSources: "参考资料",
    projectSourcesHide: "收起资料",
    projectShowMore: "查看更多",
    projectMore: "展开更多",
    projectLess: "收起名单",
    projectDetailShow: "查看详情",
    projectDetailHide: "收起详情",
    projectShowAll: "查看全部",
    projectCollapse: "收起",
    projectDetails: "查看详情",
    projectDetailsHide: "收起详情",
    projectCopySource: "复制链接",
    projectMoreFees: "比较费用",
    projectMoreWait: "比较等待",
    projectMoreBooking: "怎么预约",
    projectMoreSources: "查看来源",
    projectChecked: "资料日期",
    projectPeriod: "适用时间",
    inputPlaceholder: "说说哪里不舒服，或你的就医问题",
    demoPlaceholder: "演示输入（请勿填写真实病情）",
    demoSafety: "离线演示 · 不提供医疗建议",
    modeKeyboard: "键盘输入",
    modeVoice: "语音模式",
    voiceCantonese: "粤语",
    voiceMandarin: "普通话",
    holdToTalk: "按住说话",
    releaseStop: "松开结束",
    voiceListening: "正在聆听",
    voiceRecognizing: "正在识别语音",
    voiceRecognized: "识别完成，请确认后发送",
    voiceDemo: "语音输入暂不可用，请改用键盘输入",
    voiceTooShort: "说话时间太短，请重新录制",
    voiceResultTitle: "识别结果",
    voiceRetry: "重新录制",
    voiceSend: "发送识别结果",
    voicePermissionDenied: "需要麦克风权限才能使用语音模式",
    safety: "AI 建议仅作分诊参考，紧急情况请立即就医",
    departmentUnknown: "暂未确定",
    viewResult: "查看初诊结论"
  },
  diagnosis: {
    overline: "AI 初诊建议",
    title: "症状小结",
    currentAdvice: "当前建议",
    demoResult: "离线示例",
    noResult: "尚未完成初诊",
    realResult: "本次初诊结果",
    riskBannerTitle: "风险提示",
    lowConfidence: "本结果由系统自动整理，可能存在偏差。",
    elapsedPrefix: "本次响应耗时",
    elapsedSuffix: "秒",
    department: "建议科室",
    visitWindow: "预计就诊",
    summaryEyebrow: "已整理信息",
    summaryTitle: "症状摘要",
    items: "项",
    // 摘要空着时必须说清「没整理出来」：原来把风险提示和就诊提示一起塞进这一栏，
    // 于是三轮无关输入也会显示「症状摘要 6 项」，里面一条症状都没有
    // （2026-11-07 用户实测，截图留档 _probe/case-20261107-非医疗输入.md）。
    summaryUncertain: "这一栏暂时空着：还没听出具体的症状描述。请补充哪里不舒服、多久了。",
    actionEyebrow: "就诊前",
    actionTitle: "行动清单",
    warningTitle: "需要立即处理的情况",
    warningCopy: "胸痛、呼吸困难、意识异常、持续抽搐或大量出血，请直接拨打急救电话或前往急诊。",
    addSymptoms: "补充症状",
    viewPricing: "查看费用预估"
  },
  pricing: {
    institution: "深港跨境医疗",
    title: "费用预估",
    demoEstimate: "虚构金额 · 仅演示",
    estimateLabel: "示例费用区间",
    apiEstimateLabel: "已查项目参考费用",
    alternativesNote: "以下项目为备选，按实际采用项目计费，不能相加。",
    estimateCaptionCny: "人民币 · 虚构金额，不用于就医预算",
    estimateCaptionHkd: "港币 · 虚构金额的展示换算",
    rateNote: "港币金额按参考汇率折算，不用于结算",
    currencyCny: "人民币 ¥",
    currencyHkd: "港币 HK$",
    adjustEyebrow: "调整条件",
    visitTypeTitle: "就诊类型",
    breakdownEyebrow: "费用构成",
    breakdownTitle: "钱会花在哪里",
    demoData: "虚构项目",
    demoPolicy: "本页金额均为虚构示例，不代表任何医院、项目或实际收费。",
    policyTitle: "结算前请确认",
    policyText: "费用区间用于行前预算。医保适用范围、医院收费与汇率以就诊当日实际结算为准。",
    saveReturn: "保存并返回咨询",
    apiCaptionCny: "人民币 · 按收费目录估算，实际以结算为准",
    apiCaptionHkd: "港币 · 按参考汇率折算，实际以结算为准",
    backendEstimate: "按收费目录估算",
    dataFromCatalog: "收费目录",
    // 没有账单时的说明态文案。费用页原来在这种情况下一律显示「示例价」（mock 里的
    // ¥420~760），那是替医院编的价钱；现在改成如实说明「按项目计价」，并把后端
    // 0 秒能给出的《本院怎么收费》整段搬上来。
    guideEyebrow: "费用说明",
    guideTitle: "这次还没有具体金额",
    guideLead: "费用是按项目一项一项算的：做哪些项目，就有对应的钱。",
    guideDetailTitle: "费用是怎么算的",
    guideLoadingText: "正在整理收费说明",
    guideBack: "回到对话问一句",
    // 没有账单，但可以先告诉患者"进门肯定要交的那几笔"：挂号与诊查费。
    // 这几条逐条来自本院收费目录（含项目编码），不是估算、不是平均、不是示例。
    guideVisitEyebrow: "先交这几笔",
    guideVisitTitle: "挂号与诊查费",
    guideVisitLoading: "正在读取挂号与诊查费的目录价",
    guideVisitUnavailable: "暂时读不到挂号与诊查费的价格，稍后再看",
    // 2026-11-08 用户反馈「不需要展示匹配精确程度」：原来费用页顶部有一行
    // 「已匹配 N 项 / 未匹配 M 项」——那是系统与收费目录的比对结果，属于内部数据质量指标，
    // 患者看不懂也不需要知道。这一行已整段删除，对应的四条文案也一并删掉，
    // 免得以后有人重新接回去（check-ui-copy 会盯着这类内部用语）。
    lowConfidence: "部分项目由系统补全，结果可能存在偏差。",
    general: "普通门诊",
    specialist: "专科门诊",
    emergency: "急诊"
  }
};

const traditionalCharacterPairs =
  "医醫疗療诊診费費价價预預测測结結单單议議状狀续續发發热熱无無础礎险險号號门門这這么麼为為间間会會说說问問请請临臨时時处處药藥检檢专專项項钱錢体體线線题題录錄带帶过過记記变變随隨择擇优優选選证證历歷别別见見听聽让讓转轉换換汇匯语語简簡务務员員级級类類给給还還后後应應该該资資际際计計划劃稳穩评評适適况況风風断斷觉覺识識护護称稱统統帮幫挂掛剂劑长長紧緊对對话話进進来來开開关關现現实實准準备備运運维維异異拨撥电電亲親属屬携攜温溫响響数數据據显顯币幣额額调調条條构構范範围圍区區当當并並确確认認规規补補咨諮询詢与與动動压壓难難经經将將继繼于於个個粤粵盘盤键鍵麦麥参參头頭岁歲龄齡脑腦离離暂暫没沒师師网網论論几幾笔筆总總验驗产產仅僅从從详詳"
    .match(/.{2}/g)
    .reduce((map, pair) => {
      map[pair[0]] = pair[1];
      return map;
    }, {});

const traditionalPhrases = [
  ["哪里", "哪裡"],
  ["里面", "裡面"],
  ["简体", "簡體"],
  ["繁体", "繁體"],
  ["人民币", "人民幣"],
  ["港币", "港幣"],
  ["基础", "基礎"],
  ["信息", "資訊"],
  ["处方", "處方"],
  ["复制链接", "複製鏈接"],
  ["比较", "比較"],
  ["预约", "預約"],
  ["输入", "輸入"],
  ["决定", "決定"],
  // 「里」只在"这里面"这类含义下才变「裡」，公里之类的不能动，所以按词处理，不放进字表。
  ["这里", "這裡"]
];

function toTraditional(text) {
  return traditionalPhrases
    .reduce((value, [simplified, traditional]) => value.split(simplified).join(traditional), text)
    .replace(/[\u4e00-\u9fff]/g, (character) => traditionalCharacterPairs[character] || character);
}

function translate(text, language) {
  if (typeof text !== "string" || language !== "zh-Hant") return text;
  return toTraditional(text);
}

function translateObject(value, language) {
  if (typeof value === "string") return translate(value, language);
  if (Array.isArray(value)) return value.map((item) => translateObject(item, language));
  if (!value || typeof value !== "object") return value;

  return Object.fromEntries(
    Object.entries(value).map(([key, item]) => [key, translateObject(item, language)])
  );
}

function getUI(page, language) {
  return translateObject(uiCopy[page], language);
}

function getSavedLanguage() {
  return wx.getStorageSync("languageMode") || "zh-Hans";
}

function saveLanguage(language) {
  wx.setStorageSync("languageMode", language);
}

module.exports = {
  getSavedLanguage,
  getUI,
  saveLanguage,
  translate,
  translateObject
};
