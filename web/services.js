(function initWebServices(root, factory) {
  const services = factory();
  if (typeof module !== "undefined" && module.exports) {
    module.exports = services;
  }
  root.WebServices = services;
})(typeof window !== "undefined" ? window : globalThis, function createWebServices() {
  "use strict";

  const DEFAULT_EXCHANGE_RATE = 1.08;
  const DEFAULT_PATHS = {
    health: "/api/health",
    triage: "/api/triage/chat",
    price: "/api/price",
    voice: "/api/voice/transcribe",
    travelRoutes: "/api/travel/routes",
    feeTable: "/api/fee-table",
    contextBudget: "/api/context-budget"
  };

  const insurancePlans = [
    {
      id: "self",
      name: "自费 / 无医保",
      shortName: "自费",
      rates: { registration: 0, exam: 0, medicine: 0, other: 0 },
      note: "按目录价自付，不应用医保报销。"
    },
    {
      id: "employee",
      name: "深圳职工医保（演示）",
      shortName: "职工医保",
      rates: { registration: 0.5, exam: 0.55, medicine: 0.5, other: 0.45 },
      note: "演示报销比例；实际受医保目录、起付线和年度额度影响。"
    },
    {
      id: "resident",
      name: "深圳居民医保（演示）",
      shortName: "居民医保",
      rates: { registration: 0.4, exam: 0.45, medicine: 0.4, other: 0.35 },
      note: "演示报销比例；实际以参保地和医院结算规则为准。"
    },
    {
      id: "crossborder",
      name: "异地就医备案（演示）",
      shortName: "异地备案",
      rates: { registration: 0.35, exam: 0.4, medicine: 0.35, other: 0.3 },
      note: "演示参数，不代表港澳居民或异地就医的真实报销政策。"
    }
  ];

  const preferentialPolicies = [
    {
      id: "senior",
      name: "长者惠民号（演示）",
      description: "挂号 / 诊查自付部分再减 50%",
      type: "registration-rate",
      value: 0.5
    },
    {
      id: "followup",
      name: "7 日内复诊免挂号（演示）",
      description: "挂号 / 诊查自付部分全免",
      type: "registration-rate",
      value: 1
    },
    {
      id: "assistance",
      name: "跨境公益援助（演示）",
      description: "经审核后，自付部分再减 10%",
      type: "self-pay-rate",
      value: 0.1
    },
    {
      id: "voucher",
      name: "预约立减券（演示）",
      description: "自付满 ¥300 减 ¥50",
      type: "fixed",
      threshold: 300,
      amount: 50
    }
  ];

  const pricingCatalog = {
    general: {
      low: 420,
      high: 760,
      note: "普通门诊适合病情稳定、需要基础评估的情况。",
      breakdown: [
        { label: "挂号 / 诊查", low: 60, high: 120, percent: 22 },
        { label: "基础检查", low: 180, high: 320, percent: 42 },
        { label: "药品及其他", low: 180, high: 320, percent: 36 }
      ]
    },
    specialist: {
      low: 580,
      high: 980,
      note: "专科门诊适合已有明确症状方向，或需要进一步专科评估的情况。",
      breakdown: [
        { label: "挂号 / 诊查", low: 120, high: 220, percent: 24 },
        { label: "专项检查", low: 250, high: 430, percent: 44 },
        { label: "药品及其他", low: 210, high: 330, percent: 32 }
      ]
    },
    emergency: {
      low: 760,
      high: 1280,
      note: "急诊适用于突发或可能危及健康的情况，实际收费受处置项目影响较大。",
      breakdown: [
        { label: "急诊诊查", low: 180, high: 280, percent: 20 },
        { label: "紧急检查", low: 360, high: 610, percent: 48 },
        { label: "处置及药品", low: 220, high: 390, percent: 32 }
      ]
    }
  };

  const defaultTriage = {
    level: "soon",
    source: "mock",
    title: "建议今日就医",
    description: "症状信息需要线下评估，建议在今日内前往全科或内科。",
    department: "全科 / 内科",
    visitWindow: "今日 4 小时内",
    summary: ["头痛、发热", "持续 1-3 天", "未发现紧急危险信号"],
    actions: [
      "携带港澳身份证件及常用药物清单",
      "记录体温变化和伴随症状",
      "优先选择支持港澳居民就诊的三甲医院"
    ],
    riskFlags: [],
    lowConfidence: false,
    elapsedSec: 0
  };

  const hospitals = [
    {
      id: "hku-szh",
      name: "香港大学深圳医院",
      shortName: "港大深圳医院",
      district: "深圳福田",
      latitude: 22.532,
      longitude: 114.017,
      stationName: "福田站",
      stationLatitude: 22.541,
      stationLongitude: 114.055,
      borderName: "福田口岸",
      borderLatitude: 22.519,
      borderLongitude: 114.067,
      hsrFareHkd: 68
    },
    {
      id: "pku-szh",
      name: "北京大学深圳医院",
      shortName: "北大深圳医院",
      district: "深圳福田",
      latitude: 22.557,
      longitude: 114.058,
      stationName: "福田站",
      stationLatitude: 22.541,
      stationLongitude: 114.055,
      borderName: "福田口岸",
      borderLatitude: 22.519,
      borderLongitude: 114.067,
      hsrFareHkd: 68
    },
    {
      id: "sz-second",
      name: "深圳市第二人民医院",
      shortName: "市二医院",
      district: "深圳福田",
      latitude: 22.56,
      longitude: 114.099,
      stationName: "深圳北站",
      stationLatitude: 22.61,
      stationLongitude: 114.029,
      borderName: "福田口岸",
      borderLatitude: 22.519,
      borderLongitude: 114.067,
      hsrFareHkd: 75
    },
    {
      id: "sz-people",
      name: "深圳市人民医院",
      shortName: "深圳市人民医院",
      district: "深圳罗湖",
      latitude: 22.558,
      longitude: 114.118,
      stationName: "深圳北站",
      stationLatitude: 22.61,
      stationLongitude: 114.029,
      borderName: "罗湖口岸",
      borderLatitude: 22.532,
      borderLongitude: 114.114,
      hsrFareHkd: 75
    }
  ];

  const uiCopy = {
    nav: {
      label: "主要功能",
      chat: "智能问诊",
      records: "问诊记录",
      footer: "AI 建议仅作分诊参考",
      modeDemo: "离线演示模式",
      modeApi: "真实接口模式"
    },
    app: {
      connecting: "正在连接后端",
      backendReady: "后端已连接",
      backendDegraded: "网关已连接，模型待就绪",
      backendDown: "后端暂未连接",
      mockStatus: "离线演示模式",
      skip: "跳到主要内容",
      noscript: "请启用 JavaScript 后使用深港医助网页版。"
    },
    chat: {
      brand: "深港医助",
      status: "深港跨境就医助手在线",
      routeFrom: "香港",
      routeTo: "深圳",
      reset: "重新开始",
      records: "问诊记录",
      eyebrow: "跨境就医 · 初诊分流",
      introLine1: "先了解症状，",
      introLine2: "再决定下一步。",
      introCopy: "从香港出发到深圳就诊，我会帮你整理症状、准备材料并估算人民币与港币费用。",
      starterHeadache: "头痛、发热",
      starterChest: "胸闷、心悸",
      starterRecords: "问诊记录",
      inputPlaceholder: "描述你的症状或就医需求",
      inputLabel: "输入消息",
      send: "发送",
      add: "添加附件（演示）",
      modeKeyboard: "键盘输入",
      modeVoice: "语音模式",
      voiceCantonese: "粤语",
      voiceMandarin: "普通话",
      holdToTalk: "点击开始录音",
      releaseStop: "点击结束录音",
      voiceListening: "正在聆听",
      voiceRecognizing: "正在识别语音",
      voiceRecognized: "识别完成，请确认后发送",
      voiceDemo: "演示转写已完成，真实模式将上传音频给后端识别",
      voiceTooShort: "说话时间太短，请重新录制",
      voiceResultTitle: "识别结果",
      voiceRetry: "重新录制",
      voiceSend: "发送识别结果",
      voicePermissionDenied: "需要麦克风权限才能使用语音模式",
      voiceUnsupported: "当前浏览器不支持麦克风录音，请改用键盘输入",
      voiceNoFile: "没有取得录音文件，请重试",
      voiceNoSpeech: "没有识别到清晰的语音，请重试",
      voiceFailed: "语音识别失败，请重试",
      safety: "AI 建议仅作分诊参考，紧急情况请立即就医",
      viewResult: "查看初诊结论",
      viewPrice: "查看费用明细",
      openPrice: "打开费用预估",
      typing: "正在输入",
      waitInitial: "正在整理病情…",
      waitSecond: "正在核对本地就诊信息…",
      waitLong: "还在整理，请稍候",
      waitSummary: "模型正在完成小结，请不要重复提交",
      priceWait: "正在估算费用…",
      backendContinue: "收到。当前演示版会先按既有问诊流程生成结果，正式接入后将由后端返回针对性回复。"
    },
    records: {
      overline: "个人就医存档",
      title: "问诊记录",
      back: "返回智能问诊",
      searchPlaceholder: "搜索症状、科室、医院或日期",
      countSuffix: "条记录",
      emptyTitle: "还没有问诊记录",
      emptyCopy: "完成一次智能问诊后，初诊结果、费用测算和就医助手进度会自动归档在这里。",
      searchEmptyTitle: "没有匹配的记录",
      searchEmptyCopy: "换一个关键词试试，或开始新的智能问诊。",
      startConsultation: "开始智能问诊",
      updatedPrefix: "最近更新",
      openRecord: "查看问诊结果",
      continueJourney: "继续就医助手",
      diagnosed: "已初诊",
      priced: "已测算费用",
      journeyReady: "已选医院路线",
      journeyActive: "就医进行中",
      journeyDone: "流程已完成",
      archiveNote: "问诊、费用和就医进度只保存在当前浏览器。",
      noDetail: "尚无科室信息"
    },
    record: {
      overline: "某次问诊存档",
      tabsLabel: "问诊记录内容",
      diagnosisTab: "初诊结果",
      pricingTab: "费用预估",
      preparationTab: "准备清单",
      journeyTab: "就医助手",
      backToRecords: "返回问诊记录",
      updatedPrefix: "更新于",
      consultationSnapshot: "本次问诊对话",
      consultationAnswers: "问诊信息",
      showConversation: "查看对话摘要",
      hideConversation: "收起对话摘要",
      restart: "重新问诊",
      nextPricing: "下一步：费用预估",
      backDiagnosis: "返回初诊结果",
      nextPreparation: "下一步：准备清单",
      backPricing: "返回费用预估",
      nextJourney: "下一步：选择医院与路线",
      backPreparation: "返回准备清单",
      deleteRecord: "删除记录",
      savedNote: "本次问诊、费用测算和就医进度已自动归档。",
      noRecordTitle: "找不到这条问诊记录",
      noRecordCopy: "记录可能已被删除，请返回问诊记录列表。"
    },
    diagnosis: {
      overline: "AI 初诊建议",
      title: "症状小结",
      currentAdvice: "当前建议",
      demoResult: "演示结果",
      realResult: "真实后端结果",
      riskBannerTitle: "风险提示",
      lowConfidence: "本结果由系统自动整理，可能存在偏差。",
      elapsedPrefix: "本次响应耗时",
      elapsedSuffix: "秒",
      department: "建议科室",
      visitWindow: "预计就诊",
      summaryEyebrow: "已整理信息",
      summaryTitle: "症状摘要",
      items: "项",
      actionEyebrow: "去深圳前",
      actionTitle: "行动清单",
      warningTitle: "需要立即处理的情况",
      warningCopy: "胸痛、呼吸困难、意识异常、持续抽搐或大量出血，请直接拨打急救电话或前往急诊。",
      addSymptoms: "补充症状",
      viewPricing: "查看费用预估",
      back: "返回对话"
    },
    pricing: {
      institution: "深圳三甲医院",
      title: "费用预估",
      demoEstimate: "演示估算",
      backendEstimate: "后端估算",
      estimateLabel: "预计个人自付费用",
      estimateCaptionCny: "人民币 · 含挂号、检查及常规用药",
      estimateCaptionHkd: "港币 · 按演示汇率换算，实际以结算为准",
      apiCaptionCny: "人民币 · 后端费用清单，实际以医院结算为准",
      apiCaptionHkd: "港币 · 按演示汇率换算，实际以结算为准",
      policyCaption: "已叠加所选医保与优惠政策（演示测算）",
      rateNote: "演示汇率：1 CNY ≈ 1.08 HKD，不用于结算",
      currencyCny: "人民币 ¥",
      currencyHkd: "港币 HK$",
      adjustEyebrow: "调整条件",
      visitTypeTitle: "就诊类型",
      general: "普通门诊",
      specialist: "专科门诊",
      emergency: "急诊",
      breakdownEyebrow: "费用构成",
      breakdownTitle: "钱会花在哪里",
      demoData: "演示数据",
      apiData: "后端清单",
      coveredPrefix: "已匹配",
      coveredSuffix: "项",
      unmatchedPrefix: "未匹配",
      unmatchedSuffix: "项",
      lowConfidence: "部分项目由系统补全，结果可能存在偏差。",
      policyTitle: "结算前请确认",
      policyText: "费用区间用于行前预算。医保适用范围、医院收费与汇率以就诊当日实际结算为准。",
      saveReturn: "保存并返回咨询",
      back: "返回初诊结果",
      selectedHospitalPrefix: "当前医院",
      hospitalPriceNote: "当前费用目录为课程示例，尚未按所选医院分别校准。",
      apiHint: "在咨询中描述具体就诊项目后，可生成后端费用清单。",
      goChat: "去咨询",
      noBreakdown: "后端未返回可展示的费用明细。",
      insuranceEyebrow: "医保测算",
      insuranceTitle: "医保类型（演示）",
      policiesEyebrow: "减免条件",
      policiesTitle: "优惠政策（可多选）",
      summaryEyebrow: "费用汇总",
      summaryTitle: "测算摘要",
      catalogPrice: "目录价",
      insuranceSupport: "医保预计承担",
      policyDiscount: "优惠减免",
      selfPay: "预计个人自付",
      insuranceNotePrefix: "医保说明",
      demoPolicyNote: "医保报销与优惠均为演示参数，实际以医院结算、医保目录和资格审核为准。",
      projectTitle: "后端费用项目",
      projectPlaceholder: "输入就诊项目，如补牙、血常规检查",
      projectButton: "生成后端清单",
      projectHint: "将调用现有 /api/price 接口；后端目录价再叠加本地演示医保与优惠。",
      projectExamples: "快速填入：补牙、血常规检查",
      breakdownSelfPay: "预计自付",
      breakdownCatalog: "目录价",
      backendPolicyNote: "当前目录价来自后端费用清单；医保和优惠为网页端演示测算。",
      itemUnit: "项"
    },
    journey: {
      overline: "就医助手",
      title: "跟随式就医助手",
      setupEyebrow: "行前设置",
      setupTitle: "选择医院与出行方案",
      setupCopy: "选好医院和出行方式后，助手会按时间线陪你完成出门清单、路程规划和医院就诊流程。",
      chooseHospitalTitle: "1. 选择医院",
      routeTitle: "2. 选择出行方式",
      locationTitle: "当前位置",
      locationIdle: "先获取位置，或使用示例位置生成演示路线",
      locationLoading: "正在获取当前位置",
      locationReady: "已获取当前位置",
      locationDenied: "未获取定位，请使用示例位置继续",
      locationButton: "获取位置",
      locationRefresh: "更新位置",
      demoLocationButton: "使用示例位置",
      routeLoading: "正在规划最近路线",
      routeReady: "路线已生成",
      routeDemo: "当前为演示路线，不是实时地图导航",
      routeUnavailable: "路线服务暂不可用，请稍后重试",
      distancePending: "待规划",
      durationSuffix: "分钟",
      hospitalSelect: "选择",
      hospitalSelected: "已选择",
      hsrMode: "高铁",
      borderMode: "口岸巴士",
      transportCostTitle: "预计单程交通",
      transportCostPerPerson: "每人",
      transportCostNote: "票价与接驳费为估算，不含餐饮、购物和临时改签。",
      hsrFareHint: "高铁费用已单独列入明细",
      confirmSetup: "确认医院与出行方案，开始就医助手",
      setupRequired: "请先获取位置或使用示例位置，生成路线后再确认。",
      confirmed: "医院与出行方案已确认",
      changeSetup: "修改医院或路线",
      assistantTitle: "全程跟随助手",
      assistantBound: "已关联本次问诊与费用测算",
      assistantLabel: "当前提示",
      progressLabel: "本次就医进度",
      stepDone: "步已完成",
      nowLabel: "现在要做",
      departureTitle: "出门清单",
      departureSubtitle: "出发前逐项确认，避免到院后补资料",
      departureDone: "出门清单已备齐",
      departurePending: "请先勾选完成出门清单",
      departureNext: "确认已带齐，进入路程规划",
      idItem: "有效出入境证件与香港身份证",
      idHint: "出发前核对有效期",
      appointmentItem: "医院预约凭证、科室和地址",
      appointmentHint: "保存离线截图",
      recordsItem: "香港病历、检查报告、用药与过敏记录",
      recordsHint: "准备纸质或电子副本",
      paymentItem: "人民币支付方式与内地通讯安排",
      paymentHint: "确认支付和网络可用",
      returnItem: "回港时间、陪同人和复诊跟进方式",
      returnHint: "提前安排返程",
      travelTitle: "路程规划",
      travelSubtitle: "按已确认路线前往，并及时记录出发与到院状态",
      travelPending: "尚未出发",
      travelStarted: "已出发，正在前往医院",
      travelArrived: "已到达医院，进入就诊流程",
      startTravel: "标记为已出发",
      arriveHospital: "我已到达医院",
      routeSummary: "已确认路线",
      travelDuration: "预计路程",
      travelCost: "预计交通",
      hospitalTitle: "医院就诊流程",
      hospitalSubtitle: "到院后按步骤完成，助手会定位当前环节",
      hospitalPending: "到达医院后自动解锁",
      hospitalWaitingTip: "到达医院后，助手会从“到院签到 / 建档”开始逐步提示。",
      travelTip: "请按确认路线出发；到院后点击“我已到达医院”，助手会切换到就诊流程。",
      departureTip: "先核对证件、预约凭证和病历资料；全部备齐后再确认出发。",
      allDone: "本次就医流程已全部完成，请保留费用凭证、报告和复诊安排。",
      completeStep: "完成当前步骤",
      completed: "已完成",
      current: "当前步骤",
      upcoming: "待完成",
      backToPricing: "查看费用摘要",
      hospitalSteps: [
        {
          id: "checkin",
          title: "到院签到 / 建档",
          hint: "出示预约凭证和有效证件，确认就诊科室与楼层。"
        },
        {
          id: "registration",
          title: "挂号 / 缴费",
          hint: "核对医保类型和费用，保留缴费凭证。"
        },
        {
          id: "consultation",
          title: "医生问诊",
          hint: "说明症状持续时间、用药、过敏和既往病史。"
        },
        {
          id: "tests",
          title: "检查 / 检验",
          hint: "按指引完成检查；如无检查可直接完成此步。"
        },
        {
          id: "pharmacy",
          title: "取药 / 结算",
          hint: "核对药品、剂量和费用清单。"
        },
        {
          id: "return",
          title: "离院与返港跟进",
          hint: "确认复诊时间、报告领取方式和回港资料。"
        }
      ]
    },
    crossborder: {
      overline: "深港跨境就医",
      title: "就医准备",
      eyebrow: "出发前 · 在深圳 · 返港后",
      heroTitle: "把跨境就医需要准备的事情一次理清",
      heroCopy: "核对证件、预约、病历、支付和回港安排，减少在香港与深圳之间来回补资料。",
      fromLabel: "香港出发",
      toLabel: "深圳就诊",
      returnLabel: "返港跟进",
      progressLabel: "准备进度",
      completed: "已完成",
      checklistTitle: "跨境就医清单",
      checklistNote: "勾选结果只保存在当前设备，用于个人准备记录。",
      idItem: "有效出入境证件与香港身份证",
      idHint: "出发前核对有效期",
      appointmentItem: "医院预约凭证、科室和地址",
      appointmentHint: "保存离线截图",
      recordsItem: "香港病历、检查报告、用药与过敏记录",
      recordsHint: "准备纸质或电子副本",
      paymentItem: "人民币支付方式与内地通讯安排",
      paymentHint: "确认支付和网络可用",
      returnItem: "回港时间、陪同人和复诊跟进方式",
      returnHint: "提前安排返程",
      differencesTitle: "深港就医差异",
      currencyTitle: "费用币种",
      currencyCopy: "深圳医院通常以人民币结算，可同时查看港币预算。",
      languageTitle: "语言与文字",
      languageCopy: "界面支持繁简体，粤语问诊可按医院实际服务确认。",
      recordTitle: "报告格式",
      recordCopy: "提前确认医院是否接受香港病历和检查报告格式。",
      followupTitle: "回港跟进",
      followupCopy: "离院前确认复诊时间、处方和可带回香港的资料。",
      pricingButton: "查看费用",
      hospitalButton: "医院与路线",
      copyButton: "复制准备清单",
      chatButton: "返回咨询",
      copied: "清单已复制",
      copyFailed: "复制失败，请手动选择清单内容",
      disclaimer: "清单仅用于就医准备，具体要求以医院和出入境规定为准。",
      syncTitle: "与就医助手联动",
      syncCopy: "这里勾选的准备进度会同步到“就医助手”的出门清单和本次问诊总进度。",
      nextJourney: "下一步：选择医院与路线",
      backPricing: "返回费用预估",
      back: "返回对话"
    },
    hospitals: {
      overline: "深港跨境就医",
      title: "医院与路程",
      locationTitle: "当前位置",
      locationIdle: "获取位置后计算到医院的最近路线",
      locationLoading: "正在获取当前位置",
      locationReady: "已获取当前位置",
      locationDenied: "未获取定位，医院按演示顺序显示",
      locationButton: "获取位置",
      locationRefresh: "更新位置",
      demoLocationButton: "使用示例位置",
      demoLocationNote: "示例位置：香港西九龙",
      privacyNote: "位置只用于路线规划，不写入费用结果；真实路线由后端地图服务计算。",
      distanceLabel: "最近路线",
      distancePending: "待规划",
      durationSuffix: "分钟",
      routeLoading: "正在规划最近路线",
      routeReady: "已按路线时长排序",
      routeDemo: "当前为演示路线，不是实时地图导航",
      routeUnavailable: "路线服务暂不可用，请稍后重试",
      hospitalSelect: "选择",
      hospitalSelected: "已选择",
      hospitalListTitle: "候选医院",
      hospitalDataNote: "医院坐标为演示数据；接入真实路线接口后，距离与时长以地图服务为准。",
      routeTitle: "出行方式",
      hsrMode: "高铁",
      borderMode: "口岸巴士",
      costTitle: "预计单程交通",
      costPerPerson: "每人",
      costNote: "路线时长来自配置的规划服务或演示模型；票价与接驳费为估算，不含餐饮、购物和临时改签。",
      hsrFareHint: "高铁费用已单独列入下方明细",
      pricingButton: "查看医院费用",
      backToPrep: "返回准备",
      selectedHospitalPrefix: "当前选择",
      hospitalPriceNote: "当前费用目录是课程示例，尚未按所选医院分别校准。",
      back: "返回就医准备"
    }
  };

  const traditionalCharacterPairs =
    "医醫疗療诊診费費价價预預测測结結单單议議状狀续續发發热熱无無础礎险險号號门門这這么麼为為间間会會说說问問请請临臨时時处處药藥检檢专專项項钱錢体體线線题題录錄带帶过過记記变變随隨择擇优優选選证證历歷别別见見听聽让讓转轉换換汇匯语語简簡务務员員级級类類给給还還后後应應该該资資际際计計划劃稳穩评評适適况況风風断斷觉覺识識护護称稱统統帮幫挂掛剂劑长長紧緊对對话話进進来來开開关關现現实實准準备備运運维維异異拨撥电電亲親属屬携攜温溫响響数數据據显顯币幣额額调調条條构構范範围圍区區当當并並确確认認规規补補咨諮询詢与與动動压壓难難经經将將继繼于於个個粤粵盘盤键鍵麦麥阅閱须須与與给給详詳细細输輸录錄线線开開启啟闭閉数數據據图圖标標导導览覽页頁码碼输輸入門门检檢查驗體体验驗复復诊診覆診术術疗療护護师師专專属屬资資料庫庫历歷史記記錄錄"
      .match(/.{2}/g)
      .reduce((map, pair) => {
        map[pair[0]] = pair[1];
        return map;
      }, {});

  Object.assign(traditionalCharacterPairs, {
    头: "頭", 闷: "悶", 龙: "龍", 罗: "羅", 约: "約", 讯: "訊", 报: "報",
    种: "種", 离: "離", 凭: "憑", 览: "覽", 浏: "瀏", 书: "書", 写: "寫",
    读: "讀", 讲: "講", 课: "課", 学: "學", 习: "習", 练: "練", 库: "庫",
    办: "辦", 缴: "繳", 纳: "納", 邮: "郵", 递: "遞", 签: "簽", 导: "導",
    廠: "廠", 厂: "廠", 险: "險", 赔: "賠", 偿: "償", 权: "權", 责: "責",
    义: "義", 协: "協", 审: "審", 总: "總", 银: "銀", 扫: "掃", 码: "碼",
    账: "賬", 户: "戶", 发: "發", 据: "據", 隐: "隱", 联: "聯", 系: "繫",
    车: "車", 铁: "鐵", 机: "機", 场: "場", 乡: "鄉", 团: "團", 队: "隊",
    游: "遊", 术: "術", 随: "隨", 访: "訪", 粤: "粵", 湾: "灣", 台: "臺",
    内: "內", 销: "銷", 点: "點", 声: "聲", 图: "圖", 镜: "鏡", 肠: "腸",
    妇: "婦", 儿: "兒", 肤: "膚", 肿: "腫", 肾: "腎", 脏: "臟", 湿: "濕",
    学: "學", 试: "試", 论: "論", 写: "寫", 讲: "講", 华: "華", 网: "網",
    节: "節", 浏: "瀏", 览: "覽", 约: "約", 记: "記", 录: "錄", 寻: "尋",
    问: "問", 题: "題", 见: "見", 议: "議", 设: "設", 置: "置", 连: "連",
    接: "接", 断: "斷", 开: "開", 关: "關", 启: "啟", 动: "動", 态: "態",
    状: "狀", 态: "態", 选: "選", 择: "擇", 项: "項", 目: "目", 详: "詳",
    细: "細", 帮: "幫", 助: "助", 热: "熱", 线: "線", 达: "達", 乡: "鄉",
    证: "證", 件: "件", 注: "注", 册: "冊", 团: "團", 队: "隊", 游: "遊",
    师: "師", 护: "護", 士: "士", 剂: "劑", 过: "過", 历: "歷", 既: "既",
    现: "現", 术: "術", 复: "復", 随: "隨", 访: "訪", 语: "語", 简: "簡",
    体: "體", 话: "話", 币: "幣", 汇: "匯", 湾: "灣", 内: "內", 销: "銷",
    号: "號", 电: "電", 剂: "劑", 药: "藥", 处: "處", 诊: "診", 疗: "療",
    费: "費", 价: "價", 预: "預", 测: "測", 结: "結", 单: "單", 钱: "錢",
    检: "檢", 专: "專", 项: "項", 线: "線", 录: "錄", 带: "帶", 过: "過",
    记: "記", 变: "變", 随: "隨", 择: "擇", 优: "優", 选: "選", 证: "證",
    历: "歷", 别: "別", 听: "聽", 让: "讓", 转: "轉", 换: "換", 语: "語",
    简: "簡", 务: "務", 员: "員", 级: "級", 类: "類", 给: "給", 还: "還",
    后: "後", 应: "應", 该: "該", 资: "資", 际: "際", 计: "計", 划: "劃",
    稳: "穩", 评: "評", 适: "適", 况: "況", 风: "風", 觉: "覺", 识: "識",
    称: "稱", 统: "統", 帮: "幫", 挂: "掛", 剂: "劑", 长: "長", 紧: "緊",
    对: "對", 进: "進", 来: "來", 现: "現", 实: "實", 准: "準", 备: "備",
    运: "運", 维: "維", 异: "異", 拨: "撥", 亲: "親", 属: "屬", 携: "攜",
    温: "溫", 响: "響", 数: "數", 据: "據", 显: "顯", 额: "額", 调: "調",
    条: "條", 构: "構", 范: "範", 围: "圍", 区: "區", 当: "當", 并: "並",
    确: "確", 认: "認", 规: "規", 补: "補", 咨: "諮", 询: "詢", 与: "與",
    压: "壓", 难: "難", 经: "經", 将: "將", 继: "繼", 于: "於", 个: "個",
    档: "檔", 归: "歸", 减: "減", 担: "擔", 叠: "疊", 锁: "鎖", 筛: "篩",
    删: "刪", 履: "履", 随: "隨", 访: "訪", 诊: "診", 断: "斷", 结: "結",
    选: "選", 择: "擇", 详: "詳", 细: "細", 优: "優", 惠: "惠", 药: "藥",
    医: "醫", 院: "院", 路: "路", 线: "線", 规: "規", 划: "劃", 预: "預",
    约: "約", 缴: "繳", 费: "費", 挂: "掛", 号: "號", 检: "檢", 验: "驗",
    报: "報", 告: "告", 处: "處", 方: "方", 剂: "劑", 量: "量", 离: "離",
    返: "返", 港: "港", 跟: "跟", 进: "進", 复: "復", 原: "原", 历: "歷",
    史: "史", 过: "過", 敏: "敏", 既: "既", 往: "往", 家: "家", 族: "族"
  });

  const traditionalPhrases = [
    ["哪里", "哪裡"],
    ["里面", "裡面"],
    ["简体", "簡體"],
    ["繁体", "繁體"],
    ["人民币", "人民幣"],
    ["港币", "港幣"],
    ["演示汇率", "演示匯率"],
    ["基础", "基礎"],
    ["信息", "資訊"],
    ["复诊", "覆診"],
    ["处方", "處方"],
    ["数据", "數據"],
    ["页面", "頁面"],
    ["后端", "後端"],
    ["接口", "接口"],
    ["输入", "輸入"],
    ["文件", "檔案"]
  ];

  function toTraditional(text) {
    if (typeof text !== "string") return text;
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

  function getUI(page, language = "zh-Hans") {
    return translateObject(uiCopy[page] || {}, language);
  }

  function clone(value) {
    return JSON.parse(JSON.stringify(value));
  }

  function createSessionId(prefix = "web") {
    return `${prefix}-${Date.now()}-${Math.random().toString(16).slice(2, 8)}`;
  }

  function createTriage(input = {}) {
    const urgent = input.redFlags === "高热不退" || input.redFlags === "呼吸困难";
    if (urgent) {
      return {
        level: "urgent",
        source: "mock",
        title: "建议尽快就医",
        description: "你提到需要优先排查的危险信号，建议立即前往急诊或联系急救。",
        department: "急诊 / 内科",
        visitWindow: "立即",
        summary: [
          input.symptom || "头痛、发热",
          `持续 ${input.duration || "1-3 天"}`,
          `危险信号：${input.redFlags}`
        ],
        actions: [
          "立即停止自行驾车，必要时呼叫急救",
          "整理用药、过敏和既往病史",
          "携带证件并由家属或朋友陪同"
        ],
        riskFlags: [input.redFlags],
        lowConfidence: false,
        elapsedSec: 0
      };
    }

    return {
      ...clone(defaultTriage),
      summary: [
        input.symptom || "头痛、发热",
        `持续 ${input.duration || "1-3 天"}`,
        `${input.redFlags || "未发现紧急危险信号"} · ${input.history || "无基础病"}`
      ]
    };
  }

  function getDefaultTriage() {
    return clone(defaultTriage);
  }

  function getPricing(visitType = "general") {
    return clone(pricingCatalog[visitType] || pricingCatalog.general);
  }

  function getExchangeRate() {
    return {
      cnyToHkd: DEFAULT_EXCHANGE_RATE,
      asOf: "2026-10-26",
      source: "演示汇率，不用于结算"
    };
  }

  function normalizeCurrency(value) {
    return value === "HKD" ? "HKD" : "CNY";
  }

  function normalizeRate(value) {
    const rate = Number(value);
    return Number.isFinite(rate) && rate > 0 ? rate : DEFAULT_EXCHANGE_RATE;
  }

  function convertAmount(value, currency, rate = DEFAULT_EXCHANGE_RATE) {
    const amount = Number(value);
    if (!Number.isFinite(amount)) return 0;
    const converted = normalizeCurrency(currency) === "HKD"
      ? amount * normalizeRate(rate)
      : amount;
    return Math.round(converted * 100) / 100;
  }

  function formatNumber(value) {
    const amount = Number(value);
    if (!Number.isFinite(amount)) return "0";
    const rounded = Math.round(amount * 100) / 100;
    const text = Number.isInteger(rounded)
      ? String(rounded)
      : rounded.toFixed(2).replace(/0+$/, "").replace(/\.$/, "");
    const [integer, decimal] = text.split(".");
    const grouped = integer.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
    return decimal ? `${grouped}.${decimal}` : grouped;
  }

  function getSymbol(currency) {
    return normalizeCurrency(currency) === "HKD" ? "HK$" : "¥";
  }

  function formatAmount(value, currency, rate = DEFAULT_EXCHANGE_RATE) {
    return `${getSymbol(currency)}${formatNumber(convertAmount(value, currency, rate))}`;
  }

  function roundMoney(value) {
    return Math.round((Number(value) || 0) * 100) / 100;
  }

  function classifyExpenseCategory(item = {}) {
    const explicit = String(item.category || "").toLowerCase();
    if (["registration", "exam", "medicine", "other"].includes(explicit)) {
      return explicit;
    }
    const label = String(item.label || "");
    if (/挂号|挂號|诊查|診查/.test(label)) return "registration";
    if (/药|藥/.test(label)) return "medicine";
    if (/检查|檢查|检验|檢驗|化验|化驗|影像|专项|專項|急诊|急診|处置|處置/.test(label)) {
      return "exam";
    }
    return "exam";
  }

  function normalizeInsuranceId(value) {
    return insurancePlans.some((plan) => plan.id === value) ? value : "self";
  }

  function normalizePolicyIds(values) {
    const allowed = new Set(preferentialPolicies.map((policy) => policy.id));
    if (!Array.isArray(values)) return [];
    return [...new Set(values.filter((value) => allowed.has(value)))];
  }

  function calculatePolicyEstimate({
    source,
    insuranceId = "self",
    policyIds = [],
    currency = "CNY",
    exchangeRate = DEFAULT_EXCHANGE_RATE
  } = {}) {
    const chosenInsurance = insurancePlans.find((plan) => plan.id === normalizeInsuranceId(insuranceId));
    const chosenPolicyIds = normalizePolicyIds(policyIds);
    const chosenPolicies = preferentialPolicies.filter((policy) => chosenPolicyIds.includes(policy.id));
    const hasSenior = chosenPolicyIds.includes("senior");
    const hasFollowup = chosenPolicyIds.includes("followup");
    const hasAssistance = chosenPolicyIds.includes("assistance");
    const hasVoucher = chosenPolicyIds.includes("voucher");
    const rate = normalizeRate(exchangeRate);
    const convertForDisplay = (value) => roundMoney(convertAmount(value, currency, rate));

    const breakdown = Array.isArray(source && source.breakdown) ? source.breakdown : [];
    const rows = breakdown.map((item) => {
      const category = classifyExpenseCategory(item);
      const insuranceRate = chosenInsurance.rates[category] || 0;
      const process = (amount) => {
        const original = roundMoney(amount);
        const insurance = roundMoney(original * insuranceRate);
        let remaining = roundMoney(original - insurance);
        let policy = 0;
        if (category === "registration") {
          if (hasSenior) {
            const saving = roundMoney(remaining * 0.5);
            policy += saving;
            remaining = roundMoney(remaining - saving);
          }
          if (hasFollowup) {
            policy += remaining;
            remaining = 0;
          }
        }
        if (hasAssistance) {
          const saving = roundMoney(remaining * 0.1);
          policy += saving;
          remaining = roundMoney(remaining - saving);
        }
        return {
          original,
          insurance,
          policy: roundMoney(policy),
          selfPay: roundMoney(remaining)
        };
      };
      const low = process(item.low);
      const high = process(item.high);
      return {
        label: item.label,
        category,
        originalLow: low.original,
        originalHigh: high.original,
        insuranceLow: low.insurance,
        insuranceHigh: high.insurance,
        policyLow: low.policy,
        policyHigh: high.policy,
        selfPayLow: low.selfPay,
        selfPayHigh: high.selfPay,
        low: low.selfPay,
        high: high.selfPay,
        percent: item.percent || 0
      };
    });

    const sumField = (field) => roundMoney(rows.reduce((sum, row) => sum + row[field], 0));
    const subtotalLow = sumField("selfPayLow");
    const subtotalHigh = sumField("selfPayHigh");
    const voucherLow = hasVoucher && subtotalLow >= 300 ? Math.min(50, subtotalLow) : 0;
    const voucherHigh = hasVoucher && subtotalHigh >= 300 ? Math.min(50, subtotalHigh) : 0;
    const originalLow = sumField("originalLow");
    const originalHigh = sumField("originalHigh");
    const insuranceLow = sumField("insuranceLow");
    const insuranceHigh = sumField("insuranceHigh");
    const itemPolicyLow = sumField("policyLow");
    const itemPolicyHigh = sumField("policyHigh");
    const selfPayLow = roundMoney(subtotalLow - voucherLow);
    const selfPayHigh = roundMoney(subtotalHigh - voucherHigh);
    const policyLow = roundMoney(itemPolicyLow + voucherLow);
    const policyHigh = roundMoney(itemPolicyHigh + voucherHigh);

    return {
      baseCurrency: "CNY",
      displayCurrency: normalizeCurrency(currency),
      original: { low: originalLow, high: originalHigh },
      insuranceSupport: { low: insuranceLow, high: insuranceHigh },
      policyDiscount: { low: policyLow, high: policyHigh },
      selfPay: { low: selfPayLow, high: selfPayHigh },
      rows: rows.map((row) => ({
        ...row,
        originalLowDisplay: convertForDisplay(row.originalLow),
        originalHighDisplay: convertForDisplay(row.originalHigh),
        selfPayLowDisplay: convertForDisplay(row.selfPayLow),
        selfPayHighDisplay: convertForDisplay(row.selfPayHigh)
      })),
      display: {
        original: {
          low: convertForDisplay(originalLow),
          high: convertForDisplay(originalHigh)
        },
        insuranceSupport: {
          low: convertForDisplay(insuranceLow),
          high: convertForDisplay(insuranceHigh)
        },
        policyDiscount: {
          low: convertForDisplay(policyLow),
          high: convertForDisplay(policyHigh)
        },
        selfPay: {
          low: convertForDisplay(selfPayLow),
          high: convertForDisplay(selfPayHigh)
        }
      },
      insurancePlan: { ...chosenInsurance, rates: { ...chosenInsurance.rates } },
      policies: chosenPolicies.map((policy) => ({ ...policy })),
      disclaimer: "医保报销与优惠均为演示参数，实际以医院结算、医保目录和资格审核为准。"
    };
  }

  function selectHospital(id) {
    return hospitals.find((item) => item.id === id) || null;
  }

  function getHospital(id) {
    const hospital = selectHospital(id);
    return hospital ? { ...hospital } : null;
  }

  function getHospitals() {
    return hospitals.map((hospital) => ({ ...hospital }));
  }

  function toRadians(value) {
    return (Number(value) * Math.PI) / 180;
  }

  function haversineKm(origin, destination) {
    if (
      !origin ||
      !destination ||
      !Number.isFinite(Number(origin.latitude)) ||
      !Number.isFinite(Number(origin.longitude)) ||
      !Number.isFinite(Number(destination.latitude)) ||
      !Number.isFinite(Number(destination.longitude))
    ) {
      return null;
    }

    const earthRadiusKm = 6371;
    const lat1 = toRadians(origin.latitude);
    const lat2 = toRadians(destination.latitude);
    const deltaLat = lat2 - lat1;
    const deltaLng = toRadians(destination.longitude) - toRadians(origin.longitude);
    const a =
      Math.sin(deltaLat / 2) ** 2 +
      Math.cos(lat1) * Math.cos(lat2) * Math.sin(deltaLng / 2) ** 2;
    return earthRadiusKm * 2 * Math.atan2(Math.sqrt(a), Math.sqrt(Math.max(0, 1 - a)));
  }

  function estimateHighSpeedRail(hospital, route, exchangeRate = DEFAULT_EXCHANGE_RATE) {
    if (!route || !route.available) return null;
    const localDistance = Number(route.localDistanceKm) || 0;
    const destinationDistance = Number(route.destinationDistanceKm) || 0;
    const localHkLow = 12 + Math.min(localDistance, 35) * 0.9;
    const localHkHigh = 20 + Math.min(localDistance, 35) * 1.4;
    const szTransferLow = 6 + destinationDistance * 2.2;
    const szTransferHigh = 12 + destinationDistance * 4.5;
    const exchange = normalizeRate(exchangeRate);
    const low = localHkLow + hospital.hsrFareHkd + szTransferLow * exchange;
    const high = localHkHigh + hospital.hsrFareHkd + szTransferHigh * exchange;

    return {
      mode: "hsr",
      durationMin: route.durationMin,
      low: formatNumber(Math.round(low * 100) / 100),
      high: formatNumber(Math.round(high * 100) / 100),
      rows: [
        {
          label: "香港市区至西九龙",
          amount: `HK$${Math.round(localHkLow)}–${Math.round(localHkHigh)}`
        },
        {
          label: `西九龙至${hospital.stationName}高铁`,
          amount: `HK$${hospital.hsrFareHkd}`
        },
        {
          label: `${hospital.stationName}至医院接驳`,
          amount: `¥${Math.round(szTransferLow)}–${Math.round(szTransferHigh)}`
        }
      ]
    };
  }

  function estimateBorderRoute(hospital, route, exchangeRate = DEFAULT_EXCHANGE_RATE) {
    if (!route || !route.available) return null;
    const localDistance = Number(route.localDistanceKm) || 0;
    const destinationDistance = Number(route.destinationDistanceKm) || 0;
    const localHkLow = 15 + Math.min(localDistance, 50) * 0.8;
    const localHkHigh = 25 + Math.min(localDistance, 50) * 1.3;
    const borderFareLow = 45;
    const borderFareHigh = 80;
    const szTransferLow = 6 + destinationDistance * 2.2;
    const szTransferHigh = 12 + destinationDistance * 4.5;
    const exchange = normalizeRate(exchangeRate);
    const low = localHkLow + borderFareLow + szTransferLow * exchange;
    const high = localHkHigh + borderFareHigh + szTransferHigh * exchange;

    return {
      mode: "border",
      durationMin: route.durationMin,
      low: formatNumber(Math.round(low * 100) / 100),
      high: formatNumber(Math.round(high * 100) / 100),
      rows: [
        {
          label: "香港市区至口岸",
          amount: `HK$${Math.round(localHkLow)}–${Math.round(localHkHigh)}`
        },
        {
          label: "跨境巴士或口岸交通",
          amount: `HK$${borderFareLow}–${borderFareHigh}`
        },
        {
          label: `${hospital.borderName}至医院`,
          amount: `¥${Math.round(szTransferLow)}–${Math.round(szTransferHigh)}`
        }
      ]
    };
  }

  function estimateRoute({ hospital, mode = "hsr", route, exchangeRate = DEFAULT_EXCHANGE_RATE } = {}) {
    if (!hospital || !route) return null;
    return mode === "border"
      ? estimateBorderRoute(hospital, route, exchangeRate)
      : estimateHighSpeedRail(hospital, route, exchangeRate);
  }

  function demoCandidateRoute(hospital, mode, origin) {
    const transferPoint = mode === "border"
      ? { latitude: hospital.borderLatitude, longitude: hospital.borderLongitude }
      : { latitude: 22.304, longitude: 114.165 };
    const destinationPoint = { latitude: hospital.latitude, longitude: hospital.longitude };
    const destinationTransferPoint = mode === "border"
      ? { latitude: hospital.borderLatitude, longitude: hospital.borderLongitude }
      : { latitude: hospital.stationLatitude, longitude: hospital.stationLongitude };
    const localDistanceKm =
      haversineKm(origin, transferPoint) * 1.32 + 1.2;
    const destinationDistanceKm =
      haversineKm(destinationTransferPoint, destinationPoint) * 1.34 + 1.5;
    const transferDistanceKm = mode === "border" ? 1.2 : 32;
    const localDurationMin = Math.max(6, Math.round((localDistanceKm / 28) * 60));
    const transferDurationMin = mode === "border" ? 28 : 20;
    const destinationDurationMin = Math.max(
      8,
      Math.round((destinationDistanceKm / 25) * 60) + 4
    );

    return {
      id: hospital.id,
      available: true,
      provider: "demo",
      distanceKm: Math.round((localDistanceKm + transferDistanceKm + destinationDistanceKm) * 10) / 10,
      durationMin: localDurationMin + transferDurationMin + destinationDurationMin,
      localDistanceKm: Math.round(localDistanceKm * 10) / 10,
      destinationDistanceKm: Math.round(destinationDistanceKm * 10) / 10
    };
  }

  function demoRoutes({ origin, hospitalList = hospitals, mode = "hsr" }) {
    return hospitalList.map((hospital) => demoCandidateRoute(hospital, mode, origin));
  }

  function normalizeRoutes(data, hospitalList = hospitals) {
    const source = data && Array.isArray(data.routes) ? data.routes : [];
    return hospitalList.map((hospital) => {
      const match = source.find((route) => route.id === hospital.id);
      if (!match) {
        return { id: hospital.id, available: false, provider: data && data.provider };
      }
      return {
        id: hospital.id,
        available: true,
        provider: data.provider || "api",
        distanceKm: Number(match.distance_km),
        durationMin: Number(match.duration_min),
        localDistanceKm: Number(match.local_distance_km || 0),
        destinationDistanceKm: Number(match.destination_distance_km || 0),
        summary: match.summary || ""
      };
    });
  }

  function createError(code, message, detail = "") {
    const error = new Error(message);
    error.code = code;
    error.detail = detail;
    return error;
  }

  function normalizeConfig(input = {}) {
    return {
      mode: input.mode === "api" ? "api" : "mock",
      baseUrl: typeof input.baseUrl === "string" ? input.baseUrl.replace(/\/+$/, "") : "",
      apiToken: typeof input.apiToken === "string" ? input.apiToken : "",
      timeoutMs: Number(input.timeoutMs) > 0 ? Number(input.timeoutMs) : 120000,
      paths: { ...DEFAULT_PATHS, ...(input.paths || {}) }
    };
  }

  function textList(value) {
    if (Array.isArray(value)) return value.filter(Boolean).map((item) => String(item));
    if (!value) return [];
    return String(value).split(/[；;\n]/).map((item) => item.trim()).filter(Boolean);
  }

  function numberValue(value) {
    const parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : 0;
  }

  function mapTriage(data = {}) {
    const json = data.json || {};
    const urgency = json["就诊紧急度"] || "建议尽快就医（1~3 天内）";
    const riskText = json["风险提示"] || "";
    const department = Array.isArray(json["建议科室"])
      ? json["建议科室"].join(" / ")
      : json["建议科室"] || "全科 / 内科";
    const riskFlags = Array.isArray(data.risk_flags) ? data.risk_flags : [];
    const urgent = /立即|急诊|120/.test(urgency) || riskFlags.length > 0;
    const routine = /常规/.test(urgency);
    const summary = [json["病情摘要"], riskText, ...textList(json["就诊提示"])].filter(Boolean);
    const actions = textList(json["就诊提示"]);

    return {
      level: urgent ? "urgent" : routine ? "routine" : "soon",
      title: urgency,
      description:
        riskText ||
        (urgent ? "当前信息提示需要尽快线下处理。" : "建议结合线下医生判断安排就诊。"),
      department,
      visitWindow: urgent ? "立即" : routine ? "常规门诊" : "1~3 天内",
      summary: summary.length ? summary : [json["病情摘要"] || "后端已生成初诊小结"],
      actions: actions.length ? actions : ["请结合线下医生建议安排就诊"],
      riskFlags,
      lowConfidence: Boolean(data.low_confidence),
      elapsedSec: data.elapsed_sec || 0,
      source: "api"
    };
  }

  function mapPrice(data = {}) {
    const bill = data.bill || {};
    const details = Array.isArray(bill["明细"]) ? bill["明细"] : [];
    const total = bill["合计"] || {};
    const breakdown = details.map((item) => ({
      label: item["本地项目名称"] || item["项目名称"] || item["名称"] || "未命名项目",
      low: numberValue(item["小计下限"]),
      high: numberValue(item["小计上限"]),
      status: item["状态"] || "",
      quantity: item["数量"] || 1,
      unit: item["单位"] || ""
    }));
    const fallbackLow = breakdown.reduce((sum, item) => sum + item.low, 0);
    const fallbackHigh = breakdown.reduce((sum, item) => sum + item.high, 0);

    return {
      source: "api",
      phase: data.phase,
      reply: data.reply || "",
      low: numberValue(total["下限"]) || fallbackLow,
      high: numberValue(total["上限"]) || fallbackHigh,
      note: "费用由后端根据本地示例价格表生成，实际以医院结算为准。",
      breakdown,
      unmatched: Array.isArray(bill["未命中"]) ? bill["未命中"] : [],
      coveredCount:
        total["覆盖项目数"] === undefined ? breakdown.length : numberValue(total["覆盖项目数"]),
      unmatchedCount:
        total["未命中项目数"] === undefined ? 0 : numberValue(total["未命中项目数"]),
      lowConfidence: Boolean(data.low_confidence),
      elapsedSec: data.elapsed_sec || 0
    };
  }

  function mockVoiceText(language) {
    return language === "yue-Hant-HK"
      ? "我阿婆七十三岁，昨晚开始说胸口闷，已经三个钟。"
      : "我头痛发热两天了，想咨询内科。";
  }

  function createServices(inputConfig = {}, options = {}) {
    const config = normalizeConfig(inputConfig);
    const fetchImpl = options.fetchImpl || (typeof fetch === "function" ? fetch.bind(globalThis) : null);

    async function request(path, requestOptions = {}) {
      if (!fetchImpl) throw createError("FETCH_UNAVAILABLE", "当前环境不支持网络请求");
      const url = /^https?:\/\//.test(path)
        ? path
        : `${config.baseUrl}${path}`;
      const headers = { ...(requestOptions.headers || {}) };
      let body;
      if (requestOptions.data !== undefined) {
        headers["Content-Type"] = "application/json";
        body = JSON.stringify(requestOptions.data);
      } else if (requestOptions.body !== undefined) {
        body = requestOptions.body;
      }
      if (config.apiToken && path !== config.paths.health && !headers["X-HFA-Token"]) {
        headers["X-HFA-Token"] = config.apiToken;
      }

      const controller = typeof AbortController !== "undefined" ? new AbortController() : null;
      const timer = controller
        ? setTimeout(() => controller.abort(), config.timeoutMs)
        : null;
      let response;
      try {
        response = await fetchImpl(url, {
          method: requestOptions.method || "GET",
          headers,
          body,
          signal: controller ? controller.signal : undefined
        });
      } catch (error) {
        if (error && error.name === "AbortError") {
          throw createError("TIMEOUT", "等待时间超过后端超时限制，请先不要连续重试");
        }
        throw createError("NETWORK_ERROR", (error && error.message) || "网络连接失败");
      } finally {
        if (timer) clearTimeout(timer);
      }

      const contentType = response.headers && response.headers.get
        ? response.headers.get("content-type") || ""
        : "";
      let payload = {};
      if (response.status !== 204) {
        if (contentType.includes("application/json")) {
          payload = await response.json().catch(() => ({}));
        } else {
          const raw = await response.text();
          try {
            payload = raw ? JSON.parse(raw) : {};
          } catch {
            payload = { raw };
          }
        }
      }

      const errorInfo = payload && payload.error ? payload.error : {};
      const isHealth = path === config.paths.health;
      const healthyGateway =
        isHealth &&
        response.status === 503 &&
        (payload.gateway === "ok" || (payload.data && payload.data.gateway === "ok"));
      if (healthyGateway) {
        const data = payload.data || payload;
        return { ...data, gateway: "ok", ready: false };
      }
      if (response.status === 401) {
        throw createError("UNAUTHORIZED", "访问口令错误，请检查后端鉴权配置");
      }
      if (response.status === 503) {
        throw createError(
          errorInfo.code || "SERVICE_UNAVAILABLE",
          errorInfo.code === "BUSY"
            ? "后端正在处理另一位用户的请求，请稍后再试"
            : "模型服务暂时不可用，请稍后重试",
          errorInfo.detail
        );
      }
      if (!response.ok) {
        throw createError(
          errorInfo.code || `HTTP_${response.status}`,
          errorInfo.message || `后端返回 HTTP ${response.status}`,
          errorInfo.detail
        );
      }
      if (payload && payload.ok === false) {
        throw createError(
          errorInfo.code || "BUSINESS_ERROR",
          errorInfo.message || "后端返回业务错误",
          errorInfo.detail
        );
      }
      if (payload && Object.prototype.hasOwnProperty.call(payload, "data")) {
        return payload.data;
      }
      return payload;
    }

    function isApiMode() {
      return config.mode === "api";
    }

    function health() {
      return request(config.paths.health);
    }

    function sendTriage({ sessionId, text, forceSummary = false }) {
      return request(config.paths.triage, {
        method: "POST",
        data: {
          session_id: sessionId,
          text,
          force_summary: Boolean(forceSummary)
        }
      }).then((data) => ({
        ...data,
        view: data.phase === "summary" ? mapTriage(data) : null
      }));
    }

    function requestPrice({ text, payCondition = "自费", forcePlan = true }) {
      return request(config.paths.price, {
        method: "POST",
        data: {
          text,
          pay_condition: payCondition,
          force_plan: Boolean(forcePlan)
        }
      }).then((data) => ({
        ...data,
        view: data.phase === "plan" ? mapPrice(data) : null
      }));
    }

    function transcribeVoice({ blob, language, filename } = {}) {
      if (!isApiMode()) {
        return new Promise((resolve) => {
          setTimeout(
            () =>
              resolve({
                text: mockVoiceText(language),
                language,
                confidence: 0.92,
                mock: true
              }),
            520
          );
        });
      }
      if (!blob) {
        return Promise.reject(createError("VOICE_REQUIRED", "没有取得录音文件，请重试"));
      }
      const formData = new FormData();
      formData.append("file", blob, filename || "voice-recording.webm");
      formData.append("language", language || "zh-CN");
      return request(config.paths.voice, {
        method: "POST",
        body: formData
      }).then((data) => ({
        text: String(data.text || "").trim(),
        language: data.language || language,
        confidence: data.confidence,
        durationSec: data.duration_sec,
        mock: false
      }));
    }

    function calculateRoutes({ origin, mode = "hsr" } = {}) {
      if (!origin) {
        return Promise.reject(createError("LOCATION_REQUIRED", "请先获取当前位置"));
      }
      const hospitalList = getHospitals();
      if (!isApiMode()) {
        return Promise.resolve({
          provider: "demo",
          routes: demoRoutes({ origin, hospitalList, mode })
        });
      }

      return request(config.paths.travelRoutes, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        data: {
          origin,
          mode,
          destinations: hospitalList.map((hospital) => ({
            id: hospital.id,
            transfer:
              mode === "border"
                ? { latitude: hospital.borderLatitude, longitude: hospital.borderLongitude }
                : { latitude: hospital.stationLatitude, longitude: hospital.stationLongitude },
            destination: { latitude: hospital.latitude, longitude: hospital.longitude }
          }))
        }
      }).then((data) => ({
        provider: data.provider || "api",
        routes: normalizeRoutes(data, hospitalList)
      }));
    }

    return {
      config,
      isApiMode,
      health,
      sendTriage,
      requestPrice,
      transcribeVoice,
      calculateRoutes,
      request,
      createSessionId,
      createTriage,
      getDefaultTriage,
      getPricing,
      getExchangeRate,
      getHospitals,
      getHospital,
      haversineKm,
      estimateRoute,
      calculatePolicyEstimate,
      normalizeInsuranceId,
      normalizePolicyIds,
      insurancePlans,
      preferentialPolicies,
      getUI,
      translate,
      translateObject
    };
  }

  return {
    DEFAULT_EXCHANGE_RATE,
    DEFAULT_PATHS,
    insurancePlans,
    preferentialPolicies,
    calculatePolicyEstimate,
    classifyExpenseCategory,
    currency: {
      buildRateNote(currency, rate = DEFAULT_EXCHANGE_RATE) {
        const normalizedCurrency = normalizeCurrency(currency);
        const normalizedRate = normalizeRate(rate);
        if (normalizedCurrency === "HKD") {
          return `演示汇率：1 CNY ≈ ${normalizedRate} HKD，不用于结算`;
        }
        return "当前金额按人民币目录价展示，不在本地换算";
      },
      convertAmount,
      formatAmount,
      formatNumber,
      getSymbol,
      normalizeCurrency,
      normalizeRate
    },
    createError,
    createServices,
    createSessionId,
    createTriage,
    demoRoutes,
    estimateRoute,
    formatAmount,
    formatNumber,
    getDefaultTriage,
    getExchangeRate,
    getHospital,
    getHospitals,
    getPricing,
    getSymbol,
    getUI,
    haversineKm,
    normalizeInsuranceId,
    normalizePolicyIds,
    mapPrice,
    mapTriage,
    mockVoiceText,
    normalizeConfig,
    normalizeRoutes,
    translate,
    translateObject
  };
});
