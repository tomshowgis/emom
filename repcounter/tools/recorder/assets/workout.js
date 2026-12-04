// Workout tab helpers: keyboard shortcuts, confirmation beeps, screen wake lock.
(function () {
  let actx = null, lastClass = "", wake = null;
  function el(id) { return document.getElementById(id); }
  function audio() {
    if (!actx) { try { actx = new (window.AudioContext || window.webkitAudioContext)(); } catch (e) { return null; } }
    if (actx.state === "suspended") actx.resume();
    return actx;
  }
  function beep(freq, dur, delay) {
    const a = audio(); if (!a) return;
    const o = a.createOscillator(), g = a.createGain(), t = a.currentTime + (delay || 0);
    o.frequency.value = freq; o.connect(g); g.connect(a.destination);
    g.gain.setValueAtTime(0.0001, t);
    g.gain.exponentialRampToValueAtTime(0.5, t + 0.01);
    g.gain.exponentialRampToValueAtTime(0.0001, t + dur);
    o.start(t); o.stop(t + dur + 0.02);
  }
  async function keepAwake() {
    try {
      if ("wakeLock" in navigator && !wake) {
        wake = await navigator.wakeLock.request("screen");
        wake.addEventListener("release", function () { wake = null; });
      }
    } catch (e) { /* not available: ignore */ }
  }
  document.addEventListener("visibilitychange", function () {
    if (document.visibilityState === "visible" && actx) keepAwake();
  });
  function formVisible() { const f = el("w-form"); return !!f && f.style.display !== "none"; }
  function repsInput() {
    const r = el("w-reps"); if (!r) return null;
    return r.tagName === "INPUT" ? r : r.querySelector("input");
  }
  document.addEventListener("keydown", function (e) {
    if (!el("w-panel")) return;               // only while the workout tab is shown
    audio(); keepAwake();
    const t = e.target, tag = (t.tagName || "").toLowerCase();
    const inNumber = tag === "input" && t.type === "number";
    const inText = tag === "textarea" || (tag === "input" && !inNumber) || t.isContentEditable;
    if (e.code === "Space" && !inText) {
      e.preventDefault();
      if (e.repeat) return;
      if (tag === "button") t.blur();
      el("w-main").click();
      return;
    }
    if (e.key === "Enter" && formVisible()) {
      e.preventDefault();
      if (!e.repeat) el("w-main").click();
      return;
    }
    if (formVisible() && !inText && !inNumber) {
      if (e.key === "ArrowUp" || e.key === "+" || e.key === "=") { e.preventDefault(); el("w-plus").click(); }
      else if (e.key === "ArrowDown" || e.key === "-") { e.preventDefault(); el("w-minus").click(); }
    }
  }, true);
  document.addEventListener("keyup", function (e) {   // stop a focused button from firing on Space release
    if (e.code === "Space" && el("w-panel") && (e.target.tagName || "").toLowerCase() === "button") e.preventDefault();
  }, true);
  document.addEventListener("click", function () { if (el("w-panel")) { audio(); keepAwake(); } }, true);
  function phaseOf(c) { const m = c.match(/phase-(\w+)/); return m ? m[1] : ""; }
  setInterval(function () {
    const p = el("w-panel");
    if (!p) { lastClass = ""; return; }
    const c = p.className;
    if (c === lastClass) return;
    const was = lastClass; lastClass = c;
    if (!was) return;
    const a = phaseOf(was), b = phaseOf(c);
    if (/mode-emom/.test(c)) {                       // minute rhythm: beeps follow the clock
      const had = new Set(was.split(/\s+/));
      c.split(/\s+/).forEach(function (tok) {
        if (had.has(tok)) return;
        if (/^step-\d+$/.test(tok)) beep(880, 0.35);               // a new minute starts
        else if (tok === "ten") { beep(660, 0.1); beep(660, 0.1, 0.18); }   // 10 s left
        else if (/^c[123]$/.test(tok)) beep(520, 0.1);              // 3, 2, 1
      });
      if (a !== b && b === "finished") { beep(660, 0.15); beep(880, 0.15, 0.2); beep(1100, 0.3, 0.4); }
      if (a !== b && b === "paused") beep(330, 0.25);
      return;
    }
    if (a !== b) {
      if (b === "recording") beep(880, 0.2);
      else if (b === "review") {
        beep(440, 0.2);
        setTimeout(function () { const r = repsInput(); if (r) { r.focus(); r.select(); } }, 400);
      }
      else if (b === "ready" && a === "review") beep(660, 0.1);
      else if (b === "finished") { beep(660, 0.15); beep(880, 0.15, 0.2); beep(1100, 0.3, 0.4); }
    } else if (/rest-over/.test(c) && !/rest-over/.test(was)) {
      beep(660, 0.12); beep(660, 0.12, 0.2);
    }
  }, 150);
})();
