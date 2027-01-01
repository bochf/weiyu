/* 微羽前端：选视频 → 分片上传 → 请求分析 → 渲染报告。无构建步骤。 */
(() => {
  "use strict";

  const $ = (sel) => document.querySelector(sel);
  const CODE_KEY = "weiyu.accessCode";
  const TECH_NAMES = { clear: "高远球", smash: "杀球", serve: "正手发高远球", backhand: "反手高远球" };

  const state = {
    config: { access_code_required: false, chunk_bytes: 8 << 20, max_upload_bytes: 200 << 20 },
    file: null,
    objectUrl: null,
    code: "",
  };

  // ---------- 小工具 ----------
  const show = (id, on = true) => { $(id).hidden = !on; };
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const fmtMB = (b) => (b / 1048576).toFixed(b < 10485760 ? 1 : 0) + " MB";
  const radio = (name) => document.querySelector(`input[name="${name}"]:checked`).value;
  const levelOf = (s) => (s >= 80 ? "good" : s >= 60 ? "ok" : "poor");
  const levelColor = { good: "#1f9e7a", ok: "#e4a12a", poor: "#e0483d" };

  class HttpError extends Error {
    constructor(message, status, body) { super(message); this.status = status; this.body = body; }
  }

  async function api(path, opts = {}) {
    const headers = Object.assign({}, opts.headers || {});
    if (state.code) headers["X-Access-Code"] = encodeURIComponent(state.code);
    let res;
    try {
      res = await fetch(path, Object.assign({}, opts, { headers }));
    } catch (e) {
      throw new HttpError("网络连接失败。请检查网络后重试。", 0);
    }
    let body = null;
    try { body = await res.json(); } catch (e) { /* 非 JSON */ }
    if (!res.ok) {
      const msg = (body && body.error) || (res.status === 429
        ? "请求太频繁了，请稍后再试。"
        : res.status === 413 ? "视频太大了。请只录 5–15 秒，或在相机设置里改用 1080p。"
        : `服务器返回错误（${res.status}）。请稍后重试。`);
      throw new HttpError(msg, res.status, body);
    }
    return body;
  }

  // ---------- 访问口令 ----------
  function initCode() {
    const url = new URL(location.href);
    const fromUrl = url.searchParams.get("code");
    if (fromUrl) {
      localStorage.setItem(CODE_KEY, fromUrl);
      url.searchParams.delete("code");
      history.replaceState(null, "", url.pathname + url.search + url.hash);
    }
    try { state.code = localStorage.getItem(CODE_KEY) || ""; } catch (e) { state.code = ""; }
  }

  function showGate(message) {
    show("#gate", true);
    show("#setup", false);
    $("#gate-error").hidden = !message;
    $("#gate-error").textContent = message || "";
    $("#gate-input").focus();
  }

  $("#gate-form").addEventListener("submit", (e) => {
    e.preventDefault();
    state.code = $("#gate-input").value.trim();
    try { localStorage.setItem(CODE_KEY, state.code); } catch (e2) { /* 隐私模式 */ }
    show("#gate", false);
    show("#setup", true);
  });

  // ---------- 选视频 ----------
  function onPick(e) {
    const file = e.target.files && e.target.files[0];
    e.target.value = ""; // 允许重复选同一个文件
    if (!file) return;
    if (file.type && !file.type.startsWith("video/")) {
      alertWarn("这不是视频文件。请选择手机录的视频（MP4 或 MOV）。");
      return;
    }
    state.file = file;
    if (state.objectUrl) URL.revokeObjectURL(state.objectUrl);
    state.objectUrl = URL.createObjectURL(file);
    const v = $("#preview-video");
    v.src = state.objectUrl;
    show("#preview", true);
    $("#preview-meta").textContent = `${file.name || "录制的视频"}｜${fmtMB(file.size)}`;
    $("#preview-warn").hidden = true;
    if (file.size > state.config.max_upload_bytes) {
      alertWarn(`视频有 ${fmtMB(file.size)}，超过上限 ${fmtMB(state.config.max_upload_bytes)}。请剪短或用 1080p 重新录制。`);
      setStart(false, "视频太大，换一段再试");
      return;
    }
    setStart(true, "大约需要 10–20 秒");
  }

  function alertWarn(msg) {
    $("#preview-warn").textContent = msg;
    $("#preview-warn").hidden = false;
    show("#preview", true);
  }

  $("#preview-video").addEventListener("loadedmetadata", (e) => {
    const d = e.target.duration;
    if (!isFinite(d) || !state.file) return;
    $("#preview-meta").textContent = `${state.file.name || "录制的视频"}｜${d.toFixed(1)} 秒｜${fmtMB(state.file.size)}`;
    if (d < 2) alertWarn("视频不到 2 秒，可能录不全一次击球。建议 5–15 秒。");
    else if (d > 30) alertWarn(`视频有 ${Math.round(d)} 秒，只会分析前 30 秒。建议剪到 5–15 秒。`);
  });

  function setStart(enabled, hint) {
    $("#start").disabled = !enabled;
    $("#start-hint").textContent = hint;
  }

  $("#record-input").addEventListener("change", onPick);
  $("#album-input").addEventListener("change", onPick);

  // ---------- 上传 + 分析 ----------
  function putChunk(uploadId, offset, blob, onProgress) {
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open("PUT", `/api/uploads/${uploadId}?offset=${offset}`);
      xhr.setRequestHeader("Content-Type", "application/octet-stream");
      if (state.code) xhr.setRequestHeader("X-Access-Code", encodeURIComponent(state.code));
      xhr.upload.onprogress = (ev) => { if (ev.lengthComputable) onProgress(ev.loaded); };
      xhr.onload = () => {
        let body = null;
        try { body = JSON.parse(xhr.responseText); } catch (e) { /* ignore */ }
        if (xhr.status >= 200 && xhr.status < 300) resolve(body);
        else reject(new HttpError((body && body.error) || `上传失败（${xhr.status}）`, xhr.status, body));
      };
      xhr.onerror = () => reject(new HttpError("上传时网络中断。请检查网络后重试。", 0));
      xhr.send(blob);
    });
  }

  async function upload(file) {
    const { upload_id } = await api("/api/uploads", { method: "POST" });
    const size = file.size;
    const chunk = state.config.chunk_bytes;
    let offset = 0;
    let retries = 0;
    while (offset < size) {
      const end = Math.min(size, offset + chunk);
      try {
        const r = await putChunk(upload_id, offset, file.slice(offset, end), (loaded) => {
          setBusy("正在上传视频", `${fmtMB(offset + loaded)} / ${fmtMB(size)}`, (offset + loaded) / size);
        });
        offset = r.received;
        retries = 0;
      } catch (e) {
        if (e.status === 409 && e.body && typeof e.body.received === "number") {
          offset = e.body.received; // 服务器已经收到的位置，从那里续传
        } else if (e.status === 0 && retries < 3) {
          retries += 1;
          await new Promise((r) => setTimeout(r, 800 * retries));
        } else {
          throw e;
        }
      }
    }
    return upload_id;
  }

  function setBusy(title, detail, fraction) {
    $("#busy-title").textContent = title;
    $("#busy-detail").textContent = detail;
    const bar = $("#busy-bar");
    if (fraction == null) {
      bar.classList.add("indeterminate");
      bar.style.width = "";
    } else {
      bar.classList.remove("indeterminate");
      bar.style.width = Math.max(3, Math.round(fraction * 100)) + "%";
    }
  }

  let ticking = null;
  async function start() {
    if (!state.file) return;
    const technique = radio("technique");
    const hand = radio("hand");
    show("#setup", false);
    show("#failure", false);
    show("#report", false);
    show("#busy", true);
    setBusy("正在上传视频", `0 / ${fmtMB(state.file.size)}`, 0);
    window.scrollTo({ top: 0, behavior: "smooth" });

    try {
      let uploadId = await upload(state.file);
      const t0 = Date.now();
      setBusy(`正在分析${TECH_NAMES[technique]}`, "识别人体关键点、检出击球…通常需要 10–20 秒", null);
      ticking = setInterval(() => {
        const s = Math.round((Date.now() - t0) / 1000);
        $("#busy-detail").textContent = s < 25
          ? `识别人体关键点、检出击球…已用 ${s} 秒`
          : `视频较长或有人在排队，请再等等…已用 ${s} 秒`;
      }, 1000);
      let report;
      try {
        report = await api("/api/analyze", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ upload_id: uploadId, technique, hand }),
        });
      } catch (e) {
        if (e.status === 404) { // 服务器重启导致上传丢失：自动重传一次
          clearInterval(ticking);
          uploadId = await upload(state.file);
          setBusy(`正在分析${TECH_NAMES[technique]}`, "重新上传完成，正在分析…", null);
          report = await api("/api/analyze", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ upload_id: uploadId, technique, hand }),
          });
        } else {
          throw e;
        }
      }
      clearInterval(ticking);
      show("#busy", false);
      renderReport(report);
    } catch (e) {
      clearInterval(ticking);
      show("#busy", false);
      if (e.status === 401) {
        showGate(e.message);
        return;
      }
      $("#failure-msg").textContent = e.message || "出了点问题，请重试。";
      show("#failure", true);
    }
  }

  $("#start").addEventListener("click", start);
  $("#retry").addEventListener("click", start);
  $("#change").addEventListener("click", resetToSetup);

  function resetToSetup() {
    pauseReplays();
    show("#failure", false);
    show("#report", false);
    show("#busy", false);
    show("#setup", true);
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  // ---------- 报告 ----------
  function ring(score) {
    const r = 48, c = 2 * Math.PI * r;
    const color = levelColor[levelOf(score)];
    return `
      <div class="ring" role="img" aria-label="综合评分 ${score} 分">
        <svg viewBox="0 0 116 116"><circle class="track" cx="58" cy="58" r="${r}"/>
          <circle class="value" cx="58" cy="58" r="${r}" stroke="${color}"
            stroke-dasharray="${c.toFixed(1)}" stroke-dashoffset="${c.toFixed(1)}" data-target="${(c * (1 - score / 100)).toFixed(1)}"/>
        </svg>
        <div class="ring-num"><strong>${score}</strong><span>综合评分</span></div>
      </div>`;
  }

  function keyframe(kf) {
    const P = kf.points;
    const hot = new Set(kf.highlight);
    const bones = kf.lines.filter(([a, b]) => P[a] && P[b]).map(([a, b]) =>
      `<line class="bone${hot.has(a) && hot.has(b) ? " hot" : ""}" x1="${P[a][0]}" y1="${P[a][1]}" x2="${P[b][0]}" y2="${P[b][1]}"/>`).join("");
    const joints = Object.entries(P).filter(([, p]) => p).map(([j, p]) =>
      `<circle class="joint${hot.has(j) ? " hot" : ""}" cx="${p[0]}" cy="${p[1]}" r="${j === "0" ? 3.2 : 4}"/>`).join("");
    const tags = window.WeiyuPlayer.layoutTags(kf.labels.map((l) => ({
      text: l.text, x: (l.at[0] / kf.width) * 100, y: (l.at[1] / kf.height) * 100, place: l.place,
    }))).map((l) => `<span class="kf-tag" style="left:${l.x}%;top:${l.top}%">${esc(l.text)}</span>`).join("");
    return `
      <figure class="kf">
        <button type="button" aria-label="放大查看${esc(kf.phase)}帧">
          <div class="kf-stage">
            <img src="${kf.image}" alt="${esc(kf.phase)}关键帧（${kf.time} 秒）" width="${kf.width}" height="${kf.height}" loading="lazy">
            <svg viewBox="0 0 ${kf.width} ${kf.height}" aria-hidden="true">${bones}${joints}</svg>
            ${tags}
          </div>
        </button>
        <figcaption><b>${esc(kf.phase)}</b>${kf.time} 秒</figcaption>
      </figure>`;
  }

  function hitCard(h) {
    const metrics = h.metrics.map((m) => {
      const lv = m.level;
      return `
        <li class="metric lv-${lv}">
          <div class="metric-row">
            <span class="metric-name">${esc(m.name)}</span>
            <span class="metric-val">${esc(m.display)}</span>
            <span class="metric-score">${m.score}分</span>
          </div>
          <div class="meter" role="meter" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${m.score}" aria-label="${esc(m.name)}得分"><i style="width:${Math.max(3, m.score)}%"></i></div>
          <p>${esc(m.text)}</p>
        </li>`;
    }).join("");
    const skipped = (h.skipped || []).map((s) => `<p class="skipped">${esc(s)}</p>`).join("");
    return `
      <article class="card hit">
        <div class="hit-head">
          <h2>第 ${h.index} 拍<span class="t">${h.time} 秒</span></h2>
          <div class="hit-score" style="color:${levelColor[levelOf(h.score)]}">${h.score}<small> 分</small></div>
        </div>
        <div class="replay" data-hit="${h.index}">${state.objectUrl && h.clip ? "" : framesHtml(h)}</div>
        <ul class="metrics">${metrics}</ul>
        ${skipped}
      </article>`;
  }

  function framesHtml(h, note) {
    return `
      ${note ? `<p class="replay-note">${esc(note)}</p>` : ""}
      <div class="frames">${h.keyframes.map(keyframe).join("")}</div>
      <p class="frames-hint">点图片放大，可以看到角度标注</p>`;
  }

  // 每一拍挂一个片段播放器（回放手机上的原视频）；放不了就换成关键帧
  function mountReplays(r) {
    if (!state.objectUrl) return;
    r.hits.forEach((h) => {
      const el = document.querySelector(`#report .replay[data-hit="${h.index}"]`);
      if (!el || !h.clip) return;
      el.classList.add("clip");
      const hint = document.createElement("p");
      hint.className = "frames-hint";
      hint.textContent = "默认 0.5 倍慢放；点“击球”停在击球瞬间，可以看到角度标注";
      window.WeiyuPlayer.mount(el, h.clip, state.objectUrl, {
        onPlay: (v) => {
          document.querySelectorAll("#report video").forEach((o) => { if (o !== v) o.pause(); });
        },
        onFail: () => {
          el.classList.remove("clip");
          el.innerHTML = framesHtml(h, "这个浏览器放不了这段视频的格式，改为显示关键帧。");
        },
      });
      if (el.classList.contains("clip")) el.appendChild(hint);
    });
  }

  function pauseReplays() {
    document.querySelectorAll("#report video").forEach((v) => v.pause());
  }

  function renderReport(r) {
    pauseReplays();
    const notes = r.notes.length ? `<div class="notes">${r.notes.map((n) => `<p>${esc(n)}</p>`).join("")}</div>` : "";
    const advice = r.advice.map((a) => `
      <li>
        <div class="tag">${esc(a.metric)}<span>第 ${a.hits.join("、")} 拍</span></div>
        <div>${esc(a.text)}</div>
      </li>`).join("");
    const lowCount = r.advice.filter((a) => a.score < 75).length;
    const adviceIntro = lowCount
      ? `按优先级排列，先改最前面的 ${Math.min(lowCount, 2)} 条。`
      : "这次没有明显短板。";

    $("#report").innerHTML = `
      <button class="btn btn-ghost btn-block again" type="button" data-again>再分析一段</button>
      <section class="card">
        <div class="summary">
          ${ring(r.overall_score)}
          <div class="summary-text">
            <div class="grade">${esc(r.grade)}</div>
            <div class="sub">${esc(r.technique_name)}｜${esc(r.hand_name)}持拍</div>
            <div class="facts">
              <span class="fact">检出 <b>${r.hit_count}</b> 拍</span>
              <span class="fact">姿态覆盖率 <b>${(r.coverage * 100).toFixed(0)}%</b></span>
              <span class="fact">视频 <b>${r.video.duration}</b> 秒</span>
            </div>
          </div>
        </div>
        ${notes}
      </section>
      <section id="save-card" class="card save-card" hidden></section>

      <section class="card">
        <h2>改进建议</h2>
        <p class="advice-intro">${adviceIntro}</p>
        <ol class="advice">${advice}</ol>
      </section>

      ${r.hits.map(hitCard).join("")}

      <section class="card">
        <details class="limits">
          <summary>这些数字是怎么来的</summary>
          <ul>${r.limitations.map((l) => `<li>${esc(l)}</li>`).join("")}</ul>
          <p class="muted" style="margin-top:8px">分析用时 ${r.elapsed} 秒，视频 ${r.video.fps} fps、${r.video.frames} 帧。</p>
        </details>
      </section>

      <button class="btn btn-primary btn-block again" type="button" data-again>再分析一段</button>`;
    show("#report", true);
    mountReplays(r);
    if (window.WeiyuAccount) window.WeiyuAccount.offerSave(r, $("#save-card"));
    window.scrollTo({ top: 0, behavior: "smooth" });

    requestAnimationFrame(() => requestAnimationFrame(() => {
      const v = $("#report .ring .value");
      if (v) v.style.strokeDashoffset = v.dataset.target;
    }));
  }

  $("#report").addEventListener("click", (e) => {
    if (e.target.closest("[data-again]")) { resetToSetup(); return; }
    const btn = e.target.closest(".kf button");
    if (!btn) return;
    const fig = btn.closest(".kf").cloneNode(true);
    fig.querySelector("button").replaceWith(...fig.querySelector("button").childNodes);
    $("#zoom-body").replaceChildren(fig);
    const dlg = $("#zoom");
    if (dlg.showModal) dlg.showModal(); else dlg.setAttribute("open", "");
  });
  $("#zoom").addEventListener("click", (e) => { if (e.target.id === "zoom") e.target.close(); });

  // ---------- 启动 ----------
  async function boot() {
    initCode();
    try {
      state.config = await api("/api/config");
      $("#version").textContent = `微羽 v${state.config.version}`;
    } catch (e) { /* 用默认配置 */ }
    if (state.config.access_code_required && !state.code) showGate();
    if (window.WeiyuAccount) window.WeiyuAccount.init();
  }
  boot();
})();
