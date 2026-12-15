/* Hearth now-playing card. The same card for the TV home screen and the screensaver.
   Static: nothing animates except a fade in/out, the progress bar and times (count every second) and a slow burn-in drift.
   Spotify rules followed (Design & Branding Guidelines, read 10 Dec 2026):
   - cover exactly as given: not cropped (contain), nothing on top, corners 8 px (large device)
   - Spotify icon (M's colours: brown circle, cream waves) with clear space; metadata as given, truncated with the full text in a title
   - play/pause only; Like as "+"; LISTEN ON SPOTIFY links back (the TV app hands Spotify links to the Spotify app)
   Usage: HearthNowPlaying.mount(parentElement, {base: "", width: 1100, drift: true}) */
(function () {
  "use strict";
  var ART_W = 892, ART_H = 387;                 // M's card art, in its own pixels; every position below is in these units
  var CSS =
    ".np{position:absolute;opacity:0;transition:opacity 1s ease,transform 4s ease;pointer-events:none;" +
    "border-radius:calc(var(--u)*26px);box-shadow:0 calc(var(--u)*14px) calc(var(--u)*40px) rgba(40,30,10,.28);" +
    "background:#fbf6e8 center/100% 100% no-repeat;font-family:system-ui,'Segoe UI',Roboto,sans-serif;overflow:hidden}" +
    ".np.on{opacity:1;pointer-events:auto}" +
    ".np *{box-sizing:border-box}" +
    ".np .ic{position:absolute;left:calc(var(--u)*223px);top:calc(var(--u)*29px);width:calc(var(--u)*172px);height:calc(var(--u)*172px)}" +
    ".np .cv{position:absolute;left:calc(var(--u)*37px);top:calc(var(--u)*191px);width:calc(var(--u)*157px);height:calc(var(--u)*157px);" +
    "object-fit:contain;border-radius:8px;box-shadow:0 calc(var(--u)*6px) calc(var(--u)*16px) rgba(60,40,10,.25)}" +
    ".np .cv.none{visibility:hidden}" +
    ".np .tt{position:absolute;left:calc(var(--u)*231px);top:calc(var(--u)*224px);width:calc(var(--u)*390px);" +
    "font-weight:700;font-size:calc(var(--u)*29px);line-height:1.2;color:#2f261b;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}" +
    ".np .ar{position:absolute;left:calc(var(--u)*231px);top:calc(var(--u)*263px);width:calc(var(--u)*390px);" +
    "font-size:calc(var(--u)*21px);line-height:1.2;color:#7c7062;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}" +
    ".np .br{position:absolute;left:calc(var(--u)*231px);top:calc(var(--u)*310px);width:calc(var(--u)*357px);height:calc(var(--u)*4px);" +
    "border-radius:9px;background:#e2d9c4}" +
    ".np .fi{height:100%;width:0;border-radius:9px;background:#e0b864;transition:width 1s linear;position:relative}" +
    ".np .fi:after{content:'';position:absolute;right:calc(var(--u)*-7px);top:calc(var(--u)*-5px);width:calc(var(--u)*14px);height:calc(var(--u)*14px);border-radius:50%;background:#e0b864}" +
    ".np .t0,.np .t1{position:absolute;top:calc(var(--u)*326px);font-size:calc(var(--u)*15px);color:#6f6557}" +
    ".np .t0{left:calc(var(--u)*231px)}.np .t1{left:calc(var(--u)*488px);width:calc(var(--u)*100px);text-align:right}" +
    ".np .pp{position:absolute;left:calc(var(--u)*656px);top:calc(var(--u)*279px);width:calc(var(--u)*56px);height:calc(var(--u)*56px);" +
    "border-radius:50%;background:#f0c46e;display:flex;align-items:center;justify-content:center}" +
    ".np .pp svg,.np .pl svg{width:46%;height:46%}" +
    ".np .pl{position:absolute;left:calc(var(--u)*736px);top:calc(var(--u)*283px);width:calc(var(--u)*48px);height:calc(var(--u)*48px);" +
    "display:flex;align-items:center;justify-content:center;border-radius:50%}" +
    ".np .ls{position:absolute;left:calc(var(--u)*640px);top:calc(var(--u)*345px);height:calc(var(--u)*28px);padding:0 calc(var(--u)*12px);" +
    "border-radius:calc(var(--u)*14px);border:calc(var(--u)*1.5px) solid #3a2214;color:#3a2214;text-decoration:none;" +
    "font-weight:700;font-size:calc(var(--u)*12px);letter-spacing:.08em;display:flex;align-items:center;white-space:nowrap}" +
    ".np a:focus{outline:calc(var(--u)*3px) solid #e0b864;outline-offset:calc(var(--u)*3px)}" +
    ".np .hide{display:none}" +
    // night card: drawn in code, no art, dim cream on near-black (OLED friendly). The cover keeps its own look, untouched.
    ".np.nt{background:#0b0805 !important;box-shadow:none;border:calc(var(--u)*1.5px) solid #2a2116}" +
    ".np.nt .tt{color:#cdbf9f}.np.nt .ar{color:#8a7a62}.np.nt .t0,.np.nt .t1{color:#7a6c55}" +
    ".np.nt .br{background:#2a2116}.np.nt .fi,.np.nt .fi:after{background:#9b7a35}" +
    ".np.nt .pp{background:#6b5326}.np.nt .pp svg path,.np.nt .pp svg rect{fill:#e7d8b4}.np.nt .pl svg circle,.np.nt .pl svg path{stroke:#b8a98a}" +
    ".np.nt .ls{border-color:#8a7a62;color:#b8a98a}.np.nt a:focus{outline-color:#9b7a35}" +
    ".np.nt .ic svg circle{fill:#2a1a10}.np.nt .ic svg path{fill:#cdbf9f}";
  // Spotify icon outline (Simple Icons, CC0): a circle with the three waves cut out. M's colours: brown circle, cream waves.
  var ICON = '<svg viewBox="0 0 24 24" width="100%" height="100%" aria-label="Spotify" role="img"><circle cx="12" cy="12" r="11.6" fill="#fbf5e5"/>' +
    '<path fill="#3a2214" d="M12 0C5.4 0 0 5.4 0 12s5.4 12 12 12 12-5.4 12-12S18.66 0 12 0zm5.521 17.34c-.24.359-.66.48-1.021.24-2.82-1.74-6.36-2.101-10.561-1.141-.418.122-.779-.179-.899-.539-.12-.421.18-.78.54-.9 4.56-1.021 8.52-.6 11.64 1.32.42.18.479.659.301 1.02zm1.44-3.3c-.301.42-.841.6-1.262.3-3.239-1.98-8.159-2.58-11.939-1.38-.479.12-1.02-.12-1.14-.6-.12-.48.12-1.021.6-1.141C9.6 9.9 15 10.561 18.72 12.84c.361.181.54.78.241 1.2zm.12-3.36C15.24 8.4 8.82 8.16 5.16 9.301c-.6.179-1.2-.181-1.38-.721-.18-.601.18-1.2.72-1.381 4.26-1.26 11.28-1.02 15.721 1.621.539.3.719 1.02.419 1.56-.299.421-1.02.599-1.559.3z"/></svg>';
  var PAUSE = '<svg viewBox="0 0 24 24"><rect x="5" y="4" width="4.5" height="16" rx="1.5" fill="#3a2a1a"/><rect x="14.5" y="4" width="4.5" height="16" rx="1.5" fill="#3a2a1a"/></svg>';
  var PLAY = '<svg viewBox="0 0 24 24"><path d="M7 4.5v15l13-7.5z" fill="#3a2a1a"/></svg>';
  var PLUS = '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="10.5" fill="none" stroke="#3a2a1a" stroke-width="1.6"/><path d="M12 7v10M7 12h10" stroke="#3a2a1a" stroke-width="1.8" stroke-linecap="round"/></svg>';

  function fmt(s) {
    if (s == null || !isFinite(s)) return "";
    s = Math.max(0, Math.floor(s));
    var h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), x = s % 60;
    return (h ? h + ":" + (m < 10 ? "0" : "") : "") + m + ":" + (x < 10 ? "0" : "") + x;
  }

  function mount(parent, opts) {
    opts = opts || {};
    var base = opts.base || "", width = opts.width || 1100;
    if (!document.getElementById("np-css")) {
      var st = document.createElement("style"); st.id = "np-css"; st.textContent = CSS; document.head.appendChild(st);
    }
    var el = document.createElement("div");
    el.className = "np";
    el.style.setProperty("--u", (width / ART_W).toFixed(4));
    el.style.width = width + "px";
    el.style.height = Math.round(width * ART_H / ART_W) + "px";
    el.style.backgroundImage = "url('" + base + "card.webp')";
    el.innerHTML =
      '<a class="ic" tabindex="0">' + ICON + '</a>' +
      '<img class="cv none" alt="">' +
      '<div class="tt"></div><div class="ar"></div>' +
      '<div class="br"><div class="fi"></div></div><div class="t0"></div><div class="t1"></div>' +
      '<div class="pp"></div><div class="pl" title="Like">' + PLUS + '</div>' +
      '<a class="ls" tabindex="0">LISTEN ON SPOTIFY</a>';
    parent.appendChild(el);
    var q = function (c) { return el.querySelector("." + c); };
    var ic = q("ic"), cv = q("cv"), tt = q("tt"), ar = q("ar"), fi = q("fi"), t0 = q("t0"), t1 = q("t1"), pp = q("pp"), pl = q("pl"), ls = q("ls");
    var cur = null, got = 0, anchorKey = "", shown = null, hideAt = 0, timer = null, tickT = null, driftT = null, stopped = false, lastArt = "";

    function show(on) { el.classList.toggle("on", on); }

    function apply(d) {
      // The progress clock: position + age is where the song is NOW; from there the page counts on its own, once a second.
      // A new poll only moves the clock if the song changed or it is off by more than 2 s (a seek), so the bar never jumps back and forth.
      var key = (d.title || "") + "|" + (d.duration || "") + "|" + d.state;
      var est = d.position != null ? d.position + (d.state === "playing" ? (+d.age || 0) : 0) : null;
      var old = cur, keep = old && key === anchorKey && est != null && shown != null && Math.abs(est - shown) < 2;
      if (keep) cur = dcopy(d, old.position);          // same song, same place: keep counting from the old anchor (got unchanged)
      else { got = Date.now(); cur = dcopy(d, est); }
      anchorKey = key;
      var spot = !!d.spotify;
      ic.classList.toggle("hide", !spot); ls.classList.toggle("hide", !spot || !d.link);
      pl.classList.toggle("hide", !spot);   // "+" shows only for Spotify content
      if (d.link) { ic.href = d.link; ls.href = d.link; } else { ic.removeAttribute("href"); ls.removeAttribute("href"); }
      tt.textContent = d.title || ""; tt.title = d.title || "";
      var who = d.kind === "podcast" || d.kind === "episode" ? (d.series || d.artist) : d.artist;
      ar.textContent = who || ""; ar.title = [who, d.album].filter(Boolean).join(" · ");
      if (d.art && d.art !== lastArt) { lastArt = d.art; cv.classList.add("none"); cv.onload = function () { cv.classList.remove("none"); }; cv.src = base + d.art; }
      if (!d.art) { lastArt = ""; cv.classList.add("none"); cv.removeAttribute("src"); }
      pp.innerHTML = d.state === "playing" ? PAUSE : PLAY;
      tick();
    }

    function dcopy(d, pos) { var o = {}; for (var k in d) o[k] = d[k]; o.position = pos; return o; }

    function tick() {
      if (!cur) return;
      var p = cur.position, dur = cur.duration;
      if (p != null && cur.state === "playing") p += (Date.now() - got) / 1000;
      if (dur && p != null) p = Math.min(p, dur);
      shown = p;
      fi.style.width = dur && p != null ? (100 * p / dur).toFixed(2) + "%" : "0";
      t0.textContent = fmt(p); t1.textContent = fmt(dur);
      var br = q("br"); br.style.visibility = dur ? "visible" : "hidden";
    }

    function poll() {
      if (stopped) return;
      var x = new XMLHttpRequest();
      x.open("GET", base + "nowplaying.json", true); x.timeout = 5000;
      x.onload = function () {
        var d = null; try { d = JSON.parse(x.responseText); } catch (e) {}
        if (d) el.classList.toggle("nt", (+d.night || 0) >= 0.5);   // night card from the hub's sunset feed
        var active = d && (d.state === "playing" || d.state === "paused") && (d.title || d.artist);
        if (active) {
          apply(d);
          if (d.state === "playing") { hideAt = 0; show(true); }
          else { if (!hideAt) hideAt = Date.now() + 10000; show(Date.now() < hideAt); }   // paused: fade away after 10 s
        } else { hideAt = 0; show(false); }
        schedule(active ? 5000 : 15000);
      };
      x.onerror = x.ontimeout = function () { show(false); schedule(30000); };
      x.send();
    }
    function schedule(ms) { clearTimeout(timer); if (!stopped) timer = setTimeout(poll, ms); }

    // Burn-in guard: every 3 min the card drifts to a new spot within 8 px, over 4 s.
    function drift() {
      if (stopped) return;
      var dx = Math.round((Math.random() * 2 - 1) * 8), dy = Math.round((Math.random() * 2 - 1) * 8);
      el.style.transform = "translate(" + dx + "px," + dy + "px)";
      driftT = setTimeout(drift, 180000);
    }

    tickT = setInterval(tick, 1000);
    if (opts.drift !== false) driftT = setTimeout(drift, 180000);
    poll();
    return {
      el: el,
      stop: function () { stopped = true; clearTimeout(timer); clearInterval(tickT); clearTimeout(driftT); show(false); cv.removeAttribute("src"); }
    };
  }

  window.HearthNowPlaying = { mount: mount };
})();
