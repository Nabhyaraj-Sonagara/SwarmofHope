/* SwarmofHope web app. Plain JavaScript, no build step, no CDN, works offline.
   Markup follows ui.css: IBM Carbon structure with Iris identity, light theme only. */
(function () {
  "use strict";

  // ---------------------------------------------------------------- pieces
  var PATHS = { // line glyphs on a 24-unit grid (Iris style), 1.7 stroke
    plus: ["M12 5v14", "M5 12h14"],
    "arrow-up": ["M12 19V5", "M6 11l6-6 6 6"],
    send: ["M4 12h14", "M12 6l6 6-6 6"],
    "shield-lock": ["M12 3l7 3v5.5c0 4.3-3 7.9-7 9.5-4-1.6-7-5.2-7-9.5V6l7-3z", "M9.5 11.5h5v4h-5z", "M10.5 11.5v-1.2a1.5 1.5 0 0 1 3 0v1.2"],
    "shield-alert": ["M12 3l7 3v5.5c0 4.3-3 7.9-7 9.5-4-1.6-7-5.2-7-9.5V6l7-3z", "M12 8.5v4.5", "M12 16v.01"],
    check: ["M5 12.5l4.5 4.5L19 7.5"],
    alert: ["M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z", "M12 7.5v5.5", "M12 16.5v.01"],
    info: ["M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z", "M12 11v5", "M12 7.8v.01"],
    heal: ["M4 12a8 8 0 0 1 14-5.3", "M18 3v4h-4", "M20 12a8 8 0 0 1-14 5.3", "M6 21v-4h4"],
    model: ["M12 3l8 4.5v9L12 21l-8-4.5v-9L12 3z", "M12 12l8-4.5", "M12 12v9", "M12 12L4 7.5"],
    download: ["M12 4v11", "M7 10.5l5 5 5-5", "M5 20h14"],
    menu: ["M4 7h16", "M4 12h16", "M4 17h16"],
    close: ["M6 6l12 12", "M18 6L6 18"],
    stop: ["M8 8h8v8H8z"],
    compose: ["M4 20h4L19 9l-4-4L4 16v4z", "M13.5 6.5l4 4"],
    layers: ["M12 3l9 5-9 5-9-5 9-5z", "M3 13l9 5 9-5", "M3 17.5l9 5 9-5"],
    copy: ["M9 9h11v11H9z", "M5 15H4V4h11v1"],
    user: ["M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8z", "M4.5 20a7.5 7.5 0 0 1 15 0"]
  };
  var PRISM = ["var(--prism-violet)", "var(--prism-sky)", "var(--prism-aqua)", "var(--prism-lime)", "var(--prism-amber)", "var(--prism-rose)"];

  function el(tag, attrs, kids) {
    var e = document.createElement(tag);
    if (attrs) for (var k in attrs) {
      var v = attrs[k];
      if (v == null || v === false) continue;
      if (k === "class") e.className = v;
      else if (k === "text") e.textContent = v;
      else if (k === "style") Object.assign(e.style, v); // CSSOM, so the CSP needs no 'unsafe-inline'
      else if (k.slice(0, 2) === "on") e.addEventListener(k.slice(2), v);
      else e.setAttribute(k, v === true ? "" : v);
    }
    (kids || []).forEach(function (c) { if (c != null && c !== false) e.appendChild(typeof c === "string" ? document.createTextNode(c) : c); });
    return e;
  }

  function icon(name, size, label) {
    var ns = "http://www.w3.org/2000/svg";
    var s = document.createElementNS(ns, "svg");
    s.setAttribute("class", "icon"); s.setAttribute("width", size || 16); s.setAttribute("height", size || 16);
    s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("fill", name === "stop" ? "currentColor" : "none");
    s.setAttribute("stroke", "currentColor"); s.setAttribute("stroke-width", "1.7");
    s.setAttribute("stroke-linecap", "round"); s.setAttribute("stroke-linejoin", "round");
    if (label) { s.setAttribute("role", "img"); s.setAttribute("aria-label", label); } else s.setAttribute("aria-hidden", "true");
    (PATHS[name] || []).forEach(function (d) { var p = document.createElementNS(ns, "path"); p.setAttribute("d", d); s.appendChild(p); });
    return s;
  }

  // Carbon button: label on the left, icon on the right.
  function button(label, opts) {
    opts = opts || {};
    var cls = "btn btn--" + (opts.kind || "secondary") + (opts.size ? " btn--" + opts.size : "");
    var b = el("button", { type: "button", class: cls, onclick: opts.onclick, disabled: opts.disabled });
    b.appendChild(el("span", { text: label }));
    if (opts.icon) b.appendChild(icon(opts.icon, 16));
    return b;
  }

  function tag(text, tone) { return el("span", { class: "tag" + (tone ? " tag--" + tone : ""), text: text }); }

  function dot(state) {
    var online = state === "online", suspect = state === "suspect";
    return el("span", { class: "dot" + (online ? " dot--online" : suspect ? " dot--suspect" : ""), role: "img",
      "aria-label": online ? "Online" : suspect ? "Not answering" : "Offline" });
  }

  function signalBars(latency, online, measuring) {
    var level = !online ? "off" : (latency == null || measuring) ? "measuring" : latency < 40 ? 3 : latency < 120 ? 2 : 1;
    var label = !online ? "Offline" : latency == null ? "Measuring latency…" : "Latency: " + Math.round(latency) + " ms";
    return el("span", { class: "signal signal--" + level, role: "img", "aria-label": label, title: label }, [el("i"), el("i"), el("i")]);
  }

  // Carbon inline notification. tone: info | warning | error | success
  function notice(text, tone, title) {
    tone = tone || "info";
    var glyph = { info: "shield-lock", warning: "shield-alert", error: "alert", success: "heal" }[tone];
    return el("div", { class: "note note--" + tone, role: tone === "error" || tone === "warning" ? "alert" : "status" }, [
      icon(glyph, 16),
      el("div", { class: "note__text" }, [title ? el("span", { class: "note__title", text: title }) : null, text])
    ]);
  }

  function progress(fraction, label) {
    var pct = Math.max(0, Math.min(100, Math.round((fraction || 0) * 100)));
    return el("div", { class: "progress", role: "progressbar", "aria-valuemin": 0, "aria-valuemax": 100, "aria-valuenow": pct, "aria-label": label },
      [el("div", { class: "progress__fill", style: { width: pct + "%" } })]);
  }

  function fileItem(name, sizeText, fraction) {
    var inFlight = typeof fraction === "number" && fraction < 1;
    return el("div", { class: "file" }, [
      el("span", { class: "file__name", title: name, text: name }),
      el("span", { class: "file__size", text: inFlight ? Math.round(fraction * 100) + "% · " + sizeText : sizeText }),
      inFlight ? progress(fraction, name) : null
    ]);
  }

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
  function isOnline(d) { return d.state === "online" || d.state === "suspect"; }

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
    var online = isOnline(d);
    var inChain = status.chain.indexOf(d.id) >= 0;
    var sub = d.kind === "local" ? "this device" : d.address;
    if (d.layers) sub += " · " + layersText(d);
    else if (!d.enabled) sub += " · not lending";
    var loading = d.load_state === "loading" && d.layers;
    var end = d.kind === "local" ? (inChain ? tag("in use", "violet") : null) : el("span", { class: "device__end" }, [
      el("span", { text: d.latency_ms == null ? "" : Math.round(d.latency_ms) + " ms" }),
      signalBars(d.latency_ms, online, d.state === "suspect")
    ]);
    var text = el("span", { class: "device__text" }, [
      el("span", { class: "device__name", text: d.name }),
      el("span", { class: "device__sub", text: sub }),
      loading ? progress(d.load_progress, "Loading layers on " + d.name) : null
    ]);
    return el("button", {
      type: "button", class: "device" + (d.enabled ? "" : " is-off"), "aria-current": inChain ? "true" : null,
      title: inChain ? d.name + " holds part of the model" : d.name,
      onclick: function () { openSheet("device", d.id); }
    }, [dot(d.state), text, end]);
  }

  function renderSidebar() {
    var box = $("devices");
    var local = status.devices.filter(function (d) { return d.kind === "local"; });
    var remote = status.devices.filter(function (d) { return d.kind !== "local"; });
    var on = remote.filter(isOnline).length;
    var kids = [
      el("div", { class: "side__heading" }, [el("span", { text: "This device" })]),
    ].concat(local.map(deviceRow)).concat([
      el("div", { class: "side__heading" }, [el("span", { text: "Swarm" }), remote.length ? tag(on + " of " + remote.length + " online", on ? "green" : null) : null])
    ]).concat(remote.length ? remote.map(deviceRow) : [el("div", { class: "side__empty", text: "Looking for devices on this network…" })]);
    box.replaceChildren.apply(box, kids);
    var link = (status.join.links || [])[0];
    $("join-link").textContent = link || "No network address";
    if (link && !$("copy-join")) {
      var b = el("button", { type: "button", class: "header__action", id: "copy-join", "aria-label": "Copy group link", title: "Copy group link",
        onclick: function () { copy(link, this); } }, [icon("copy", 16)]);
      $("join-link").parentNode.appendChild(b);
    }
  }

  function renderTitle() {
    var m = status.model;
    $("title").textContent = m ? m.name : "No model";
    var sub = $("subtitle");
    sub.classList.toggle("is-live", busy || status.plan_state === "loading");
    if (busy) sub.textContent = "Answering…";
    else if (status.plan_state === "loading") sub.textContent = "Sharing out the layers…";
    else if (!m) sub.textContent = "Add a model to start";
    else {
      var on = status.devices.filter(function (d) { return d.enabled && d.state === "online"; }).length;
      var parts = [m.layers + " layers", on + (on === 1 ? " device" : " devices")];
      if (status.stats.tokens_per_s) parts.push(status.stats.tokens_per_s.toFixed(1) + " tokens/s");
      sub.textContent = parts.join(" · ");
    }
    setSendButton();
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
    chat.forEach(function (msg) {
      if (msg === live && !msg.content && !msg.failed) return; // the typing row stands in for it
      if (msg.kind === "notice") { inner.appendChild(notice(msg.content, msg.tone, msg.title)); return; }
      inner.appendChild(message(msg));
    });
    if (busy && live && !live.content) {
      inner.appendChild(el("div", { class: "msg" }, [
        el("div", { class: "msg__avatar" }, [el("img", { src: "/static/icons/iris-mark.svg", width: 18, height: 18, alt: "" })]),
        el("div", { class: "msg__head" }, [el("span", { class: "msg__who", text: "Swarm" }),
          el("span", { class: "typing", role: "status", "aria-label": "The swarm is answering" }, [el("span"), el("span"), el("span")])])
      ]));
    }
    t.replaceChildren(inner);
    if (nearBottom || busy) t.scrollTop = t.scrollHeight;
  }

  function message(msg) {
    var me = msg.role === "user";
    var meta = null;
    if (msg.failed) meta = el("span", { class: "msg__meta is-failed" }, [icon("alert", 14), "Not answered. " + msg.failed]);
    else if (msg.meta) meta = el("span", { class: "msg__meta", text: msg.meta });
    var cls = "msg" + (me ? " msg--me" : "") + (msg.arriving ? " is-arriving" : "");
    msg.arriving = false;
    return el("div", { class: cls }, [
      el("div", { class: "msg__avatar", "aria-hidden": "true" }, me ? [icon("user", 16)] : [el("img", { src: "/static/icons/iris-mark.svg", width: 18, height: 18, alt: "" })]),
      el("div", { class: "msg__head" }, [el("span", { class: "msg__who", text: me ? "You" : "Swarm" }), meta]),
      el("div", { class: "msg__body", text: shown(msg.content) || (msg === live ? "…" : "") })
    ]);
  }

  function shown(text) { return (text || "").replace(/^\s+/, ""); } // models often open with blank lines

  function emptyState() {
    var m = status.model;
    var box = el("div", { class: "empty" }, [el("img", { src: "/static/icons/iris-mark.svg", width: 48, height: 48, alt: "" })]);
    if (!m) {
      box.appendChild(el("h1", { class: "empty__title", text: "Add a model" }));
      box.appendChild(el("p", { class: "empty__text", text: status.model_error || "Pick a model to download. The swarm shares it out to every device, so each device holds only a part." }));
      box.appendChild(button("Choose a model", { kind: "primary", size: "lg", icon: "model", onclick: function () { openSheet("models"); } }));
      return box;
    }
    if (status.plan_state === "loading") {
      box.appendChild(el("h1", { class: "empty__title", text: "Sharing out the model" }));
      box.appendChild(el("p", { class: "empty__text", text: "Each device gets its layers. Devices that do not have the model get only their part from this device." }));
      var list = el("div", { class: "empty__list" });
      chainOrPlanned().forEach(function (d) {
        list.appendChild(fileItem(d.name + (d.layers ? " · " + layersText(d) : ""), d.fetched_mb ? Math.round(d.fetched_mb) + " MB received" : "loading", d.load_state === "ready" ? 1 : d.load_progress));
      });
      box.appendChild(list);
      return box;
    }
    var on = status.devices.filter(function (d) { return d.enabled && d.state === "online"; }).length;
    box.appendChild(el("h1", { class: "empty__title", text: "Ask the swarm" }));
    box.appendChild(el("p", { class: "empty__text", text: m.name + " runs across " + on + (on === 1 ? " device" : " devices") + " on this network. Each device holds a part of the model." }));
    if (status.plan_state === "error") box.appendChild(notice(status.plan_error, "error", "Could not share out the model."));
    box.appendChild(notice("Devices in the swarm can read the work they do.", "info", "Questions and answers stay on this network."));
    return box;
  }

  function chainOrPlanned() {
    return status.devices.filter(function (d) { return d.layers; }).sort(function (a, b) { return a.layers[0] - b.layers[0]; });
  }

  // ---------------------------------------------------------------- chat
  function send(text) {
    if (busy || !text.trim() || !status || !status.model) return;
    chat.push({ role: "user", content: text, arriving: true });
    live = { role: "assistant", content: "", arriving: true };
    chat.push(live);
    busy = true;
    $("field").value = ""; autosize();
    setSendButton();
    threadKey = ""; render();
    var history = chat.filter(function (m) { return m.kind !== "notice" && m !== live && !m.failed; })
      .map(function (m) { return { role: m.role, content: m.content }; }).slice(-12);
    controller = new AbortController();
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
        busy = false; live = null; controller = null;
        saveChat(); setSendButton(); threadKey = ""; render();
      });
  }

  function onEvent(e) {
    if (!live) return;
    if (e.type === "token") {
      live.content += e.text;
      renderThreadLive();
    } else if (e.type === "plan") {
      threadKey = "";
    } else if (e.type === "heal") {
      var idx = chat.indexOf(live);
      chat.splice(idx, 0, { kind: "notice", tone: "success", title: e.device + " stopped answering.",
        content: "The swarm moved its layers to the devices that are left and went on from where it was." });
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
    var bodies = t.querySelectorAll(".msg:not(.msg--me) .msg__body");
    var last = bodies[bodies.length - 1];
    if (last && live.content && !t.querySelector(".typing")) {
      last.textContent = shown(live.content);
      t.scrollTop = t.scrollHeight;
    } else { threadKey = ""; renderThread(); }
  }

  function setSendButton() {
    var b = $("send");
    b.replaceChildren(icon(busy ? "stop" : "send", 20));
    b.className = "btn composer__send " + (busy ? "btn--secondary" : "btn--primary");
    b.setAttribute("aria-label", busy ? "Stop" : "Send");
    b.title = busy ? "Stop" : "Send";
    b.disabled = !busy && (!$("field").value.trim() || !(status && status.model));
  }

  function autosize() {
    var f = $("field");
    f.style.height = "auto";
    f.style.height = Math.min(f.scrollHeight + 1, 160) + "px";
  }

  // ---------------------------------------------------------------- modals
  function openSheet(kind, id) {
    sheet = { kind: kind, id: id };
    $("sheet-layer").hidden = false;
    $("open-map").setAttribute("aria-pressed", kind === "map" ? "true" : "false");
    renderSheet(true);
    var first = $("sheet-body").querySelector("input, button");
    if (first && kind !== "device") first.focus();
  }
  function closeSheet() { sheet = null; $("sheet-layer").hidden = true; $("open-map").setAttribute("aria-pressed", "false"); }

  function renderSheet(force) {
    var body = $("sheet-body");
    if (!force && body.contains(document.activeElement) && document.activeElement.tagName === "INPUT") return; // do not redraw under typing
    var fn = { device: deviceSheet, add: addSheet, models: modelsSheet, map: mapSheet }[sheet.kind];
    var r = fn();
    if (!r) { closeSheet(); return; }
    $("sheet-label").textContent = r.label || "SwarmofHope";
    $("sheet-title").textContent = r.title;
    body.replaceChildren.apply(body, r.kids);
  }

  function copy(text, btn) {
    var done = function () {
      if (!btn) return;
      var label = btn.querySelector("span");
      if (label) { var t = label.textContent; label.textContent = "Copied"; setTimeout(function () { label.textContent = t; }, 1200); }
      else { btn.title = "Copied"; setTimeout(function () { btn.title = "Copy group link"; }, 1200); }
    };
    if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(text).then(done);
    else {
      var a = el("textarea", { class: "sr-only" }); a.value = text; document.body.appendChild(a); a.select();
      try { document.execCommand("copy"); done(); } catch (e) { } a.remove();
    }
  }

  function snippet(text, copyLabel) {
    return el("div", { class: "snippet" }, [
      el("code", { class: "snippet__code", text: text }),
      button(copyLabel || "Copy", { kind: "ghost", icon: "copy", onclick: function () { copy(text, this); } })
    ]);
  }

  function stateTag(d) {
    return {
      online: tag("Online", "green"), suspect: tag("Not answering…", "amber"),
      offline: tag("Offline"), connecting: tag("Connecting…")
    }[d.state] || tag(d.state);
  }

  function deviceSheet() {
    var d = status.devices.filter(function (x) { return x.id === sheet.id; })[0];
    if (!d) return null;
    var online = isOnline(d);
    var rows = [
      ["Status", stateTag(d)],
      ["Address", el("span", { class: "mono", text: d.address })],
      ["System", (d.platform || "Unknown") + (d.cpus ? " · " + d.cpus + " CPUs" : "")],
      ["Memory free", gb(d.mem_free_gb) + (d.mem_total_gb ? " of " + gb(d.mem_total_gb) : "")],
      ["Holds", d.layers ? layersText(d) : "nothing yet"],
      d.kind === "local" ? null : ["Latency", d.latency_ms == null ? "Measuring latency…" : Math.round(d.latency_ms) + " ms"],
      ["Last token", d.tokens_served ? d.compute_ms + " ms work, " + d.network_ms + " ms network" : "none yet"]
    ];
    var facts = el("dl", { class: "facts" });
    rows.forEach(function (r) { if (r) { facts.appendChild(el("dt", { text: r[0] })); facts.appendChild(el("dd", null, [r[1]])); } });
    var kids = [facts];
    if (d.load_error) kids.push(notice(d.load_error, "error", "Could not load layers."));
    if (d.error && !online) kids.push(notice(d.error, "warning", "Not reachable."));
    if (d.kind === "local") kids.push(el("p", { text: "This device runs the app. It keeps the model files and sends each word through the swarm." }));
    kids.push(el("div", { class: "actions" }, [
      button(d.enabled ? "Stop lending" : "Lend this device", { kind: d.enabled ? "tertiary" : "primary",
        onclick: function () { api("/api/devices/" + encodeURIComponent(d.id), { enabled: !d.enabled }).then(poll1); } }),
      d.kind === "local" ? null : button("Remove device", { kind: "danger-ghost", onclick: function () { api("/api/devices/" + encodeURIComponent(d.id), { remove: true }).then(function () { closeSheet(); poll1(); }); } })
    ]));
    return { label: d.kind === "local" ? "This device" : "Device", title: d.name, kids: kids };
  }

  function addSheet() {
    var input = el("input", { class: "field mono", id: "add-address", placeholder: "192.168.1.23:7100", autocomplete: "off", autocapitalize: "off", spellcheck: "false", inputmode: "url" });
    var err = el("p", { class: "field-error", hidden: true });
    var add = function () {
      api("/api/devices", { address: input.value.trim() }).then(function () { input.value = ""; closeSheet(); poll1(); })
        .catch(function (e) { err.textContent = e.message; err.hidden = false; });
    };
    input.addEventListener("keydown", function (e) { if (e.key === "Enter") add(); });
    return { label: "Swarm", title: "Add a device", kids: [
      el("p", { text: "Any laptop or desktop with SwarmofHope installed can lend its memory. On that device, run:" }),
      snippet(status.join.worker, "Copy"),
      el("p", { text: "Devices on this network usually show up by themselves. If one does not, type its address." }),
      el("div", null, [
        el("label", { class: "field-label", for: "add-address", text: "Device address" }),
        el("div", { class: "field-row" }, [input, button("Add", { kind: "primary", icon: "plus", onclick: add })]), err
      ]),
      el("h3", { text: "Phones and tablets" }),
      el("p", { text: "To use the app on a phone or tablet, open this link on it. It has the group code in it, so share it only with people you trust." }),
      snippet((status.join.links || [])[0] || "No network address", "Copy")
    ] };
  }

  function modelsSheet() {
    var kids = [];
    var cur = status.model && status.model.id;
    if (status.models.length) {
      kids.push(el("h3", { text: "On this device" }));
      var list = el("div", { class: "list" });
      status.models.forEach(function (m) {
        list.appendChild(el("div", { class: "row", "aria-current": m.id === cur ? "true" : null }, [
          el("div", { class: "row__text" }, [el("span", { class: "row__title", text: m.name }), el("span", { class: "row__sub", text: (m.layers || "?") + " layers · " + m.family })]),
          !m.supported ? tag("Not supported") : m.id === cur ? tag("In use", "violet") :
            button("Use", { kind: "tertiary", size: "sm", disabled: busy, onclick: function () { api("/api/models/select", { id: m.id }).then(poll1).catch(alertErr); } })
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
      dl.appendChild(el("div", { class: "row" }, [
        el("div", { class: "row__text" }, [el("span", { class: "row__title", text: s.repo.split("/")[1] }), el("span", { class: "row__sub", text: s.note })]),
        have ? tag("Downloaded", "green") : st && st.state === "downloading" ? tag("Downloading…", "violet") :
          button("Download", { kind: "ghost", size: "sm", icon: "download", onclick: function () { api("/api/models/download", { repo: s.repo }).then(poll1).catch(alertErr); } })
      ]));
    });
    kids.push(dl);
    var input = el("input", { class: "field mono", id: "hf-repo", placeholder: "owner/model", autocomplete: "off", autocapitalize: "off", spellcheck: "false" });
    kids.push(el("div", null, [
      el("label", { class: "field-label", for: "hf-repo", text: "Any other model, for example Qwen/Qwen2.5-0.5B-Instruct" }),
      el("div", { class: "field-row" }, [input, button("Download", { kind: "primary", icon: "download", onclick: function () { api("/api/models/download", { repo: input.value.trim() }).then(poll1).catch(alertErr); } })])
    ]));
    Object.keys(status.downloads).forEach(function (repo) {
      var st = status.downloads[repo];
      if (st.state === "downloading") kids.push(fileItem(repo, Math.round(st.done / 1048576) + " of " + (st.total ? Math.round(st.total / 1048576) + " MB" : "…"), st.total ? st.done / st.total : 0));
      if (st.state === "error") kids.push(notice(st.error, "error", repo));
    });
    kids.push(el("p", { text: "Llama and Qwen2 models in .safetensors format work. Set HF_TOKEN on this device for gated models." }));
    return { label: "Library", title: "Models", kids: kids };
  }

  function mapSheet() {
    var m = status.model;
    var kids = [];
    var ds = chainOrPlanned();
    if (!m || !ds.length) {
      kids.push(el("p", { text: m ? "The model is not shared out yet. It is shared out when you ask the first question." : "Add a model first." }));
    } else {
      kids.push(el("p", { text: "Each word goes through these devices in order. Each one runs its layers of " + m.name + " and sends the result to the next." }));
      var bar = el("div", { class: "stagebar", role: "img", "aria-label": "How the layers are shared: " + ds.map(function (d) { return d.name + " " + layersText(d); }).join(", ") });
      ds.forEach(function (d, i) { bar.appendChild(el("span", { style: { flex: String(d.layers[1] - d.layers[0]), background: PRISM[i % PRISM.length] }, title: d.name + ", " + layersText(d) })); });
      kids.push(bar);
      var pipe = el("div", { class: "list" });
      ds.forEach(function (d, i) {
        pipe.appendChild(el("div", { class: "hop" }, [
          el("span", { class: "hop__swatch", style: { background: PRISM[i % PRISM.length] } }),
          el("span", { class: "hop__name", text: d.name }),
          el("span", { class: "hop__end" }, [el("span", { text: d.tokens_served ? d.compute_ms + " ms work · " + d.network_ms + " ms network" : "" }), d.kind === "local" ? null : signalBars(d.latency_ms, isOnline(d))]),
          el("span", { class: "hop__layers", text: layersText(d) + (d.layers[0] === 0 ? " + input" : "") + (d.layers[1] === m.layers ? " + output" : "") })
        ]));
      });
      kids.push(pipe);
    }
    kids.push(el("h3", { text: "How to share the model" }));
    kids.push(el("div", { class: "switcher", role: "group", "aria-label": "How to share the model" }, ["spread", "fewest"].map(function (mode) {
      return el("button", { type: "button", "aria-pressed": status.mode === mode ? "true" : "false", text: mode === "spread" ? "Every device" : "Fewest devices",
        onclick: function () { api("/api/settings", { mode: mode }).then(poll1); } });
    })));
    kids.push(el("p", { text: status.mode === "spread" ? "Every device that lends memory holds a part. This lets the swarm run models that no single device can hold." :
      "The model goes on as few devices as it fits on. Fewer hops make each answer faster." }));
    if (status.plan_error) kids.push(notice(status.plan_error, "error", "Could not share out the model."));
    kids.push(el("div", { class: "actions" }, [button("Share out again", { kind: "tertiary", icon: "heal", disabled: busy, onclick: function () { api("/api/plan", {}).then(poll1); } })]));
    var ev = (status.events || []).slice(-6).reverse();
    if (ev.length) {
      kids.push(el("h3", { text: "Recent" }));
      kids.push(el("div", { class: "list" }, ev.map(function (e) {
        var t = new Date(e.t * 1000);
        return el("div", { class: "row" }, [el("span", { class: "row__time", text: t.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }) }), el("span", { class: "row__text", text: e.text })]);
      })));
    }
    return { label: "Swarm", title: "Swarm map", kids: kids };
  }

  function alertErr(e) { window.alert(e.message); }
  function poll1() { return api("/api/status").then(function (s) { status = s; render(); }); }

  // ---------------------------------------------------------------- wiring
  $("open-side").appendChild(icon("menu", 20));
  $("open-models").appendChild(icon("model", 20));
  $("open-map").appendChild(icon("layers", 20));
  $("new-chat").appendChild(icon("compose", 20));
  $("add-device").appendChild(icon("plus", 16));
  $("sheet-layer").querySelector(".modal__head [data-close]").appendChild(icon("close", 20));
  setSendButton();

  function setSide(open) {
    $("app").classList.toggle("side-open", open);
    $("open-side").setAttribute("aria-expanded", open ? "true" : "false");
  }
  $("open-side").addEventListener("click", function () { setSide(!$("app").classList.contains("side-open")); });
  $("scrim").addEventListener("click", function () { setSide(false); });
  $("side").addEventListener("click", function (e) { if (e.target.closest(".device, #add-device")) setSide(false); });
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
