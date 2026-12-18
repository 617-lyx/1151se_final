/* =========================================================================
   全站共用前端工具（window.UI）
   - UI.toast(訊息, 類型)               右下角提示，取代 alert
   - UI.confirm({...}) / UI.prompt({...}) 對話框，回傳 Promise，取代 confirm / prompt
   - UI.api(url, options)               fetch 包裝：自動帶 JSON、統一錯誤訊息、網路斷線提示、登入逾時導回登入頁
   - UI.busy(button, 文字)              按鈕送出中（防止連點），回傳還原函式
   - UI.localDate(date)                 本地日期 YYYY-MM-DD（不用 toISOString，避免 UTC 跨日）
   - 圖片載入：放在 .img-wrap 裡的 <img> 會自動顯示轉圈圈，載好淡入、失敗顯示提示
   ========================================================================= */
(function () {
  "use strict";

  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  // ---------------------------------------------------------------- toast
  function stack() {
    let el = document.querySelector(".toast-stack");
    if (!el) {
      el = document.createElement("div");
      el.className = "toast-stack";
      el.setAttribute("role", "status");
      el.setAttribute("aria-live", "polite");
      document.body.appendChild(el);
    }
    return el;
  }

  function toast(message, type = "info", ms) {
    const icons = { ok: "", err: "", warn: "", info: "" };
    const t = document.createElement("div");
    t.className = `toast ${type}`;
    t.innerHTML = `<span>${esc(message)}</span><button class="x" aria-label="關閉">✕</button>`;
    const close = () => { t.classList.add("out"); setTimeout(() => t.remove(), 200); };
    t.querySelector(".x").addEventListener("click", close);
    stack().appendChild(t);
    setTimeout(close, ms ?? (type === "err" ? 6000 : 3500));
    return close;
  }

  // ---------------------------------------------------------------- 對話框
  function modal({ title = "", message = "", okText = "確定", cancelText = "取消", danger = false, input = false,
                   placeholder = "", presets = [], defaultValue = "", required = false } = {}) {
    return new Promise((resolve) => {
      const prev = document.activeElement;
      const bg = document.createElement("div");
      bg.className = "ui-modal-bg";
      bg.innerHTML = `
        <div class="ui-modal" role="dialog" aria-modal="true" aria-label="${esc(title || message)}">
          ${title ? `<h3>${esc(title)}</h3>` : ""}
          ${message ? `<p>${esc(message)}</p>` : ""}
          ${input && presets.length ? `<div class="presets">${presets.map((p) => `<button type="button">${esc(p)}</button>`).join("")}</div>` : ""}
          ${input ? `<textarea placeholder="${esc(placeholder)}" maxlength="300">${esc(defaultValue)}</textarea>` : ""}
          <div class="actions">
            ${cancelText ? `<button type="button" class="ui-btn ghost" data-act="cancel">${esc(cancelText)}</button>` : ""}
            <button type="button" class="ui-btn ${danger ? "danger" : "primary"}" data-act="ok">${esc(okText)}</button>
          </div>
        </div>`;
      const ta = bg.querySelector("textarea");
      const done = (val) => {
        document.removeEventListener("keydown", onKey, true);
        bg.remove();
        if (prev && prev.focus) prev.focus();
        resolve(val);
      };
      const ok = () => {
        if (input && required && !ta.value.trim()) { ta.focus(); ta.style.borderColor = "#b3261e"; return; }
        done(input ? ta.value.trim() : true);
      };
      const cancel = () => done(input ? null : false);
      const onKey = (e) => {
        if (e.key === "Escape") { e.stopPropagation(); cancel(); }
        if (e.key === "Enter" && !input) { e.preventDefault(); ok(); }
        if (e.key === "Enter" && input && (e.ctrlKey || e.metaKey)) { e.preventDefault(); ok(); }
      };
      bg.addEventListener("click", (e) => { if (e.target === bg) cancel(); });
      bg.querySelector('[data-act="ok"]').addEventListener("click", ok);
      const c = bg.querySelector('[data-act="cancel"]');
      if (c) c.addEventListener("click", cancel);
      bg.querySelectorAll(".presets button").forEach((b) => b.addEventListener("click", () => {
        ta.value = ta.value ? `${ta.value}；${b.textContent}` : b.textContent;
        ta.focus();
      }));
      document.addEventListener("keydown", onKey, true);
      document.body.appendChild(bg);
      (ta || bg.querySelector('[data-act="ok"]')).focus();
    });
  }
  const confirmDialog = (opts) => modal(typeof opts === "string" ? { message: opts } : opts);
  const promptDialog = (opts) => modal({ ...opts, input: true });
  const alertDialog = (opts) => modal({ ...(typeof opts === "string" ? { message: opts } : opts), cancelText: "" });

  // ---------------------------------------------------------------- API
  async function api(url, opts = {}) {
    const o = { ...opts, headers: { ...(opts.headers || {}) } };
    if (o.json !== undefined) {
      o.body = JSON.stringify(o.json);
      o.headers["Content-Type"] = "application/json";
      delete o.json;
    }
    let res;
    try {
      res = await fetch(url, o);
    } catch (e) {
      const err = new Error(navigator.onLine ? "無法連線到伺服器，請稍後再試" : "目前沒有網路連線，請檢查網路後再試");
      err.network = true;
      throw err;
    }
    let body = null;
    const text = await res.text();
    try { body = text ? JSON.parse(text) : null; } catch (e) { body = null; }
    if (!res.ok) {
      let msg = body && (typeof body.detail === "string" ? body.detail : Array.isArray(body.detail) ? "輸入資料格式不正確" : null);
      if (!msg) msg = { 401: "請先登入", 403: "權限不足", 404: "找不到資料", 409: "資料衝突，請重新整理後再試", 413: "檔案太大", 503: "系統暫時無法使用，請稍後再試" }[res.status] || `系統發生錯誤（${res.status}）`;
      const err = new Error(msg);
      err.status = res.status;
      if (res.status === 401 && !opts.noRedirect) {
        toast("登入已逾時，請重新登入", "warn");
        setTimeout(() => { location.href = `/login?next=${encodeURIComponent(location.pathname + location.search)}`; }, 1200);
      }
      throw err;
    }
    return body;
  }

  // ---------------------------------------------------------------- 按鈕送出中
  function busy(btn, text) {
    if (!btn) return () => {};
    const old = btn.innerHTML;
    btn.disabled = true;
    btn.classList.add("is-busy");
    if (text) btn.textContent = text;
    return () => { btn.disabled = false; btn.classList.remove("is-busy"); btn.innerHTML = old; };
  }

  // ---------------------------------------------------------------- 日期
  function localDate(d = new Date()) {
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  }

  // ---------------------------------------------------------------- 圖片載入狀態
  function markImg(img, ok) {
    const wrap = img.closest && img.closest(".img-wrap");
    if (!wrap) return;
    wrap.classList.toggle("loaded", ok);
    wrap.classList.toggle("failed", !ok);
  }
  document.addEventListener("load", (e) => { if (e.target.tagName === "IMG") markImg(e.target, true); }, true);
  document.addEventListener("error", (e) => { if (e.target.tagName === "IMG") markImg(e.target, false); }, true);
  // 已經從快取載好的圖片不會再觸發 load，補標記一次
  function scanImages(root = document) {
    root.querySelectorAll(".img-wrap > img").forEach((img) => {
      if (img.complete) markImg(img, img.naturalWidth > 0);
    });
  }
  new MutationObserver(() => scanImages()).observe(document.documentElement, { childList: true, subtree: true });

  // ---------------------------------------------------------------- 導覽列（手機版選單、點外面關閉使用者選單）
  document.addEventListener("click", (e) => {
    const t = e.target.closest(".nav-toggle");
    if (t) {
      const nav = t.closest(".app-nav");
      nav.classList.toggle("open");
      t.setAttribute("aria-expanded", nav.classList.contains("open"));
    }
    document.querySelectorAll(".user-menu[open]").forEach((m) => { if (!m.contains(e.target)) m.removeAttribute("open"); });
  });

  // ---------------------------------------------------------------- 表單送出前確認：<form data-confirm="訊息" data-danger>
  document.addEventListener("submit", async (e) => {
    const f = e.target;
    if (!f.matches || !f.matches("form[data-confirm]") || f.dataset.confirmed) return;
    e.preventDefault();
    const ok = await confirmDialog({ title: f.dataset.title || "請確認", message: f.dataset.confirm,
                                     okText: f.dataset.ok || "確定", danger: f.hasAttribute("data-danger") });
    if (!ok) return;
    f.dataset.confirmed = "1";
    const btn = e.submitter || f.querySelector("button[type=submit], button:not([type])");
    if (btn) busy(btn);
    if (e.submitter && e.submitter.name) {   // 保留按下的按鈕名稱與值（例如 action=approve）
      const h = document.createElement("input");
      h.type = "hidden"; h.name = e.submitter.name; h.value = e.submitter.value; f.appendChild(h);
    }
    f.submit();
  }, true);

  // ---------------------------------------------------------------- 離線提示
  function offlineBar(show) {
    let bar = document.querySelector(".offline-bar");
    if (!bar) {
      bar = document.createElement("div");
      bar.className = "offline-bar";
      bar.textContent = "目前沒有網路連線，資料可能不是最新的";
      document.body.appendChild(bar);
    }
    bar.classList.toggle("show", show);
  }
  window.addEventListener("offline", () => offlineBar(true));
  window.addEventListener("online", () => { offlineBar(false); toast("網路已恢復連線", "ok", 2500); });

  window.UI = { toast, confirm: confirmDialog, prompt: promptDialog, alert: alertDialog, api, busy, localDate, esc, scanImages };
})();
