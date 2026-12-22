/* Swarm of Hope web app on IBM Carbon (carbon.css). Plain JavaScript: no build step, no CDN, works offline. */
(function () {
  "use strict";

  // ---------------------------------------------------------------- Carbon pieces
  // Icons from @carbon/icons (Apache License 2.0), 32-unit grid, filled with currentColor.
  var ICONS = {
    "add": "<path d=\"M17 15 17 8 15 8 15 15 8 15 8 17 15 17 15 24 17 24 17 17 24 17 24 15z\"/>",
    "send": "<path d=\"M27.45,15.11l-22-11a1,1,0,0,0-1.08.12,1,1,0,0,0-.33,1L7,16,4,26.74A1,1,0,0,0,5,28a1,1,0,0,0,.45-.11l22-11a1,1,0,0,0,0-1.78Zm-20.9,10L8.76,17H18V15H8.76L6.55,6.89,24.76,16Z\"/>",
    "stop--filled": "<path d=\"M16,2A14,14,0,1,0,30,16,14,14,0,0,0,16,2Zm6,18a2,2,0,0,1-2,2H12a2,2,0,0,1-2-2V12a2,2,0,0,1,2-2h8a2,2,0,0,1,2,2Z\"/>",
    "close": "<path d=\"M17.4141 16 24 9.4141 22.5859 8 16 14.5859 9.4143 8 8 9.4141 14.5859 16 8 22.5859 9.4143 24 16 17.4141 22.5859 24 24 22.5859 17.4141 16z\"/>",
    "mobile": "<path d=\"M22,4H10A2.002,2.002,0,0,0,8,6V28a2.0023,2.0023,0,0,0,2,2H22a2.0027,2.0027,0,0,0,2-2V6A2.0023,2.0023,0,0,0,22,4Zm0,2,0,2H10V6ZM10,28V10H22V28Z\"/>",
    "menu": "<path d=\"M4 6H28V8H4z\"/><path d=\"M4 24H28V26H4z\"/><path d=\"M4 12H28V14H4z\"/><path d=\"M4 18H28V20H4z\"/>",
    "flow": "<path d=\"M27,22.14V17a2,2,0,0,0-2-2H17V9.86a4,4,0,1,0-2,0V15H7a2,2,0,0,0-2,2v5.14a4,4,0,1,0,2,0V17H25v5.14a4,4,0,1,0,2,0ZM8,26a2,2,0,1,1-2-2A2,2,0,0,1,8,26ZM14,6a2,2,0,1,1,2,2A2,2,0,0,1,14,6ZM26,28a2,2,0,1,1,2-2A2,2,0,0,1,26,28Z\"/>",
    "add-comment": "<path d=\"M17.74,30,16,29l4-7h6a2,2,0,0,0,2-2V8a2,2,0,0,0-2-2H6A2,2,0,0,0,4,8V20a2,2,0,0,0,2,2h9v2H6a4,4,0,0,1-4-4V8A4,4,0,0,1,6,4H26a4,4,0,0,1,4,4V20a4,4,0,0,1-4,4H21.16Z\"/><path d=\"M17 9 15 9 15 13 11 13 11 15 15 15 15 19 17 19 17 15 21 15 21 13 17 13 17 9z\"/>",
    "download": "<path d=\"M26,24v4H6V24H4v4H4a2,2,0,0,0,2,2H26a2,2,0,0,0,2-2h0V24Z\"/><path d=\"M26 14 24.59 12.59 17 20.17 17 2 15 2 15 20.17 7.41 12.59 6 14 16 24 26 14z\"/>",
    "information--filled": "<path fill=\"none\" d=\"M16,8a1.5,1.5,0,1,1-1.5,1.5A1.5,1.5,0,0,1,16,8Zm4,13.875H17.125v-8H13v2.25h1.875v5.75H12v2.25h8Z\" data-icon-path=\"inner-path\"/><path d=\"M16,2A14,14,0,1,0,30,16,14,14,0,0,0,16,2Zm0,6a1.5,1.5,0,1,1-1.5,1.5A1.5,1.5,0,0,1,16,8Zm4,16.125H12v-2.25h2.875v-5.75H13v-2.25h4.125v8H20Z\"/>",
    "warning--filled": "<path d=\"M16,2C8.3,2,2,8.3,2,16s6.3,14,14,14s14-6.3,14-14C30,8.3,23.7,2,16,2z M14.9,8h2.2v11h-2.2V8z M16,25 c-0.8,0-1.5-0.7-1.5-1.5S15.2,22,16,22c0.8,0,1.5,0.7,1.5,1.5S16.8,25,16,25z\"/><path fill=\"none\" d=\"M17.5,23.5c0,0.8-0.7,1.5-1.5,1.5c-0.8,0-1.5-0.7-1.5-1.5S15.2,22,16,22 C16.8,22,17.5,22.7,17.5,23.5z M17.1,8h-2.2v11h2.2V8z\" data-icon-path=\"inner-path\" opacity=\"0\"/>",
    "error--filled": "<path fill=\"none\" d=\"M14.9 7.2H17.1V24.799H14.9z\" data-icon-path=\"inner-path\" transform=\"rotate(-45 16 16)\"/><path d=\"M16,2A13.914,13.914,0,0,0,2,16,13.914,13.914,0,0,0,16,30,13.914,13.914,0,0,0,30,16,13.914,13.914,0,0,0,16,2Zm5.4449,21L9,10.5557,10.5557,9,23,21.4448Z\"/>",
    "checkmark--filled": "<path d=\"M16,2A14,14,0,1,0,30,16,14,14,0,0,0,16,2ZM14,21.5908l-5-5L10.5906,15,14,18.4092,21.41,11l1.5957,1.5859Z\"/><path fill=\"none\" d=\"M14 21.591 9 16.591 10.591 15 14 18.409 21.41 11 23.005 12.585 14 21.591z\" data-icon-path=\"inner-path\"/>",
    "copy": "<path d=\"M28,10V28H10V10H28m0-2H10a2,2,0,0,0-2,2V28a2,2,0,0,0,2,2H28a2,2,0,0,0,2-2V10a2,2,0,0,0-2-2Z\"/><path d=\"M4,18H2V4A2,2,0,0,1,4,2H18V4H4Z\"/>",
    "events": "<path d=\"M26,14H24v2h2a3.0033,3.0033,0,0,1,3,3v4h2V19A5.0058,5.0058,0,0,0,26,14Z\"/><path d=\"M24,4a3,3,0,1,1-3,3,3,3,0,0,1,3-3m0-2a5,5,0,1,0,5,5A5,5,0,0,0,24,2Z\"/><path d=\"M23,30H21V28a3.0033,3.0033,0,0,0-3-3H14a3.0033,3.0033,0,0,0-3,3v2H9V28a5.0059,5.0059,0,0,1,5-5h4a5.0059,5.0059,0,0,1,5,5Z\"/><path d=\"M16,13a3,3,0,1,1-3,3,3,3,0,0,1,3-3m0-2a5,5,0,1,0,5,5A5,5,0,0,0,16,11Z\"/><path d=\"M8,14H6a5.0059,5.0059,0,0,0-5,5v4H3V19a3.0033,3.0033,0,0,1,3-3H8Z\"/><path d=\"M8,4A3,3,0,1,1,5,7,3,3,0,0,1,8,4M8,2a5,5,0,1,0,5,5A5,5,0,0,0,8,2Z\"/>",
    "logout": "<path d=\"M6,30H18a2.0023,2.0023,0,0,0,2-2V25H18v3H6V4H18V7h2V4a2.0023,2.0023,0,0,0-2-2H6A2.0023,2.0023,0,0,0,4,4V28A2.0023,2.0023,0,0,0,6,30Z\"/><path d=\"M20.586 20.586 24.172 17 10 17 10 15 24.172 15 20.586 11.414 22 10 28 16 22 22 20.586 20.586z\"/>",
    "login": "<path d=\"M26,30H14a2,2,0,0,1-2-2V25h2v3H26V4H14V7H12V4a2,2,0,0,1,2-2H26a2,2,0,0,1,2,2V28A2,2,0,0,1,26,30Z\"/><path d=\"M14.59 20.59 18.17 17 4 17 4 15 18.17 15 14.59 11.41 16 10 22 16 16 22 14.59 20.59z\"/>",
    "renew": "<path d=\"M12,10H6.78A11,11,0,0,1,27,16h2A13,13,0,0,0,6,7.68V4H4v8h8Z\"/><path d=\"M20,22h5.22A11,11,0,0,1,5,16H3a13,13,0,0,0,23,8.32V28h2V20H20Z\"/>",
    "machine-learning-model": "<path stroke-width=\"0\" d=\"m27,19c1.6543,0,3-1.3457,3-3s-1.3457-3-3-3c-1.302,0-2.4016.8384-2.8157,2h-5.7703l7.3008-7.3008c.3911.1875.8235.3008,1.2852.3008,1.6543,0,3-1.3457,3-3s-1.3457-3-3-3-3,1.3457-3,3c0,.4619.1135.894.3005,1.2852l-8.3005,8.3008v-6.5859c0-1.1025.897-2,2-2h2v-2h-2c-1.2002,0-2.2661.5425-3,1.3823-.7339-.8398-1.7998-1.3823-3-1.3823h-1c-4.9624,0-9,4.0371-9,9v6c0,4.9629,4.0376,9,9,9h1c1.2002,0,2.2661-.5425,3-1.3823.7339.8398,1.7998,1.3823,3,1.3823h2v-2h-2c-1.103,0-2-.8975-2-2v-6.5859l8.3005,8.3008c-.187.3911-.3005.8232-.3005,1.2852,0,1.6543,1.3457,3,3,3s3-1.3457,3-3-1.3457-3-3-3c-.4617,0-.894.1133-1.2852.3008l-7.3008-7.3008h5.7703c.4141,1.1616,1.5137,2,2.8157,2Zm0-4c.5513,0,1,.4482,1,1s-.4487,1-1,1-1-.4482-1-1,.4487-1,1-1Zm0-11c.5515,0,1,.4487,1,1s-.4485,1-1,1-1-.4487-1-1,.4485-1,1-1Zm-13,8h-2v2h2v4h-2c-1.6543,0-3,1.3457-3,3v2h2v-2c0-.5518.4487-1,1-1h2v4c0,1.1025-.897,2-2,2h-1c-3.5195,0-6.4324-2.6133-6.9202-6h1.9202v-2h-2v-4h3c1.6543,0,3-1.3457,3-3v-2h-2v2c0,.5518-.4487,1-1,1h-2.9202c.4878-3.3867,3.4006-6,6.9202-6h1c1.103,0,2,.8975,2,2v4Zm14,15c0,.5513-.4485,1-1,1s-1-.4487-1-1,.4485-1,1-1,1,.4487,1,1Z\"/>"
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
    var s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    s.setAttribute("class", "cds--icon");
    s.setAttribute("width", size || 16); s.setAttribute("height", size || 16);
    s.setAttribute("viewBox", "0 0 32 32"); s.setAttribute("fill", "currentColor"); s.setAttribute("focusable", "false");
    if (label) { s.setAttribute("role", "img"); s.setAttribute("aria-label", label); } else s.setAttribute("aria-hidden", "true");
    s.innerHTML = ICONS[name] || "";
    return s;
  }

  // Carbon button: text on the left, icon on the right. kind: primary, secondary, tertiary, ghost, danger.
  function button(label, opts) {
    opts = opts || {};
    var cls = "cds--btn cds--btn--" + (opts.kind || "secondary") + (opts.size ? " cds--btn--" + opts.size : "") + (opts.cls ? " " + opts.cls : "");
    var b = el("button", { type: "button", class: cls, id: opts.id, onclick: opts.onclick, disabled: opts.disabled }, [el("span", { text: label })]);
    if (opts.icon) b.appendChild(icon(opts.icon, 16));
    return b;
  }

  function iconButton(name, label, opts) {
    opts = opts || {};
    var b = el("button", { type: "button", class: "cds--btn cds--btn--" + (opts.kind || "ghost") + " cds--btn--icon-only" + (opts.size ? " cds--btn--" + opts.size : ""),
      "aria-label": label, title: label, onclick: opts.onclick }, [icon(name, 16)]);
    if (opts.cls) b.className += " " + opts.cls;
    return b;
  }

  function statusShape(kind, text) {
    return el("span", { class: "cds--status cds--status--" + kind, title: text }, [el("span", { class: "cds--status__shape" }), el("span", { class: "cds--visually-hidden", text: text })]);
  }

  function tag(text, color) { return el("span", { class: "cds--tag cds--tag--sm" + (color ? " cds--tag--" + color : ""), text: text }); }

  function notification(text, tone, title) {
    tone = tone || "info";
    var glyph = { info: "information--filled", warning: "warning--filled", error: "error--filled", success: "checkmark--filled" }[tone];
    return el("div", { class: "cds--inline-notification cds--inline-notification--" + tone, role: tone === "error" || tone === "warning" ? "alert" : "status" }, [
      icon(glyph, 20),
      el("div", { class: "cds--inline-notification__text" }, [title ? el("span", { class: "cds--inline-notification__title", text: title }) : null, el("span", { text: text })])
    ]);
  }

  function progressBar(label, valueText, progress) {
    var known = typeof progress === "number";
    var pct = Math.round((progress || 0) * 100);
    return el("div", { class: "cds--progress-bar" + (known ? "" : " cds--progress-bar--indeterminate") }, [
      el("div", { class: "cds--progress-bar__label" }, [el("span", { text: label }), el("span", { text: valueText })]),
      el("div", { class: "cds--progress-bar__track", role: "progressbar", "aria-label": label, "aria-valuemin": 0, "aria-valuemax": 100, "aria-valuenow": known ? pct : null },
        [el("span", { class: "cds--progress-bar__bar", style: "width:" + (known ? pct : 30) + "%" })])
    ]);
  }

  function aiLabel() { return el("span", { class: "cds--ai-label", title: "Written by a language model", text: "AI" }); }

  // ---------------------------------------------------------------- theme: Carbon white (light) and g100 (dark)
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
  var chat = []; // [{role, content, meta?, kind?}]. Every launch opens a new chat; past chats are in the side panel.
  var chatId = null; // the id of this chat in the saved list, once it has a question
  var busy = false, controller = null, live = null;
  var sheet = null; // {kind, id, opener}

  // ---- saved chats: the newest first, at most 50, in this window or browser only
  var CHATS_MAX = 50;
  function loadChats() {
    try { var a = JSON.parse(localStorage.getItem("soh-chats") || "[]"); return Array.isArray(a) ? a : []; } catch (e) { return []; }
  }
  function saveChats(list) { try { localStorage.setItem("soh-chats", JSON.stringify(list.slice(0, CHATS_MAX))); } catch (e) { } }
  function newId() { return Date.now().toString(36) + Math.random().toString(36).slice(2, 7); }
  (function migrate() { // version 0.3.0 kept only the last chat, under soh-chat
    try {
      var old = JSON.parse(localStorage.getItem("soh-chat") || "null");
      if (Array.isArray(old) && old.length) {
        var first = old.filter(function (m) { return m.role === "user"; })[0];
        saveChats([{ id: newId(), title: first ? first.content.slice(0, 80) : "Chat", t: Date.now(), messages: old }].concat(loadChats()));
      }
      localStorage.removeItem("soh-chat");
    } catch (e) { }
  })();
  function storeChat() {
    var msgs = chat.filter(function (m) { return m !== live || m.content; }).map(function (m) {
      return { role: m.role, content: m.content, meta: m.meta, kind: m.kind, tone: m.tone, failed: m.failed };
    });
    if (!msgs.some(function (m) { return m.role === "user"; })) return;
    if (!chatId) chatId = newId();
    var first = msgs.filter(function (m) { return m.role === "user"; })[0];
    var entry = { id: chatId, title: first.content.replace(/\s+/g, " ").trim().slice(0, 80) || "Chat", t: Date.now(), messages: msgs.slice(-200) };
    saveChats([entry].concat(loadChats().filter(function (c) { return c.id !== chatId; }))); // read again: another tab may have saved
    chatsKey = ""; renderChats();
  }
  function openChat(id) {
    if (busy) return;
    var c = loadChats().filter(function (x) { return x.id === id; })[0];
    if (!c) return;
    chat = c.messages.slice(); chatId = c.id; threadKey = ""; chatsKey = ""; render();
  }
  function deleteChat(id) {
    saveChats(loadChats().filter(function (c) { return c.id !== id; }));
    if (id === chatId && !busy) { chat = []; chatId = null; threadKey = ""; }
    chatsKey = ""; render();
  }
  function when(t) {
    var d = new Date(t), now = new Date();
    if (d.toDateString() === now.toDateString()) return d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
    var y = new Date(now); y.setDate(now.getDate() - 1);
    if (d.toDateString() === y.toDateString()) return "Yesterday";
    return d.toLocaleDateString([], { month: "short", day: "numeric" });
  }
  var chatsKey = "";
  function renderChats() {
    var list = loadChats();
    var key = JSON.stringify([chatId, list.map(function (c) { return [c.id, c.t, c.title]; })]);
    if (key === chatsKey) return;
    chatsKey = key;
    var box = $("chats");
    var kids = [el("div", { class: "cds--side-nav__heading", text: "Chats" })];
    if (!list.length) kids.push(el("div", { class: "empty-side", text: "Your chats show here." }));
    list.forEach(function (c) {
      kids.push(el("div", { class: "chat-row" }, [
        el("button", { type: "button", class: "cds--side-nav__link chat-row__open", "aria-current": c.id === chatId ? "true" : null,
          onclick: function () { openChat(c.id); } }, [el("span", { class: "row__text" }, [
            el("span", { class: "row__title", text: c.title }), el("span", { class: "row__sub", text: when(c.t) })])]),
        iconButton("close", "Delete chat", { size: "sm", cls: "chat-row__delete", onclick: function () { deleteChat(c.id); } })
      ]));
    });
    box.replaceChildren.apply(box, kids);
  }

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
  function plural(n, one, many) { return n + " " + (n === 1 ? one : many); }
  // A room member chats with the room host's model; every other device uses its own model.
  function isMember() { return !!(status && status.room && status.room.role === "member"); }
  function chatModel() {
    if (!status) return null;
    if (isMember()) return status.room.host_connected ? status.room.host_model : null;
    return status.model;
  }
  function waitText(n) { return n === 1 ? "1 question is before yours" : n + " questions are before yours"; }

  // ---------------------------------------------------------------- polling
  function poll() {
    api("/api/status").then(function (s) {
      notice(s);
      status = s;
      render();
    }).catch(function () {
      $("subtitle").textContent = "Cannot reach the app. Trying again…";
    }).then(function () {
      var loading = status && (status.plan_state === "loading" || Object.keys(status.downloads || {}).some(function (k) { return status.downloads[k].state === "downloading"; }));
      setTimeout(poll, loading ? 700 : 1500);
    });
  }

  // Toasts for changes that arrive in /api/status. The first poll only records what is there.
  var polled = false, seenErr = {}, prevMembers = null;
  function notice(s) {
    Object.keys(s.downloads || {}).forEach(function (repo) {
      var d = s.downloads[repo];
      if (d.state !== "error") return;
      var k = repo + "|" + d.error;
      if (!seenErr[k] && polled) toast(repo + ": " + d.error, "error");
      seenErr[k] = true;
    });
    var m = s.room && s.room.role === "host" ? (s.room.members || []) : null;
    if (polled && prevMembers && m) {
      m.filter(function (x) { return prevMembers.indexOf(x) < 0; }).forEach(function (n) { toast(n + " joined the room.", "success"); });
      prevMembers.filter(function (x) { return m.indexOf(x) < 0; }).forEach(function (n) { toast(n + " left the room.", "info"); });
    }
    prevMembers = m;
    polled = true;
  }

  function toast(text, kind) {
    kind = kind || "info";
    var box = $("toasts");
    var glyph = { info: "information--filled", warning: "warning--filled", error: "error--filled", success: "checkmark--filled" }[kind];
    var t = el("div", { class: "cds--toast-notification cds--toast-notification--" + kind, role: kind === "error" ? "alert" : "status" }, [
      icon(glyph, 20), el("div", { class: "cds--toast-notification__details", text: text })]);
    var close = el("button", { type: "button", class: "cds--toast-notification__close-button", "aria-label": "Close", title: "Close",
      onclick: function () { t.remove(); } }, [icon("close", 20)]);
    t.appendChild(close);
    box.appendChild(t);
    while (box.children.length > 4) box.firstChild.remove();
    if (kind !== "error") setTimeout(function () { t.remove(); }, 5000);
    return t;
  }

  // ---------------------------------------------------------------- render
  function render() {
    renderChats();
    if (!status) return;
    renderRoom();
    renderSidebar();
    renderTitle();
    renderThread();
    if (sheet) renderSheet();
  }

  // ---- room panel (side nav, under the devices)
  var roomKey = "";
  function renderRoom() {
    var r = status.room, here = status.here !== false;
    var key = JSON.stringify([r, here]);
    if (key === roomKey) return;
    roomKey = key;
    var box = $("room");
    var head = el("div", { class: "cds--side-nav__heading" }, [el("span", { text: "Room" }),
      r ? tag(r.role === "host" ? "Host" : "Member", r.role === "host" ? "blue" : "green") : null]);
    var kids = [head];
    if (!r) {
      kids.push(el("p", { class: "room__text", text: here ?
        "Let other devices help run the model." :
        "Open Swarm of Hope on the computer itself to start or join a room." }));
      if (here) kids.push(el("div", { class: "room__actions" }, [
        button("Start a room", { kind: "primary", size: "md", icon: "add", id: "create-room", onclick: createRoom }),
        button("Join a room", { kind: "tertiary", size: "md", icon: "login", id: "join-room", cls: "closes-side", onclick: function () { openSheet("join"); } })
      ]));
    } else if (r.role === "host") {
      var n = (r.members || []).length;
      kids.push(el("div", {}, [el("span", { class: "cds--label", text: "Room code" }), el("p", { class: "room__code", "aria-label": "Room code " + r.code.split("").join(" "), text: r.code })]));
      kids.push(el("p", { class: "room__text", text: n ? plural(n, "device", "devices") + " joined: " + r.members.join(", ") + "." :
        "No device has joined yet. On the other device, click Join a room and type this code." }));
      kids.push(el("p", { class: "room__text", text: "Members can chat with the model too. Each chat shows only on the device that asked." }));
      if (here) kids.push(el("div", { class: "room__actions" }, [
        button("Copy code", { kind: "secondary", size: "md", icon: "copy", onclick: function () { copy(r.code, this); } }),
        button("How to join", { kind: "ghost", size: "md", icon: "events", cls: "closes-side", onclick: function () { openSheet("room"); } }),
        button("Leave room", { kind: "ghost", size: "md", icon: "logout", onclick: leaveRoom })
      ]));
    } else {
      kids.push(el("div", {}, [el("span", { class: "cds--label", text: "Room code" }), el("p", { class: "room__code", text: r.code })]));
      kids.push(el("span", { class: "cds--status " + (r.host_connected ? "cds--status--online" : "cds--status--warning") }, [el("span", { class: "cds--status__shape" }),
        el("span", { text: r.host_connected ? "Connected to " + (r.host_name || "the host") : "Looking for the host of this room…" })]));
      if (r.host_old) kids.push(notification("A room host on this network runs an older Swarm of Hope. Update it to chat in this room.", "warning"));
      kids.push(el("p", { class: "room__text", text: "You can chat with this room's model. Your chats show only on this device." }));
      if (r.connected) kids.push(el("p", { class: "room__text", text: "This device also helps " + (r.lent_to || r.host_name || "the host") + " run the model." }));
      if (here) kids.push(el("div", { class: "room__actions" }, [button("Leave room", { kind: "ghost", size: "md", icon: "logout", onclick: leaveRoom })]));
    }
    box.replaceChildren.apply(box, kids);
  }

  function createRoom() { api("/api/room/create", {}).then(poll1).catch(alertErr); }
  function leaveRoom() { api("/api/room/leave", {}).then(poll1).catch(alertErr); }

  // ---- devices
  function deviceRow(d) {
    var online = d.state === "online" || d.state === "suspect";
    var inChain = status.chain.indexOf(d.id) >= 0;
    var sub = (d.kind === "local" ? "This device · " : "") + (!d.enabled ? "not used" : d.layers ? "helps run the model" : online ? "ready to help" : "");
    var loading = d.load_state === "loading" && d.layers;
    var stateText = { online: "Online", suspect: "Not answering", offline: "Offline", connecting: "Connecting" }[d.state] || d.state;
    var shape = d.state === "online" ? "online" : d.state === "offline" ? "offline" : "warning";
    var text = el("span", { class: "row__text" }, [
      el("span", { class: "row__title", text: d.name }),
      el("span", { class: "row__sub", text: sub }),
      loading ? el("span", { class: "row__track", role: "progressbar", "aria-label": "Getting ready", "aria-valuenow": Math.round(d.load_progress * 100) },
        [el("span", { class: "row__fill", style: "width:" + Math.round(d.load_progress * 100) + "%" })]) : null
    ]);
    var end = d.kind === "local" || !online || d.latency_ms == null ? null : el("span", { class: "row__end", title: "Latency", text: Math.round(d.latency_ms) + " ms" });
    return el("button", {
      type: "button", class: "cds--side-nav__link" + (d.enabled ? "" : " row__off"), "aria-current": inChain ? "true" : null,
      onclick: function () { openSheet("device", d.id); }
    }, [statusShape(shape, stateText), text, end]);
  }

  function renderSidebar() {
    var box = $("devices");
    var local = status.devices.filter(function (d) { return d.kind === "local"; });
    var remote = status.devices.filter(function (d) { return d.kind !== "local"; });
    var r = status.room;
    var hint = !r ? "Only this device so far." :
      r.role === "host" ? "Waiting for devices to join room " + r.code + "." : "This device helps the room host.";
    var kids = [el("div", { class: "cds--side-nav__heading", text: "Your devices" })].concat(local.map(deviceRow)).concat(remote.map(deviceRow));
    if (!remote.length) kids.push(el("div", { class: "empty-side", text: hint }));
    box.replaceChildren.apply(box, kids);
  }

  function chainOrPlanned() {
    return status.devices.filter(function (d) { return d.layers; }).sort(function (a, b) { return a.layers[0] - b.layers[0]; });
  }

  function onlineCount() { return status.devices.filter(function (d) { return d.enabled && d.state === "online"; }).length; }
  function remoteOnline() { return status.devices.filter(function (d) { return d.kind !== "local" && d.enabled && d.state === "online"; }).length; }

  function setLabel(id, text) {
    var b = $(id);
    b.querySelector(".header__label").textContent = text;
    b.setAttribute("aria-label", text); b.title = text;
  }

  function renderTitle() {
    var m = chatModel(), member = isMember(), q = status.queue || {};
    $("title").textContent = m ? m.name : "Swarm of Hope";
    setLabel("open-models", m ? "Model: " + m.name : member ? "Model: chosen by the room host" : "Choose a model");
    setLabel("open-map", "Devices · " + onlineCount());
    var sub = $("subtitle");
    var other = !busy && !member && q.answering && q["for"] === "other";
    sub.classList.toggle("bar__subtitle--busy", busy || other || (!member && status.plan_state === "loading"));
    sub.classList.remove("bar__subtitle--idle");
    if (busy) sub.textContent = live && live.ahead ? "Waiting for your turn" : "Writing the answer";
    else if (other) sub.textContent = "Writing an answer for another device" + (q.waiting ? " · " + q.waiting + " waiting" : "");
    else if (!member && status.plan_state === "loading") sub.textContent = "Getting devices ready";
    else if (member && !m) sub.textContent = "Looking for the room host";
    else if (!m) sub.textContent = "No model yet";
    else if (member) sub.textContent = "Room " + status.room.code + " · hosted by " + (status.room.host_name || "another device");
    else {
      var parts = [plural(onlineCount(), "device", "devices")];
      if (status.room) parts.push("room " + status.room.code);
      sub.textContent = parts.join(" · ");
      sub.classList.add("bar__subtitle--idle"); // the header buttons already say this on a wide screen
    }
    setSendButton();
  }

  // ---------------------------------------------------------------- thread
  var threadKey = "";
  function renderThread() {
    var cm = chatModel();
    var key = JSON.stringify([chat.length, cm && cm.id, status.room && [status.room.host_connected, status.room.host_old], status.plan_state, status.plan_error, status.room && status.room.role,
      status.devices.map(function (d) { return [d.load_progress, d.load_state]; }), busy, status.model_error, status.downloads,
      remoteOnline(), status.here]);
    if (key === threadKey && !live) return;
    threadKey = key;
    var t = $("thread");
    var nearBottom = t.scrollHeight - t.scrollTop - t.clientHeight < 80;
    var inner = el("div", { class: "thread__inner" });
    if (!chat.length) inner.appendChild(emptyState());
    var prev = null;
    chat.forEach(function (msg) {
      if (msg === live && !msg.content && !msg.failed) return; // the loading dots stand in for it
      if (msg.kind === "notice") { inner.appendChild(notification(msg.content, msg.tone)); prev = null; return; }
      var from = msg.role === "user" ? "user" : "ai";
      inner.appendChild(message(msg, from, prev !== from));
      prev = from;
    });
    if (busy && live && !live.content) {
      inner.appendChild(el("div", { class: "msg msg--ai" }, [prev === "ai" ? null : aiHead(),
        el("div", { class: "cds--inline-loading", role: "status" }, [el("span", { class: "cds--inline-loading__dots", "aria-hidden": "true" }, [el("span"), el("span"), el("span")]),
          el("span", { text: live.ahead ? waitText(live.ahead) : "Writing the answer" })])]));
    }
    t.replaceChildren(inner);
    if (nearBottom || busy) t.scrollTop = t.scrollHeight;
  }

  function aiHead() {
    return el("div", { class: "msg__head" }, [el("span", { class: "msg__avatar msg__avatar--mark" }, [el("img", { src: "/static/icons/mark.svg", alt: "", width: 24, height: 24 })]), el("span", { text: "Swarm of Hope" }), aiLabel()]);
  }

  function message(msg, from, first) {
    var meta = null;
    if (msg.meta || msg.failed) {
      meta = el("div", { class: "msg__meta" + (msg.failed ? " msg__meta--failed" : "") }, [
        msg.failed ? icon("error--filled", 16) : null,
        el("span", { text: msg.failed ? "Not answered. " + msg.failed : msg.meta })
      ]);
    }
    var arrive = msg.arriving ? " msg--arrive" : "";
    msg.arriving = false;
    if (from === "user") return el("div", { class: "msg msg--user" + arrive }, [el("div", { class: "msg__bubble", text: msg.content }), meta]);
    return el("div", { class: "msg msg--ai" + arrive }, [first ? aiHead() : null,
      el("div", { class: "msg__body", text: msg.content || (msg === live ? "…" : "") }), meta]);
  }

  var EXAMPLES = ["Explain how a rainbow forms, in three sentences.", "Give me three ideas for a weekend project.", "What is a good first step to learn to code?"];

  function step(n, title, state, body, optional) {
    return el("li", { class: "cds--progress-step cds--progress-step--" + state, "aria-current": state === "current" ? "step" : null }, [
      el("span", { class: "cds--progress-line" }),
      el("span", { class: "cds--progress-mark" }, [state === "complete" ? icon("checkmark--filled", 16, "Done") : null]),
      el("span", { class: "cds--progress-label" }, [n + ". " + title, optional ? el("span", { class: "cds--progress-optional", text: "Optional" }) : null]),
      el("div", { class: "cds--progress-body" }, body)
    ]);
  }

  // Ready to chat: a quiet screen with a few questions to try. The start list shows only until then.
  function readyState(m) {
    var box = el("div", { class: "empty ready" });
    box.appendChild(el("p", { class: "empty__eyebrow", text: m.name }));
    box.appendChild(el("h1", { class: "empty__title", text: "What can I help with?" }));
    box.appendChild(el("div", { class: "examples" }, EXAMPLES.map(function (q) {
      return button(q, { kind: "ghost", size: "md", cls: "example", onclick: function () { send(q); } });
    })));
    return box;
  }

  function emptyState() {
    var cm = chatModel();
    if (cm && (isMember() || (status.plan_state !== "loading" && status.plan_state !== "error"))) return readyState(cm);
    if (isMember()) return memberStart();
    var m = status.model, here = status.here !== false;
    var box = el("div", { class: "empty" });
    box.appendChild(el("p", { class: "empty__eyebrow", text: m ? m.name : "Swarm of Hope" }));
    box.appendChild(el("h1", { class: "empty__title", text: "Get started" }));
    var downloads = status.downloads || {};
    var running = Object.keys(downloads).filter(function (k) { return downloads[k].state === "downloading"; });
    var failed = Object.keys(downloads).filter(function (k) { return downloads[k].state === "error"; });

    var one = [];
    if (m) one.push(el("p", { text: m.name + " is ready." }));
    else {
      if (running.length) running.forEach(function (repo) {
        var st = downloads[repo];
        one.push(progressBar("Downloading " + repo.split("/")[1], Math.round(st.done / 1048576) + " of " + (st.total ? Math.round(st.total / 1048576) + " MB" : "…"), st.total ? st.done / st.total : undefined));
      });
      else one.push(el("p", { text: "Download a free model. It runs on this computer." }));
      if (status.model_error) one.push(notification(status.model_error, "error"));
      failed.forEach(function (repo) { one.push(notification(repo + ": " + downloads[repo].error, "error")); });
      if (!running.length) one.push(button("Choose a model", { kind: "primary", size: "md", icon: "machine-learning-model", id: "start-model", onclick: function () { openSheet("models"); } }));
    }

    var others = remoteOnline();
    var two = others ? [el("p", { text: plural(others, "other device helps", "other devices help") + " run the model." })] :
      [el("p", { text: "Other computers, phones and tablets on your Wi-Fi can help run bigger models." }),
        here ? button("Add a device", { kind: "tertiary", size: "md", icon: "add", id: "start-devices", onclick: function () { openSheet("devices"); } }) :
          el("p", { text: "Open Swarm of Hope on the computer itself to add devices." })];

    var three = [];
    if (!m) three.push(el("p", { text: "Type a question in the box at the bottom, then press Enter." }));
    else if (status.plan_state === "loading") {
      three.push(el("p", { text: "Getting devices ready. Each device gets its part of " + m.name + "." }));
      var list = el("div", { class: "load-list" });
      chainOrPlanned().forEach(function (d) {
        var ready = d.load_state === "ready";
        list.appendChild(progressBar(d.name, ready ? "Ready" : d.fetched_mb ? Math.round(d.fetched_mb) + " MB received" : "Getting ready", ready ? 1 : d.load_progress));
      });
      three.push(list);
    } else {
      if (status.plan_state === "error" && status.plan_error) three.push(notification(status.plan_error, "error"));
      three.push(el("p", { text: "Type in the box at the bottom, or try one of these:" }));
      three.push(el("div", { class: "examples" }, EXAMPLES.map(function (q) {
        return button(q, { kind: "tertiary", size: "md", cls: "example", onclick: function () { send(q); } });
      })));
    }

    box.appendChild(el("ol", { class: "cds--progress start", "aria-label": "Get started" }, [
      step(1, "Get a model", m ? "complete" : "current", one),
      step(2, "Add your other devices", others ? "complete" : "incomplete", two, !others),
      step(3, "Ask a question", m ? "current" : "incomplete", three)
    ]));
    return box;
  }

  // A room member: the room host chooses the model and runs every answer.
  function memberStart() {
    var r = status.room, m = chatModel();
    var box = el("div", { class: "empty" });
    box.appendChild(el("p", { class: "empty__eyebrow", text: m ? m.name : "Room " + r.code }));
    box.appendChild(el("h1", { class: "empty__title", text: "Get started" }));
    var one = [el("p", { text: m ? "The room host chose " + m.name + "." :
      r.host_connected ? "Waiting for the room host to choose a model." : "Looking for the room host…" })];
    if (r.host_old) one.push(notification("A room host on this network runs an older Swarm of Hope. Update it to chat in this room.", "warning"));
    var two = [el("p", { text: "The devices in room " + r.code + " share the work on each answer. Your chats show only on this device." })];
    var three = m ? [el("p", { text: "Type in the box at the bottom, or try one of these:" }),
      el("div", { class: "examples" }, EXAMPLES.map(function (q) { return button(q, { kind: "tertiary", size: "md", cls: "example", onclick: function () { send(q); } }); }))] :
      [el("p", { text: "Type a question in the box at the bottom, then press Enter." })];
    box.appendChild(el("ol", { class: "cds--progress start", "aria-label": "Get started" }, [
      step(1, "Get a model", m ? "complete" : "current", one),
      step(2, "Join a room", "complete", two),
      step(3, "Ask a question", m ? "current" : "incomplete", three)
    ]));
    return box;
  }

  // ---------------------------------------------------------------- chat
  function send(text) {
    if (busy || !text.trim() || !chatModel()) return;
    chat.push({ role: "user", content: text, arriving: true });
    live = { role: "assistant", content: "", arriving: true };
    chat.push(live);
    storeChat(); // saved now, so a chat closed mid-answer still shows its question
    busy = true;
    $("field").value = ""; autosize();
    setSendButton();
    render();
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
        if (live && !live.content && !live.failed && !live.meta) live.failed = "No answer came back. Try again.";
        if (live && live.failed && !live.content) live.content = "";
        busy = false; live = null; controller = null;
        storeChat(); setSendButton(); threadKey = ""; render();
      });
  }

  function onEvent(e) {
    if (!live) return;
    if (e.type === "token") {
      live.content += e.text;
      renderThreadLive();
    } else if (e.type === "queued") {
      live.ahead = e.ahead;
      threadKey = ""; renderThread(); renderTitle();
    } else if (e.type === "plan") {
      threadKey = "";
    } else if (e.type === "moved") {
      var at = chat.indexOf(live);
      chat.splice(at, 0, { kind: "notice", tone: "info", content: "The devices shared out the work again, because a battery, the heat or other work changed. The answer went on." });
      threadKey = ""; render();
    } else if (e.type === "heal") {
      var idx = chat.indexOf(live);
      chat.splice(idx, 0, { kind: "notice", tone: "warning", content: e.device + " stopped answering. The other devices took over its part, and the answer went on." });
      threadKey = ""; render();
    } else if (e.type === "done") {
      var parts = [];
      if (e.tokens_per_s) parts.push(e.tokens_per_s.toFixed(1) + " tokens/s");
      if (e.tokens_per_trip && e.tokens_per_trip >= 1.05) parts.push(e.tokens_per_trip.toFixed(1) + " tokens per round");
      parts.push(plural(e.devices.length, "device", "devices"));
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
    var bodies = t.querySelectorAll(".msg--ai .msg__body");
    var last = bodies[bodies.length - 1];
    if (last && live.content && !t.querySelector(".cds--inline-loading")) {
      last.textContent = live.content;
      t.scrollTop = t.scrollHeight;
    } else { threadKey = ""; renderThread(); }
  }

  function setSendButton() {
    var b = $("send");
    var want = busy ? "stop" : "send";
    if (b.getAttribute("data-icon") !== want) {
      b.replaceChildren(icon(busy ? "stop--filled" : "send", 16));
      b.setAttribute("data-icon", want);
      b.setAttribute("aria-label", busy ? "Stop" : "Send");
      b.title = busy ? "Stop" : "Send";
    }
    var ready = !!chatModel();
    b.disabled = !busy && (!$("field").value.trim() || !ready);
    var f = $("field");
    f.disabled = !ready;
    var ph = !status ? "Connecting…" : !ready ? (isMember() ? "Looking for the room host…" : "Choose a model first") :
      busy ? (live && live.ahead ? "Waiting for your turn…" : "Writing the answer…") : "Ask anything";
    if (f.placeholder !== ph) f.placeholder = ph;
  }

  // The field grows with the text up to 120px, then scrolls. It shows no scroll bar before that.
  function autosize() {
    var f = $("field");
    f.style.height = "auto";
    var h = f.scrollHeight;
    f.style.height = Math.min(h, 120) + "px";
    f.classList.toggle("is-scrolling", h > 120);
  }

  // ---------------------------------------------------------------- dialogs
  function openSheet(kind, id) {
    sheet = { kind: kind, id: id, opener: document.activeElement };
    $("sheet-layer").hidden = false;
    renderSheet(true);
    var first = $("sheet-body").querySelector("input") || (kind === "device" ? null : $("sheet-body").querySelector("button"));
    (first || $("sheet-layer").querySelector("[data-close]")).focus();
  }
  function closeSheet() {
    if (!sheet) return;
    var opener = sheet.opener;
    sheet = null; $("sheet-layer").hidden = true;
    if (opener && opener.isConnected && opener.focus) opener.focus();
  }

  function renderSheet(force) {
    var body = $("sheet-body");
    if (!force && sheet.fixed) return; // dialogs that hold typed text draw once
    if (!force && body.contains(document.activeElement) && /^(INPUT|SELECT)$/.test(document.activeElement.tagName)) return; // do not redraw under typing
    var fn = { device: deviceSheet, devices: devicesSheet, add: devicesSheet, models: modelsSheet, map: devicesSheet, join: joinSheet, room: roomSheet, phone: phoneSheet }[sheet.kind];
    var r = fn();
    if (!r) { closeSheet(); return; }
    sheet.fixed = !!r.fixed;
    $("sheet-label").textContent = r.label || "Swarm of Hope";
    $("sheet-title").textContent = r.title;
    body.replaceChildren.apply(body, r.kids);
  }

  function copy(text, btn) {
    var span = btn && btn.querySelector("span");
    var done = function () { if (span) { var t = span.textContent; span.textContent = "Copied"; setTimeout(function () { span.textContent = t; }, 1200); } };
    if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(text).then(done);
    else {
      var a = el("textarea", { style: "position:fixed;opacity:0" }); a.value = text; document.body.appendChild(a); a.select();
      try { document.execCommand("copy"); done(); } catch (e) { } a.remove();
    }
  }

  function snippet(text) {
    return el("div", { class: "cds--snippet" }, [el("code", { class: "cds--snippet__text", text: text }),
      iconButton("copy", "Copy", { size: "md", onclick: function () { copy(text, null); this.setAttribute("title", "Copied"); } })]);
  }

  function group(kids) { return el("div", { class: "group" }, kids); }

  function powerText(d) {
    var p = d.power || {};
    var t = p.battery == null ? "No battery" : p.battery + "% battery" + (p.charging ? ", charging" : "");
    if (p.load != null) t += " · CPU " + Math.round(p.load * 100) + "% busy with other work";
    if (p.hot) t += " · hot";
    if (d.factor != null && d.factor < 1) t += " · takes " + Math.round(d.factor * 100) + "% of its share";
    return t;
  }

  function deviceSheet() {
    var d = status.devices.filter(function (x) { return x.id === sheet.id; })[0];
    if (!d) return null;
    var online = d.state === "online" || d.state === "suspect";
    var facts = el("dl", { class: "facts" }, [
      el("dt", { text: "Status" }), el("dd", { text: { online: "Online", suspect: "Not answering…", offline: "Offline", connecting: "Connecting…" }[d.state] || d.state }),
      el("dt", { text: "Address" }), el("dd", { class: "mono", text: d.address }),
      el("dt", { text: "System" }), el("dd", { text: (d.platform || "Unknown") + (d.cpus ? " · " + d.cpus + " CPUs" : "") }),
      el("dt", { text: "Runs the model on" }), el("dd", { text: d.engine === "mlx" ? "GPU (Apple MLX)" : "CPU (numpy)" }),
      el("dt", { text: "Memory free" }), el("dd", { text: gb(d.mem_free_gb) + (d.mem_total_gb ? " of " + gb(d.mem_total_gb) : "") }),
      el("dt", { text: "Holds" }), el("dd", { text: d.layers ? layersText(d) : "nothing yet" }),
      el("dt", { text: "Power" }), el("dd", { text: powerText(d) }),
      d.kind === "local" ? null : el("dt", { text: "Latency" }), d.kind === "local" ? null : el("dd", { text: d.latency_ms == null ? "Measuring…" : Math.round(d.latency_ms) + " ms" }),
      el("dt", { text: "Last token" }), el("dd", { text: d.tokens_served ? d.compute_ms + " ms work, " + d.network_ms + " ms network" : "none yet" })
    ]);
    var kids = [facts];
    if (d.load_error) kids.push(notification(d.load_error, "error"));
    if (d.error && !online) kids.push(notification(d.error, "error"));
    kids.push(el("div", { class: "actions" }, [
      button(d.enabled ? "Stop Using This Device" : "Use This Device", { kind: "secondary", size: "md", onclick: function () { api("/api/devices/" + encodeURIComponent(d.id), { enabled: !d.enabled }).then(poll1).catch(alertErr); } }),
      d.kind === "local" ? null : button("Remove Device", { kind: "danger", size: "md", onclick: function () { api("/api/devices/" + encodeURIComponent(d.id), { remove: true }).then(function () { closeSheet(); poll1(); }).catch(alertErr); } })
    ]));
    if (d.kind === "local") kids.push(el("p", { text: "This device runs the app. It keeps the model files and sends each word through the other devices." }));
    return { label: d.kind === "local" ? "This device" : "Device", title: d.name, kids: kids };
  }

  function joinSheet() {
    var input = el("input", { class: "cds--text-input code-input", id: "room-code", placeholder: "K7Q2PM", maxlength: 9, autocomplete: "off",
      autocapitalize: "characters", autocorrect: "off", spellcheck: "false", "aria-describedby": "room-code-help" });
    var err = el("p", { class: "cds--form-requirement", id: "room-code-error", hidden: true });
    var go = button("Join room", { kind: "primary", size: "md", icon: "login", disabled: true });
    var clean = function () { return input.value.toUpperCase().replace(/[\s-]/g, ""); };
    input.addEventListener("input", function () { go.disabled = !/^[A-Z0-9]{6}$/.test(clean()); err.hidden = true; input.removeAttribute("aria-invalid"); });
    var join = function () {
      if (go.disabled) return;
      go.disabled = true;
      api("/api/room/join", { code: clean() }).then(function () { closeSheet(); poll1(); })
        .catch(function (e) { err.textContent = e.message; err.hidden = false; input.setAttribute("aria-invalid", "true"); go.disabled = false; });
    };
    go.addEventListener("click", join);
    input.addEventListener("keydown", function (e) { if (e.key === "Enter") join(); });
    return { fixed: true, label: "Room", title: "Join a room", kids: [
      el("p", { text: "Type the 6-character code that the host device shows. This device then helps the host run its model. When you use this app yourself, this device comes first." }),
      el("div", {}, [el("label", { class: "cds--label", for: "room-code", text: "Room code" }), input,
        el("p", { class: "cds--helper", id: "room-code-help", text: "Letters and numbers. Spaces and dashes are ignored." }), err]),
      el("div", { class: "actions" }, [go])
    ] };
  }

  function roomSheet() {
    var r = status.room;
    if (!r || r.role !== "host") return null;
    var j = status.join;
    var kids = [
      el("div", {}, [el("span", { class: "cds--label", text: "Room code" }), el("p", { class: "room__code", text: r.code })]),
      status.here === false ? el("p", { text: "The room code shows only on the computer that hosts the room." }) :
      group([el("h3", { text: "Another device with the app" }),
        el("p", { text: "Open Swarm of Hope on it, click Join a room and type the code. Or open this link on that device:" }), snippet(j.room_link || "")]),
      status.here === false ? null :
      group([el("h3", { text: "A computer with only the worker" }),
        el("p", { text: "Run this command on the computer. It finds this room on the network." }), snippet(j.room_worker || "")]),
      group([el("h3", { text: "Joined" }),
        (r.members || []).length ? el("div", { class: "list" }, r.members.map(function (n) { return el("div", { class: "item" }, [statusShape("online", "Online"), el("span", { class: "item__title", text: n })]); }))
          : el("p", { text: "No device has joined yet." })])
    ];
    return { label: "Room", title: "How to join room " + r.code, kids: kids.filter(Boolean) };
  }

  function connectGroup() {
    var r = status.room, here = status.here !== false;
    var rows = [el("h3", { text: "Connect another device" })];
    if (r && r.role === "host" && !here) {
      rows.push(el("p", { text: "The room code shows only on the computer that hosts the room." }));
    } else if (r && r.role === "host") {
      rows.push(el("p", { text: "On the other device, open Swarm of Hope, click Join a room and type this code:" }));
      rows.push(el("p", { class: "room__code", text: r.code }));
      rows.push(el("p", { text: "On a computer with only the worker, run:" }));
      rows.push(snippet(status.join.room_worker || ""));
    } else if (r) {
      rows.push(notification("This device is in room " + r.code + ". Other devices join the room on its host.", "info"));
    } else if (here) {
      rows.push(el("p", { text: "A room lets other devices help run the model. Start a room here, then type its code on the other devices." }));
      rows.push(el("div", { class: "actions" }, [
        button("Start a room", { kind: "primary", size: "md", icon: "add", onclick: function () { createRoom(); } }),
        button("Join a room", { kind: "tertiary", size: "md", icon: "login", onclick: function () { openSheet("join"); } })]));
    } else {
      rows.push(notification("Open Swarm of Hope on the computer itself to start a room.", "info"));
    }
    var input = el("input", { class: "cds--text-input mono", id: "add-address", placeholder: "192.168.1.23:7100", autocomplete: "off", autocapitalize: "off", spellcheck: "false", inputmode: "url" });
    var err = el("p", { class: "cds--form-requirement", hidden: true });
    var add = function () {
      api("/api/devices", { address: input.value.trim() }).then(function () { input.value = ""; closeSheet(); poll1(); })
        .catch(function (e) { err.textContent = e.message; err.hidden = false; input.setAttribute("aria-invalid", "true"); });
    };
    input.addEventListener("keydown", function (e) { if (e.key === "Enter") add(); });
    rows.push(el("p", { text: "If a worker does not show up by itself, type its address." }));
    rows.push(el("div", {}, [el("label", { class: "cds--label", for: "add-address", text: "Device address" }),
      el("div", { class: "cds--field-row" }, [input, button("Add", { kind: "primary", size: "md", onclick: add })]), err]));
    return group(rows);
  }

  var pick = { owner: "Qwen", name: "" }; // the Models dialog's owner and typed name, kept over redraws

  function modelsSheet() {
    var kids = [], member = isMember();
    var cur = member ? null : status.model && status.model.id;
    if (member) {
      var hm = chatModel();
      kids.push(notification((hm ? "This room uses " + hm.name + ". " : "") + "The room host chooses the model.", "info"));
    }
    if (status.models.length) {
      var list = el("div", { class: "list" });
      status.models.forEach(function (m) {
        list.appendChild(el("div", { class: "item", "aria-current": m.id === cur ? "true" : null }, [
          el("div", { class: "item__text" }, [el("span", { class: "item__title", text: m.name }), el("span", { class: "item__sub", text: (m.layers || "?") + " layers · " + m.family + (m.supported ? "" : " · not supported") + (m.incomplete ? " · download not finished" : "") })]),
          m.incomplete ? button("Download again", { kind: "tertiary", size: "sm", icon: "download", disabled: member || busy, onclick: function () { api("/api/models/download", { repo: m.id.replace("--", "/") }).then(poll1).catch(alertErr); } }) :
          m.id === cur ? tag("In use", "blue") :
            button("Use", { kind: "tertiary", size: "sm", disabled: member || !m.supported || busy, onclick: function () { api("/api/models/select", { id: m.id }).then(poll1).catch(alertErr); } })
        ]));
      });
      kids.push(group([el("h3", { text: "On this device" }), list]));
    }
    var dl = el("div", { class: "list" });
    status.suggested.forEach(function (s) {
      var st = status.downloads[s.repo];
      var have = status.models.some(function (m) { return m.id === s.repo.replace("/", "--") && !m.incomplete; });
      dl.appendChild(el("div", { class: "item" }, [
        el("div", { class: "item__text" }, [el("span", { class: "item__title", text: s.repo.split("/")[1] }), el("span", { class: "item__sub", text: s.note })]),
        have ? tag("Downloaded", "green") : st && st.state === "downloading" ? tag("Downloading", "blue") :
          button("Download", { kind: "ghost", size: "sm", icon: "download", onclick: function () { api("/api/models/download", { repo: s.repo }).then(poll1).catch(alertErr); } })
      ]));
    });
    // Pick the owner from a list, then type only the model's name. "Other" takes owner/name.
    var owners = status.owners || [];
    var owner = function () { return owners.filter(function (o) { return o.owner === pick.owner; })[0]; };
    var select = el("select", { class: "cds--text-input cds--select", id: "hf-owner", "aria-label": "Owner",
      onchange: function () { pick.owner = select.value; update(); } },
      owners.map(function (o) { return el("option", { value: o.owner, text: o.label, selected: o.owner === pick.owner }); })
        .concat([el("option", { value: "", text: "Other (type owner/name)", selected: !pick.owner })]));
    var input = el("input", { class: "cds--text-input mono", id: "hf-repo", autocomplete: "off", autocapitalize: "off", spellcheck: "false",
      oninput: function () { pick.name = input.value; } });
    input.value = pick.name;
    var hint = el("p", { class: "cds--helper" });
    var label = el("label", { class: "cds--label", for: "hf-repo" });
    var update = function () {
      var o = owner();
      label.textContent = o ? "Model name" : "Model (owner/name)";
      input.placeholder = o ? o.example : "Qwen/Qwen2.5-0.5B-Instruct";
      hint.textContent = o ? (o.note ? o.note + " " : "") + "Downloads " + o.owner + "/" + (input.value.trim() || o.example) + "." : "";
      hint.hidden = !hint.textContent;
    };
    input.addEventListener("input", update);
    var repo = function () {
      var name = input.value.trim(), o = owner();
      return o && name.indexOf("/") < 0 ? o.owner + "/" + name : name; // owner/name typed in full also works
    };
    var download = function () { api("/api/models/download", { repo: repo() }).then(function () { pick.name = ""; poll1(); }).catch(alertErr); };
    input.addEventListener("keydown", function (e) { if (e.key === "Enter") download(); });
    update();
    var rows = [el("h3", { text: "Download from Hugging Face" }),
      el("p", { text: "The devices hold the model in memory as 32-bit numbers. This needs about 4 GB for each billion parameters, shared across the devices." }), dl,
      el("div", { class: "owner-pick" }, [el("label", { class: "cds--label", for: "hf-owner", text: "Owner" }), el("div", { class: "cds--select-wrap" }, [select])]),
      el("div", {}, [label,
        el("div", { class: "cds--field-row" }, [input, button("Download", { kind: "primary", size: "md", icon: "download", onclick: download })]), hint])];
    Object.keys(status.downloads).forEach(function (repo) {
      var st = status.downloads[repo];
      if (st.state === "downloading") rows.push(progressBar(repo, Math.round(st.done / 1048576) + " of " + (st.total ? Math.round(st.total / 1048576) + " MB" : "…"), st.total ? st.done / st.total : undefined));
      if (st.state === "error") rows.push(notification(repo + ": " + st.error, "error"));
    });
    kids.push(group(rows));
    kids.push(el("p", { text: "Llama, Mistral, Qwen2, Qwen3, Gemma (1, 2 and 3) and Phi-3 models in .safetensors format work. Set HF_TOKEN on this device for gated models." }));
    return { label: "Models", title: "Models", kids: kids };
  }

  function phoneSheet() {
    var link = (status.join.links || [])[0];
    var kids = [el("p", { text: "Open this link on a phone or tablet on the same Wi-Fi. On a phone, use Add to Home Screen to keep it as an app." })];
    kids.push(link ? snippet(link) : notification("This device has no network address yet.", "warning"));
    var groups = [group(kids)];
    var safe = (status.join.secure_links || [])[0];
    if (safe) groups.push(group([el("h3", { text: "On shared Wi-Fi" }),
      el("p", { text: "The link above is not encrypted, so others on the same Wi-Fi could read the chat. This link is encrypted. The phone warns once that it does not know this device: choose to continue." }),
      snippet(safe)]));
    return { title: "Use on a phone", kids: groups };
  }

  function devicesSheet() {
    var m = status.model;
    var kids = [connectGroup()];
    var ds = chainOrPlanned();
    var split = [el("h3", { text: "How the model is split" })];
    if (!m || !ds.length) {
      split.push(el("p", { text: m ? "The model is split when you ask the first question." : "Choose a model first." }));
    } else {
      var bar = el("div", { class: "stagebar", role: "img", "aria-label": "How the layers are shared" });
      ds.forEach(function (d) { bar.appendChild(el("span", { style: "flex:" + (d.layers[1] - d.layers[0]), title: d.name + ", " + layersText(d) })); });
      var pipe = el("div", { class: "list" });
      ds.forEach(function (d) {
        pipe.appendChild(el("div", { class: "item hop" }, [
          el("span", { class: "hop__name", text: d.name }),
          el("span", { class: "hop__ms", text: (d.tokens_served ? d.compute_ms + " ms work · " + d.network_ms + " ms network" : (d.kind === "local" || d.latency_ms == null ? "" : Math.round(d.latency_ms) + " ms")) + (d.power_why ? " · " + d.power_why : "") }),
          el("span", { class: "hop__layers", text: layersText(d) + (d.layers[0] === 0 ? " + input" : "") + (d.layers[1] === m.layers ? " + output" : "") })
        ]));
      });
      split.push(el("p", { text: "Each word goes through these devices in order. Each one runs its part of " + m.name + " and sends the result to the next. What they send is encrypted." }), bar, pipe);
    }
    var seg = el("div", { class: "cds--content-switcher", role: "group", "aria-label": "How to split the model" }, ["spread", "fewest"].map(function (mode) {
      return el("button", { type: "button", class: "cds--content-switcher-btn", "aria-pressed": status.mode === mode ? "true" : "false",
        text: mode === "spread" ? "Use every device" : "Use fewest devices",
        onclick: function () { api("/api/settings", { mode: mode }).then(poll1).catch(alertErr); } });
    }));
    split.push(seg, el("p", { text: status.mode === "spread" ? "Every device holds a part. This runs bigger models than one device can hold." :
      "The model goes on as few devices as it fits on. This gives faster answers." }));
    if (status.plan_error) split.push(notification(status.plan_error, "error"));
    split.push(speedGroup());
    split.push(el("div", { class: "actions" }, [button("Split again", { kind: "tertiary", size: "md", icon: "renew", disabled: busy, onclick: function () { api("/api/plan", {}).then(poll1).catch(alertErr); } })]));
    kids.push(group(split));
    var ev = (status.events || []).slice(-6).reverse();
    if (ev.length) {
      kids.push(group([el("h3", { text: "Recent" }), el("div", { class: "list" }, ev.map(function (e) {
        var t = new Date(e.t * 1000);
        return el("div", { class: "item" }, [el("div", { class: "item__text" }, [el("span", { class: "item__sub", text: t.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }) }), el("span", { class: "item__title", text: e.text })])]);
      }))]));
    }
    return { label: "Swarm of Hope", title: "Devices", kids: kids };
  }

  // Guessing ahead (speculative decoding) and the battery-aware split.
  function speedGroup() {
    var sp = status.speculative || {}, bal = status.balance || {};
    var switcher = function (label, pressed, choices) {
      return el("div", { class: "cds--content-switcher", role: "group", "aria-label": label }, choices.map(function (c) {
        return el("button", { type: "button", class: "cds--content-switcher-btn", "aria-pressed": pressed === c[0] ? "true" : "false",
          text: c[1], onclick: function () { api("/api/settings", c[2]).then(poll1).catch(alertErr); } });
      }));
    };
    var kids = [el("h3", { text: "Speed" })];
    kids.push(switcher("Guess ahead", sp.mode === "off" ? "off" : "on",
      [["on", "Guess ahead", { speculative: "auto" }], ["off", "One token at a time", { speculative: "off" }]]));
    var from = !sp.drafter || sp.drafter === "off" ? "" : sp.drafter.indexOf("model:") === 0 ?
      "The guesses come from the small model " + sp.drafter.slice(6).split("--").pop().replace(/-/g, " ") + "." :
      "The guesses copy words that came before in the chat.";
    kids.push(el("p", { text: sp.mode === "off" ? "Each round through the devices gives one token." :
      "This device guesses the next tokens. The other devices check all the guesses in one round, so one round can give many tokens. The answer stays the same. " + from }));
    if (sp.mode !== "off" && sp.drafted) kids.push(el("p", { class: "item__sub", text: Math.round(100 * (sp.kept_share || 0)) + "% of guesses kept · " + (status.stats.tokens_per_trip || 1) + " tokens per round in the last answer" }));
    kids.push(switcher("Battery-aware split", bal.on ? "on" : "off",
      [["on", "Battery-aware", { balance: true }], ["off", "Memory only", { balance: false }]]));
    kids.push(el("p", { text: bal.on ? "A device on a low battery, a hot device or a busy device gets a smaller part. Parts move between devices while the model talks." :
      "Each device gets a part in proportion to its free memory." }));
    var wt = status.weights || {};
    kids.push(switcher("How devices keep the model", wt.setting || "auto",
      [["auto", "Automatic", { weights: "auto" }], ["float32", "Full size", { weights: "float32" }], ["int8", "Compact", { weights: "int8" }]]));
    var wtText = { auto: "The model is kept at full size when it fits, and compact (about a quarter of the memory) when it does not.",
      float32: "The model is kept at full size: the fastest answers and the exact model, but bigger models need more devices.",
      int8: "The model is kept compact: about a quarter of the memory, so bigger models fit. The answers can differ a little. On a CPU each token takes longer; a Mac GPU keeps it in 4 bits, which is the fastest." };
    kids.push(el("p", { text: wtText[wt.setting || "auto"] + (wt.in_use ? " Now: " + (wt.in_use === "int8" ? "compact." : "full size.") : "") }));
    if (bal.moving) kids.push(notification("Moving parts of the model" + (bal.moving.why ? ": " + bal.moving.why : "") + "…", "info"));
    return el("div", {}, kids);
  }

  function alertErr(e) { toast(e.message, "error"); }
  function poll1() { return api("/api/status").then(function (s) { notice(s); status = s; render(); }); }

  // ---------------------------------------------------------------- wiring
  $("open-side").appendChild(icon("menu", 20));
  [["open-models", "machine-learning-model"], ["open-map", "flow"], ["new-chat", "add-comment"]].forEach(function (x) {
    $(x[0]).insertBefore(icon(x[1], 20), $(x[0]).firstChild);
  });
  $("add-device").appendChild(icon("add", 16));
  $("open-phone").appendChild(icon("mobile", 16));
  $("sheet-layer").querySelector("[data-close]").appendChild(icon("close", 20));
  setSendButton();

  // On a phone the menu button slides the side panel over the chat. On a wider screen it hides or shows the panel.
  var wide = matchMedia("(min-width: 720px)");
  function setSide(open) {
    $("app").classList.toggle("side-open", open);
    $("scrim").hidden = !open;
    $("open-side").setAttribute("aria-expanded", open ? "true" : "false");
  }
  function setCollapsed(hide) {
    $("app").classList.toggle("side-collapsed", hide);
    try { localStorage.setItem("soh-side", hide ? "hidden" : "shown"); } catch (e) { }
    if (wide.matches) $("open-side").setAttribute("aria-expanded", hide ? "false" : "true");
  }
  try { if (localStorage.getItem("soh-side") === "hidden") $("app").classList.add("side-collapsed"); } catch (e) { }
  function syncSideButton() {
    $("open-side").setAttribute("aria-expanded", wide.matches ? (!$("app").classList.contains("side-collapsed")).toString() : $("app").classList.contains("side-open").toString());
    if (wide.matches) setSide(false);
  }
  if (wide.addEventListener) wide.addEventListener("change", syncSideButton); else if (wide.addListener) wide.addListener(syncSideButton);
  syncSideButton();
  $("open-side").addEventListener("click", function () {
    if (wide.matches) setCollapsed(!$("app").classList.contains("side-collapsed"));
    else setSide(!$("app").classList.contains("side-open"));
  });
  $("open-phone").addEventListener("click", function () { openSheet("phone"); });
  $("scrim").addEventListener("click", function () { setSide(false); });
  $("side").addEventListener("click", function (e) { if (e.target.closest(".cds--side-nav__link, #add-device, #open-phone, .closes-side")) setSide(false); });
  $("add-device").addEventListener("click", function () { openSheet("devices"); });
  $("open-models").addEventListener("click", function () { openSheet("models"); });
  $("open-map").addEventListener("click", function () { openSheet("devices"); });
  $("new-chat").addEventListener("click", function () { if (busy) return; chat = []; chatId = null; threadKey = ""; chatsKey = ""; render(); $("field").focus(); });
  $("sheet-layer").addEventListener("click", function (e) { if (e.target === this || e.target.closest("[data-close]")) closeSheet(); });
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape") { if (sheet) closeSheet(); else setSide(false); }
    if ((e.metaKey || e.ctrlKey) && e.key === "n" && !e.shiftKey && !e.altKey) { e.preventDefault(); $("new-chat").click(); }
    if ((e.metaKey || e.ctrlKey) && e.key === "i") { e.preventDefault(); openSheet("devices"); }
  });
  var field = $("field"), composer = $("composer");
  field.addEventListener("focus", function () { composer.classList.add("is-focused"); });
  field.addEventListener("blur", function () { composer.classList.remove("is-focused"); });
  field.addEventListener("input", function () { autosize(); setSendButton(); });
  field.addEventListener("keydown", function (e) {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(field.value); }
  });
  composer.addEventListener("submit", function (e) {
    e.preventDefault();
    if (busy) { if (controller) controller.abort(); return; }
    send(field.value);
  });

  // ---------------------------------------------------------------- copy and paste in the Mac window
  // pywebview's macOS window drops the right-click menu and does not always pass Cmd+C, Cmd+V and
  // Cmd+X to the page, and WebKit reads the clipboard only after a "Paste" prompt. In that window
  // (and only there) desktop.py gives the page window.pywebview.api.clipboard_read/clipboard_write,
  // and this handles the keys and a small Cut/Copy/Paste/Select all menu.
  function nativeClipboard() {
    var api = window.pywebview && window.pywebview.api;
    return api && typeof api.clipboard_read === "function" && typeof api.clipboard_write === "function" ? api : null;
  }
  function isTextField(t) {
    if (!t) return false;
    if (t.tagName === "TEXTAREA") return !t.readOnly && !t.disabled;
    if (t.tagName === "INPUT") return /^(text|search|url|email|password|tel|number)?$/i.test(t.getAttribute("type") || "") && !t.readOnly && !t.disabled;
    return !!t.isContentEditable;
  }
  function hasCaret(t) { return t && (t.tagName === "TEXTAREA" || t.tagName === "INPUT") && typeof t.selectionStart === "number"; }
  function selectedText() {
    var a = document.activeElement;
    if (hasCaret(a)) return a.value.slice(a.selectionStart, a.selectionEnd);
    return String(window.getSelection() || "");
  }
  function insertText(t, text) {
    t.focus();
    if (document.execCommand("insertText", false, text)) return;  // keeps Undo working
    if (hasCaret(t)) {
      t.setRangeText(text, t.selectionStart, t.selectionEnd, "end");
      t.dispatchEvent(new Event("input", { bubbles: true }));
    }
  }
  var edit = {
    copy: function (api) { var text = selectedText(); if (text) api.clipboard_write(text); return !!text; },
    cut: function (api) {
      var t = document.activeElement, text = selectedText();
      if (!isTextField(t) || !text) return false;
      api.clipboard_write(text); t.focus(); document.execCommand("delete"); return true;
    },
    paste: function (api) {
      var t = document.activeElement;
      if (!isTextField(t)) return false;
      Promise.resolve(api.clipboard_read()).then(function (text) { if (text) insertText(t, String(text)); });
      return true;
    },
    selectAll: function () {
      var t = document.activeElement;
      if (hasCaret(t)) t.select();
      else {
        var area = $("thread") || document.body, r = document.createRange();
        r.selectNodeContents(area);
        var sel = window.getSelection(); sel.removeAllRanges(); sel.addRange(r);
      }
      return true;
    }
  };
  document.addEventListener("keydown", function (e) {
    var api = nativeClipboard();
    if (!api || !e.metaKey || e.ctrlKey || e.altKey || e.isComposing) return;
    var k = (e.key || "").toLowerCase(), t = document.activeElement, done = false;
    if (k === "c" && !e.shiftKey) done = edit.copy(api);
    else if (k === "x" && !e.shiftKey) done = edit.cut(api);
    else if (k === "v" && !e.shiftKey) done = edit.paste(api);
    else if (k === "a" && !e.shiftKey) done = edit.selectAll();
    else if (k === "z" && isTextField(t)) done = document.execCommand(e.shiftKey ? "redo" : "undo") || true;
    if (done) { e.preventDefault(); e.stopPropagation(); }
  }, true);

  var editMenu = null;
  function closeEditMenu() { if (editMenu) { editMenu.remove(); editMenu = null; } }
  document.addEventListener("contextmenu", function (e) {
    var api = nativeClipboard();
    if (!api) return;
    e.preventDefault();
    closeEditMenu();
    var t = document.activeElement, field = isTextField(t) && (t === e.target || t.contains(e.target)), text = selectedText();
    if (!field && isTextField(e.target)) { e.target.focus(); t = e.target; field = true; text = selectedText(); }
    function item(label, keys, on, fn) {
      return el("button", { type: "button", class: "edit-menu__item", role: "menuitem", disabled: !on,
        onmousedown: function (ev) { ev.preventDefault(); },  // keep the selection and the focus
        onclick: function () { closeEditMenu(); fn(api); } }, [el("span", { text: label }), el("kbd", { text: keys })]);
    }
    editMenu = el("div", { class: "edit-menu", role: "menu" }, [
      item("Cut", "⌘X", field && !!text, edit.cut),
      item("Copy", "⌘C", !!text, edit.copy),
      item("Paste", "⌘V", field, edit.paste),
      item("Select all", "⌘A", true, edit.selectAll)]);
    document.body.appendChild(editMenu);
    var w = editMenu.offsetWidth, h = editMenu.offsetHeight;
    editMenu.style.left = Math.max(4, Math.min(e.clientX, window.innerWidth - w - 4)) + "px";
    editMenu.style.top = Math.max(4, Math.min(e.clientY, window.innerHeight - h - 4)) + "px";
  });
  document.addEventListener("mousedown", function (e) { if (editMenu && !editMenu.contains(e.target)) closeEditMenu(); }, true);
  document.addEventListener("keydown", function (e) { if (editMenu && e.key === "Escape") { e.stopPropagation(); closeEditMenu(); } }, true);
  window.addEventListener("blur", closeEditMenu);
  window.addEventListener("resize", closeEditMenu);
  document.addEventListener("scroll", closeEditMenu, true);

  if ("serviceWorker" in navigator && window.isSecureContext) navigator.serviceWorker.register("/sw.js").catch(function () { });
  poll();
})();
