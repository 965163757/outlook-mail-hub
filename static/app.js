(() => {
  const state = {
    offset: 0,
    limit: 60,
    total: 0,
    query: "",
    folder: "inbox",
    selectedEmail: "",
    messages: [],
    selectedMsgIdx: -1,
    viewMode: "html",
    reqSeq: 0,
  };

  const AVATAR_PALETTE = [
    "#2563eb", "#0891b2", "#059669", "#7c3aed",
    "#db2777", "#ea580c", "#4f46e5", "#0d9488",
  ];
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s || "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", "\"": "&quot;", "'": "&#39;",
  }[c]));

  function avatarColor(seed) {
    let h = 0;
    for (let i = 0; i < seed.length; i++) h = (h * 31 + seed.charCodeAt(i)) >>> 0;
    return AVATAR_PALETTE[h % AVATAR_PALETTE.length];
  }

  function initials(text) {
    const clean = String(text || "?").trim();
    return (clean[0] || "?").toUpperCase();
  }

  function toast(msg, isErr = false) {
    const el = document.createElement("div");
    el.className = isErr ? "toast err" : "toast";
    el.textContent = msg;
    $("toastWrap").appendChild(el);
    setTimeout(() => el.remove(), 2600);
  }

  function setStatus(msg, mode = "ok") {
    $("globalStatus").textContent = msg;
    $("statusDot").className = mode === "busy" ? "dot busy" : mode === "err" ? "dot err" : "dot";
  }

  async function copyText(text, label) {
    try {
      await navigator.clipboard.writeText(text);
      toast(`已复制${label || ""}`);
    } catch {
      toast("复制失败，请检查浏览器剪贴板权限", true);
    }
  }
  const SUN_SVG = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="4"></circle><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"></path></svg>`;
  const MOON_SVG = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z"></path></svg>`;
  const COPY_SVG = `<svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2"><rect x="9" y="9" width="13" height="13" rx="2"></rect><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"></path></svg>`;

  function applyTheme(theme) {
    document.documentElement.setAttribute("data-theme", theme);
    localStorage.setItem("omh_theme", theme);
    $("btnTheme").innerHTML = theme === "dark" ? SUN_SVG : MOON_SVG;
  }

  function formatTime(iso) {
    if (!iso) return "";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return String(iso).slice(0, 16);
    const now = new Date();
    const pad = (n) => String(n).padStart(2, "0");
    if (d.toDateString() === now.toDateString()) {
      return `${pad(d.getHours())}:${pad(d.getMinutes())}`;
    }
    return `${d.getFullYear() === now.getFullYear() ? "" : d.getFullYear() + "/"}${pad(d.getMonth() + 1)}/${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  }

  function buildApiUrl(endpoint) {
    const email = state.selectedEmail || "example@outlook.com";
    const qs = new URLSearchParams({
      email,
      folder: state.folder,
      protocol: $("protoSel").value,
    });
    if (endpoint === "/api/mail") qs.set("limit", $("msgLimit").value || "20");
    const kw = $("msgKeyword").value.trim();
    if (kw) qs.set("q", kw);
    return `${location.origin}${endpoint}?${qs}`;
  }

  async function loadAccounts() {
    const qs = new URLSearchParams({ q: state.query, offset: state.offset, limit: state.limit });
    const res = await fetch(`/api/accounts?${qs}`);
    const data = await res.json();
    state.total = data.total || 0;
    $("totalBadge").textContent = `${state.total.toLocaleString()} 个邮箱`;
    const cur = state.total ? Math.floor(state.offset / state.limit) + 1 : 0;
    const max = state.total ? Math.ceil(state.total / state.limit) : 0;
    $("pageInfo").textContent = `第 ${cur} / ${max} 页`;
    $("btnPrev").disabled = state.offset <= 0;
    $("btnNext").disabled = state.offset + state.limit >= state.total;

    const list = $("accList");
    if (!data.items || !data.items.length) {
      list.innerHTML = `<div class="empty-state"><div class="empty-title">未找到匹配邮箱</div></div>`;
      return;
    }
    list.innerHTML = data.items.map((a) => `
      <div class="acc-card ${a.email === state.selectedEmail ? "active" : ""}" data-email="${esc(a.email)}">
        <div class="avatar" style="background:${avatarColor(a.email)}">${esc(initials(a.email))}</div>
        <div class="acc-meta">
          <div class="acc-name" title="${esc(a.email)}">${esc(a.email)}</div>
          <div class="acc-sub"><span>#${a.index}</span><span>·</span><span>OAuth2</span></div>
        </div>
        <button class="btn ghost icon-only acc-copy" data-copy="${esc(a.email)}" title="复制邮箱">${COPY_SVG}</button>
      </div>
    `).join("");

    list.querySelectorAll(".acc-card").forEach((card) => {
      card.onclick = (e) => {
        const copyBtn = e.target.closest("[data-copy]");
        if (copyBtn) {
          e.stopPropagation();
          copyText(copyBtn.dataset.copy, `邮箱 ${copyBtn.dataset.copy}`);
          return;
        }
        selectAccount(card.dataset.email);
      };
    });
  }
  async function selectAccount(email) {
    state.selectedEmail = email;
    document.querySelectorAll(".acc-card").forEach((el) => {
      el.classList.toggle("active", el.dataset.email === email);
    });
    await fetchMessages();
  }

  async function fetchMessages() {
    if (!state.selectedEmail) return;
    const seq = ++state.reqSeq;
    setStatus(`正在拉取 ${state.selectedEmail}...`, "busy");
    $("msgList").innerHTML = `<div class="skeleton"></div><div class="skeleton"></div><div class="skeleton"></div><div class="skeleton"></div>`;
    try {
      const res = await fetch(buildApiUrl("/api/mail"));
      const data = await res.json();
      if (seq !== state.reqSeq) return;
      if (!res.ok || !data.ok) throw new Error(data.error || `HTTP ${res.status}`);
      state.messages = data.messages || [];
      state.selectedMsgIdx = -1;
      setStatus(`${state.selectedEmail} · ${state.messages.length} 封 (${data.protocol.toUpperCase()})`, "ok");
      renderMessages();
      if (state.messages.length) {
        selectMessage(0);
      } else {
        $("readerShell").innerHTML = `<div class="empty-state"><div class="empty-title">当前目录为空</div><div class="empty-sub">${esc(state.selectedEmail)} 在此文件夹中没有匹配的邮件</div></div>`;
      }
    } catch (err) {
      if (seq !== state.reqSeq) return;
      setStatus(`拉取失败: ${err.message}`, "err");
      toast(`拉取失败: ${err.message}`, true);
      $("msgList").innerHTML = `<div class="empty-state"><div class="empty-title" style="color:var(--err)">拉取失败</div><div class="empty-sub">${esc(err.message)}</div></div>`;
    }
  }

  function renderMessages() {
    const box = $("msgList");
    if (!state.messages.length) {
      box.innerHTML = `<div class="empty-state"><div class="empty-title">没有匹配的邮件</div></div>`;
      return;
    }
    box.innerHTML = state.messages.map((m, idx) => {
      const sender = m.from_name || m.from_email || "未知发件人";
      const codes = (m.codes || []).map((c) => `<span class="otp-chip" data-otp="${esc(c)}" title="点击复制验证码">验证码 ${esc(c)}</span>`).join("");
      return `
        <div class="msg-card ${idx === state.selectedMsgIdx ? "active" : ""}" data-idx="${idx}">
          <div class="msg-top">
            <span class="msg-from">${esc(sender)}</span>
            <span class="msg-time">${esc(formatTime(m.received_at))}</span>
          </div>
          <div class="msg-subj">${esc(m.subject || "(无主题)")}</div>
          <div class="msg-prev">${esc(m.preview || m.body_text || "")}</div>
          ${codes ? `<div class="code-row">${codes}</div>` : ""}
        </div>
      `;
    }).join("");

    box.querySelectorAll(".msg-card").forEach((el) => {
      el.onclick = (e) => {
        const otp = e.target.closest("[data-otp]");
        if (otp) {
          e.stopPropagation();
          copyText(otp.dataset.otp, `验证码 ${otp.dataset.otp}`);
          return;
        }
        selectMessage(Number(el.dataset.idx));
      };
    });
  }
  function selectMessage(idx) {
    state.selectedMsgIdx = idx;
    document.querySelectorAll(".msg-card").forEach((el) => {
      el.classList.toggle("active", Number(el.dataset.idx) === idx);
    });
    const m = state.messages[idx];
    if (!m) return;

    const senderName = m.from_name || m.from_email || "未知发件人";
    const codesHtml = (m.codes || []).map(
      (c) => `<button class="otp-chip" data-otp="${esc(c)}">${COPY_SVG} 复制验证码 ${esc(c)}</button>`
    ).join("");

    const shell = $("readerShell");
    shell.innerHTML = `
      <div class="reader-head">
        <h2 class="reader-subject">${esc(m.subject || "(无主题)")}</h2>
        <div class="reader-meta-row">
          <div class="sender-box">
            <div class="avatar" style="background:${avatarColor(senderName)}">${esc(initials(senderName))}</div>
            <div class="sender-info">
              <div class="sender-name">${esc(senderName)}</div>
              <div class="sender-email">${esc(m.from_email || "")} · ${esc(formatTime(m.received_at))}</div>
            </div>
          </div>
          <div class="reader-tools">
            <span class="proto-tag">${esc(m.protocol || "graph")}</span>
            <button class="btn" id="btnToggleMode">${state.viewMode === "html" ? "纯文本视图" : "HTML 富文本"}</button>
          </div>
        </div>
        ${codesHtml ? `<div class="code-row" style="margin-top:12px">${codesHtml}</div>` : ""}
      </div>
      <div class="reader-body" id="readerBody"></div>
    `;

    shell.querySelectorAll("[data-otp]").forEach((btn) => {
      btn.onclick = () => copyText(btn.dataset.otp, `验证码 ${btn.dataset.otp}`);
    });
    $("btnToggleMode").onclick = () => {
      state.viewMode = state.viewMode === "html" ? "text" : "html";
      selectMessage(idx);
    };

    const bodyEl = $("readerBody");
    if (state.viewMode === "html" && m.body_html) {
      const iframe = document.createElement("iframe");
      iframe.setAttribute("sandbox", "allow-same-origin");
      iframe.srcdoc = m.body_html;
      bodyEl.appendChild(iframe);
    } else {
      const pre = document.createElement("pre");
      pre.textContent = m.body_text || m.preview || "(空正文)";
      bodyEl.appendChild(pre);
    }
  }

  let searchTimer = null;
  $("accSearch").oninput = (e) => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => {
      state.query = e.target.value;
      state.offset = 0;
      loadAccounts();
    }, 160);
  };

  document.addEventListener("keydown", (e) => {
    if (e.key === "/" && !["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName)) {
      e.preventDefault();
      $("accSearch").focus();
    }
  });

  $("folderTabs").querySelectorAll(".tab").forEach((tab) => {
    tab.onclick = () => {
      state.folder = tab.dataset.folder;
      $("folderTabs").querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t === tab));
      fetchMessages();
    };
  });

  $("btnPrev").onclick = () => { state.offset = Math.max(0, state.offset - state.limit); loadAccounts(); };
  $("btnNext").onclick = () => { if (state.offset + state.limit < state.total) { state.offset += state.limit; loadAccounts(); } };
  $("btnFetch").onclick = fetchMessages;
  $("protoSel").onchange = fetchMessages;
  $("msgLimit").onchange = fetchMessages;
  $("msgKeyword").onkeydown = (e) => { if (e.key === "Enter") fetchMessages(); };

  $("btnTheme").onclick = () => {
    const cur = document.documentElement.getAttribute("data-theme") || "light";
    applyTheme(cur === "dark" ? "light" : "dark");
  };

  $("btnApiModal").onclick = () => {
    const listUrl = buildApiUrl("/api/mail");
    const latestUrl = buildApiUrl("/api/mail/latest");
    $("apiListUrl").textContent = listUrl;
    $("apiLatestUrl").textContent = latestUrl;
    $("apiCurl").textContent = `curl "${latestUrl}"`;
    $("apiDlg").showModal();
  };
  $("btnApiClose").onclick = () => $("apiDlg").close();
  $("btnCopyList").onclick = () => copyText($("apiListUrl").textContent, "邮件列表 API");
  $("btnCopyLatest").onclick = () => copyText($("apiLatestUrl").textContent, "最新邮件 API");

  $("btnReload").onclick = async () => {
    const res = await fetch("/api/accounts/reload", { method: "POST" });
    const data = await res.json();
    toast(`已重载文件，共 ${data.total} 个邮箱`);
    loadAccounts();
  };

  $("btnImport").onclick = () => $("importDlg").showModal();
  $("btnImportClose").onclick = () => $("importDlg").close();
  $("btnImportCancel").onclick = () => $("importDlg").close();
  $("btnImportSubmit").onclick = async () => {
    const lines = $("importText").value;
    const persist = $("importPersist").checked;
    const res = await fetch("/api/accounts/import", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ lines, persist }),
    });
    const data = await res.json();
    $("importDlg").close();
    $("importText").value = "";
    toast(`导入完成：新增 ${data.added}，重复 ${data.skipped}，无效 ${data.invalid}`);
    loadAccounts();
  };

  applyTheme(localStorage.getItem("omh_theme") || "light");
  loadAccounts();
})();
