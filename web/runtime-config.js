window.HFA_WEB_CONFIG = Object.assign(
  {
    mode: "mock",
    baseUrl: "",
    apiToken: "",
    timeoutMs: 120000,
    paths: {
      health: "/api/health",
      triage: "/api/triage/chat",
      price: "/api/price",
      voice: "/api/voice/transcribe",
      travelRoutes: "/api/travel/routes",
      feeTable: "/api/fee-table",
      contextBudget: "/api/context-budget"
    }
  },
  window.HFA_WEB_CONFIG || {}
);
