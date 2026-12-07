// 默认离线演示。切换为 "api" 后，仅连接下方明确配置的地址。
// localhost HTTP 联调只用于微信开发者工具；真机与正式版应使用微信认可的 HTTPS 域名。
// 服务端密钥不要写入小程序。apiToken 仅为本机开发兼容字段，仓库与发布包请保持为空。
module.exports = {
  mode: "mock",
  baseUrl: "http://127.0.0.1:8090",
  fallbackBaseUrls: [],
  apiToken: "",
  timeoutMs: 600000,
  fx: { cnyToHkd: 1.18, asOf: "", source: "本地参考值" },
  paths: {
    health: "/api/health",
    triage: "/api/triage/chat",
    projectData: "/api/project-data",
    projectCatalog: "/api/project-data/specialties",
    price: "/api/price",
    voice: "/api/voice/transcribe",
    feeTable: "/api/fee-table",
    fx: "/api/fx",
    visitFee: "/api/visit-fee",
    contextBudget: "/api/context-budget"
  }
};
