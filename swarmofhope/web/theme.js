/* Light (Carbon white) or dark (Carbon g100), like the system. Used by the server's small pages. */
(function () {
  var dark = matchMedia("(prefers-color-scheme: dark)").matches, hc = matchMedia("(prefers-contrast: more)").matches;
  document.documentElement.setAttribute("data-theme", (dark ? "dark" : "light") + (hc ? "-hc" : ""));
})();
