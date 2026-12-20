// The browser keeps the grant only in the services closure, never in a URL or storage.
window.createPrivacyCenter = function ({ state, services, t, escapeHTML, resetConversation, showToast, refresh }) {
  const version = "2026-12-20.2";
  const dialog = document.createElement("dialog");
  dialog.className = "privacy-dialog";
  dialog.setAttribute("aria-labelledby", "privacyTitle");
  document.body.append(dialog);
  const legacyKeys = ["consultationRecords", "activeRecordId", "diagnosisResult", "priceEstimate"];
  let idleTimer, deadline = 0;
  const text = (value) => escapeHTML(t(value));
  const shield = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 2.8 20 6v5.5c0 4.9-3.8 8-8 9.8-4.2-1.8-8-4.9-8-9.8V6z"/><path d="m8.4 11.6 2.5 2.6 4.9-5"/></svg>';
  function hasLegacy() {
    try {
      return legacyKeys.some(key => Object.hasOwn(window.localStorage, key));
    } catch { return false; }
  }

  dialog.addEventListener("close", () => {
    if (!dialog.open) dialog.replaceChildren();
  });

  function frame(title, contents, actions) {
    if (dialog.open) dialog.close();
    dialog.innerHTML = `
      <div class="privacy-head">
        <div class="privacy-symbol">${shield}</div>
        <div><p>${text("深港医助 · 隐私保护")}</p><h2 id="privacyTitle">${text(title)}</h2></div>
        <button class="privacy-x" type="button" aria-label="${text("关闭")}">×</button>
      </div>
      <div class="privacy-body">${contents}</div>
      <div class="privacy-actions">${actions}</div>`;
    const cancel = () => {
      if (dialog.querySelector("#allowHealth:disabled")) services.revoke().catch(() => {});
      dialog.close();
    };
    dialog.oncancel = event => { event.preventDefault(); cancel(); };
    dialog.querySelector(".privacy-x").onclick = cancel;
    dialog.querySelector("[data-cancel]")?.addEventListener("click", cancel);
    dialog.showModal();
  }

  function button(label, key, style = "") {
    return '<button type="button" class="privacy-btn ' + style + '" data-' + key + '>' + text(label) + '</button>';
  }

  function recipient() {
    if (state.modelProvider === "deepseek") {
      return {
        name: "DeepSeek",
        note: "DeepSeek（杭州深度求索人工智能基础技术研究有限公司）",
        transfer: "我单独同意将必要的问诊信息发给 DeepSeek，可能涉及跨境处理。",
        retention: "DeepSeek 默认缓存上下文，停止使用后通常数小时至数天清除缓存。",
        details: "DeepSeek API 默认启用上下文硬盘缓存。缓存清除时间不代表其他数据的保留期限，撤回本页授权不会清除服务商已收到的信息。",
        url: "https://api-docs.deepseek.com/zh-cn/guides/kv_cache/",
        more: "查看 DeepSeek 缓存说明"
      };
    }
    if (state.modelProvider === "openai") {
      return {
        name: "OpenAI",
        note: "OpenAI（可能在境外处理）",
        transfer: "我单独同意将必要的问诊信息发给 OpenAI，可能涉及境外处理。",
        retention: "OpenAI 安全日志通常最多保留 30 天，法律或安全需要时可能更久。",
        details: "应用已关闭响应存储。OpenAI API 默认不用于训练，项目主动共享除外。安全日志可能含输入与回答。",
        url: "https://developers.openai.com/api/docs/guides/your-data",
        more: "查看 OpenAI 数据说明"
      };
    }
    return null;
  }

  function notice() {
    const target = recipient();
    return `<div class="privacy-facts">
      <section><strong>01　${text("问诊需要哪些信息")}</strong>
        <p>${text("只需描述症状、持续时间、年龄和相关病史。医疗健康信息属于敏感个人信息。请勿填写姓名、电话、证件号或详细住址。")}</p></section>
      <section><strong>02　${text("谁会收到")}</strong>
        <p>${text(target
          ? "同意后，本机服务只将问诊文字、必要上下文和相关就医资料经加密连接发给 " + target.note + "，用于分诊与复核。"
          : "尚未确认模型服务，暂时无法提交问诊。")}</p></section>
      <section><strong>03　${text("保留多久")}</strong>
        <p>${text("新对话会保留本页已生成的记录，不会把它们带入新问诊。15 分钟未提交、刷新浏览器或关闭网页会清除本页记录。" + (target?.retention || ""))}</p></section>
    </div>`;
  }

  function details() {
    const target = recipient();
    return `<details class="privacy-more">
      <summary>${text("收集与共享清单、保留期限和你的权利")}</summary>
      <p>${text("本机：只把语言、币种偏好写入浏览器。估价栏的项目名称仅供本机查价，医保选项和行程不发给模型服务。定位由你单次选择，网页只在本地估算路线。不开启相机、麦克风或附件。")}</p>
      <p>${text("一次问诊可能分多次请求完成，仅使用本次启动选择的服务。" + (target?.details || ""))}</p>
      <p>${text("敏感信息在云端或跨境处理可能带来泄露或被识别的风险。自动拦截只覆盖部分常见号码和标识，无法保证匿名。请仅用虚构信息试用。")}</p>
      <p>${text("你可以不授权，继续浏览页面。可在对话中更正信息，或在隐私中心撤回并清空。撤回只影响后续处理，无法收回已发出的内容，也不会删除你自行复制的内容。")}</p>
      <p>${text("涉及未成年人时请由监护人操作。紧急情况请在当地立即求助：香港 999，内地 120。")}</p>
      ${target ? '<a href="' + target.url + '" target="_blank" rel="noreferrer noopener">' + text(target.more) + ' ↗</a>' : ""}
    </details>`;
  }

  function center() {
    const active = services.authorized();
    frame("隐私保护中心",
      '<div class="privacy-status">' + text((active ? "本次已授权" : "尚未授权") + " · " + (state.modelId || "未连接")) +
      '</div>' + notice() + details() +
      '<div class="privacy-ledger">' + text("当前页面") + ' · ' +
      text("当前对话已提交消息") + ' ' + state.messages.filter(x => x.role === "user").length +
      '　' + text("临时记录") + ' ' + state.records.length + '</div>' +
      (hasLegacy() ? '<div class="privacy-old">' + text("此站点仍有旧版缓存。新版不读取其中的病情。") +
        button("清除旧版缓存", "legacy", "danger") + '</div>' : ""),
      button("返回", "cancel") + button(active ? "撤回授权并清空" : "清空本页内容", "erase", "danger"));
    dialog.querySelector("[data-erase]").onclick = () => confirmEnd(false);
    dialog.querySelector("[data-legacy]")?.addEventListener("click", () => confirmEnd(true));
  }

  function confirmEnd(legacy) {
    frame(legacy ? "删除旧版缓存？" : "清空当前页面？",
      '<p class="privacy-explain">' + text(legacy
        ? "仅删除当前站点旧版留存的问诊记录、小结和费用数据，删除后无法恢复。"
        : "本页对话、草稿、问诊记录和路线将被清空，授权同时结束。已发给模型服务的内容无法撤回。") + '</p>',
      button("取消", "cancel") + button("确认清除", "confirm", "danger"));
    dialog.querySelector("[data-confirm]").onclick = () => {
      dialog.close();
      if (!legacy) return end();
      try {
        legacyKeys.forEach(key => localStorage.removeItem(key));
        showToast("旧版问诊缓存已清除");
        refresh();
      } catch { showToast("未能清除旧缓存，请在浏览器的站点设置中清理。"); }
    };
  }

  function resetTimer() {
    clearTimeout(idleTimer);
    deadline = Date.now() + 900000;
    idleTimer = setTimeout(expire, 900000);
  }

  function watchDraft() {
    // Typing in a new chat must not extend the lifetime of earlier records.
    if (!services.authorized() && !state.records.length) resetTimer();
  }

  function expire() {
    if (deadline && Date.now() >= deadline) end("本次问诊已超时，页面内容已清除。");
  }

  function restart() {
    const start = () => closeConversation(state.records.length
      ? "已开启新对话，之前的小结可在「问诊记录」查看。"
      : "已开启新对话。");
    const unfinished = state.messages.some(item => item.role === "user") && !state.messages.at(-1)?.result;
    if (!unfinished && !state.inputValue && !state.processing && !state.pricingRecordId) return start();
    frame("开启新对话？",
      '<p class="privacy-explain">' + text("已生成的问诊记录会保留在本页。聊天草稿和未生成小结的内容会丢弃，本轮尚未返回的回复也不会显示。") + '</p>',
      button("取消", "cancel") + button("开启新对话", "start-chat", "primary"));
    dialog.querySelector("[data-start-chat]").onclick = start;
  }

  function end(message = "本页已清空，授权已结束。", leaving = false) {
    state.records.length = 0;
    closeConversation(message, { leaving });
  }

  function closeConversation(message, { leaving = false, screen = "chat" } = {}) {
    if (!state.records.length) {
      clearTimeout(idleTimer);
      deadline = 0;
    } else if (deadline && Date.now() >= deadline) {
      return expire();
    }
    dialog.close();
    dialog.replaceChildren();
    const closing = services.revoke();
    resetConversation({ leaving, screen });
    if (!leaving) showToast(message);
    closing.catch(() => {
      if (!leaving) showToast("未确认服务端清除，原会话将在闲置 15 分钟后失效。", 5500);
    });
  }

  function sensitive(value) {
    const input = value.normalize("NFKC").replace(/\p{Cf}/gu, "");
    if (!/(?:\d[ \t().+-]*){8,}|[a-z]{1,2}\d{6}\(?[\da]\)?|[a-z]\d{7,9}|[\w.+-]+@[\w.-]+|https?:\/\/|sk-[\w-]{8,}|我叫(?!不醒|不动|不動|不出)|我姓|姓名[：:为是 ]*[\u4e00-\u9fffa-z]|(?:住址|地址|家住|住在)[：: ]*[^，。？！,?]{2,}|(?:身份证|身份證|護照|护照|病历号|病歷號|就诊卡|就診卡|医保卡|醫保卡|微信号|微信號|电话|電話|手機|手机|邮箱|電郵)(?:号|號|码|碼)?[：:是为 ]*[a-z0-9]{3,}|(?:街|巷|路|道|栋|棟|室|座|村|楼|樓)\s*\d+\s*(?:号|號|室|单元|樓|楼|座|栋|棟)|(?:19|20)\d{2}[-/.年]\d{1,2}[-/.月]\d{1,2}/i.test(input)) return false;
    showToast("未发送。请删去姓名、号码、详细住址或其他身份信息。", 4300);
    return true;
  }

  function authorize(action) {
    if (deadline && Date.now() >= deadline) return expire();
    if (services.authorized()) {
      resetTimer();
      return action();
    }
    const provider = state.modelProvider;
    const target = recipient();
    if (!target) return showToast(state.backendMessage || "正在确认模型服务，请稍后重试。");
    frame("发送前，请确认",
      notice() + details() +
      '<label class="consent-line"><input type="checkbox" id="allowHealth"><span>' +
      text("我同意本次问诊处理我的敏感健康信息。") + '</span></label>' +
      '<label class="consent-line"><input type="checkbox" id="allowTransfer"><span>' +
      text(target.transfer) + '</span></label>' +
      '<p class="consent-error" role="alert"></p>',
      button("暂不发送", "cancel") + button("确认并发送", "authorize", "primary"));
    const send = dialog.querySelector("[data-authorize]");
    const health = dialog.querySelector("#allowHealth");
    const cloud = dialog.querySelector("#allowTransfer");
    const error = dialog.querySelector(".consent-error");
    const update = () => { send.disabled = state.backendState !== "ready" || !(health.checked && cloud.checked); };
    health.onchange = cloud.onchange = update;
    update();
    if (state.backendState !== "ready") {
      error.textContent = t(state.backendMessage || target.name + " 尚未连接，内容不会发送。");
    }
    send.onclick = async () => {
      if (!health.checked || !cloud.checked || send.disabled) return;
      send.disabled = health.disabled = cloud.disabled = true;
      error.textContent = text("正在核对本机服务…");
      const epoch = state.conversationToken;
      try {
        await services.consent(version, health.checked, provider, cloud.checked);
        if (!dialog.open || !send.isConnected || state.conversationToken !== epoch) {
          await services.revoke();
          return;
        }
        dialog.close();
        state.backendState = "ready";
        resetTimer();
        action();
      } catch (failure) {
        error.textContent = t(failure.message);
        send.disabled = health.disabled = cloud.disabled = false;
      }
    };
  }

  function location(allow, demo) {
    frame("仅本次使用位置？",
      '<p class="privacy-explain">' + text("同意后将请求浏览器定位。网页只在本机用约略位置估算演示路线，不发给模型服务。你也可以用示例位置继续。") + '</p>',
      button("使用示例位置", "demo") + button("允许本次定位", "locate", "primary"));
    dialog.querySelector("[data-demo]").onclick = () => { dialog.close(); demo(); };
    dialog.querySelector("[data-locate]").onclick = () => { dialog.close(); allow(); };
  }

  document.addEventListener("visibilitychange", expire);
  window.addEventListener("pagehide", () => end("", true));
  window.addEventListener("pageshow", event => { if (event.persisted) refresh(); });
  document.addEventListener("click", event => {
    if (event.target.closest("[data-privacy]")) center();
  });
  return { version, shield, center, authorize, sensitive, location, end, hasLegacy, watchDraft,
           restart, closeConversation };
};
