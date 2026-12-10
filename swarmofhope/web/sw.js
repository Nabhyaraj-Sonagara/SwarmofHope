/* Lets browsers install the app on a home screen. Every request still goes to the network,
   so the app never shows old files after an update. */
self.addEventListener("install", function () { self.skipWaiting(); });
self.addEventListener("activate", function (e) { e.waitUntil(self.clients.claim()); });
self.addEventListener("fetch", function () { /* network only */ });
