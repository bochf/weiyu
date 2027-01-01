/* 微羽动作片段播放器。
 *
 * 直接回放用户手机上的原视频（报告里的时间段），按服务端给出的逐帧关键点在画布上画骨架、
 * 手腕挥拍轨迹和击球瞬间的角度标注。浏览器放不了这个视频格式时调用 onFail，由调用方改用关键帧。
 *
 * 对外：window.WeiyuPlayer = { mount(root, clip, url, opts), layoutTags(items) }
 */
(() => {
  "use strict";

  const TAG_H = 6.5;          // 一条标注大约占容器高度的百分比，用于避让
  const TRAIL_SECONDS = 0.45; // 手腕轨迹保留的时长
  const SPEEDS = [0.25, 0.5, 1];
  const DEFAULT_SPEED = 0.5;
  const COLORS = { bone: "#5ce0b8", hot: "#ffd166", joint: "#ffffff", jointEdge: "#1b2252", trail: "255, 209, 102" };

  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  /** 标注排布。items: [{text, x, y, place}]，x/y 为百分比。
   *  place="above" 放在点上方，"below" 放在点下方；与已放的标注（以及 reserved 里预先占住的
   *  区域，形如 {x, top}）重叠就往下挪一行。 */
  function layoutTags(items, reserved = []) {
    const boxes = reserved.slice();
    return items.map((l) => {
      const x = Math.min(84, Math.max(16, l.x));
      let top = l.place === "below" ? l.y + 2 : l.y - TAG_H - 1.5;
      top = Math.min(100 - TAG_H - 1, Math.max(1, top));
      let moved = true;
      while (moved) {
        moved = false;
        for (const b of boxes) {
          if (Math.abs(b.x - x) < 30 && Math.abs(b.top - top) < TAG_H) { top = b.top + TAG_H + 0.5; moved = true; }
        }
      }
      top = Math.min(100 - TAG_H - 1, top);
      boxes.push({ x, top });
      return { text: l.text, x, top };
    });
  }

  const ICON_PLAY = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M8 5.5v13l10.5-6.5z"/></svg>';
  const ICON_PAUSE = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="6.5" y="5.5" width="4" height="13" rx="1"/><rect x="13.5" y="5.5" width="4" height="13" rx="1"/></svg>';

  let uid = 0;

  function mount(root, clip, url, opts = {}) {
    const onFail = opts.onFail || (() => {});
    const onPlay = opts.onPlay || (() => {});
    const [cx, cy, cw, ch] = clip.crop;
    const span = clip.end - clip.start;
    const id = `clip${++uid}`;
    const frameTimes = clip.frames.map((f) => f[0]);
    const contactIdx = nearest(clip.contact);
    const halfFrame = frameTimes.length > 1 ? (frameTimes[frameTimes.length - 1] - frameTimes[0]) / (frameTimes.length - 1) : 0.04;

    const marks = clip.phases.map((p) =>
      `<span class="clip-mark${p.phase === "击球" ? " hit" : ""}" style="left:${((p.t - clip.start) / span) * 100}%"></span>`).join("");
    const jumps = clip.phases.map((p, i) =>
      `<button type="button" class="clip-jump" data-i="${i}">${esc(p.phase)}</button>`).join("");
    const speeds = SPEEDS.map((s) => `
      <label><input type="radio" name="${id}-speed" value="${s}"${s === DEFAULT_SPEED ? " checked" : ""}><span>${s}×</span></label>`).join("");

    root.innerHTML = `
      <div class="clip-stage" style="aspect-ratio:${clip.aspect}">
        <div class="clip-frame" style="width:${100 / cw}%;height:${100 / ch}%;left:${(-cx / cw) * 100}%;top:${(-cy / ch) * 100}%">
          <video muted playsinline preload="auto" disableremoteplayback></video>
        </div>
        <img class="clip-poster" src="${clip.poster}" alt="" aria-hidden="true">
        <canvas class="clip-canvas" aria-hidden="true"></canvas>
        <div class="clip-tags" aria-hidden="true"></div>
        <span class="clip-phase">击球</span>
        <button type="button" class="clip-center" aria-label="播放这一拍">${ICON_PLAY}</button>
      </div>
      <div class="clip-bar">
        <button type="button" class="clip-toggle" aria-label="播放">${ICON_PLAY}</button>
        <div class="clip-track">
          <div class="clip-marks" aria-hidden="true">${marks}</div>
          <input type="range" min="${clip.start}" max="${clip.end}" step="0.001" value="${clip.contact}" aria-label="拖动查看动作">
        </div>
        <span class="clip-time" aria-live="off"></span>
      </div>
      <div class="clip-row">
        <div class="clip-jumps" role="group" aria-label="跳到动作瞬间">${jumps}</div>
        <div class="seg seg-mini" role="radiogroup" aria-label="播放速度">${speeds}</div>
      </div>`;

    const stage = root.querySelector(".clip-stage");
    const video = root.querySelector("video");
    const poster = root.querySelector(".clip-poster");
    const canvas = root.querySelector(".clip-canvas");
    const ctx = canvas.getContext("2d");
    const tagsEl = root.querySelector(".clip-tags");
    const phaseEl = root.querySelector(".clip-phase");
    const toggle = root.querySelector(".clip-toggle");
    const center = root.querySelector(".clip-center");
    const range = root.querySelector('input[type="range"]');
    const timeEl = root.querySelector(".clip-time");
    let speed = DEFAULT_SPEED;
    let dragging = false;
    let failed = false;
    let shownTime = clip.contact;

    // ---------- 时间 → 关键点 ----------
    function nearest(t) {
      let lo = 0, hi = frameTimes.length - 1;
      while (lo < hi) {
        const mid = (lo + hi) >> 1;
        if (frameTimes[mid] < t) lo = mid + 1; else hi = mid;
      }
      if (lo > 0 && Math.abs(frameTimes[lo - 1] - t) <= Math.abs(frameTimes[lo] - t)) lo -= 1;
      return lo;
    }
    const toStage = (p, w, h) => [((p[0] - cx) / cw) * w, ((p[1] - cy) / ch) * h];

    // ---------- 绘制 ----------
    function fitCanvas() {
      const dpr = Math.min(window.devicePixelRatio || 1, 3);
      const w = Math.round(stage.clientWidth * dpr), h = Math.round(stage.clientHeight * dpr);
      if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
      return dpr;
    }

    function draw(t) {
      shownTime = t;
      const dpr = fitCanvas();
      const w = canvas.width, h = canvas.height;
      ctx.clearRect(0, 0, w, h);
      const i = nearest(t);
      const pts = clip.frames[i][1];
      const lw = Math.max(2, (stage.clientWidth / 110)) * dpr;
      const hot = new Set(clip.highlight);

      // 手腕挥拍轨迹：最近 0.45 秒，越新越不透明
      const trail = [];
      for (let k = i; k >= 0 && frameTimes[i] - frameTimes[k] <= TRAIL_SECONDS; k--) {
        const p = clip.trail ? clip.trail[k] : clip.frames[k][1][clip.wrist];
        if (p) trail.unshift(toStage(p, w, h));
      }
      ctx.lineCap = "round";
      ctx.lineJoin = "round";
      for (let k = 1; k < trail.length; k++) {
        ctx.strokeStyle = `rgba(${COLORS.trail}, ${(0.15 + 0.6 * (k / trail.length)).toFixed(2)})`;
        ctx.lineWidth = lw * 1.1;
        ctx.beginPath(); ctx.moveTo(...trail[k - 1]); ctx.lineTo(...trail[k]); ctx.stroke();
      }

      // 骨架
      for (const [a, b] of clip.lines) {
        if (!pts[a] || !pts[b]) continue;
        const isHot = hot.has(a) && hot.has(b);
        ctx.strokeStyle = isHot ? COLORS.hot : COLORS.bone;
        ctx.lineWidth = isHot ? lw * 1.3 : lw;
        ctx.beginPath(); ctx.moveTo(...toStage(pts[a], w, h)); ctx.lineTo(...toStage(pts[b], w, h)); ctx.stroke();
      }
      pts.forEach((p, j) => {
        if (!p) return;
        const [x, y] = toStage(p, w, h);
        ctx.beginPath();
        ctx.arc(x, y, (j === 0 ? 0.8 : 1.1) * lw, 0, Math.PI * 2);
        ctx.fillStyle = hot.has(j) ? COLORS.hot : COLORS.joint;
        ctx.fill();
        ctx.lineWidth = Math.max(1, lw * 0.35);
        ctx.strokeStyle = COLORS.jointEdge;
        ctx.stroke();
      });

      // 击球瞬间（±1.5 帧）显示角度标注
      const atContact = Math.abs(t - clip.contact) <= halfFrame * 1.5;
      if (atContact) {
        const cp = clip.frames[contactIdx][1];
        const items = clip.labels.filter((l) => cp[l.joint]).map((l) => {
          const [x, y] = toStage(cp[l.joint], 100, 100);
          return { text: l.text, x, y, place: l.place };
        });
        // 左上角是阶段徽标，先占住，标注会避开它
        tagsEl.innerHTML = layoutTags(items, [{ x: 12, top: 1.5 }]).map((l) =>
          `<span class="kf-tag" style="left:${l.x}%;top:${l.top}%">${esc(l.text)}</span>`).join("");
      } else if (tagsEl.childElementCount) {
        tagsEl.innerHTML = "";
      }

      // 当前阶段
      const phase = t < clip.contact - halfFrame * 1.5 ? "引拍" : atContact ? "击球" : "随挥";
      if (phaseEl.textContent !== phase) phaseEl.textContent = phase;
      phaseEl.classList.toggle("hit", phase === "击球");

      if (!dragging) range.value = String(t);
      timeEl.textContent = `${t.toFixed(2)} 秒`;
    }

    // ---------- 播放控制 ----------
    function setPlaying(on) {
      toggle.innerHTML = on ? ICON_PAUSE : ICON_PLAY;
      toggle.setAttribute("aria-label", on ? "暂停" : "播放");
      center.hidden = on;
      root.classList.toggle("playing", on);
    }

    function play() {
      if (failed) return;
      if (video.currentTime >= clip.end - 0.02 || video.currentTime < clip.start) video.currentTime = clip.start;
      video.playbackRate = speed;
      const p = video.play();
      if (p && p.catch) p.catch(() => setPlaying(false));
      onPlay(video);
    }

    function seekTo(t) {
      video.pause();
      draw(t);                     // 骨架立即跟上，视频画面在 seeked 后到位
      video.currentTime = t;
    }

    toggle.addEventListener("click", () => (video.paused ? play() : video.pause()));
    center.addEventListener("click", play);
    stage.addEventListener("click", (e) => {
      if (e.target === center || center.contains(e.target)) return;
      video.paused ? play() : video.pause();
    });
    root.querySelectorAll(".clip-jump").forEach((b) => b.addEventListener("click", () => {
      seekTo(clip.phases[Number(b.dataset.i)].t + 0.001);
    }));
    root.querySelectorAll(`input[name="${id}-speed"]`).forEach((r) => r.addEventListener("change", () => {
      speed = Number(r.value);
      video.playbackRate = speed;
    }));
    range.addEventListener("input", () => { dragging = true; seekTo(Number(range.value)); });
    range.addEventListener("change", () => { dragging = false; });

    video.addEventListener("play", () => { video.playbackRate = speed; setPlaying(true); });
    video.addEventListener("pause", () => setPlaying(false));
    video.addEventListener("playing", () => { poster.hidden = true; });

    // 循环播放：到片段末尾跳回开头（片段不跨剪辑切换，不能让它播进下一个镜头）
    function keepInClip(t) {
      if (!video.paused && (t >= clip.end || t < clip.start - 0.05)) video.currentTime = clip.start;
    }

    // 逐帧同步：支持 requestVideoFrameCallback 的浏览器按真实显示帧画；否则用 rAF
    if ("requestVideoFrameCallback" in HTMLVideoElement.prototype) {
      const onFrame = (_now, meta) => {
        poster.hidden = true;
        keepInClip(meta.mediaTime);
        draw(meta.mediaTime);
        video.requestVideoFrameCallback(onFrame);
      };
      video.requestVideoFrameCallback(onFrame);
    } else {
      const loop = () => {
        if (!video.paused) { keepInClip(video.currentTime); draw(video.currentTime); requestAnimationFrame(loop); }
      };
      video.addEventListener("play", () => requestAnimationFrame(loop));
      video.addEventListener("seeked", () => {
        if (video.readyState >= 2) poster.hidden = true;
        draw(video.currentTime);
      });
    }
    video.addEventListener("timeupdate", () => keepInClip(video.currentTime));

    // ---------- 加载与失败 ----------
    function fail() {
      if (failed) return;
      failed = true;
      video.removeAttribute("src");
      video.load();
      onFail();
    }
    const timer = setTimeout(() => { if (video.readyState < 1) fail(); }, 10000);
    video.addEventListener("error", fail);
    video.addEventListener("loadedmetadata", () => {
      clearTimeout(timer);
      // 有的浏览器不支持这种视频编码时只能读到音轨，画面宽度为 0
      if (!video.videoWidth) { fail(); return; }
      video.currentTime = clip.contact + 0.001;  // 停在击球瞬间，封面与画面一致
    });

    if ("ResizeObserver" in window) new ResizeObserver(() => draw(shownTime)).observe(stage);
    video.src = url;
    draw(clip.contact);
    setPlaying(false);
  }

  window.WeiyuPlayer = { mount, layoutTags };
})();
