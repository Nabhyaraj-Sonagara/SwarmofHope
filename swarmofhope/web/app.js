/* SwarmofHope web app. Plain JavaScript on the Iris ir- classes: no build step, no CDN, works offline. */
(function () {
  "use strict";

  // ---------------------------------------------------------------- Iris pieces
  var PATHS = { // Iris line glyphs (24-unit grid, 1.7 stroke), plus a few for this app
    plus: ["M12 5v14", "M5 12h14"],
    "arrow-up": ["M12 19V5", "M6 11l6-6 6 6"],
    "shield-lock": ["M12 3l7 3v5.5c0 4.3-3 7.9-7 9.5-4-1.6-7-5.2-7-9.5V6l7-3z", "M9.5 11.5h5v4h-5z", "M10.5 11.5v-1.2a1.5 1.5 0 0 1 3 0v1.2"],
    "shield-alert": ["M12 3l7 3v5.5c0 4.3-3 7.9-7 9.5-4-1.6-7-5.2-7-9.5V6l7-3z", "M12 8.5v4.5", "M12 16v.01"],
    check: ["M5 12.5l4.5 4.5L19 7.5"],
    clock: ["M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z", "M12 7.5V12l3 2"],
    alert: ["M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z", "M12 7.5v5.5", "M12 16.5v.01"],
    doc: ["M7 3h7l5 5v13H7z", "M14 3v5h5"],
    download: ["M12 4v11", "M7 10.5l5 5 5-5", "M5 20h14"],
    sidebar: ["M5 5h14a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2z", "M9 5v14"],
    info: ["M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z", "M12 11v5", "M12 7.8v.01"],
    close: ["M6 6l12 12", "M18 6L6 18"],
    stop: ["M8 8h8v8H8z"],
    compose: ["M4 20h4L19 9l-4-4L4 16v4z", "M13.5 6.5l4 4"],
    layers: ["M12 3l9 5-9 5-9-5 9-5z", "M3 13l9 5 9-5", "M3 17.5l9 5 9-5"]
  };

  function el(tag, attrs, kids) {
    var e = document.createElement(tag);
    if (attrs) for (var k in attrs) {
      var v = attrs[k];
      if (v == null || v === false) continue;
      if (k === "class") e.className = v;
      else if (k === "text") e.textContent = v;
      else if (k.slice(0, 2) === "on") e.addEventListener(k.slice(2), v);
      else e.setAttribute(k, v === true ? "" : v);
    }
    (kids || []).forEach(function (c) { if (c != null && c !== false) e.appendChild(typeof c === "string" ? document.createTextNode(c) : c); });
    return e;
  }

  function icon(name, size, label) {
    var ns = "http://www.w3.org/2000/svg";
    var s = document.createElementNS(ns, "svg");
    s.setAttribute("class", "ir-icon"); s.setAttribute("width", size || 16); s.setAttribute("height", size || 16);
    s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("fill", name === "stop" ? "currentColor" : "none");
    s.setAttribute("stroke", "currentColor"); s.setAttribute("stroke-width", "1.7");
    s.setAttribute("stroke-linecap", "round"); s.setAttribute("stroke-linejoin", "round");
    if (label) { s.setAttribute("role", "img"); s.setAttribute("aria-label", label); } else s.setAttribute("aria-hidden", "true");
    (PATHS[name] || []).forEach(function (d) { var p = document.createElementNS(ns, "path"); p.setAttribute("d", d); s.appendChild(p); });
    return s;
  }

  function button(label, opts) {
    opts = opts || {};
    var b = el("button", { type: "button", class: "ir-btn ir-btn--" + (opts.variant || "glass") + (opts.size === "sm" ? " ir-btn--sm" : ""), onclick: opts.onclick, disabled: opts.disabled });
    if (opts.icon) b.appendChild(icon(opts.icon, 14));
    b.appendChild(document.createTextNode(label));
    return b;
  }

  function presenceDot(online) {
    return el("span", { class: "ir-dot " + (online ? "ir-dot--online" : "ir-dot--offline"), role: "img", "aria-label": online ? "Online" : "Offline" });
  }

  function signalBars(latency, online, measuring) {
    var level = !online ? "off" : (latency == null || measuring) ? "measuring" : latency < 40 ? 3 : latency < 120 ? 2 : 1;
    var label = !online ? "Offline" : latency == null ? "Measuring latency…" : "Latency: " + Math.round(latency) + " ms";
    return el("span", { class: "ir-signal ir-signal--" + level, role: "img", "aria-label": label, title: label }, [el("i"), el("i"), el("i")]);
  }

  function notice(text, tone) {
    tone = tone || "info";
    return el("div", { class: "ir-glass ir-glass--strong ir-shape--capsule ir-notice ir-notice--" + tone, role: tone === "warning" ? "alert" : "note" },
      [icon(tone === "warning" ? "shield-alert" : "shield-lock", 14), el("span", { class: "ir-notice__text", text: text })]);
  }

  function progressCard(name, sizeText, progress) {
    var inFlight = typeof progress === "number" && progress < 1;
    var pct = Math.round((progress || 0) * 100);
    return el("div", { class: "ir-file" }, [
      el("div", { class: "ir-file__glyph" }, [icon("layers", 18)]),
      el("div", { class: "ir-file__name", title: name, text: name }),
      el("div", { class: "ir-file__size", text: inFlight ? pct + "% · " + sizeText : sizeText }),
      inFlight ? el("div", { class: "ir-file__track", role: "progressbar", "aria-valuemin": 0, "aria-valuemax": 100, "aria-valuenow": pct, "aria-label": name },
        [el("div", { class: "ir-file__fill", style: "width:" + pct + "%" })]) : null
    ]);
  }

  // ---------------------------------------------------------------- theme
  function applyTheme() {
    var dark = matchMedia("(prefers-color-scheme: dark)").matches;
    var hc = matchMedia("(prefers-contrast: more)").matches;
    document.documentElement.setAttribute("data-theme", (dark ? "dark" : "light") + (hc ? "-hc" : ""));
  }
  applyTheme();
  ["(prefers-color-scheme: dark)", "(prefers-contrast: more)"].forEach(function (q) {
    var m = matchMedia(q);
    if (m.addEventListener) m.addEventListener("change", applyTheme); else if (m.addListener) m.addListener(applyTheme);
  });

  // ---------------------------------------------------------------- state
  var $ = function (id) { return document.getElementById(id); };
  var status = null;
  var chat = loadChat(); // [{role, content, meta?, kind?}]
  var busy = false, controller = null, live = null;
  var sheet = null; // {kind, id}

  function loadChat() { try { return JSON.parse(localStorage.getItem("soh-chat") || "[]"); } catch (e) { return []; } }
  function saveChat() { try { localStorage.setItem("soh-chat", JSON.stringify(chat.slice(-200))); } catch (e) { } }

  function api(path, body) {
    var opts = body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
    return fetch(path, opts).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (j) {
        if (!r.ok) throw new Error(j.error || ("Error " + r.status));
        return j;
      });
    });
  }

  function gb(x) { return (x || 0) < 10 ? (Math.round(x * 10) / 10) + " GB" : Math.round(x) + " GB"; }
  function layersText(d) { return d.layers ? "layers " + d.layers[0] + "–" + (d.layers[1] - 1) : ""; }

  // ---------------------------------------------------------------- polling
  function poll() {
    api("/api/status").then(function (s) {
      status = s;
      render();
    }).catch(function () {
      $("subtitle").textContent = "Cannot reach the app. Trying again…";
    }).then(function () {
      var loading = status && (status.plan_state === "loading" || Object.keys(status.downloads || {}).some(function (k) { return status.downloads[k].state === "downloading"; }));
      setTimeout(poll, loading ? 700 : 1500);
    });
  }

  // ---------------------------------------------------------------- render
  function render() {
    if (!status) return;
    renderSidebar();
    renderTitle();
    renderThread();
    if (sheet) renderSheet();
  }

  function deviceRow(d) {
    var online = d.state === "online" || d.state === "suspect";
    var inChain = status.chain.indexOf(d.id) >= 0;
    var sub = d.kind === "local" ? "this device" : d.address;
    if (d.layers) sub += " · " + layersText(d);
    else if (!d.enabled) sub += " · not lending";
    var loading = d.load_state === "loading" && d.layers;
    var end = el("span", { class: "row__end" }, [
      d.kind === "local" ? null : el("span", { class: "ir-row__latency", text: d.latency_ms == null ? "" : Math.round(d.latency_ms) + " ms" }),
      d.kind === "local" ? null : signalBars(d.latency_ms, online, d.state === "suspect")
    ]);
    var text = el("span", { class: "ir-row__text" }, [
      el("span", { class: "ir-row__title", text: d.name }),
      el("span", { class: "row__sub", text: sub }),
      loading ? el("span", { class: "row__track", role: "progressbar", "aria-label": "Loading layers", "aria-valuenow": Math.round(d.load_progress * 100) },
        [el("span", { class: "row__fill", style: "display:block;width:" + Math.round(d.load_progress * 100) + "%" })]) : null
    ]);
    return el("button", {
      type: "button", class: "ir-row" + (d.enabled ? "" : " row__off"), "aria-current": inChain ? "true" : null,
      onclick: function () { openSheet("device", d.id); }
    }, [presenceDot(online), text, end]);
  }

  function renderSidebar() {
    var box = $("devices");
    var local = status.devices.filter(function (d) { return d.kind === "local"; });
    var remote = status.devices.filter(function (d) { return d.kind !== "local"; });
    var kids = [
      el("div", { class: "ir-section" }, [el("div", { class: "ir-section__label", text: "This device" })].concat(local.map(deviceRow))),
      el("div", { class: "ir-section" }, [el("div", { class: "ir-section__label", text: "Swarm" })].concat(
        remote.length ? remote.map(deviceRow) : [el("div", { class: "empty-side", text: "Looking for devices on this network…" })]))
    ];
    box.replaceChildren.apply(box, kids);
    var link = (status.join.links || [])[0];
    var jl = $("join-link");
    jl.textContent = link || "No network address";
    if (link && !$("copy-join")) {
      $("identity").appendChild(el("button", { type: "button", class: "copy-link", id: "copy-join", text: "Copy Link", onclick: function () { copy(link, this); } }));
    }
  }

  function chainDevices() {
    return status.chain.map(function (id) { return status.devices.filter(function (d) { return d.id === id; })[0]; }).filter(Boolean);
  }

  function renderTitle() {
    var m = status.model;
    $("title").textContent = m ? m.name : "SwarmofHope";
    var sub = $("subtitle");
    sub.classList.toggle("ir-window__subtitle--typing", busy || status.plan_state === "loading");
    if (busy) sub.textContent = "Answering…";
    else if (status.plan_state === "loading") sub.textContent = "Sharing out the layers…";
    else if (!m) sub.textContent = "No model yet";
    else {
      var on = status.devices.filter(function (d) { return d.enabled && d.state === "online"; }).length;
      var parts = [m.layers + " layers", on + (on === 1 ? " device" : " devices")];
      if (status.stats.tokens_per_s) parts.push(status.stats.tokens_per_s.toFixed(1) + " tokens/s");
      sub.textContent = parts.join(" · ");
    }
    $("send").disabled = !busy && (!$("field").value.trim() || !m);
  }

  // ---------------------------------------------------------------- thread
  var threadKey = "";
  function renderThread() {
    var key = JSON.stringify([chat.length, status.model && status.model.id, status.plan_state, status.plan_error,
      status.devices.map(function (d) { return [d.load_progress, d.load_state]; }), busy, status.model_error]);
    if (key === threadKey && !live) return;
    threadKey = key;
    var t = $("thread");
    var nearBottom = t.scrollHeight - t.scrollTop - t.clientHeight < 80;
    var inner = el("div", { class: "thread__inner" });
    if (!chat.length) inner.appendChild(emptyState());
    var prev = null;
    chat.forEach(function (msg, i) {
      if (msg === live && !msg.content && !msg.failed) return; // the typing dots stand in for it
      if (msg.kind === "notice") { inner.appendChild(el("div", { class: "notice-row" }, [notice(msg.content, msg.tone)])); prev = null; return; }
      var from = msg.role === "user" ? "me" : "them";
      var next = chat[i + 1];
      var sameNext = next && next.kind !== "notice" && (next.role === "user") === (msg.role === "user");
      var samePrev = prev === from;
      var group = samePrev && sameNext ? "middle" : samePrev ? "last" : sameNext ? "first" : "single";
      inner.appendChild(bubble(msg, from, group, !samePrev && i > 0));
      prev = from;
    });
    if (busy && live && !live.content) {
      inner.appendChild(el("div", { class: "ir-msg ir-msg--them ir-msg--gap" }, [el("div", { class: "ir-typing", role: "status", "aria-label": "The swarm is answering" }, [el("span"), el("span"), el("span")])]));
    }
    t.replaceChildren(inner);
    if (nearBottom || busy) t.scrollTop = t.scrollHeight;
  }

  function bubble(msg, from, group, spaced) {
    var meta = null;
    if (msg.meta || msg.failed) {
      meta = el("div", { class: "ir-meta" + (msg.failed ? " ir-meta--failed" : "") }, [
        msg.failed ? icon("alert", 12, "Not sent") : null,
        el("span", { text: msg.failed ? "Not answered. " + msg.failed : msg.meta })
      ]);
    }
    var cls = "ir-bubble" + (from === "me" ? " ir-prism" : "") + (msg.arriving ? " ir-bubble--arrive" : "");
    msg.arriving = false;
    return el("div", { class: "ir-msg ir-msg--" + from + " ir-msg--" + group + (spaced ? " ir-msg--gap" : "") }, [
      el("div", { class: cls }, [el("div", { class: "ir-bubble__body", text: msg.content || (msg === live ? "…" : "") })]),
      meta
    ]);
  }

  function emptyState() {
    var m = status.model;
    var box = el("div", { class: "empty" }, [el("img", { src: "/static/icons/iris-mark.svg", width: 56, height: 56, alt: "" })]);
    if (!m) {
      box.appendChild(el("h1", { class: "empty__title", text: "Add a model" }));
      box.appendChild(el("p", { class: "empty__text", text: status.model_error || "Pick a model to download. The swarm shares it out to every device, so each device holds only a part." }));
      box.appendChild(button("Choose a Model…", { variant: "primary", onclick: function () { openSheet("models"); } }));
      return box;
    }
    if (status.plan_state === "loading") {
      box.appendChild(el("h1", { class: "empty__title", text: "Sharing out the model" }));
      box.appendChild(el("p", { class: "empty__text", text: "Each device gets its layers. Devices that do not have the model get only their part from this device." }));
      var list = el("div", { class: "load-list" });
      chainOrPlanned().forEach(function (d) {
        list.appendChild(progressCard(d.name + (d.layers ? " · " + layersText(d) : ""), d.fetched_mb ? Math.round(d.fetched_mb) + " MB received" : "loading", d.load_state === "ready" ? 1 : d.load_progress));
      });
      box.appendChild(list);
      return box;
    }
    var on = status.devices.filter(function (d) { return d.enabled && d.state === "online"; }).length;
    box.appendChild(el("h1", { class: "empty__title", text: "Ask the swarm" }));
    box.appendChild(el("p", { class: "empty__text", text: (status.plan_state === "error" ? status.plan_error + " " : "") +
      m.name + " runs across " + on + (on === 1 ? " device" : " devices") + " on this network. Each device holds a part of the model." }));
    box.appendChild(notice("Questions and answers stay on this network. Devices in the swarm can read the work they do."));
    return box;
  }

  function chainOrPlanned() {
    return status.devices.filter(function (d) { return d.layers; }).sort(function (a, b) { return a.layers[0] - b.layers[0]; });
  }

  // ---------------------------------------------------------------- chat
  function send(text) {
    if (busy || !text.trim() || !status || !status.model) return;
    chat.push({ role: "user", content: text, arriving: false });
    live = { role: "assistant", content: "", arriving: true };
    chat.push(live);
    busy = true;
    $("field").value = ""; autosize();
    setSendButton();
    render();
    var history = chat.filter(function (m) { return m.kind !== "notice" && m !== live && !m.failed; })
      .map(function (m) { return { role: m.role, content: m.content }; }).slice(-12);
    controller = new AbortController();
    var started = Date.now();
    fetch("/api/chat", { method: "POST", headers: { "Content-Type": "application/json" }, signal: controller.signal,
      body: JSON.stringify({ messages: history, max_tokens: 768, temperature: 0.7, stream: true }) })
      .then(function (r) {
        if (!r.ok) return r.json().then(function (j) { throw new Error(j.error || ("Error " + r.status)); });
        var reader = r.body.getReader(), dec = new TextDecoder(), buf = "";
        function pump() {
          return reader.read().then(function (x) {
            if (x.done) return;
            buf += dec.decode(x.value, { stream: true });
            var parts = buf.split("\n\n"); buf = parts.pop();
            parts.forEach(function (p) { if (p.indexOf("data: ") === 0) onEvent(JSON.parse(p.slice(6))); });
            return pump();
          });
        }
        return pump();
      })
      .catch(function (e) {
        if (e.name === "AbortError") { live.meta = "Stopped"; return; }
        live.failed = e.message;
      })
      .then(function () {
        if (live && !live.content && !live.failed && !live.meta) live.failed = "The swarm sent no answer.";
        if (live && live.failed && !live.content) live.content = "";
        busy = false; live = null; controller = null;
        saveChat(); setSendButton(); threadKey = ""; render();
      });
  }

  function onEvent(e) {
    if (!live) return;
    if (e.type === "token") {
      live.content += e.text;
      live.hops = e.hops;
      renderThreadLive();
    } else if (e.type === "plan") {
      threadKey = "";
    } else if (e.type === "heal") {
      var idx = chat.indexOf(live);
      chat.splice(idx, 0, { kind: "notice", tone: "info", content: e.device + " stopped answering. The swarm moved its layers to the devices that are left and went on from where it was." });
      threadKey = ""; render();
    } else if (e.type === "done") {
      var parts = [];
      if (e.tokens_per_s) parts.push(e.tokens_per_s.toFixed(1) + " tokens/s");
      parts.push(e.devices.length + (e.devices.length === 1 ? " device" : " devices"));
      if (e.heals) parts.push("recovered automatically");
      live.meta = parts.join(" · ");
      live.content = e.text;
    } else if (e.type === "error") {
      live.failed = e.error;
    } else if (e.type === "stopped") {
      live.meta = "Stopped";
    }
  }

  function renderThreadLive() {
    var t = $("thread");
    var bodies = t.querySelectorAll(".ir-msg--them .ir-bubble__body");
    var last = bodies[bodies.length - 1];
    if (last && live.content && !t.querySelector(".ir-typing")) {
      last.textContent = live.content;
      t.scrollTop = t.scrollHeight;
    } else { threadKey = ""; renderThread(); }
  }

  function setSendButton() {
    var b = $("send");
    b.replaceChildren(icon(busy ? "stop" : "arrow-up", 16));
    b.setAttribute("aria-label", busy ? "Stop" : "Send");
    b.title = busy ? "Stop" : "Send";
    b.disabled = !busy && (!$("field").value.trim() || !(status && status.model));
  }

  function autosize() {
    var f = $("field");
    f.style.height = "auto";
    f.style.height = Math.min(f.scrollHeight, 120) + "px";
  }

  // ---------------------------------------------------------------- sheets
  function openSheet(kind, id) {
    sheet = { kind: kind, id: id, key: "" };
    $("sheet-layer").hidden = false;
    renderSheet(true);
    var first = $("sheet-body").querySelector("input, button");
    if (first && kind !== "device") first.focus();
  }
  function closeSheet() { sheet = null; $("sheet-layer").hidden = true; }

  function renderSheet(force) {
    var body = $("sheet-body");
    if (!force && body.contains(document.activeElement) && document.activeElement.tagName === "INPUT") return; // do not redraw under typing
    var fn = { device: deviceSheet, add: addSheet, models: modelsSheet, map: mapSheet }[sheet.kind];
    var r = fn();
    if (!r) { closeSheet(); return; }
    $("sheet-title").textContent = r.title;
    body.replaceChildren.apply(body, r.kids);
  }

  function copy(text, btn) {
    var done = function () { if (btn) { var t = btn.textContent; btn.textContent = "Copied"; setTimeout(function () { btn.textContent = t; }, 1200); } };
    if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(text).then(done);
    else {
      var a = el("textarea", { style: "position:fixed;opacity:0" }); a.value = text; document.body.appendChild(a); a.select();
      try { document.execCommand("copy"); done(); } catch (e) { } a.remove();
    }
  }

  function deviceSheet() {
    var d = status.devices.filter(function (x) { return x.id === sheet.id; })[0];
    if (!d) return null;
    var online = d.state === "online" || d.state === "suspect";
    var facts = el("dl", { class: "facts" }, [
      el("dt", { text: "Status" }), el("dd", { text: { online: "Online", suspect: "Not answering…", offline: "Offline", connecting: "Connecting…" }[d.state] || d.state }),
      el("dt", { text: "Address" }), el("dd", { class: "item__mono", text: d.address }),
      el("dt", { text: "System" }), el("dd", { text: (d.platform || "Unknown") + (d.cpus ? " · " + d.cpus + " CPUs" : "") }),
      el("dt", { text: "Memory free" }), el("dd", { text: gb(d.mem_free_gb) + (d.mem_total_gb ? " of " + gb(d.mem_total_gb) : "") }),
      el("dt", { text: "Holds" }), el("dd", { text: d.layers ? layersText(d) : "nothing yet" }),
      d.kind === "local" ? null : el("dt", { text: "Latency" }), d.kind === "local" ? null : el("dd", { text: d.latency_ms == null ? "Measuring latency…" : Math.round(d.latency_ms) + " ms" }),
      el("dt", { text: "Last token" }), el("dd", { text: d.tokens_served ? d.compute_ms + " ms work, " + d.network_ms + " ms network" : "none yet" })
    ]);
    var kids = [facts];
    if (d.load_error) kids.push(el("p", { class: "error", text: d.load_error }));
    if (d.error && !online) kids.push(el("p", { class: "error", text: d.error }));
    kids.push(el("div", { class: "actions" }, [
      button(d.enabled ? "Stop Lending" : "Lend This Device", { onclick: function () { api("/api/devices/" + encodeURIComponent(d.id), { enabled: !d.enabled }).then(poll1); } }),
      d.kind === "local" ? null : button("Remove Device", { variant: "plain", onclick: function () { api("/api/devices/" + encodeURIComponent(d.id), { remove: true }).then(function () { closeSheet(); poll1(); }); } })
    ]));
    if (d.kind === "local") kids.push(el("p", { text: "This device runs the app. It keeps the model files and sends each word through the swarm." }));
    return { title: d.name, kids: kids };
  }

  function addSheet() {
    var input = el("input", { class: "field", id: "add-address", placeholder: "192.168.1.23:7100", autocomplete: "off", autocapitalize: "off", spellcheck: "false", inputmode: "url", "aria-label": "Device address" });
    var err = el("p", { class: "error", hidden: true });
    var add = function () {
      api("/api/devices", { address: input.value.trim() }).then(function () { input.value = ""; closeSheet(); poll1(); })
        .catch(function (e) { err.textContent = e.message; err.hidden = false; });
    };
    input.addEventListener("keydown", function (e) { if (e.key === "Enter") add(); });
    var cmd = status.join.worker;
    return { title: "Add Device", kids: [
      el("p", { text: "Any laptop, desktop or Android phone with SwarmofHope installed can lend its memory. On that device, run:" }),
      el("code", { class: "code", text: cmd }),
      el("div", { class: "actions" }, [button("Copy Command", { size: "sm", onclick: function () { copy(cmd, this); } })]),
      el("p", { text: "Devices on this network usually show up by themselves. If one does not, type its address." }),
      el("div", { class: "field-row" }, [input, button("Add", { variant: "primary", onclick: add })]), err,
      el("h3", { text: "Phones and tablets" }),
      el("p", { text: "To use the app on a phone or tablet, open this link on it. It has the group code in it, so share it only with people you trust." }),
      el("code", { class: "code", text: (status.join.links || [])[0] || "No network address" })
    ] };
  }

  function modelsSheet() {
    var kids = [];
    var cur = status.model && status.model.id;
    if (status.models.length) {
      kids.push(el("h3", { text: "On this device" }));
      var list = el("div", { class: "list" });
      status.models.forEach(function (m) {
        list.appendChild(el("div", { class: "item", "aria-current": m.id === cur ? "true" : null }, [
          el("div", { class: "item__text" }, [el("span", { class: "item__title", text: m.name }), el("span", { class: "item__sub", text: (m.layers || "?") + " layers · " + m.family + (m.supported ? "" : " · not supported") })]),
          m.id === cur ? el("span", { class: "item__sub", text: "In use" }) :
            button("Use", { size: "sm", disabled: !m.supported || busy, onclick: function () { api("/api/models/select", { id: m.id }).then(poll1).catch(alertErr); } })
        ]));
      });
      kids.push(list);
    }
    kids.push(el("h3", { text: "Download from Hugging Face" }));
    kids.push(el("p", { text: "The swarm holds the model in memory as 32-bit numbers, so it needs about 4 GB for each billion parameters, shared across the devices." }));
    var dl = el("div", { class: "list" });
    status.suggested.forEach(function (s) {
      var st = status.downloads[s.repo];
      var have = status.models.some(function (m) { return m.id === s.repo.replace("/", "--"); });
      dl.appendChild(el("div", { class: "item" }, [
        el("div", { class: "item__text" }, [el("span", { class: "item__title", text: s.repo.split("/")[1] }), el("span", { class: "item__sub", text: s.note })]),
        have ? el("span", { class: "item__sub", text: "Downloaded" }) : st && st.state === "downloading" ? el("span", { class: "item__sub", text: "Downloading…" }) :
          button("Download", { size: "sm", icon: "download", onclick: function () { api("/api/models/download", { repo: s.repo }).then(poll1).catch(alertErr); } })
      ]));
    });
    kids.push(dl);
    var input = el("input", { class: "field", placeholder: "owner/model, for example Qwen/Qwen2.5-0.5B-Instruct", autocomplete: "off", autocapitalize: "off", spellcheck: "false", "aria-label": "Hugging Face model" });
    kids.push(el("div", { class: "field-row" }, [input, button("Download", { onclick: function () { api("/api/models/download", { repo: input.value.trim() }).then(poll1).catch(alertErr); } })]));
    Object.keys(status.downloads).forEach(function (repo) {
      var st = status.downloads[repo];
      if (st.state === "downloading") kids.push(progressCard(repo, Math.round(st.done / 1048576) + " of " + (st.total ? Math.round(st.total / 1048576) + " MB" : "…"), st.total ? st.done / st.total : 0));
      if (st.state === "error") kids.push(el("p", { class: "error", text: repo + ": " + st.error }));
    });
    kids.push(el("p", { text: "Llama and Qwen2 models in .safetensors format work. Set HF_TOKEN on this device for gated models." }));
    return { title: "Models", kids: kids };
  }

  function mapSheet() {
    var m = status.model;
    var kids = [];
    var ds = chainOrPlanned();
    if (!m || !ds.length) {
      kids.push(el("p", { text: m ? "The model is not shared out yet. It is shared out when you ask the first question." : "Add a model first." }));
    } else {
      var bar = el("div", { class: "stagebar", role: "img", "aria-label": "How the layers are shared" });
      ds.forEach(function (d) { bar.appendChild(el("span", { style: "flex:" + (d.layers[1] - d.layers[0]), title: d.name + ", " + layersText(d) })); });
      kids.push(el("p", { text: "Each word goes through these devices in order. Each one runs its layers of " + m.name + " and sends the result to the next." }));
      kids.push(bar);
      var pipe = el("div", { class: "pipeline" });
      ds.forEach(function (d) {
        var online = d.state === "online" || d.state === "suspect";
        pipe.appendChild(el("div", { class: "item hop" }, [
          el("span", { class: "hop__name", text: d.name }),
          el("span", { class: "hop__ms" }, [el("span", { text: d.tokens_served ? d.compute_ms + " ms work · " + d.network_ms + " ms network" : "" }), d.kind === "local" ? null : signalBars(d.latency_ms, online)]),
          el("span", { class: "hop__layers", text: layersText(d) + (d.layers[0] === 0 ? " + input" : "") + (d.layers[1] === m.layers ? " + output" : "") })
        ]));
      });
      kids.push(pipe);
    }
    kids.push(el("h3", { text: "How to share the model" }));
    var seg = el("div", { class: "segmented", role: "group", "aria-label": "How to share the model" }, ["spread", "fewest"].map(function (mode) {
      return el("button", { type: "button", "aria-pressed": status.mode === mode ? "true" : "false", text: mode === "spread" ? "Every Device" : "Fewest Devices",
        onclick: function () { api("/api/settings", { mode: mode }).then(poll1); } });
    }));
    kids.push(seg);
    kids.push(el("p", { text: status.mode === "spread" ? "Every device that lends memory holds a part. This lets the swarm run models that no single device can hold." :
      "The model goes on as few devices as it fits on. Fewer hops make each answer faster." }));
    if (status.plan_error) kids.push(el("p", { class: "error", text: status.plan_error }));
    kids.push(el("div", { class: "actions" }, [button("Share Out Again", { disabled: busy, onclick: function () { api("/api/plan", {}).then(poll1); } })]));
    var ev = (status.events || []).slice(-6).reverse();
    if (ev.length) {
      kids.push(el("h3", { text: "Recent" }));
      kids.push(el("div", { class: "list" }, ev.map(function (e) {
        var t = new Date(e.t * 1000);
        return el("div", { class: "item" }, [el("div", { class: "item__text" }, [el("span", { class: "item__sub", text: t.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }) }), el("span", { text: e.text })])]);
      })));
    }
    return { title: "Swarm Map", kids: kids };
  }

  function alertErr(e) { window.alert(e.message); }
  function poll1() { return api("/api/status").then(function (s) { status = s; render(); }); }

  // ---------------------------------------------------------------- wiring
  $("open-side").appendChild(icon("sidebar", 16));
  $("open-models").appendChild(icon("doc", 16));
  $("open-map").appendChild(icon("layers", 16));
  $("new-chat").appendChild(icon("compose", 16));
  $("sheet-layer").querySelector(".sheet__head [data-close]").appendChild(icon("close", 16));
  setSendButton();

  function setSide(open) { $("app").classList.toggle("side-open", open); $("scrim").hidden = !open; }
  $("open-side").addEventListener("click", function () { setSide(true); });
  $("scrim").addEventListener("click", function () { setSide(false); });
  $("side").addEventListener("click", function (e) { if (e.target.closest(".ir-row, #add-device")) setSide(false); });
  $("add-device").addEventListener("click", function () { openSheet("add"); });
  $("open-models").addEventListener("click", function () { openSheet("models"); });
  $("open-map").addEventListener("click", function () { openSheet("map"); });
  $("new-chat").addEventListener("click", function () { if (busy) return; chat = []; saveChat(); threadKey = ""; render(); $("field").focus(); });
  $("sheet-layer").addEventListener("click", function (e) { if (e.target.closest("[data-close]")) closeSheet(); });
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape") { if (sheet) closeSheet(); else setSide(false); }
    if ((e.metaKey || e.ctrlKey) && e.key === "n" && !e.shiftKey && !e.altKey) { e.preventDefault(); $("new-chat").click(); }
    if ((e.metaKey || e.ctrlKey) && e.key === "i") { e.preventDefault(); openSheet("map"); }
  });
  $("field").addEventListener("input", function () { autosize(); setSendButton(); });
  $("field").addEventListener("keydown", function (e) {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send($("field").value); }
  });
  $("composer").addEventListener("submit", function (e) {
    e.preventDefault();
    if (busy) { if (controller) controller.abort(); return; }
    send($("field").value);
  });

  if ("serviceWorker" in navigator && window.isSecureContext) navigator.serviceWorker.register("/sw.js").catch(function () { });
  poll();
})();
