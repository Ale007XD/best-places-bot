/* Aggregate pageview counter without cookies, visitor IDs, or third-party trackers.
 *
 * Sends POST {endpoint}/v1/events with { type: "pageview", id: "<normalized-path>", source: "<bucket>" }.
 * Respects Do Not Track (DNT), Global Privacy Control (GPC), bot user agents, and ?notrack=1.
 * Browser storage: localStorage["nn_notrack"] ONLY (no sessionStorage, no cookies, no indexedDB).
 */
(function (w, d) {
  "use strict";

  var script = d.currentScript;
  if (!script) {
    return;
  }
  var endpoint = (script.getAttribute("data-endpoint") || "").replace(/\/+$/, "");
  if (!endpoint) {
    return;
  }

  function safeApiEventsUrl(base) {
    try {
      var parsed = new URL(base + "/v1/events");
      if (parsed.protocol === "https:") {
        return parsed.href;
      }
      if (parsed.hostname === "localhost" || parsed.hostname === "127.0.0.1") {
        return parsed.href;
      }
    } catch (_err) {
      return "";
    }
    return "";
  }

  var targetUrl = safeApiEventsUrl(endpoint);
  if (!targetUrl) {
    return;
  }

  var ROBOT = /bot|crawl|spider|slurp|headless|lighthouse|pagespeed|inspectiontool|googleother|facebookexternalhit|preview/i;
  var SOURCE_RULES = [
    ["chatgpt", "chatgpt"],
    ["openai", "chatgpt"],
    ["perplexity", "perplexity"],
    ["claude", "claude"],
    ["google", "google"],
    ["yandex", "yandex"],
    ["ya.ru", "yandex"],
    ["bing", "bing"],
    ["reddit", "reddit"]
  ];

  function optedOut() {
    try {
      if (/[?&]notrack=1(&|$)/.test(w.location.search)) {
        w.localStorage.setItem("nn_notrack", "1");
      }
      return w.localStorage.getItem("nn_notrack") === "1";
    } catch (_err) {
      return false;
    }
  }

  var nav = w.navigator || {};
  if (
    ROBOT.test(nav.userAgent || "") ||
    nav.webdriver === true ||
    nav.doNotTrack === "1" ||
    w.doNotTrack === "1" ||
    nav.globalPrivacyControl === true ||
    optedOut()
  ) {
    return;
  }

  function normalizePageId(rawPath) {
    var s = String(rawPath || "").toLowerCase();
    s = s.replace(/\.html$/i, "");
    s = s.replace(/^\/+|\/+$/g, "");
    s = s.replace(/\/index$/, "");
    s = s.replace(/[^a-z0-9/_-]+/g, "_");
    s = s.replace(/^_+|_+$/g, "");
    if (!s || s === "index") {
      return "home";
    }
    return s.slice(0, 64);
  }

  function matchSource(raw) {
    var low = String(raw || "").trim().toLowerCase();
    if (!low) {
      return "";
    }
    for (var i = 0; i < SOURCE_RULES.length; i += 1) {
      if (low.indexOf(SOURCE_RULES[i][0]) !== -1) {
        return SOURCE_RULES[i][1];
      }
    }
    return "";
  }

  function detectSource() {
    try {
      var utm = new URLSearchParams(w.location.search).get("utm_source") || "";
      var fromUtm = matchSource(utm);
      if (fromUtm) {
        return fromUtm;
      }
    } catch (_err) {
      // ignore malformed query strings
    }
    var ref = d.referrer || "";
    if (!ref) {
      return "direct";
    }
    try {
      var parsed = new URL(ref);
      if (parsed.hostname === w.location.hostname) {
        return "internal";
      }
      return matchSource(parsed.hostname) || "other";
    } catch (_err) {
      return "other";
    }
  }

  var pageId = normalizePageId(w.location.pathname);
  var source = detectSource();
  var body = JSON.stringify({ type: "pageview", id: pageId, source: source });

  try {
    w.fetch(targetUrl, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: body,
      credentials: "omit",
      keepalive: true
    }).catch(function () {});
  } catch (_err) {
    // telemetry errors are intentionally ignored
  }
})(window, document);
