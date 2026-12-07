const runtime = require("../config/runtime");

const BASE_CACHE_KEY = "hfaBaseUrl";

function createError(code, message, detail = "") {
  const error = new Error(message);
  error.code = code;
  error.detail = detail;
  return error;
}

// ---------- 地址解析 ----------
// 只连接已配置的地址。上次成功的地址仍在配置中时，可优先尝试。
function readCachedBase() {
  try {
    const v = wx.getStorageSync(BASE_CACHE_KEY);
    return typeof v === "string" && /^https?:\/\//.test(v) ? v : "";
  } catch (error) {
    return "";
  }
}

function cacheBase(base) {
  try {
    wx.setStorageSync(BASE_CACHE_KEY, base);
  } catch (error) {
    /* 存不下就算了，不影响功能 */
  }
}

function listBases() {
  const raw = [runtime.baseUrl].concat(runtime.fallbackBaseUrls || []);
  const seen = {};
  const list = [];
  raw.forEach((item) => {
    const base = String(item || "").trim().replace(/\/$/, "");
    if (!/^https?:\/\//.test(base)) return;
    if (seen[base]) return;
    seen[base] = true;
    list.push(base);
  });
  const cached = readCachedBase();
  return seen[cached] ? [cached].concat(list.filter((base) => base !== cached)) : list;
}

function buildHeaders(path) {
  const headers = { "Content-Type": "application/json" };
  if (runtime.apiToken && path !== runtime.paths.health) {
    headers["X-HFA-Token"] = runtime.apiToken;
  }
  return headers;
}

function ensureApiMode() {
  if (runtime.mode !== "api") {
    throw createError("MOCK_MODE", "服务暂不可用，请稍后再试");
  }
  if (!listBases().length) {
    throw createError("INVALID_BASE_URL", "请先在 config/runtime.js 中填写后端地址");
  }
}

// 单次尝试。网络层失败标记 retryable，交给上层换地址；后端返回的 4xx/5xx 一律不换地址。
function attempt(base, path, options) {
  return new Promise((resolve, reject) => {
    wx.request({
      url: base + path,
      method: options.method || "GET",
      data: options.data,
      header: buildHeaders(path),
      timeout: Math.max(Number(runtime.timeoutMs) || 0, 600000),
      success(response) {
        const body = response.data || {};

        if (response.statusCode === 401) {
          reject(createError("UNAUTHORIZED", "访问口令错误，请检查 X-HFA-Token"));
          return;
        }

        if (response.statusCode === 503) {
          const code = (body.error && body.error.code) || "SERVICE_UNAVAILABLE";
          const message =
            code === "BUSY"
              ? "当前问诊请求较多，请稍后再试"
              : (body.error && body.error.message) || "模型服务暂时不可用，请稍后重试";
          const error = createError(code, message);
          error.backendReached = true;
          error.requestId = body.error && body.error.request_id;
          reject(error);
          return;
        }

        if (response.statusCode < 200 || response.statusCode >= 300) {
          const error = createError(
            (body.error && body.error.code) || `HTTP_${response.statusCode}`,
            (body.error && body.error.message) || `服务暂时不可用（HTTP ${response.statusCode}），请稍后再试`
          );
          error.backendReached = true;
          error.requestId = body.error && body.error.request_id;
          reject(error);
          return;
        }

        if (!body.ok) {
          const error = createError(
            (body.error && body.error.code) || "BUSINESS_ERROR",
            (body.error && body.error.message) || "服务处理失败，请稍后再试",
            body.error && body.error.detail
          );
          error.backendReached = true;
          error.requestId = body.error && body.error.request_id;
          reject(error);
          return;
        }

        resolve(body.data);
      },
      fail(error) {
        const message = error.errMsg || "网络连接失败";
        const timeout = /timeout/i.test(message);
        const failure = createError(
          timeout ? "TIMEOUT" : "NETWORK_ERROR",
          timeout
            ? "等待超过 10 分钟仍没有结果，请先不要连续重试"
            : `${message}（已尝试 ${base}）`
        );
        // 超时不换地址：后端可能正是在算，换地址只会再排一次队。
        failure.retryable = !timeout;
        failure.base = base;
        reject(failure);
      }
    });
  });
}

// 按顺序找第一个连得上的地址
function request(path, options = {}) {
  try {
    ensureApiMode();
  } catch (error) {
    return Promise.reject(error);
  }

  const bases = listBases();
  const tried = [];

  function next(index) {
    if (index >= bases.length) {
      const error = createError(
        "NETWORK_ERROR",
        `暂时连不上服务，请稍后再试。（技术信息：试过 ${tried.join("、")}；请确认电脑上的网关已启动，且手机与电脑在同一网络）`
      );
      return Promise.reject(error);
    }
    const base = bases[index];
    return attempt(base, path, options).then(
      (data) => {
        cacheBase(base);
        return data;
      },
      (error) => {
        if (!error.retryable) throw error;
        tried.push(base);
        return next(index + 1);
      }
    );
  }

  return next(0);
}

function health() {
  return request(runtime.paths.health);
}

// 后端在线但模型没启动时，/api/health 返回 HTTP 503，此时网关本身是活的。
// 这个函数把「网关活着」「模型能不能用」拆成两件事，供界面分别显示。
function probe() {
  return health().then(
    (data) => {
      // Current gateways publish readiness for the active flow. The legacy
      // model_service field describes 8080, which semantic mode does not need.
      const model = typeof data.ready === "boolean"
        ? data.ready
        : data.active_flow === "semantic" || (!data.active_flow && data.semantic_service != null)
          ? data.semantic_service === "ok"
          : data.model_service !== "down";
      return { gateway: true, model, data };
    },
    (error) => ({
      gateway: Boolean(error && error.backendReached),
      model: false,
      error
    })
  );
}

function triageChat({ sessionId, text, forceSummary = false }) {
  return request(runtime.paths.triage, {
    method: "POST",
    data: {
      session_id: sessionId,
      text,
      force_summary: Boolean(forceSummary)
    }
  });
}

function estimatePrice({ sessionId, text, payCondition = "自费", forcePlan = true }) {
  return request(runtime.paths.price, {
    method: "POST",
    data: {
      text,
      session_id: sessionId,
      pay_condition: payCondition,
      force_plan: Boolean(forcePlan)
    }
  });
}

// 对话资料查询复用问诊会话：服务端统一处理急症优先和「那另一家呢」的上下文。
function queryProjectData({ sessionId, text }) {
  return triageChat({ sessionId, text, forceSummary: false });
}

function searchProjectData({ text }) {
  return request(runtime.paths.projectData, { data: { q: text } });
}

function getProjectCatalog() {
  return request(runtime.paths.projectCatalog);
}

function getFeeTable() {
  return request(runtime.paths.feeTable);
}

// 港币展示用的汇率。后端带 6 小时缓存并会在行情挂掉时降级，所以这个接口基本不会失败；
// 真失败了调用方用 config/runtime.js 里的兜底值即可，不要因为汇率拿不到就让价格页白屏。
function getFx() {
  return request(runtime.paths.fx);
}

function getContextBudget() {
  return request(runtime.paths.contextBudget);
}

// 挂号与诊查费的单价档位。没有就诊清单时，费用页只展示这几笔（目录里真实存在的），
// 不展示任何"总价"——本院目录按项目计价，没有一条能代表"看这个病多少钱"。
function getVisitFee() {
  return request(runtime.paths.visitFee);
}

function uploadVoice(base, filePath, language) {
  const headers = {};
  if (runtime.apiToken) headers["X-HFA-Token"] = runtime.apiToken;

  return new Promise((resolve, reject) => {
    wx.uploadFile({
      url: base + runtime.paths.voice,
      filePath,
      name: "file",
      formData: { language },
      header: headers,
      timeout: Math.max(Number(runtime.timeoutMs) || 0, 600000),
      success(response) {
        let body;
        try {
          body = typeof response.data === "string" ? JSON.parse(response.data) : response.data;
        } catch (error) {
          const failure = createError("INVALID_RESPONSE", "语音识别服务返回了无法解析的内容");
          failure.backendReached = true;
          reject(failure);
          return;
        }

        if (response.statusCode === 401) {
          reject(createError("UNAUTHORIZED", "访问口令错误，请检查 X-HFA-Token"));
          return;
        }
        if (response.statusCode < 200 || response.statusCode >= 300 || !body.ok) {
          const failure = createError(
            (body.error && body.error.code) || `HTTP_${response.statusCode}`,
            (body.error && body.error.message) || "语音识别失败，请重试"
          );
          failure.backendReached = true;
          reject(failure);
          return;
        }
        resolve(body.data);
      },
      fail(error) {
        const message = error.errMsg || "语音上传失败";
        const timeout = /timeout/i.test(message);
        const failure = createError(
          timeout ? "TIMEOUT" : "NETWORK_ERROR",
          timeout ? "语音识别超时，请重新录制" : message
        );
        failure.retryable = !timeout;
        reject(failure);
      }
    });
  });
}

function transcribeVoice({ filePath, language }) {
  try {
    ensureApiMode();
  } catch (error) {
    return Promise.reject(error);
  }

  const bases = listBases();
  const tried = [];

  function next(index) {
    if (index >= bases.length) {
      return Promise.reject(
        createError("NETWORK_ERROR", `语音上传失败，已试过：${tried.join("、")}`)
      );
    }
    const base = bases[index];
    return uploadVoice(base, filePath, language).then(
      (data) => {
        cacheBase(base);
        return data;
      },
      (error) => {
        if (!error.retryable) throw error;
        tried.push(base);
        return next(index + 1);
      }
    );
  }

  return next(0);
}

module.exports = {
  estimatePrice,
  getContextBudget,
  getFeeTable,
  getFx,
  getProjectCatalog,
  getVisitFee,
  health,
  listBases,
  probe,
  queryProjectData,
  request,
  searchProjectData,
  transcribeVoice,
  triageChat
};
