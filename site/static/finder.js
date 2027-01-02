(function () {
  "use strict";

  var MAPLIBRE_VERSION = "4.7.1";
  var MAPLIBRE_JS = "https://unpkg.com/maplibre-gl@" + MAPLIBRE_VERSION + "/dist/maplibre-gl.js";
  var MAPLIBRE_CSS = "https://unpkg.com/maplibre-gl@" + MAPLIBRE_VERSION + "/dist/maplibre-gl.css";
  var MAP_STYLE = "https://tiles.openfreemap.org/styles/liberty";
  var PREFS_KEY = "nn_finder_prefs";
  var CONSENT_KEY = "nn_geo_consent";
  var REQUEST_TIMEOUT_MS = 5000;
  var ALLOWED_RADII = [100, 200, 500, 1000];
  var ALLOWED_KINDS = ["all", "restaurant", "cafe", "bar"];

  var STRINGS = {
    ru: {
      title: "Поиск рядом",
      subtitleCity: "Центр города (можно уточнить на карте или по геопозиции)",
      subtitleGps: "Ваша примерная точка (~11 м, не сохраняется)",
      subtitleCustom: "Выбранная точка на карте",
      close: "Закрыть",
      radiusUnit: "м",
      kinds: {
        all: "Всё",
        restaurant: "Рестораны",
        cafe: "Кафе",
        bar: "Бары"
      },
      myLocation: "📍 Моя геопозиция",
      showMap: "🗺 Показать карту",
      hideMap: "Скрыть карту",
      mapHint: "Нажмите на карту, чтобы сдвинуть точку поиска.",
      mapUnavailable: "Интерактивная карта недоступна — список и фильтры продолжают работать.",
      loading: "Ищу заведения рядом…",
      noResults: "Поблизости ничего не найдено. Попробуйте увеличить радиус или сдвинуть точку.",
      expandedRadius: "Радиус расширен до {used} м, чтобы найти больше мест.",
      degradedNote: "Работает резервный режим поиска.",
      outsideCoverage: "Эта точка пока вне зоны веб-поиска. Попробуйте открыть Telegram-бота.",
      rateLimited: "Слишком много запросов. Повторите через минуту или откройте Telegram-бота.",
      unavailable: "Поиск временно недоступен. Откройте Telegram-бота, чтобы найти места рядом.",
      noEndpoint: "Веб-поиск сейчас не подключён. Найдите места в Telegram-боте.",
      geoDenied: "Не удалось получить геопозицию. Используется центр города.",
      geoUnsupported: "Браузер не поддерживает геопозицию.",
      geoConsentTitle: "Согласие на передачу геолокации",
      geoConsentBody: "Точная геолокация относится к чувствительным персональным данным (в т. ч. по праву Вьетнама). Координаты округляются в браузере (~11 м), используются только для текущего поиска и не сохраняются на сервере.",
      geoConsentCheckPrefix: "Я даю ",
      geoConsentLinkText: "отдельное согласие на обработку геолокации",
      geoConsentCheckMid: " и ознакомился(ась) с ",
      geoPrivacyLinkText: "Политикой конфиденциальности",
      geoConsentAccept: "Определить местоположение",
      geoConsentDecline: "Выбрать точку на карте",
      geoRevoke: "Отозвать согласие на геолокацию",
      geoRevokedNotice: "Согласие на геолокацию отозвано. Показан центр города.",
      likelyClosed: "Похоже, закрыто",
      openMap: "На карте",
      sponsored: "Реклама · Партнёр рядом",
      promo: "Промокод",
      cpaTitle: "Полезно в городе",
      openBot: "Открыть в Telegram-боте",
      removeDish: "Сбросить фильтр блюда",
      clearDishLabel: "Блюдо: "
    },
    en: {
      title: "Find nearby",
      subtitleCity: "City center (refine on the map or with your location)",
      subtitleGps: "Approximate location (~11 m, never stored)",
      subtitleCustom: "Selected map point",
      close: "Close",
      radiusUnit: "m",
      kinds: {
        all: "All",
        restaurant: "Restaurants",
        cafe: "Cafés",
        bar: "Bars"
      },
      myLocation: "📍 My location",
      showMap: "🗺 Show map",
      hideMap: "Hide map",
      mapHint: "Tap the map to move the search point.",
      mapUnavailable: "Interactive map is unavailable — the list and filters still work.",
      loading: "Searching nearby places…",
      noResults: "No matching places nearby. Try a wider radius or move the point.",
      expandedRadius: "Radius expanded to {used} m to find more places.",
      degradedNote: "Fallback search mode is active.",
      outsideCoverage: "This point is outside web search coverage. Try opening the Telegram bot.",
      rateLimited: "Too many requests. Try again in a minute or open the Telegram bot.",
      unavailable: "Search is temporarily unavailable. Open the Telegram bot to find places.",
      noEndpoint: "Web search is not configured yet. Open the Telegram bot instead.",
      geoDenied: "Could not access your location. Using the city center.",
      geoUnsupported: "Geolocation is not supported by this browser.",
      geoConsentTitle: "Location data consent",
      geoConsentBody: "Precise geolocation is sensitive personal data (including under Vietnam PDPL). Coordinates are rounded in your browser (~11 m), used only for this lookup, and never stored on the server.",
      geoConsentCheckPrefix: "I give ",
      geoConsentLinkText: "separate consent to process geolocation",
      geoConsentCheckMid: " and have read the ",
      geoPrivacyLinkText: "Privacy Policy",
      geoConsentAccept: "Use my location",
      geoConsentDecline: "Choose point on map",
      geoRevoke: "Revoke location consent",
      geoRevokedNotice: "Location consent revoked. Showing city center.",
      likelyClosed: "Possibly closed",
      openMap: "Map",
      sponsored: "Ad · Partner nearby",
      promo: "Promo code",
      cpaTitle: "Useful in this city",
      openBot: "Open in Telegram bot",
      removeDish: "Clear dish filter",
      clearDishLabel: "Dish: "
    },
    zh: {
      title: "附近搜索",
      subtitleCity: "城市中心（可在地图或定位中调整）",
      subtitleGps: "大致位置（约 11 米，不会保存）",
      subtitleCustom: "地图选点",
      close: "关闭",
      radiusUnit: "米",
      kinds: {
        all: "全部",
        restaurant: "餐厅",
        cafe: "咖啡馆",
        bar: "酒吧"
      },
      myLocation: "📍 我的位置",
      showMap: "🗺 显示地图",
      hideMap: "隐藏地图",
      mapHint: "点击地图可移动搜索位置。",
      mapUnavailable: "交互地图暂不可用，列表和筛选仍可正常使用。",
      loading: "正在搜索附近地点…",
      noResults: "附近未找到匹配地点，可尝试扩大半径或移动搜索点。",
      expandedRadius: "搜索半径已扩大至 {used} 米以展示更多地点。",
      degradedNote: "当前处于备用搜索模式。",
      outsideCoverage: "该位置暂不在网页搜索范围内，请打开 Telegram 机器人。",
      rateLimited: "请求过于频繁，请稍后重试或打开 Telegram 机器人。",
      unavailable: "搜索暂时不可用，请打开 Telegram 机器人查找地点。",
      noEndpoint: "网页搜索尚未配置，请使用 Telegram 机器人。",
      geoDenied: "无法获取位置，已使用城市中心。",
      geoUnsupported: "当前浏览器不支持定位。",
      geoConsentTitle: "位置数据授权",
      geoConsentBody: "精确地理位置属于敏感个人信息（包括越南个人数据保护法）。坐标会在浏览器内四舍五入至约 11 米，仅用于本次查询，不会保存在服务器上。",
      geoConsentCheckPrefix: "我同意",
      geoConsentLinkText: "单独的位置数据处理授权",
      geoConsentCheckMid: "，并已阅读",
      geoPrivacyLinkText: "隐私政策",
      geoConsentAccept: "获取我的位置",
      geoConsentDecline: "在地图上选点",
      geoRevoke: "撤回定位授权",
      geoRevokedNotice: "已撤回定位授权，当前显示城市中心。",
      likelyClosed: "可能已歇业",
      openMap: "查看地图",
      sponsored: "广告 · 附近合作商家",
      promo: "优惠码",
      cpaTitle: "当地实用服务",
      openBot: "在 Telegram 机器人中打开",
      removeDish: "清除菜品筛选",
      clearDishLabel: "菜品："
    }
  };

  var container = document.querySelector("[data-city][data-city-lat][data-city-lon]");
  if (!container) {
    return;
  }

  var rawLang = (document.documentElement.getAttribute("lang") || "en").slice(0, 2).toLowerCase();
  var lang = Object.prototype.hasOwnProperty.call(STRINGS, rawLang) ? rawLang : "en";
  var t = STRINGS[lang];

  var cityId = container.getAttribute("data-city") || "";
  var cityLat = parseFloat(container.getAttribute("data-city-lat") || "");
  var cityLon = parseFloat(container.getAttribute("data-city-lon") || "");
  if (!isFinite(cityLat) || !isFinite(cityLon)) {
    return;
  }
  var endpoint = (container.getAttribute("data-endpoint") || "").replace(/\/+$/, "");
  var botUsername = (container.getAttribute("data-bot") || "").replace(/^@/, "");
  var privacyUrl = container.getAttribute("data-privacy-url") || "../privacy.html";
  var consentUrl = container.getAttribute("data-consent-url") || "../consent.html";
  var consentVersion = container.getAttribute("data-consent-version") || "2027-01-01";

  var seenAdViews = new Set();
  var seenCpaViews = new Set();

  function roundCoord(val) {
    return Math.round(val * 10000) / 10000;
  }

  function safeDocUrl(raw) {
    if (typeof raw !== "string") {
      return "";
    }
    var trimmed = raw.trim();
    if (!trimmed) {
      return "";
    }
    if (/^[./a-z0-9_-]+\.html$/i.test(trimmed)) {
      return trimmed;
    }
    return safeHttpsUrl(trimmed);
  }

  function loadGeoConsent() {
    try {
      var raw = window.localStorage.getItem(CONSENT_KEY);
      if (!raw) {
        return false;
      }
      var parsed = JSON.parse(raw);
      return !!(parsed && parsed.granted === true && parsed.v === consentVersion);
    } catch (_err) {
      return false;
    }
  }

  function saveGeoConsent() {
    try {
      window.localStorage.setItem(
        CONSENT_KEY,
        JSON.stringify({ v: consentVersion, granted: true, ts: new Date().toISOString() })
      );
    } catch (_err) {
      // ignore storage errors
    }
  }

  function clearGeoConsent() {
    try {
      window.localStorage.removeItem(CONSENT_KEY);
    } catch (_err) {
      // ignore storage errors
    }
  }

  function loadPrefs() {
    var prefs = { radius: 500, kind: "all" };
    try {
      var raw = window.localStorage.getItem(PREFS_KEY);
      if (raw) {
        var parsed = JSON.parse(raw);
        if (parsed && ALLOWED_RADII.indexOf(parsed.radius) !== -1) {
          prefs.radius = parsed.radius;
        }
        if (parsed && ALLOWED_KINDS.indexOf(parsed.kind) !== -1) {
          prefs.kind = parsed.kind;
        }
      }
    } catch (_err) {
      // ignore storage errors
    }
    return prefs;
  }

  function savePrefs(radius, kind) {
    try {
      window.localStorage.setItem(PREFS_KEY, JSON.stringify({ radius: radius, kind: kind }));
    } catch (_err) {
      // ignore storage errors
    }
  }

  function safeHttpsUrl(raw) {
    if (typeof raw !== "string") {
      return "";
    }
    var trimmed = raw.trim();
    if (!trimmed) {
      return "";
    }
    try {
      var parsed = new URL(trimmed);
      return parsed.protocol === "https:" ? parsed.href : "";
    } catch (_err) {
      return "";
    }
  }

  var SOURCE_KEY = "nn_ref_src";
  var SOURCE_RULES = [
    ["chatgpt", "cg"],
    ["openai", "cg"],
    ["perplexity", "px"],
    ["claude", "cl"],
    ["google", "gg"],
    ["yandex", "ya"],
    ["bing", "bg"],
    ["reddit", "rd"]
  ];

  function normalizeSource(raw) {
    if (typeof raw !== "string") {
      return "";
    }
    var low = raw.trim().toLowerCase();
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

  function detectSourceTag() {
    var found = "";
    try {
      var params = new URLSearchParams(window.location.search);
      found = normalizeSource(params.get("utm_source") || "");
    } catch (_err) {
      found = "";
    }
    if (!found && document.referrer) {
      try {
        found = normalizeSource(new URL(document.referrer).hostname);
      } catch (_err) {
        found = "";
      }
    }
    try {
      if (found) {
        window.sessionStorage.setItem(SOURCE_KEY, found);
        return found;
      }
      var cached = window.sessionStorage.getItem(SOURCE_KEY) || "";
      if (/^[a-z]{2}$/.test(cached)) {
        return cached;
      }
    } catch (_err) {
      // ignore storage errors
    }
    return found;
  }

  var sourceTag = detectSourceTag();

  function withSourceTag(rawUrl) {
    var safe = safeHttpsUrl(rawUrl);
    if (!safe || !sourceTag) {
      return safe;
    }
    try {
      var parsed = new URL(safe);
      if (parsed.hostname !== "t.me") {
        return safe;
      }
      var startVal = parsed.searchParams.get("start") || "";
      var nextVal = startVal;
      if (startVal.indexOf("site_guide_") === 0) {
        nextVal = "site_" + sourceTag + "_" + startVal.slice("site_guide_".length);
      } else if (startVal.indexOf("site_dish_") === 0) {
        nextVal = "site_" + sourceTag + "_dish_" + startVal.slice("site_dish_".length);
      } else if (startVal.indexOf("web_") === 0 && startVal.indexOf("web_" + sourceTag + "_") !== 0) {
        nextVal = "web_" + sourceTag + "_" + startVal.slice("web_".length);
      }
      if (nextVal !== startVal && /^[a-z0-9_]{1,64}$/.test(nextVal)) {
        parsed.searchParams.set("start", nextVal);
        return parsed.href;
      }
    } catch (_err) {
      return safe;
    }
    return safe;
  }

  function defaultBotUrl() {
    if (!botUsername) {
      return "";
    }
    var cleanCity = /^[a-z0-9_]+$/.test(cityId) ? "_" + cityId : "";
    var raw = "https://t.me/" + encodeURIComponent(botUsername) + "?start=site_guide_" + encodeURIComponent(lang) + cleanCity;
    return withSourceTag(raw);
  }

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) {
      node.className = className;
    }
    if (typeof text === "string") {
      node.textContent = text;
    }
    return node;
  }

  function externalLink(href, className, text, onClick) {
    var safe = safeHttpsUrl(href);
    if (!safe) {
      return null;
    }
    var a = el("a", className, text);
    a.href = safe;
    a.target = "_blank";
    a.rel = "noopener noreferrer nofollow";
    if (typeof onClick === "function") {
      a.addEventListener("click", onClick);
    }
    return a;
  }

  function sendEvent(type, id, network) {
    if (!endpoint || !id) {
      return;
    }
    var url = safeHttpsUrl(endpoint + "/v1/events");
    if (!url && endpoint.indexOf("http://localhost") !== 0 && endpoint.indexOf("http://127.0.0.1") !== 0) {
      return;
    }
    var target = url || (endpoint + "/v1/events");
    var body = { type: type, id: id };
    if (network) {
      body.network = network;
    }
    try {
      window.fetch(target, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
        keepalive: true
      }).catch(function () {});
    } catch (_err) {
      // telemetry errors are intentionally ignored
    }
  }

  function allowedApiUrl(pathAndQuery) {
    if (!endpoint) {
      return "";
    }
    var full = endpoint + pathAndQuery;
    var safe = safeHttpsUrl(full);
    if (safe) {
      return safe;
    }
    if (endpoint.indexOf("http://localhost") === 0 || endpoint.indexOf("http://127.0.0.1") === 0) {
      return full;
    }
    return "";
  }

  var initialPrefs = loadPrefs();
  var state = {
    open: false,
    lat: cityLat,
    lon: cityLon,
    locMode: "city",
    radius: initialPrefs.radius,
    kind: initialPrefs.kind,
    dishId: "",
    dishTitle: "",
    mapVisible: false,
    mapLoading: false,
    mapFailed: false,
    map: null,
    originMarker: null,
    placeMarkers: [],
    lastPlaces: [],
    abortCtrl: null
  };

  var maplibPromise = null;
  var dom = null;

  function hasWebGL() {
    try {
      var canvas = document.createElement("canvas");
      return !!(window.WebGLRenderingContext && (canvas.getContext("webgl") || canvas.getContext("experimental-webgl")));
    } catch (_err) {
      return false;
    }
  }

  function loadMapLibre() {
    if (window.maplibregl) {
      return Promise.resolve(window.maplibregl);
    }
    if (!hasWebGL()) {
      return Promise.reject(new Error("webgl_unavailable"));
    }
    if (maplibPromise) {
      return maplibPromise;
    }
    maplibPromise = new Promise(function (resolve, reject) {
      if (!document.querySelector('link[data-nn-maplibre="1"]')) {
        var link = document.createElement("link");
        link.rel = "stylesheet";
        link.href = MAPLIBRE_CSS;
        link.setAttribute("data-nn-maplibre", "1");
        document.head.appendChild(link);
      }
      var script = document.createElement("script");
      script.src = MAPLIBRE_JS;
      script.async = true;
      script.onload = function () {
        if (window.maplibregl) {
          resolve(window.maplibregl);
        } else {
          reject(new Error("maplibre_missing"));
        }
      };
      script.onerror = function () {
        maplibPromise = null;
        reject(new Error("maplibre_load_failed"));
      };
      document.head.appendChild(script);
    });
    return maplibPromise;
  }

  function clearPlaceMarkers() {
    while (state.placeMarkers.length > 0) {
      var m = state.placeMarkers.pop();
      if (m && typeof m.remove === "function") {
        m.remove();
      }
    }
  }

  function syncMapMarkers() {
    if (!state.map || !window.maplibregl) {
      return;
    }
    if (state.originMarker) {
      state.originMarker.setLngLat([state.lon, state.lat]);
    }
    clearPlaceMarkers();
    var bounds = new window.maplibregl.LngLatBounds([state.lon, state.lat], [state.lon, state.lat]);
    var hasExtra = false;
    state.lastPlaces.forEach(function (place, idx) {
      if (typeof place.lat !== "number" || typeof place.lon !== "number") {
        return;
      }
      var pin = el("div", "nn-marker-num", String(idx + 1));
      var marker = new window.maplibregl.Marker({ element: pin })
        .setLngLat([place.lon, place.lat])
        .addTo(state.map);
      state.placeMarkers.push(marker);
      bounds.extend([place.lon, place.lat]);
      hasExtra = true;
    });
    if (hasExtra) {
      state.map.fitBounds(bounds, { padding: 36, maxZoom: 16, duration: 250 });
    } else {
      state.map.easeTo({ center: [state.lon, state.lat], duration: 250 });
    }
  }

  function ensureMapVisible() {
    if (!dom) {
      return;
    }
    dom.mapWrap.hidden = !state.mapVisible;
    dom.mapToggleBtn.textContent = state.mapVisible ? t.hideMap : t.showMap;
    dom.mapToggleBtn.classList.toggle("is-active", state.mapVisible);
    if (!state.mapVisible) {
      return;
    }
    if (state.mapFailed) {
      dom.mapWrap.hidden = true;
      dom.mapNotice.hidden = false;
      dom.mapNotice.textContent = t.mapUnavailable;
      return;
    }
    if (state.map) {
      state.map.resize();
      syncMapMarkers();
      return;
    }
    if (state.mapLoading) {
      return;
    }
    state.mapLoading = true;
    loadMapLibre()
      .then(function (ml) {
        state.mapLoading = false;
        if (!dom || !state.mapVisible) {
          return;
        }
        state.map = new ml.Map({
          container: dom.mapCanvas,
          style: MAP_STYLE,
          center: [state.lon, state.lat],
          zoom: 14,
          attributionControl: true
        });
        var originPin = el("div", "nn-marker-origin");
        state.originMarker = new ml.Marker({ element: originPin })
          .setLngLat([state.lon, state.lat])
          .addTo(state.map);
        state.map.on("click", function (ev) {
          state.lat = ev.lngLat.lat;
          state.lon = ev.lngLat.lng;
          state.locMode = "custom";
          updateSubtitle();
          runSearch();
        });
        state.map.on("load", function () {
          syncMapMarkers();
        });
      })
      .catch(function () {
        state.mapLoading = false;
        state.mapFailed = true;
        state.mapVisible = false;
        if (dom) {
          dom.mapWrap.hidden = true;
          dom.mapToggleBtn.textContent = t.showMap;
          dom.mapToggleBtn.classList.remove("is-active");
          dom.mapNotice.hidden = false;
          dom.mapNotice.textContent = t.mapUnavailable;
        }
      });
  }

  function updateSubtitle() {
    if (!dom) {
      return;
    }
    if (state.locMode === "gps") {
      dom.subtitle.textContent = t.subtitleGps;
    } else if (state.locMode === "custom") {
      dom.subtitle.textContent = t.subtitleCustom;
    } else {
      dom.subtitle.textContent = t.subtitleCity;
    }
  }

  function updateFilterControls() {
    if (!dom) {
      return;
    }
    dom.radiusBtns.forEach(function (btn) {
      btn.classList.toggle("is-active", parseInt(btn.getAttribute("data-radius") || "0", 10) === state.radius);
    });
    dom.kindBtns.forEach(function (btn) {
      btn.classList.toggle("is-active", (btn.getAttribute("data-kind") || "") === state.kind);
    });
    dom.dishChipRow.textContent = "";
    if (state.dishId) {
      var chip = el("span", "nn-dish-chip");
      chip.appendChild(document.createTextNode(t.clearDishLabel + (state.dishTitle || state.dishId)));
      var clearBtn = el("button", "", "×");
      clearBtn.type = "button";
      clearBtn.setAttribute("aria-label", t.removeDish);
      clearBtn.addEventListener("click", function () {
        state.dishId = "";
        state.dishTitle = "";
        updateFilterControls();
        runSearch();
      });
      chip.appendChild(clearBtn);
      dom.dishChipRow.appendChild(chip);
    }
  }

  function clearNode(node) {
    while (node.firstChild) {
      node.removeChild(node.firstChild);
    }
  }

  function renderFallback(message, botHref) {
    clearNode(dom.results);
    var status = el("p", "nn-finder-status is-error", message);
    dom.results.appendChild(status);
    var cta = externalLink(withSourceTag(botHref) || defaultBotUrl(), "btn nn-bot-cta", t.openBot);
    if (cta) {
      dom.results.appendChild(cta);
    }
  }

  function renderResults(data) {
    clearNode(dom.results);
    var botHref = withSourceTag(data.bot_url) || defaultBotUrl();
    if (data.supported === false) {
      state.lastPlaces = [];
      syncMapMarkers();
      renderFallback(t.outsideCoverage, botHref);
      return;
    }

    if (data.degraded) {
      dom.results.appendChild(el("p", "nn-finder-notice", t.degradedNote));
    }
    if (typeof data.radius_used === "number" && data.radius_used > state.radius) {
      dom.results.appendChild(
        el("p", "nn-finder-notice", t.expandedRadius.replace("{used}", String(data.radius_used)))
      );
    }

    var places = Array.isArray(data.places) ? data.places.slice(0, 3) : [];
    state.lastPlaces = places;
    syncMapMarkers();

    if (places.length === 0) {
      dom.results.appendChild(el("p", "nn-finder-status", t.noResults));
    } else {
      var list = el("div", "nn-places-list");
      places.forEach(function (place, idx) {
        var card = el("div", "nn-place-card");
        var head = el("div", "nn-place-head");
        var title = el("h3", "nn-place-title");
        title.appendChild(el("span", "nn-place-idx", String(idx + 1)));
        title.appendChild(document.createTextNode(place.name || "—"));
        head.appendChild(title);
        if (typeof place.dist === "number") {
          var distLabel = String(place.dist) + " " + t.radiusUnit;
          if (place.arrow) {
            distLabel += " " + place.arrow;
          }
          head.appendChild(el("span", "nn-place-dist", distLabel));
        }
        card.appendChild(head);

        var metaParts = [];
        if (place.cat) {
          metaParts.push(place.cat);
        }
        if (place.street) {
          metaParts.push(place.street);
        }
        if (metaParts.length > 0) {
          card.appendChild(el("p", "nn-place-meta", metaParts.join(" · ")));
        }
        if (place.hours) {
          card.appendChild(el("p", "nn-place-meta", place.hours));
        }
        if (place.likely_closed) {
          card.appendChild(el("p", "nn-place-badge", t.likelyClosed));
        }
        if (place.map) {
          var linksRow = el("div", "nn-place-links");
          var mapA = externalLink(place.map, "", t.openMap);
          if (mapA) {
            linksRow.appendChild(mapA);
            card.appendChild(linksRow);
          }
        }
        list.appendChild(card);
      });
      dom.results.appendChild(list);
    }

    if (data.partner && data.partner.id) {
      var partner = data.partner;
      var pBox = el("div", "nn-partner-card");
      pBox.appendChild(el("div", "nn-partner-label", t.sponsored));
      pBox.appendChild(el("p", "nn-partner-title", partner.title || ""));
      if (partner.text) {
        pBox.appendChild(el("p", "nn-partner-text", partner.text));
      }
      if (partner.promo) {
        pBox.appendChild(el("p", "nn-partner-promo", t.promo + ": " + partner.promo));
      }
      var pLinks = el("div", "nn-place-links");
      var pMain = externalLink(partner.url, "", partner.title || t.openMap, function () {
        sendEvent("ad_click", partner.id);
      });
      if (pMain) {
        pLinks.appendChild(pMain);
      }
      var pMap = externalLink(partner.map, "", t.openMap, function () {
        sendEvent("ad_click", partner.id);
      });
      if (pMap) {
        pLinks.appendChild(pMap);
      }
      if (pLinks.firstChild) {
        pBox.appendChild(pLinks);
      }
      dom.results.appendChild(pBox);
      if (!seenAdViews.has(partner.id)) {
        seenAdViews.add(partner.id);
        sendEvent("ad_view", partner.id);
      }
    }

    if (data.cpa && data.cpa.city_id && Array.isArray(data.cpa.items) && data.cpa.items.length > 0) {
      var cpaBox = el("div", "nn-cpa-box");
      cpaBox.appendChild(el("p", "nn-cpa-title", t.cpaTitle));
      var cpaLinks = el("div", "nn-cpa-links");
      data.cpa.items.forEach(function (item) {
        var link = externalLink(item.url, "nn-cpa-link", item.label || item.network, function () {
          sendEvent("cpa_click", data.cpa.city_id, item.network);
        });
        if (link) {
          cpaLinks.appendChild(link);
        }
      });
      if (cpaLinks.firstChild) {
        cpaBox.appendChild(cpaLinks);
        dom.results.appendChild(cpaBox);
        if (!seenCpaViews.has(data.cpa.city_id)) {
          seenCpaViews.add(data.cpa.city_id);
          sendEvent("cpa_view", data.cpa.city_id);
        }
      }
    }

    if (data.attribution) {
      dom.results.appendChild(el("p", "nn-attribution", data.attribution));
    }

    var botBtn = externalLink(botHref, "btn btn-secondary nn-bot-cta", t.openBot);
    if (botBtn) {
      dom.results.appendChild(botBtn);
    }
  }

  function runSearch() {
    if (!dom || !state.open) {
      return;
    }
    if (!endpoint) {
      renderFallback(t.noEndpoint, defaultBotUrl());
      return;
    }
    if (state.abortCtrl) {
      state.abortCtrl.abort();
    }
    var ctrl = new AbortController();
    state.abortCtrl = ctrl;
    var timedOut = false;
    var timer = window.setTimeout(function () {
      timedOut = true;
      ctrl.abort();
    }, REQUEST_TIMEOUT_MS);

    clearNode(dom.results);
    dom.results.appendChild(el("p", "nn-finder-status", t.loading));

    var url = allowedApiUrl("/v1/search");
    if (!url) {
      window.clearTimeout(timer);
      renderFallback(t.noEndpoint, defaultBotUrl());
      return;
    }

    var body = {
      lat: state.lat,
      lon: state.lon,
      radius: state.radius,
      kind: state.kind,
      lang: lang
    };
    if (cityId) {
      body.city = cityId;
    }
    if (state.dishId) {
      body.dish = state.dishId;
    }

    window.fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      signal: ctrl.signal,
      credentials: "omit"
    })
      .then(function (resp) {
        window.clearTimeout(timer);
        if (state.abortCtrl !== ctrl) {
          return null;
        }
        if (resp.status === 429) {
          renderFallback(t.rateLimited, defaultBotUrl());
          return null;
        }
        if (resp.status === 503) {
          renderFallback(t.unavailable, defaultBotUrl());
          return null;
        }
        if (!resp.ok) {
          renderFallback(t.unavailable, defaultBotUrl());
          return null;
        }
        return resp.json();
      })
      .then(function (data) {
        if (!data || state.abortCtrl !== ctrl) {
          return;
        }
        renderResults(data);
      })
      .catch(function (err) {
        window.clearTimeout(timer);
        if (state.abortCtrl !== ctrl) {
          return;
        }
        if (err && err.name === "AbortError" && !timedOut) {
          return;
        }
        renderFallback(t.unavailable, defaultBotUrl());
      });
  }

  function buildDrawer() {
    var backdrop = el("div", "nn-finder-backdrop");
    backdrop.setAttribute("role", "dialog");
    backdrop.setAttribute("aria-modal", "true");
    backdrop.addEventListener("click", function (ev) {
      if (ev.target === backdrop) {
        closeDrawer();
      }
    });

    var drawer = el("div", "nn-finder-drawer");
    var head = el("div", "nn-finder-head");
    var titleWrap = el("div");
    var title = el("h2", "nn-finder-title", t.title);
    var subtitle = el("p", "nn-finder-subtitle", t.subtitleCity);
    titleWrap.appendChild(title);
    titleWrap.appendChild(subtitle);
    var closeBtn = el("button", "nn-finder-close", "×");
    closeBtn.type = "button";
    closeBtn.setAttribute("aria-label", t.close);
    closeBtn.addEventListener("click", closeDrawer);
    head.appendChild(titleWrap);
    head.appendChild(closeBtn);

    var body = el("div", "nn-finder-body");
    var controls = el("div", "nn-finder-controls");

    var dishChipRow = el("div", "nn-chip-row");
    controls.appendChild(dishChipRow);

    var radiusRow = el("div", "nn-pill-row");
    var radiusBtns = [];
    ALLOWED_RADII.forEach(function (r) {
      var btn = el("button", "nn-pill", String(r) + " " + t.radiusUnit);
      btn.type = "button";
      btn.setAttribute("data-radius", String(r));
      btn.addEventListener("click", function () {
        state.radius = r;
        savePrefs(state.radius, state.kind);
        updateFilterControls();
        runSearch();
      });
      radiusBtns.push(btn);
      radiusRow.appendChild(btn);
    });
    controls.appendChild(radiusRow);

    var kindRow = el("div", "nn-pill-row");
    var kindBtns = [];
    ALLOWED_KINDS.forEach(function (k) {
      var btn = el("button", "nn-pill", t.kinds[k]);
      btn.type = "button";
      btn.setAttribute("data-kind", k);
      btn.addEventListener("click", function () {
        state.kind = k;
        savePrefs(state.radius, state.kind);
        updateFilterControls();
        runSearch();
      });
      kindBtns.push(btn);
      kindRow.appendChild(btn);
    });
    controls.appendChild(kindRow);

    function syncConsentUi() {
      if (!dom) {
        return;
      }
      dom.geoRevokeBtn.hidden = !loadGeoConsent();
    }

    function requestBrowserGeo() {
      if (!navigator.geolocation) {
        dom.mapNotice.hidden = false;
        dom.mapNotice.textContent = t.geoUnsupported;
        return;
      }
      navigator.geolocation.getCurrentPosition(
        function (pos) {
          state.lat = roundCoord(pos.coords.latitude);
          state.lon = roundCoord(pos.coords.longitude);
          state.locMode = "gps";
          dom.mapNotice.hidden = true;
          updateSubtitle();
          syncMapMarkers();
          runSearch();
        },
        function () {
          dom.mapNotice.hidden = false;
          dom.mapNotice.textContent = t.geoDenied;
        },
        { enableHighAccuracy: false, timeout: 8000, maximumAge: 60000 }
      );
    }

    var consentBox = el("div", "nn-geo-consent");
    consentBox.hidden = true;
    consentBox.appendChild(el("p", "nn-geo-consent-title", t.geoConsentTitle));
    consentBox.appendChild(el("p", "nn-geo-consent-text", t.geoConsentBody));

    var checkLabel = el("label", "nn-geo-consent-check");
    var checkInput = document.createElement("input");
    checkInput.type = "checkbox";
    checkInput.checked = false;
    checkLabel.appendChild(checkInput);

    var checkText = document.createElement("span");
    checkText.appendChild(document.createTextNode(t.geoConsentCheckPrefix));
    var safeConsentHref = safeDocUrl(consentUrl);
    if (safeConsentHref) {
      var consentLink = el("a", "", t.geoConsentLinkText);
      consentLink.href = safeConsentHref;
      consentLink.target = "_blank";
      consentLink.rel = "noopener noreferrer";
      checkText.appendChild(consentLink);
    } else {
      checkText.appendChild(document.createTextNode(t.geoConsentLinkText));
    }
    checkText.appendChild(document.createTextNode(t.geoConsentCheckMid));
    var safePrivacyHref = safeDocUrl(privacyUrl);
    if (safePrivacyHref) {
      var privacyLink = el("a", "", t.geoPrivacyLinkText);
      privacyLink.href = safePrivacyHref;
      privacyLink.target = "_blank";
      privacyLink.rel = "noopener noreferrer";
      checkText.appendChild(privacyLink);
    } else {
      checkText.appendChild(document.createTextNode(t.geoPrivacyLinkText));
    }
    checkLabel.appendChild(checkText);
    consentBox.appendChild(checkLabel);

    var consentActions = el("div", "nn-geo-consent-actions");
    var consentAcceptBtn = el("button", "nn-loc-btn nn-geo-consent-accept", t.geoConsentAccept);
    consentAcceptBtn.type = "button";
    consentAcceptBtn.disabled = true;
    checkInput.addEventListener("change", function () {
      consentAcceptBtn.disabled = !checkInput.checked;
    });
    consentAcceptBtn.addEventListener("click", function () {
      if (!checkInput.checked) {
        return;
      }
      saveGeoConsent();
      consentBox.hidden = true;
      checkInput.checked = false;
      consentAcceptBtn.disabled = true;
      syncConsentUi();
      requestBrowserGeo();
    });

    var consentDeclineBtn = el("button", "nn-loc-btn", t.geoConsentDecline);
    consentDeclineBtn.type = "button";
    consentDeclineBtn.addEventListener("click", function () {
      consentBox.hidden = true;
      checkInput.checked = false;
      consentAcceptBtn.disabled = true;
      state.mapVisible = true;
      ensureMapVisible();
    });
    consentActions.appendChild(consentAcceptBtn);
    consentActions.appendChild(consentDeclineBtn);
    consentBox.appendChild(consentActions);

    var geoRevokeBtn = el("button", "nn-geo-revoke", t.geoRevoke);
    geoRevokeBtn.type = "button";
    geoRevokeBtn.hidden = !loadGeoConsent();
    geoRevokeBtn.addEventListener("click", function () {
      clearGeoConsent();
      consentBox.hidden = true;
      checkInput.checked = false;
      consentAcceptBtn.disabled = true;
      state.lat = cityLat;
      state.lon = cityLon;
      state.locMode = "city";
      dom.mapNotice.hidden = false;
      dom.mapNotice.textContent = t.geoRevokedNotice;
      updateSubtitle();
      syncConsentUi();
      syncMapMarkers();
      runSearch();
    });

    var locRow = el("div", "nn-loc-row");
    var gpsBtn = el("button", "nn-loc-btn", t.myLocation);
    gpsBtn.type = "button";
    gpsBtn.addEventListener("click", function () {
      if (!navigator.geolocation) {
        dom.mapNotice.hidden = false;
        dom.mapNotice.textContent = t.geoUnsupported;
        return;
      }
      if (loadGeoConsent()) {
        requestBrowserGeo();
      } else {
        checkInput.checked = false;
        consentAcceptBtn.disabled = true;
        consentBox.hidden = !consentBox.hidden;
      }
    });

    var mapToggleBtn = el("button", "nn-loc-btn", t.showMap);
    mapToggleBtn.type = "button";
    mapToggleBtn.addEventListener("click", function () {
      state.mapVisible = !state.mapVisible;
      ensureMapVisible();
    });

    locRow.appendChild(gpsBtn);
    locRow.appendChild(mapToggleBtn);
    controls.appendChild(locRow);
    controls.appendChild(consentBox);
    controls.appendChild(geoRevokeBtn);

    var mapNotice = el("p", "nn-finder-notice");
    mapNotice.hidden = true;
    var mapWrap = el("div", "nn-finder-map-wrap");
    mapWrap.hidden = true;
    var mapCanvas = el("div", "nn-finder-map");
    var mapHint = el("p", "nn-map-hint", t.mapHint);
    mapWrap.appendChild(mapCanvas);
    mapWrap.appendChild(mapHint);

    var results = el("div", "nn-finder-results");

    body.appendChild(controls);
    body.appendChild(mapNotice);
    body.appendChild(mapWrap);
    body.appendChild(results);

    drawer.appendChild(head);
    drawer.appendChild(body);
    backdrop.appendChild(drawer);

    return {
      backdrop: backdrop,
      subtitle: subtitle,
      dishChipRow: dishChipRow,
      radiusBtns: radiusBtns,
      kindBtns: kindBtns,
      mapToggleBtn: mapToggleBtn,
      geoRevokeBtn: geoRevokeBtn,
      geoConsentBox: consentBox,
      mapNotice: mapNotice,
      mapWrap: mapWrap,
      mapCanvas: mapCanvas,
      results: results
    };
  }

  function openDrawer(opts) {
    if (!dom) {
      dom = buildDrawer();
    }
    state.open = true;
    state.dishId = opts.dishId || "";
    state.dishTitle = opts.dishTitle || "";
    if (opts.openMap) {
      state.mapVisible = true;
    } else {
      state.mapVisible = false;
    }
    if (!dom.backdrop.parentNode) {
      document.body.appendChild(dom.backdrop);
    }
    document.body.classList.add("nn-finder-open");
    dom.mapNotice.hidden = true;
    updateSubtitle();
    updateFilterControls();
    ensureMapVisible();
    runSearch();
  }

  function closeDrawer() {
    state.open = false;
    if (state.abortCtrl) {
      state.abortCtrl.abort();
      state.abortCtrl = null;
    }
    if (dom && dom.backdrop.parentNode) {
      dom.backdrop.parentNode.removeChild(dom.backdrop);
    }
    document.body.classList.remove("nn-finder-open");
  }

  document.addEventListener("keydown", function (ev) {
    if (ev.key === "Escape" && state.open) {
      closeDrawer();
    }
  });

  document.addEventListener("click", function (ev) {
    var target = ev.target;
    if (!target || typeof target.closest !== "function") {
      return;
    }
    var dishBtn = target.closest(".dish-find");
    if (dishBtn) {
      openDrawer({
        dishId: dishBtn.getAttribute("data-dish") || "",
        dishTitle: dishBtn.getAttribute("data-dish-title") || "",
        openMap: false
      });
      return;
    }
    var cityBtn = target.closest(".city-find");
    if (cityBtn) {
      openDrawer({
        dishId: "",
        dishTitle: "",
        openMap: true
      });
    }
  });

  if (sourceTag) {
    var botLinks = container.querySelectorAll('.article-actions a[href*="t.me/"]');
    for (var j = 0; j < botLinks.length; j += 1) {
      var tagged = withSourceTag(botLinks[j].getAttribute("href") || "");
      if (tagged) {
        botLinks[j].setAttribute("href", tagged);
      }
    }
  }

  try {
    var findParam = new URLSearchParams(window.location.search).get("find");
    if (findParam) {
      var normalized = findParam.trim();
      var dishButtons = document.querySelectorAll(".dish-find[data-dish]");
      for (var i = 0; i < dishButtons.length; i += 1) {
        var dId = dishButtons[i].getAttribute("data-dish") || "";
        if (dId === normalized || dId.replace(/_/g, "-") === normalized) {
          openDrawer({
            dishId: dId,
            dishTitle: dishButtons[i].getAttribute("data-dish-title") || "",
            openMap: false
          });
          break;
        }
      }
    }
  } catch (_err) {
    // ignore malformed query strings
  }
})();
