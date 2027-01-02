/* 微羽：登录、保存训练记录、查看训练历史。
 *
 * 不登录也能分析；登录只为了保存历史。每次分析完由用户决定是否保存（只存时间、动作、得分）。
 * 没登录时点“登录并保存”，分析结果先放在 sessionStorage，登录回来后再问一次。
 * 服务端没开通登录（没有签名密钥或登录方式）时，这个文件什么都不显示。
 *
 * 对外：window.WeiyuAccount = { init(), offerSave(report, el) }
 */
(() => {
  "use strict";

  const $ = (s) => document.querySelector(s);
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const TECH = { clear: "高远球", smash: "杀球", serve: "正手发高远球", backhand: "反手高远球" };
  const SOURCE = { google: "Google 登录", wechat: "微信登录", dev: "本地测试登录" };
  const PENDING_KEY = "weiyu.pendingRecord";
  const LOGIN_ERRORS = {
    not_configured: "微信登录还没开通。",
    open_in_wechat: "请在微信里打开这个网页再登录：复制链接，发到微信聊天里点开。",
    state: "登录超时或被打断了，请再点一次登录。",
    denied: "你取消了微信授权，没有登录。",
    snapshot: "请先点页面底部的“使用完整服务”，再点登录。",
    wechat: "微信登录失败了，请稍后再试。",
    google: "Google 登录失败了，请稍后再试。",
    open_in_browser: "微信等 App 的内置浏览器里不能用 Google 登录：请点右上角“···”，选择“在浏览器打开”，再登录。",
  };
  const levelOf = (s) => (s >= 80 ? "good" : s >= 60 ? "ok" : "poor");
  const inWeChat = /micromessenger/i.test(navigator.userAgent);
  // Google 禁止在 App 内置浏览器里登录（微信、LinkedIn、Facebook 等），与服务端的判断一致
  const inApp = /micromessenger|fban|fbav|instagram|linkedinapp|line\/|weibo|dingtalk/i.test(navigator.userAgent);
  const G_LOGO = '<svg class="g-logo" viewBox="0 0 48 48" aria-hidden="true"><path fill="#EA4335" d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z"/><path fill="#4285F4" d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z"/><path fill="#FBBC05" d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z"/><path fill="#34A853" d="M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z"/></svg>';

  const st = { me: null, login: { enabled: false }, filter: "", savedTokens: new Set(), hiddenByHistory: [] };

  // ---------- 小工具 ----------
  async function api(path, opts = {}) {
    const headers = Object.assign({ "X-Weiyu": "1" }, opts.body ? { "Content-Type": "application/json" } : {}, opts.headers || {});
    let res;
    try {
      res = await fetch(path, Object.assign({}, opts, { headers, credentials: "same-origin" }));
    } catch (e) {
      throw new Error("网络连接失败，请稍后再试。");
    }
    let body = null;
    try { body = await res.json(); } catch (e) { /* 非 JSON */ }
    if (!res.ok) {
      const err = new Error((body && body.error) || `请求失败（${res.status}）`);
      err.status = res.status;
      throw err;
    }
    return body;
  }

  let toastTimer = null;
  function toast(msg, ms = 4000) {
    const el = $("#toast");
    el.textContent = msg;
    el.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { el.hidden = true; }, ms);
  }

  function fmtTime(iso) {
    const d = new Date(iso);
    if (isNaN(d)) return "";
    const now = new Date();
    const pad = (n) => String(n).padStart(2, "0");
    const day = d.toDateString() === now.toDateString() ? "今天"
      : `${d.getFullYear() !== now.getFullYear() ? d.getFullYear() + "年" : ""}${d.getMonth() + 1}月${d.getDate()}日`;
    return `${day} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  }

  function avatarHtml(user, size) {
    if (user.avatar) {
      return `<img class="avatar" src="${esc(user.avatar)}" width="${size}" height="${size}" alt="" referrerpolicy="no-referrer">`;
    }
    const ch = (user.nickname || "羽").trim().charAt(0) || "羽";
    return `<span class="avatar avatar-text" style="width:${size}px;height:${size}px">${esc(ch)}</span>`;
  }

  // ---------- 登录 ----------
  function canLogin() {
    return st.login.enabled;
  }

  // 用哪种方式登录：在微信里且配了服务号 → 微信；否则有 Google 就用 Google；再否则微信扫码 / 本地模拟
  function provider() {
    const l = st.login;
    if (inWeChat && l.wechat_mp) return "wechat";
    if (l.google) return "google";
    if (l.wechat_mp || l.wechat_open) return "wechat";
    if (l.dev) return "dev";
    return null;
  }

  function loginButton(label) {
    if (provider() === "google") {
      return `<button type="button" class="btn btn-google" data-login>${G_LOGO}<span>${esc(label.replace("登录", "用 Google 登录"))}</span></button>`;
    }
    const text = provider() === "wechat" ? label.replace("登录", "微信登录") : label;
    return `<button type="button" class="btn btn-primary" data-login>${esc(text)}</button>`;
  }

  function startLogin(pendingReport) {
    if (pendingReport && pendingReport.record_token) {
      try {
        sessionStorage.setItem(PENDING_KEY, JSON.stringify({
          token: pendingReport.record_token, technique: pendingReport.technique,
          score: pendingReport.overall_score, at: pendingReport.analyzed_at,
        }));
      } catch (e) { /* 隐私模式下存不了，登录回来就不再提示 */ }
    }
    const p = provider();
    if (p === "google") {
      if (inApp) { toast(LOGIN_ERRORS.open_in_browser, 8000); return; }
      location.href = "/auth/google/login";
    } else if (p === "wechat") {
      if (st.login.wechat_mp && !st.login.wechat_open && !inWeChat) { toast(LOGIN_ERRORS.open_in_wechat, 7000); return; }
      location.href = "/auth/wechat/login";
    } else if (p === "dev") {
      const name = prompt("本地测试登录：输入一个昵称", "测试球友");
      if (name) location.href = `/auth/dev/login?name=${encodeURIComponent(name)}`;
    }
  }

  function renderAccountChip() {
    const el = $("#account");
    if (!canLogin()) { el.hidden = true; return; }
    el.hidden = false;
    if (st.me) {
      el.innerHTML = `<a class="account-btn" href="#history" aria-label="我的训练记录">${avatarHtml(st.me, 30)}<span>记录</span></a>`;
    } else {
      el.innerHTML = `<button type="button" class="account-btn" data-login>登录</button>`;
      el.querySelector("[data-login]").addEventListener("click", () => startLogin(null));
    }
  }

  // ---------- 保存这次训练 ----------
  function offerSave(report, el) {
    if (!el) return;
    if (!canLogin() || !report.record_token) { el.hidden = true; return; }
    el.hidden = false;
    const what = `${esc(report.technique_name)} · <b>${report.overall_score}</b> 分`;
    if (st.savedTokens.has(report.record_token)) {
      el.innerHTML = savedHtml(what);
      return;
    }
    if (st.me) {
      el.innerHTML = `
        <div class="save-text"><h2>保存这次训练？</h2><p>${what}｜只记时间、动作和得分，不存视频。</p></div>
        <div class="save-actions">
          <button type="button" class="btn btn-primary" data-save>保存</button>
          <button type="button" class="btn btn-ghost" data-skip>不保存</button>
        </div>`;
      el.querySelector("[data-save]").addEventListener("click", () => save(report.record_token, el, what));
    } else {
      const inAppHint = provider() === "google" && inApp
        ? `<p class="save-hint">在微信等 App 里打开的网页不能用 Google 登录，请先点右上角“···”选择“在浏览器打开”。</p>` : "";
      el.innerHTML = `
        <div class="save-text"><h2>想留下这次的成绩？</h2><p>${what}｜登录后可以保存，只记时间、动作和得分。</p>${inAppHint}</div>
        <div class="save-actions${provider() === "google" ? " stack" : ""}">
          ${loginButton("登录并保存")}
          <button type="button" class="btn btn-ghost" data-skip>不保存</button>
        </div>`;
      el.querySelector("[data-login]").addEventListener("click", () => startLogin(report));
    }
    el.querySelector("[data-skip]").addEventListener("click", () => {
      el.innerHTML = `<p class="save-done muted">这次没有保存。</p>`;
    });
  }

  function savedHtml(what) {
    return `<p class="save-done"><span class="tick" aria-hidden="true">✓</span>已保存 ${what}　<a href="#history">查看训练记录</a></p>`;
  }

  async function save(token, el, what) {
    const btn = el.querySelector("[data-save]");
    if (btn) btn.disabled = true;
    try {
      await api("/api/history", { method: "POST", body: JSON.stringify({ record_token: token }) });
      st.savedTokens.add(token);
      el.innerHTML = savedHtml(what);
    } catch (e) {
      if (btn) btn.disabled = false;
      toast(e.message);
    }
  }

  function renderPending() {
    const el = $("#pending");
    let p = null;
    try { p = JSON.parse(sessionStorage.getItem(PENDING_KEY) || "null"); } catch (e) { p = null; }
    if (!p || !st.me || !canLogin()) { el.hidden = true; return; }
    const what = `${esc(TECH[p.technique] || "")} · <b>${Number(p.score)}</b> 分`;
    el.hidden = false;
    el.innerHTML = `
      <div class="save-text"><h2>刚才的训练还没保存</h2><p>${what}｜${esc(fmtTime(p.at))}</p></div>
      <div class="save-actions">
        <button type="button" class="btn btn-primary" data-save>保存</button>
        <button type="button" class="btn btn-ghost" data-skip>不保存</button>
      </div>`;
    const clear = () => { try { sessionStorage.removeItem(PENDING_KEY); } catch (e) { /* ignore */ } };
    el.querySelector("[data-save]").addEventListener("click", async () => {
      await save(p.token, el, what);
      if (st.savedTokens.has(p.token)) clear();
    });
    el.querySelector("[data-skip]").addEventListener("click", () => { clear(); el.hidden = true; });
  }

  // ---------- 训练记录 ----------
  const MAIN_VIEWS = ["#gate", "#pending", "#setup", "#busy", "#failure", "#report"];

  function enterHistory() {
    if (!st.me) { location.hash = ""; if (canLogin()) startLogin(null); return; }
    st.hiddenByHistory = MAIN_VIEWS.filter((s) => !$(s).hidden);
    MAIN_VIEWS.forEach((s) => { $(s).hidden = true; });
    $("#history").hidden = false;
    document.querySelectorAll("#report video").forEach((v) => v.pause());
    window.scrollTo({ top: 0 });
    loadHistory();
  }

  function leaveHistory() {
    if ($("#history").hidden) return;
    $("#history").hidden = true;
    (st.hiddenByHistory.length ? st.hiddenByHistory : ["#setup"]).forEach((s) => { $(s).hidden = false; });
    st.hiddenByHistory = [];
  }

  function route() {
    if (location.hash === "#history") enterHistory(); else leaveHistory();
  }

  async function loadHistory() {
    const el = $("#history");
    if (!el.innerHTML) el.innerHTML = `<div class="card"><p class="muted">正在读取训练记录…</p></div>`;
    try {
      const q = st.filter ? `?technique=${st.filter}` : "";
      renderHistory(await api(`/api/history${q}`));
    } catch (e) {
      if (e.status === 401) { st.me = null; renderAccountChip(); location.hash = ""; toast("登录已过期，请重新登录。"); return; }
      el.innerHTML = `<div class="card failure"><p>${esc(e.message)}</p></div>`;
    }
  }

  function trend(records) {
    const pts = records.slice(0, 30).reverse();  // 最近 30 次，时间从左到右
    if (pts.length < 2) return "";
    const scores = pts.map((r) => r.score);
    // 纵轴按数据范围缩放（并始终包含 80 分参考线），分数变化才看得出来
    const lo = Math.max(0, Math.min(...scores, 80) - 6);
    const hi = Math.min(100, Math.max(...scores, 80) + 6);
    const W = 300, H = 96, padX = 22, padY = 12;
    const y = (s) => H - padY - ((s - lo) / Math.max(1, hi - lo)) * (H - 2 * padY);
    const xy = pts.map((r, i) => [padX + (i * (W - 2 * padX)) / (pts.length - 1), y(r.score)]);
    const line = xy.map(([px, py]) => `${px.toFixed(1)},${py.toFixed(1)}`).join(" ");
    const dots = xy.map(([px, py], i) => `<circle cx="${px.toFixed(1)}" cy="${py.toFixed(1)}" r="3.2" class="lv-${levelOf(pts[i].score)}"/>`).join("");
    const first = xy[0], last = xy[xy.length - 1];
    return `
      <figure class="trend">
        <svg viewBox="0 0 ${W} ${H}" role="img" aria-label="最近 ${pts.length} 次得分，从 ${scores[0]} 分到 ${scores[scores.length - 1]} 分">
          <line x1="${padX}" x2="${W - padX}" y1="${y(80).toFixed(1)}" y2="${y(80).toFixed(1)}" class="trend-ref"/>
          <text x="${W - padX + 3}" y="${(y(80) + 3).toFixed(1)}" class="trend-ref-label">80</text>
          <polyline points="${line}" class="trend-line"/>${dots}
          <text x="${first[0].toFixed(1)}" y="${(first[1] - 7).toFixed(1)}" class="trend-label" text-anchor="middle">${scores[0]}</text>
          <text x="${last[0].toFixed(1)}" y="${(last[1] - 7).toFixed(1)}" class="trend-label" text-anchor="middle">${scores[scores.length - 1]}</text>
        </svg>
        <figcaption>最近 ${pts.length} 次得分走势</figcaption>
      </figure>`;
  }

  function renderHistory(h) {
    const el = $("#history");
    const u = st.me;
    const chips = [["", "全部", h.total]].concat(Object.keys(TECH).map((k) => [k, TECH[k], h.counts[k] || 0]))
      .map(([k, name, n]) => `
        <label class="chip"><input type="radio" name="hist-filter" value="${k}"${st.filter === k ? " checked" : ""}>
          <span>${esc(name)}<em>${n}</em></span></label>`).join("");
    const s = h.stats;
    const stats = s.count ? `
      <div class="hist-stats">
        <div><b>${s.count}</b><span>次</span></div>
        <div><b class="lv-${levelOf(s.best)}">${s.best}</b><span>最高分</span></div>
        <div><b>${s.average}</b><span>平均分</span></div>
      </div>` : "";
    const rows = h.records.map((r) => `
      <li class="rec" data-id="${esc(r.id)}">
        <div class="rec-main">
          <span class="rec-time">${esc(fmtTime(r.time))}</span>
          ${st.filter ? "" : `<span class="rec-tech">${esc(TECH[r.technique] || r.technique)}</span>`}
        </div>
        <span class="rec-score lv-${levelOf(r.score)}">${r.score}<small>分</small></span>
        <button type="button" class="rec-del" data-del aria-label="删除这条记录">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 7h12M10 7V5h4v2M8 7l1 12h6l1-12"/></svg>
        </button>
        <div class="rec-confirm" hidden>
          <span>删除这条记录？</span>
          <button type="button" class="btn-link danger" data-yes>删除</button>
          <button type="button" class="btn-link" data-no>取消</button>
        </div>
      </li>`).join("");
    const empty = h.total === 0
      ? `<p class="hist-empty">还没有记录。分析完一段视频后点“保存”，记录就会出现在这里。</p>`
      : (h.records.length ? "" : `<p class="hist-empty">这个动作还没有记录。</p>`);

    el.innerHTML = `
      <a class="btn btn-ghost btn-block again" href="#">返回</a>
      <section class="card">
        <div class="me">
          ${avatarHtml(u, 48)}
          <div class="me-text"><div class="me-name">${esc(u.nickname)}</div>
            <div class="muted">用户名 ${esc(u.username)}｜${esc(SOURCE[u.source] || u.source)}</div></div>
        </div>
      </section>
      <section class="card">
        <h2>我的训练记录</h2>
        <div class="chips" role="radiogroup" aria-label="按动作类型筛选">${chips}</div>
        ${stats}
        ${st.filter ? trend(h.records) : ""}
        ${empty}
        <ul class="recs">${rows}</ul>
      </section>
      <section class="card acct">
        <p class="muted">微羽只保存你的用户名、昵称、头像、登录方式，以及你选择保存的训练记录（时间、动作、得分），不保存视频。</p>
        <div class="acct-actions">
          <button type="button" class="btn btn-ghost" data-logout>退出登录</button>
          <button type="button" class="btn-link danger" data-delete-account>删除账号和全部记录</button>
        </div>
        <div class="acct-confirm" hidden>
          <p>确定删除账号吗？你的 ${h.total} 条训练记录会一起删除，无法恢复。</p>
          <div class="acct-actions">
            <button type="button" class="btn btn-danger" data-delete-yes>确定删除</button>
            <button type="button" class="btn btn-ghost" data-delete-no>取消</button>
          </div>
        </div>
      </section>`;

    el.querySelectorAll('input[name="hist-filter"]').forEach((r) => r.addEventListener("change", () => {
      st.filter = r.value;
      loadHistory();
    }));
    el.querySelectorAll(".rec").forEach((li) => {
      const confirmBox = li.querySelector(".rec-confirm");
      li.querySelector("[data-del]").addEventListener("click", () => { confirmBox.hidden = false; });
      li.querySelector("[data-no]").addEventListener("click", () => { confirmBox.hidden = true; });
      li.querySelector("[data-yes]").addEventListener("click", async () => {
        try {
          await api(`/api/history/${li.dataset.id}`, { method: "DELETE" });
          loadHistory();
        } catch (e) { toast(e.message); }
      });
    });
    el.querySelector("[data-logout]").addEventListener("click", async () => {
      try { await api("/api/logout", { method: "POST" }); } catch (e) { /* 忽略 */ }
      st.me = null;
      renderAccountChip();
      location.hash = "";
      toast("已退出登录。");
    });
    const confirmAcct = el.querySelector(".acct-confirm");
    el.querySelector("[data-delete-account]").addEventListener("click", () => { confirmAcct.hidden = false; });
    el.querySelector("[data-delete-no]").addEventListener("click", () => { confirmAcct.hidden = true; });
    el.querySelector("[data-delete-yes]").addEventListener("click", async () => {
      try {
        await api("/api/me", { method: "DELETE" });
        st.me = null;
        renderAccountChip();
        location.hash = "";
        toast("账号和全部训练记录已删除。");
      } catch (e) { toast(e.message); }
    });
  }

  // ---------- 启动 ----------
  async function init() {
    const url = new URL(location.href);
    const loginOk = url.searchParams.get("login") === "ok";
    const loginErr = url.searchParams.get("login_error");
    if (loginOk || loginErr) {
      url.searchParams.delete("login");
      url.searchParams.delete("login_error");
      history.replaceState(null, "", url.pathname + url.search + url.hash);
    }
    try {
      const r = await api("/api/me");
      st.me = r.user;
      st.login = r.login || { enabled: false };
    } catch (e) {
      st.login = { enabled: false };
    }
    if (!canLogin()) return;
    renderAccountChip();
    if (loginOk && st.me) toast(`已登录：${st.me.nickname}`);
    if (loginErr) toast(LOGIN_ERRORS[loginErr] || "登录失败，请再试一次。", 7000);
    renderPending();
    window.addEventListener("hashchange", route);
    route();
  }

  window.WeiyuAccount = { init, offerSave };
})();
