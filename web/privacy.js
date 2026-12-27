// The browser keeps the grant only in the services closure, never in a URL or storage.
window.createPrivacyCenter = function ({ state, services, t, escapeHTML, resetConversation, showToast, refresh }) {
  const version = "2026-12-27.billing";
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
    const chapters = [...dialog.querySelectorAll(".policy-chapter")];
    const expand = dialog.querySelector("[data-policy-expand]");
    const allOpen = () => chapters.every(chapter => chapter.open);
    const updateLabel = () => {
      expand.textContent = t(allOpen() ? "全部收起" : "全部展开");
    };
    if (expand) expand.onclick = () => {
      const open = !allOpen();
      chapters.forEach(chapter => { chapter.open = open; });
      updateLabel();
    };
    chapters.forEach(chapter => {
      chapter.addEventListener("toggle", () => {
        if (!chapter.isConnected) return;
        updateLabel();
        if (!chapter.open || allOpen()) return;
        const body = dialog.querySelector(".privacy-body");
        body.scrollTop += chapter.getBoundingClientRect().top - body.getBoundingClientRect().top - 10;
      });
    });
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
        retention: "DeepSeek 默认启用上下文缓存，通常在停止使用后数小时至数日内清除。",
        details: "该期限仅适用于上下文缓存，不代表其他数据的保存期限。"
      };
    }
    if (state.modelProvider === "openai") {
      return {
        name: "OpenAI",
        note: "OpenAI",
        retention: "OpenAI 安全监测日志通常保存不超过 30 日，因法律或安全需要可能延长。",
        details: "安全监测日志可能包含输入及输出内容。本应用已关闭响应存储。除非项目主动共享，API 数据默认不用于模型训练。"
      };
    }
    return null;
  }

  function notice() {
    const target = recipient();
    const canSend = target && state.backendState === "ready";
    return `<div class="privacy-facts">
      <section><strong>${text("信息处理范围")}</strong>
        <p>${text("症状、持续时间、年龄及相关病史可能涉及敏感个人信息。本版本仅供虚构病例试用，请勿提交真实身份信息或病历。")}</p></section>
      <section><strong>${text("接收方及用途")}</strong>
        <p>${text(canSend ? "经您单独同意，本应用将必要的问诊内容及上下文加密传输至 " + target.note + "，用于分诊及复核。"
          : "当前未启用在线问诊，预览示例不涉及向模型服务提供方传输信息。")}</p></section>
      <section><strong>${text("信息保存期限")}</strong>
        <p>${text("连续 15 分钟未提交问诊请求，或刷新、关闭页面时，本页记录将自动清除。新建对话保留已有记录。" + (canSend ? target.retention : ""))}</p></section>
    </div>`;
  }

  function policySections() {
    const preview = state.backendState === "degraded";
    const target = preview ? null : recipient();
    const recipientNotice = preview
      ? "本机预览使用预设的虚构病例，无需提供个人信息。预览期间，本应用不调用模型服务，也不读取问诊草稿作为示例内容。"
      : "当前尚未确定模型服务提供方，在线问诊暂不可用。首次提交前，本应用将告知接收方、处理目的及传输范围。";
    const chapters = [
      ["适用范围与敏感个人信息",
        "本政策适用于深港医助本机试用版（以下简称“本应用”）。本应用仅供虚构病例演示，提供初步分诊及就医信息查询服务，不提供医疗诊断、挂号或结算服务。",
        "医疗健康信息属于敏感个人信息，泄露或不当使用可能损害个人权益。本应用可识别并拦截部分身份信息，但无法保证信息匿名化。请勿提交真实病历、姓名、联系方式、证件号码、详细住址或他人个人信息。未成年人应在监护人阅读本政策并同意后，由监护人陪同使用。"],
      ["信息处理目的、方式及范围",
        "未提交的问诊草稿仅暂存于当前页面。经您授权后，本应用处理您提交的症状、持续时间、年龄、相关病史、用药及过敏情况等必要信息，用于补充问诊资料、评估就医紧急程度、提供科室建议及复核结果。一次问诊可能涉及多次模型调用。",
        "就诊类型、试算政策、虚构出生年份、资格选项、就诊日期与科室、账单及余额、医疗券换算率、准备清单、医院及路线选择仅用于本机费用测算、路线估算和进度展示，不自动提供给模型服务提供方或医疗机构。您在问诊对话中另行提交的相关内容将按问诊信息处理。"],
      ["信息接收方与跨境处理",
        target ? "本次问诊的模型服务提供方为 " + target.note + "。经您分别同意处理敏感个人信息及向该接收方提供信息后，本应用通过加密连接传输必要的问诊内容、对话上下文及相关就医资料，用于初步分诊和复核。信息可能涉及跨境传输或境外处理，存在泄露或重新识别个人身份的风险。" : recipientNotice,
        "每次问诊仅使用启动时选定的模型服务。该服务不可用时，本应用不会将问诊信息转交其他模型服务提供方。",
        target ? target.retention + target.details + "撤回本应用授权不直接删除接收方已取得的信息。" : ""],
      ["设备权限与剪贴板使用",
        "本应用默认采用香港西九龙作为示例起点。仅在您选择“使用我的位置”、确认定位用途并授予浏览器相应权限后，本应用才请求单次定位。经纬度保留两位小数，仅在本机用于路线估算，不向模型服务提供方或医院传输。浏览器或操作系统的定位服务可能需要联网。您可通过浏览器设置撤销权限，拒绝定位不影响示例路线的使用。",
        "本应用不申请相机、麦克风或相册权限。仅在您选择“复制准备清单”时，本应用才将清单写入剪贴板，不读取剪贴板中的其他内容。清除页面记录不影响您另行复制或保存的资料。"],
      ["信息保存期限与安全措施",
        "问诊记录、费用预估及出行进度暂存于当前页面内存。自上次提交问诊请求起满 15 分钟未再次提交，或页面刷新、关闭时，本应用清除本页记录。查阅记录、编辑草稿或勾选清单不延长已有记录的保存期限。新建对话将终止当次授权，已生成的记录在上述期限内保留，不作为新对话的上下文。",
        "本机服务仅接受本机访问，校验请求来源和临时授权，不记录访问日志。浏览器异常退出或网络中断时，临时授权自上次有效请求起满 15 分钟失效。浏览器仅持久保存语言及币种偏好。经验证的模型密钥可存储于当前用户的 Windows 凭据管理器，不传递至网页。您可通过启动菜单选项 4 更换或删除密钥。"],
      ["个人信息权利与授权管理",
        "您可在提交前修改内容，或在对话中补充、更正信息。选择“取消”不影响浏览页面，但无法使用需要授权的功能。您可在“问诊记录”中查阅或逐条删除记录。删除当前对话关联的记录将同时终止当次授权。",
        "您可在“隐私保护中心”选择“撤回授权并清空”或“清空本页内容”，经确认后清除本页记录及草稿。撤回授权后，本应用停止基于该授权的后续提交，并丢弃尚未返回的结果。已传输的信息无法通过此操作收回。旧版问诊缓存可在原浏览器的相应站点单独清除。",
        "本应用将核对授权所对应的政策版本和信息接收方。如有变更，须重新确认并授权。如需行使相关权利或对信息处理提出异议，请联系本机试用版提供方的项目负责人。请勿在公开反馈渠道披露健康信息或密钥。"]
    ];
    return `<div class="privacy-policy">
      <div class="policy-lead">
        <div><h3>${text("深港医助隐私政策")}</h3><span>${text("本机试用版 · 2026 年 12 月 27 日生效")}</span></div>
        <button type="button" data-policy-expand>${text("全部展开")}</button>
      </div>
      ${chapters.map(([title, ...paragraphs], idx) => `
        <details class="policy-chapter">
          <summary><span>0${idx+1}</span>${text(title)}</summary>
          ${paragraphs.filter(Boolean).map(line => "<p>" + text(line) + "</p>").join("")}
        </details>`).join("")}
    </div>`;
  }

  function center() {
    const active = services.authorized();
    const status = state.backendState === "degraded" ? "仅预览 · 未连接模型" :
      (active ? "本次已授权" : "尚未授权") + " · " + (state.modelId || "未连接");
    frame("隐私保护中心",
      '<div class="privacy-overview"><strong>' + text(status) + '</strong>' +
      '<span>' + text("本次已提交") + ' ' + state.messages.filter(x => x.role === "user").length +
      '　' + text("本页记录") + ' ' + state.records.length + '</span></div>' +
      notice() + policySections() +
      (hasLegacy() ? '<div class="privacy-old">' + text("当前站点存在旧版问诊缓存，本版本不读取其内容。") +
        button("清除旧版缓存", "legacy", "danger") + '</div>' : ""),
      button("返回", "cancel") + button(active ? "撤回授权并清空" : "清空本页内容", "erase", "danger"));
    dialog.querySelector("[data-erase]").onclick = () => confirmEnd(false);
    dialog.querySelector("[data-legacy]")?.addEventListener("click", () => confirmEnd(true));
  }

  function confirmEnd(legacy) {
    frame(legacy ? "旧版缓存删除确认" : "本页信息清除确认",
      '<p class="privacy-explain">' + text(legacy
        ? "仅删除当前站点旧版留存的问诊记录、小结和费用数据，删除后无法恢复。"
        : "确认后将清除本页对话、草稿、问诊记录及路线信息，并终止当次授权。已向模型服务提供方传输的信息无法通过此操作收回。") + '</p>',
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
    if (!unfinished && !state.inputValue && !state.processing) return start();
    frame("新建对话确认",
      '<p class="privacy-explain">' + text("新建对话将终止当次授权，清除草稿及尚未形成小结的对话内容，并取消显示待返回的结果。已生成的问诊记录在原保存期限内保留。") + '</p>',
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
    frame("个人信息处理告知与授权",
      notice() + '<details class="privacy-more"><summary>' + text("《深港医助隐私政策》全文") +
      '</summary>' + policySections() + '</details>' +
      '<label class="consent-line"><input type="checkbox" id="allowHealth"><span>' +
      text("本人已阅读《深港医助隐私政策》，单独同意深港医助为本次问诊处理医疗健康信息（敏感个人信息）。") + '</span></label>' +
      '<label class="consent-line"><input type="checkbox" id="allowTransfer"><span>' +
      text("本人知悉相关信息可能涉及跨境处理，单独同意深港医助向 " + target.name + " 提供本次问诊所必需的信息。") + '</span></label>' +
      '<p class="consent-error" role="alert"></p>',
      button("取消", "cancel") + button("同意并提交", "authorize", "primary"));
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
    frame("位置信息使用授权",
      '<p class="privacy-explain">' + text("经您同意，本应用将向浏览器请求单次定位，仅在本机使用近似位置估算路线。浏览器定位服务可能需要联网。本应用不向模型服务提供方或医疗机构传输坐标。您也可选择香港西九龙作为示例起点。") + '</p>',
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
           startPreviewTimer: resetTimer, restart, closeConversation };
};
