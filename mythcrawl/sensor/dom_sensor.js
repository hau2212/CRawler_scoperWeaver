/**
 * MythCrawl Standalone Playwright DOM Sensor (Ported & Upgraded from crawler-agent.js)
 *
 * Capabilities:
 * - Pierces open & closed Shadow DOM via early attachShadow patch (injected via add_init_script).
 * - Enumerates interactive elements (buttons, links, tabs, menu items, dropdowns, selects, search,
 *   onclick/tabindex/framework-delegated handlers) with strict visibility & bounds filtering.
 * - Sorts deterministically in visual reading order: (round(y / 12), x).
 * - Extracts 3-layer human-readable UI naming:
 *     page_title_label + ui_regions (popup/section/menu/form) + row_context + visible/icon label.
 * - Builds stable structural signatures & extracts form field metadata for deterministic/AI filling.
 * - Provides element spotlight highlight & Shadow-DOM-safe element resolution.
 */
(function () {
  if (window.__MYTHCRAWL_SENSOR_INSTALLED__) return;
  window.__MYTHCRAWL_SENSOR_INSTALLED__ = true;

  var ROW_TOLERANCE = 12;
  var shadowRootsMap = new WeakMap();
  var origAttachShadow =
    window.Element && window.Element.prototype && window.Element.prototype.attachShadow;

  if (typeof origAttachShadow === "function") {
    window.Element.prototype.attachShadow = function (init) {
      var sr = origAttachShadow.call(this, init);
      try {
        shadowRootsMap.set(this, sr);
      } catch (e) {}
      return sr;
    };
  }

  // Track SPA route mutations without breaking history
  window.__MYTHCRAWL_ROUTE_EPOCH__ = 0;
  window.__MYTHCRAWL_LAST_URL__ = location.href;
  function bumpRouteEpoch() {
    if (location.href !== window.__MYTHCRAWL_LAST_URL__) {
      window.__MYTHCRAWL_LAST_URL__ = location.href;
      window.__MYTHCRAWL_ROUTE_EPOCH__ += 1;
    }
  }
  try {
    var origPush = history.pushState;
    var origReplace = history.replaceState;
    history.pushState = function () {
      var res = origPush.apply(this, arguments);
      bumpRouteEpoch();
      return res;
    };
    history.replaceState = function () {
      var res = origReplace.apply(this, arguments);
      bumpRouteEpoch();
      return res;
    };
    window.addEventListener("hashchange", bumpRouteEpoch);
    window.addEventListener("popstate", bumpRouteEpoch);
  } catch (e) {}

  function getShadowRoot(el) {
    if (!el) return null;
    try {
      return shadowRootsMap.get(el) || el.shadowRoot || null;
    } catch (e) {
      return null;
    }
  }

  function getParentAcrossShadow(node) {
    if (!node) return null;
    try {
      if (node.parentElement) return node.parentElement;
      if (node.parentNode) {
        if (node.parentNode.nodeType === 11 && node.parentNode.host) {
          return node.parentNode.host;
        }
        if (node.parentNode.nodeType === 1) return node.parentNode;
      }
      if (node.getRootNode) {
        var root = node.getRootNode();
        if (root && root !== node && root.host) return root.host;
      }
    } catch (e) {}
    return null;
  }

  function closestAcrossShadow(el, selector) {
    var cur = el;
    for (var d = 0; cur && d < 35; d++) {
      try {
        if (cur.nodeType === 1 && cur.matches && cur.matches(selector)) return cur;
      } catch (e) {}
      cur = getParentAcrossShadow(cur);
    }
    return null;
  }

  function containsAcrossShadow(container, target) {
    if (!container || !target) return false;
    try {
      if (container.contains && container.contains(target)) return true;
    } catch (e) {}
    var cur = target;
    for (var d = 0; cur && d < 35; d++) {
      if (cur === container) return true;
      cur = getParentAcrossShadow(cur);
    }
    return false;
  }

  function sanitizeLabel(raw, maxLen) {
    if (raw == null) return "";
    var s = String(raw)
      .replace(/[\r\n\t]+/g, " ")
      .replace(/>/g, "›")
      .replace(/"/g, "'")
      .replace(/\s+/g, " ")
      .trim();
    var limit = maxLen || 56;
    if (s.length > limit) {
      s = s.slice(0, limit - 3).trim() + "...";
    }
    return s;
  }

  function isVolatileId(idStr) {
    if (!idStr) return true;
    var s = String(idStr).trim();
    if (!s || s.length > 48) return true;
    if (/^\d+$/.test(s)) return true;
    if (/^(:r[0-9a-z]+:|react-|mui-|mat-|ng-|ember|headlessui-|radix-|chakra-)/i.test(s)) {
      return true;
    }
    if (/[0-9a-f]{8}-[0-9a-f]{4}-/i.test(s) || /[0-9a-f]{12,}/i.test(s)) return true;
    return false;
  }

  function isVisible(el) {
    if (!el || el.nodeType !== 1) return false;
    try {
      if (el.hidden || el.getAttribute("aria-hidden") === "true") return false;
      var style = window.getComputedStyle(el);
      if (!style) return false;
      if (style.display === "none" || style.visibility === "hidden" || parseFloat(style.opacity || "1") === 0) {
        return false;
      }
      var rect = el.getBoundingClientRect();
      if (!rect || rect.width <= 1 || rect.height <= 1) return false;
      // Exclude elements far outside logical document bounds (off-screen drawers/sr-only)
      if (rect.right < 0 || rect.left > Math.max(window.innerWidth, 1600) + 200) return false;
      if (rect.bottom < -50 && rect.top < -50) return false;
      if (rect.width <= 2 && rect.height <= 2 && style.overflow === "hidden") return false;
      return true;
    } catch (e) {
      return false;
    }
  }

  function isDisabled(el) {
    if (!el) return true;
    if (el.disabled) return true;
    if ((el.getAttribute("aria-disabled") || "").toLowerCase() === "true") return true;
    var cls = typeof el.className === "string" ? el.className.toLowerCase() : "";
    if (/(^|\s)(disabled|is-disabled|ant-btn-disabled)(\s|$)/.test(cls)) return true;
    return false;
  }

  var MODAL_SELECTOR = [
    "[role='dialog']",
    "[role='alertdialog']",
    "[aria-modal='true']",
    "dialog[open]",
    ".modal.show",
    ".modal.open",
    ".modal[style*='display: block']",
    ".ant-modal-wrap:not([style*='display: none']) .ant-modal",
    ".MuiDialog-root [role='dialog']",
    ".mat-dialog-container",
    ".cdk-overlay-pane [role='dialog']"
  ].join(",");

  function findVisibleModal(doc) {
    try {
      var list = (doc || document).querySelectorAll(MODAL_SELECTOR);
      for (var i = list.length - 1; i >= 0; i--) {
        if (isVisible(list[i])) return list[i];
      }
    } catch (e) {}
    return null;
  }

  function findModalContainer(el) {
    var cur = el;
    for (var d = 0; cur && d < 25; d++) {
      try {
        if (cur.nodeType === 1 && cur.matches && cur.matches(MODAL_SELECTOR) && isVisible(cur)) {
          return cur;
        }
      } catch (e) {}
      cur = getParentAcrossShadow(cur);
    }
    return null;
  }

  function isModalCloseButton(el, label) {
    if (!el) return false;
    var lbl = (label || "").trim().toLowerCase();
    var aria = (el.getAttribute("aria-label") || "").trim().toLowerCase();
    var title = (el.getAttribute("title") || "").trim().toLowerCase();
    var cls = typeof el.className === "string" ? el.className.toLowerCase() : "";
    if (/^(close|cancel|dismiss|đóng|hủy|huỷ|x|×|✕|✖)$/.test(lbl)) return true;
    if (/^(close|cancel|dismiss|đóng|hủy|huỷ)$/.test(aria)) return true;
    if (/^(close|cancel|dismiss|đóng|hủy|huỷ)$/.test(title)) return true;
    if (/(^|\s)(btn-close|modal-close|ant-modal-close|close-modal)(\s|$)/.test(cls)) return true;
    return false;
  }

  var ATOMIC_INTERACTIVE_SEL = [
    "a[href]",
    "button",
    "[role='button']",
    "[role='tab']",
    "[role='menuitem']",
    "[role='menuitemcheckbox']",
    "[role='menuitemradio']",
    "[role='link']",
    "[role='switch']",
    "[role='combobox']",
    "[role='searchbox']",
    "input[type='submit']",
    "input[type='button']",
    "input[type='search']",
    "select",
    "summary",
    "[onclick]",
    "[tabindex='0']"
  ].join(",");

  function hasFrameworkClickHandler(el) {
    if (!el || el.nodeType !== 1) return false;
    try {
      if (
        el.hasAttribute("@click") ||
        el.hasAttribute("v-on:click") ||
        el.hasAttribute("(click)") ||
        el.hasAttribute("ng-click") ||
        el.hasAttribute("data-action") ||
        el.hasAttribute("data-bs-toggle") ||
        el.hasAttribute("data-toggle") ||
        el.hasAttribute("hx-get") ||
        el.hasAttribute("hx-post")
      ) {
        return true;
      }
      if (el._vei && (el._vei.onClick || el._vei.onChange)) return true;
      var keys = Object.keys(el);
      for (var i = 0; i < keys.length; i++) {
        if (keys[i].indexOf("__reactProps$") === 0) {
          var rp = el[keys[i]];
          if (rp && (typeof rp.onClick === "function" || typeof rp.onSubmit === "function")) {
            return true;
          }
        }
      }
    } catch (e) {}
    return false;
  }

  function isInteractive(el) {
    if (!el || el.nodeType !== 1) return false;
    var tag = (el.tagName || "").toUpperCase();
    if (tag === "BUTTON" || tag === "SELECT" || tag === "SUMMARY") return true;
    if (tag === "A" && el.hasAttribute("href")) return true;
    if (tag === "INPUT") {
      var tp = (el.type || "text").toLowerCase();
      if (tp === "submit" || tp === "button" || tp === "search" || tp === "image") return true;
      return false;
    }
    var role = (el.getAttribute("role") || "").toLowerCase();
    if (
      role === "button" ||
      role === "tab" ||
      role === "menuitem" ||
      role === "menuitemcheckbox" ||
      role === "menuitemradio" ||
      role === "link" ||
      role === "switch" ||
      role === "combobox" ||
      role === "searchbox"
    ) {
      return true;
    }
    if (
      el.hasAttribute("onclick") ||
      el.getAttribute("tabindex") === "0" ||
      el.hasAttribute("aria-haspopup") ||
      el.hasAttribute("aria-expanded") ||
      hasFrameworkClickHandler(el)
    ) {
      // Avoid generic large container wrappers that already contain atomic buttons/links
      if (isCompositeWrapper(el)) return false;
      return true;
    }
    return false;
  }

  function isCompositeWrapper(node) {
    if (!node || !node.querySelector) return false;
    var tag = (node.tagName || "").toUpperCase();
    var role = (node.getAttribute("role") || "").toLowerCase();
    if (
      tag === "BUTTON" ||
      tag === "A" ||
      tag === "SELECT" ||
      tag === "INPUT" ||
      tag === "SUMMARY" ||
      role === "button" ||
      role === "tab" ||
      role === "menuitem" ||
      role === "link"
    ) {
      return false;
    }
    try {
      var child = node.querySelector(ATOMIC_INTERACTIVE_SEL);
      if (child && child !== node && isVisible(child)) return true;
    } catch (e) {}
    return false;
  }

  function extractDirectVisibleText(el) {
    if (!el) return "";
    var chunks = [];
    var SKIP = { SCRIPT: 1, STYLE: 1, NOSCRIPT: 1, SVG: 1, UL: 1, OL: 1, MENU: 1, SELECT: 1 };
    function walk(node, depth) {
      if (!node || depth > 5 || chunks.join(" ").length > 72) return;
      if (node.nodeType === 3) {
        var t = (node.nodeValue || "").replace(/\s+/g, " ").trim();
        if (t) chunks.push(t);
        return;
      }
      if (node.nodeType !== 1) return;
      if (node !== el) {
        var nt = (node.tagName || "").toUpperCase();
        if (SKIP[nt]) return;
        if (node.getAttribute && node.getAttribute("aria-hidden") === "true") return;
        var cls = typeof node.className === "string" ? node.className.toLowerCase() : "";
        if (cls.indexOf("dropdown-menu") >= 0 || cls.indexOf("submenu") >= 0) return;
        if (!isVisible(node)) return;
      }
      var kids = node.childNodes;
      for (var i = 0; i < kids.length; i++) {
        walk(kids[i], depth + 1);
      }
    }
    walk(el, 0);
    return sanitizeLabel(chunks.join(" "), 52);
  }

  function inferIconLabel(el, tag, rawHref) {
    var clueParts = [
      el.getAttribute("data-testid") || "",
      el.getAttribute("data-icon") || "",
      typeof el.className === "string" ? el.className : "",
      el.getAttribute("name") || "",
      isVolatileId(el.id) ? "" : el.id || ""
    ];
    try {
      var iconNode = el.querySelector && el.querySelector("svg, i, span[class*='icon'], use, img");
      if (iconNode) {
        clueParts.push(iconNode.getAttribute("alt") || "");
        clueParts.push(iconNode.getAttribute("data-icon") || "");
        clueParts.push(iconNode.getAttribute("aria-label") || "");
        clueParts.push(iconNode.getAttribute("href") || iconNode.getAttribute("xlink:href") || "");
        if (typeof iconNode.className === "string") clueParts.push(iconNode.className);
        else if (iconNode.className && iconNode.className.baseVal) clueParts.push(iconNode.className.baseVal);
      }
    } catch (e) {}
    var clue = clueParts.join(" ").toLowerCase();
    var ICON_MAP = [
      [/search|magnif|find/, "Tìm kiếm (icon)"],
      [/close|dismiss|cancel|times/, "Đóng (icon)"],
      [/menu|hamburger|bars/, "Menu (icon)"],
      [/user|profile|account|avatar/, "Tài khoản (icon)"],
      [/cart|bag|basket/, "Giỏ hàng (icon)"],
      [/prev|arrow[-_]?left|chevron[-_]?left/, "Trang trước (icon)"],
      [/next|arrow[-_]?right|chevron[-_]?right/, "Trang tiếp (icon)"],
      [/bell|notif/, "Thông báo (icon)"],
      [/filter/, "Bộ lọc (icon)"],
      [/edit|pencil|pen/, "Sửa (icon)"],
      [/trash|delete|remove|bin/, "Xóa (icon)"],
      [/plus|add|create/, "Thêm mới (icon)"],
      [/download|export/, "Tải xuống (icon)"],
      [/upload|import/, "Tải lên (icon)"],
      [/eye|view|detail|info/, "Xem chi tiết (icon)"],
      [/cog|gear|setting/, "Cài đặt (icon)"],
      [/refresh|reload|sync/, "Làm mới (icon)"],
      [/logout|sign[-_]?out/, "Đăng xuất (icon)"]
    ];
    for (var i = 0; i < ICON_MAP.length; i++) {
      if (ICON_MAP[i][0].test(clue)) {
        return { label: ICON_MAP[i][1], is_icon_only: true };
      }
    }
    if (rawHref && !rawHref.startsWith("#") && !rawHref.startsWith("javascript:")) {
      try {
        var u = new URL(rawHref, location.href);
        var segs = (u.pathname || "").split("/").filter(Boolean);
        if (segs.length > 0) return { label: sanitizeLabel(segs[segs.length - 1], 36), is_icon_only: true };
      } catch (e) {}
    }
    return { label: "", is_icon_only: true };
  }

  function resolveElementKind(el) {
    var tag = (el.tagName || "").toUpperCase();
    var role = (el.getAttribute("role") || "").toLowerCase();
    var tp = (el.type || "").toLowerCase();
    if (role === "tab") return "tab";
    if (role === "menuitem" || role === "menuitemcheckbox" || role === "menuitemradio") return "menu-item";
    if (role === "switch") return "toggle";
    if (role === "searchbox" || (tag === "INPUT" && tp === "search")) return "search";
    if (tag === "SELECT" || role === "combobox") return "select";
    if (tag === "A" || role === "link") return "link";
    if (tag === "SUMMARY") return "accordion";
    if (tag === "INPUT" && tp === "submit") return "button";
    return "button";
  }

  function resolveElementLabel(el, kind) {
    var aria = sanitizeLabel(el.getAttribute("aria-label") || "", 52);
    var title = sanitizeLabel(el.getAttribute("title") || "", 52);
    var text = extractDirectVisibleText(el);
    var valueAttr = "";
    var tag = (el.tagName || "").toUpperCase();
    if (tag === "INPUT") {
      valueAttr = sanitizeLabel(el.value || el.placeholder || "", 52);
    } else if (tag === "SELECT") {
      var lbl = findInputLabelText(el);
      valueAttr = sanitizeLabel(lbl || el.name || el.getAttribute("aria-label") || "", 52);
    }
    // Prefer visible text first so Excel matches what the human sees on screen
    if (text && !/^[•·.\-_|]+$/.test(text)) {
      return { label: text, is_icon_only: false };
    }
    if (valueAttr) return { label: valueAttr, is_icon_only: false };
    if (aria) return { label: aria, is_icon_only: false };
    if (title) return { label: title, is_icon_only: false };

    // Icon-only button: try heuristic icon dictionary and mark is_icon_only=true
    return inferIconLabel(el, kind, el.getAttribute("href") || "");
  }

  function findHeadingAbove(container, el, elRect, ownLower) {
    if (!container) return "";
    try {
      var aria = sanitizeLabel(
        container.getAttribute && (container.getAttribute("aria-label") || container.getAttribute("data-title")),
        40
      );
      if (aria && aria.toLowerCase() !== ownLower) return aria;
      var labelledBy = container.getAttribute && container.getAttribute("aria-labelledby");
      if (labelledBy) {
        var lblEl = document.getElementById(labelledBy);
        if (lblEl) {
          var lt = sanitizeLabel(extractDirectVisibleText(lblEl), 40);
          if (lt && lt.toLowerCase() !== ownLower) return lt;
        }
      }
      if (container.querySelectorAll) {
        var headings = container.querySelectorAll(
          "h1, h2, h3, h4, legend, .modal-title, .card-title, .card-header, .panel-title, .section-title, [role='heading']"
        );
        for (var i = 0; i < headings.length && i < 6; i++) {
          var hd = headings[i];
          if (!hd || hd === el || containsAcrossShadow(hd, el) || !isVisible(hd)) continue;
          if (elRect) {
            var hr = hd.getBoundingClientRect();
            if (hr.top > elRect.bottom + 8) continue;
          }
          var txt = sanitizeLabel(extractDirectVisibleText(hd), 40);
          if (txt && txt.length >= 2 && txt.toLowerCase() !== ownLower) return txt;
        }
      }
    } catch (e) {}
    return "";
  }

  function extractPageTitleLabel() {
    // 1. Active nav / sidebar / tab item
    try {
      var activeNav = document.querySelector(
        "nav [aria-current='page'], aside .active, .sidebar .active, .nav-link.active, .ant-menu-item-selected"
      );
      if (activeNav && isVisible(activeNav)) {
        var navTxt = sanitizeLabel(extractDirectVisibleText(activeNav), 40);
        if (navTxt && navTxt.length >= 2) return navTxt;
      }
    } catch (e) {}

    // 2. Visible page H1 / page-title inside main
    try {
      var h1 = document.querySelector("main h1, [role='main'] h1, .page-title, h1");
      if (h1 && isVisible(h1)) {
        var h1Txt = sanitizeLabel(extractDirectVisibleText(h1), 40);
        if (h1Txt && h1Txt.length >= 2) return h1Txt;
      }
    } catch (e) {}

    // 3. Document title (strip common app suffixes like " | AppName")
    if (document.title) {
      var rawTitle = document.title.split(/\s[|\-–—]\s/)[0];
      var cleanTitle = sanitizeLabel(rawTitle, 40);
      if (cleanTitle && cleanTitle.length >= 2) return cleanTitle;
    }
    return "";
  }

  function extractTableRowContext(el) {
    var tr = closestAcrossShadow(el, "tr, [role='row']");
    if (!tr) return { is_row_action: false, table_key: "", row_index: -1, row_context: "" };
    // Ignore table header rows
    if (closestAcrossShadow(el, "thead") || tr.querySelector("th") && !tr.querySelector("td")) {
      return { is_row_action: false, table_key: "", row_index: -1, row_context: "" };
    }
    var tbody = closestAcrossShadow(tr, "tbody, table, [role='rowgroup'], [role='grid']");
    var rowIndex = 0;
    if (tbody) {
      var rows = tbody.querySelectorAll("tr, [role='row']");
      var dataIdx = 0;
      for (var i = 0; i < rows.length; i++) {
        if (rows[i].querySelector("th") && !rows[i].querySelector("td")) continue;
        if (rows[i] === tr) {
          rowIndex = dataIdx;
          break;
        }
        dataIdx++;
      }
    }
    var table = closestAcrossShadow(tr, "table, [role='grid'], [role='table']");
    var tableKey = "";
    if (table) {
      var tId = !isVolatileId(table.id) ? table.id : table.getAttribute("data-testid") || table.getAttribute("aria-label") || "";
      tableKey = tId || ("table_" + Math.round(table.getBoundingClientRect().top / 50));
    }
    // Extract concise row identifier from first non-empty text cell
    var firstCellText = "";
    var cells = tr.querySelectorAll("td, [role='cell']");
    for (var c = 0; c < cells.length && c < 3; c++) {
      if (containsAcrossShadow(cells[c], el)) continue;
      var ct = sanitizeLabel(extractDirectVisibleText(cells[c]), 24);
      if (ct && !/^\d+$/.test(ct)) {
        firstCellText = ct;
        break;
      }
    }
    var rowLabel = firstCellText ? ('dòng ' + (rowIndex + 1) + ' (' + firstCellText + ')') : ('dòng ' + (rowIndex + 1));
    return {
      is_row_action: true,
      table_key: tableKey,
      row_index: rowIndex,
      row_context: rowLabel
    };
  }

  function extractUiRegionSegments(el, ownLabel) {
    var segs = [];
    var ownLower = (ownLabel || "").trim().toLowerCase();
    var seen = {};
    function pushSeg(prefix, title) {
      var clean = sanitizeLabel(title, 36);
      if (!clean) return;
      var low = clean.toLowerCase();
      if (low === ownLower || seen[low]) return;
      seen[low] = true;
      segs.push(prefix + ' "' + clean + '"');
    }
    try {
      var elRect = el.getBoundingClientRect ? el.getBoundingClientRect() : null;
      var modal = findModalContainer(el);
      if (modal) {
        var mTitle = findHeadingAbove(modal, el, elRect, ownLower) || "hộp thoại";
        pushSeg("popup", mTitle);
      }

      var tabPane = closestAcrossShadow(el, "[role='tabpanel'], .tab-pane");
      if (tabPane) {
        var tabTitle = findHeadingAbove(tabPane, el, elRect, ownLower);
        if (tabTitle) pushSeg("tab", tabTitle);
      }

      var submenu = closestAcrossShadow(el, ".dropdown-menu, .sub-menu, .submenu, [role='menu']");
      if (submenu) {
        var parentMenu = closestAcrossShadow(submenu, ".dropdown, li, .menu-item");
        if (parentMenu) {
          var trig = parentMenu.querySelector("a, button, [role='button']");
          if (trig && trig !== el) {
            pushSeg("menu", extractDirectVisibleText(trig));
          }
        }
      }

      var formEl = closestAcrossShadow(el, "form");
      if (formEl) {
        var fTitle = findHeadingAbove(formEl, el, elRect, ownLower);
        if (fTitle) pushSeg("form", fTitle);
      }

      if (segs.length === 0) {
        var section = closestAcrossShadow(el, "section, article, .card, .panel, aside, nav[aria-label]");
        if (section) {
          var sTitle = findHeadingAbove(section, el, elRect, ownLower);
          if (sTitle) pushSeg("section", sTitle);
        }
      }
    } catch (e) {}
    return segs;
  }

  function findInputLabelText(inputEl) {
    if (!inputEl) return "";
    try {
      if (inputEl.id) {
        var lbl = document.querySelector('label[for="' + CSS.escape(inputEl.id) + '"]');
        if (lbl) return sanitizeLabel(extractDirectVisibleText(lbl), 40);
      }
      var wrapLabel = closestAcrossShadow(inputEl, "label");
      if (wrapLabel) return sanitizeLabel(extractDirectVisibleText(wrapLabel), 40);
      var aria = inputEl.getAttribute("aria-label") || inputEl.getAttribute("placeholder") || "";
      if (aria) return sanitizeLabel(aria, 40);
      var prev = inputEl.previousElementSibling;
      if (prev && (prev.tagName === "LABEL" || prev.tagName === "SPAN")) {
        return sanitizeLabel(extractDirectVisibleText(prev), 40);
      }
    } catch (e) {}
    return sanitizeLabel(inputEl.name || inputEl.id || "", 40);
  }

  function buildCssPath(el) {
    var parts = [];
    var cur = el;
    for (var depth = 0; cur && cur.nodeType === 1 && depth < 8; depth++) {
      var tag = (cur.tagName || "div").toLowerCase();
      if (tag === "body" || tag === "html") break;
      var testId = cur.getAttribute && cur.getAttribute("data-testid");
      if (testId) {
        parts.unshift(tag + '[data-testid="' + testId.replace(/"/g, '\\"') + '"]');
        break;
      }
      if (!isVolatileId(cur.id)) {
        parts.unshift("#" + CSS.escape(cur.id));
        break;
      }
      var parent = cur.parentElement;
      if (parent) {
        var sameTagSiblings = [];
        for (var i = 0; i < parent.children.length; i++) {
          if (parent.children[i].tagName === cur.tagName) sameTagSiblings.push(parent.children[i]);
        }
        var idx = sameTagSiblings.indexOf(cur);
        if (sameTagSiblings.length > 1 && idx >= 0) {
          parts.unshift(tag + ":nth-of-type(" + (idx + 1) + ")");
        } else {
          parts.unshift(tag);
        }
      } else {
        parts.unshift(tag);
      }
      if (cur.parentNode && cur.parentNode.nodeType === 11) break;
      cur = cur.parentElement;
    }
    return parts.join(" > ");
  }

  function buildShadowChain(el) {
    var chain = [];
    var cur = el;
    var safety = 0;
    while (cur && safety < 8) {
      safety++;
      chain.unshift(buildCssPath(cur));
      var root = cur.getRootNode ? cur.getRootNode() : document;
      if (root && root.nodeType === 11 && root.host) {
        cur = root.host;
      } else {
        break;
      }
    }
    return chain;
  }

  function buildCompactDomPath(el) {
    var parts = [];
    var cur = el;
    for (var d = 0; cur && cur.nodeType === 1 && d < 5; d++) {
      var tag = (cur.tagName || "").toLowerCase();
      if (tag === "body" || tag === "html") break;
      var role = cur.getAttribute("role") || "";
      var testId = cur.getAttribute("data-testid") || "";
      var seg = tag;
      if (testId) seg += "[dt=" + sanitizeLabel(testId, 24) + "]";
      else if (!isVolatileId(cur.id)) seg += "#" + sanitizeLabel(cur.id, 24);
      else if (role) seg += "[r=" + role + "]";
      parts.unshift(seg);
      cur = getParentAcrossShadow(cur);
    }
    return parts.join("/");
  }

  function extractFormFieldsForTrigger(el) {
    var form = closestAcrossShadow(el, "form");
    if (!form) return [];
    var tp = (el.type || "").toLowerCase();
    var tag = (el.tagName || "").toUpperCase();
    var lbl = (extractDirectVisibleText(el) || el.value || "").toLowerCase();
    var isSubmitLike =
      tp === "submit" ||
      (tag === "BUTTON" && tp !== "button" && tp !== "reset") ||
      /(submit|save|create|add|send|update|confirm|apply|login|register|search|lưu|tạo|gửi|xác nhận|cập nhật|thêm|đăng ký|tìm)/i.test(
        lbl
      );
    if (!isSubmitLike) return [];

    var fields = [];
    var nodes = form.querySelectorAll("input, select, textarea");
    for (var i = 0; i < nodes.length; i++) {
      var f = nodes[i];
      if (!isVisible(f) || isDisabled(f)) continue;
      var ftag = (f.tagName || "").toLowerCase();
      var ftype = (f.type || (ftag === "select" ? "select" : "text")).toLowerCase();
      if (ftype === "hidden" || ftype === "submit" || ftype === "button" || ftype === "reset") continue;
      var options = [];
      if (ftag === "select") {
        for (var o = 0; o < f.options.length && o < 12; o++) {
          if (!f.options[o].disabled && f.options[o].value !== "") {
            options.push({ value: f.options[o].value, text: sanitizeLabel(f.options[o].text, 32) });
          }
        }
      }
      fields.push({
        selector: buildCssPath(f),
        shadow_selectors: buildShadowChain(f),
        tag: ftag,
        type: ftype,
        name: f.name || f.id || ("field_" + i),
        label: findInputLabelText(f),
        placeholder: f.placeholder || "",
        required: !!f.required || f.getAttribute("aria-required") === "true",
        pattern: f.getAttribute("pattern") || "",
        minlength: f.minLength > 0 ? f.minLength : null,
        maxlength: f.maxLength > 0 && f.maxLength < 10000 ? f.maxLength : null,
        min: f.getAttribute("min") || "",
        max: f.getAttribute("max") || "",
        current_value: f.value || "",
        options: options
      });
    }
    return fields;
  }

  function isPaginationElement(el, label) {
    var low = (label || "").toLowerCase().trim();
    var cls = typeof el.className === "string" ? el.className.toLowerCase() : "";
    var inPag = !!closestAcrossShadow(el, ".pagination, [aria-label*='pagination' i], nav[aria-label*='page' i]");
    if (inPag) return true;
    if (/^(next|prev|previous|trang sau|trang trước|tiếp|trước|\d+|»|«|>|<)$/.test(low) && /page|pagin/.test(cls)) {
      return true;
    }
    return false;
  }

  function collectAllElements(root, out) {
    if (!root) return;
    var walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT, null);
    var node = walker.currentNode;
    while (node) {
      if (node.nodeType === 1) {
        out.push(node);
        var sr = getShadowRoot(node);
        if (sr) {
          collectAllElements(sr, out);
        }
      }
      node = walker.nextNode();
    }
  }

  function resolveByShadowChain(shadowSelectors, cssSelector) {
    try {
      if (Array.isArray(shadowSelectors) && shadowSelectors.length > 1) {
        var root = document;
        var el = null;
        for (var i = 0; i < shadowSelectors.length; i++) {
          el = root.querySelector(shadowSelectors[i]);
          if (!el) return null;
          if (i < shadowSelectors.length - 1) {
            root = getShadowRoot(el);
            if (!root) return null;
          }
        }
        return el;
      }
      if (cssSelector) {
        return document.querySelector(cssSelector);
      }
    } catch (e) {}
    return null;
  }

  window.__MYTHCRAWL__ = {
    extractState: function () {
      var activeModal = findVisibleModal(document);
      var pageTitleLabel = extractPageTitleLabel();
      var allNodes = [];
      collectAllElements(activeModal || document.body, allNodes);

      var items = [];
      var seenSigCount = {};

      for (var i = 0; i < allNodes.length; i++) {
        var el = allNodes[i];
        if (!isInteractive(el)) continue;
        if (!isVisible(el) || isDisabled(el)) continue;

        var rect = el.getBoundingClientRect();
        var kind = resolveElementKind(el);
        var labelObj = resolveElementLabel(el, kind);
        var label = labelObj.label;
        var ariaLabel = sanitizeLabel(el.getAttribute("aria-label") || "", 52);
        var titleAttr = sanitizeLabel(el.getAttribute("title") || "", 52);
        var href = el.getAttribute("href") || "";
        var tag = (el.tagName || "").toLowerCase();
        var role = (el.getAttribute("role") || "").toLowerCase();
        var domPath = buildCompactDomPath(el);
        var uiRegions = extractUiRegionSegments(el, label);
        var rowInfo = extractTableRowContext(el);

        var normLabel = label.toLowerCase().replace(/\d+/g, "#").trim();
        var baseSig = [tag, kind, normLabel, ariaLabel.toLowerCase(), domPath].join("|");
        var occ = seenSigCount[baseSig] || 0;
        seenSigCount[baseSig] = occ + 1;
        var sig = occ === 0 ? baseSig : baseSig + "#" + occ;

        var isDropdown =
          el.hasAttribute("aria-haspopup") ||
          el.hasAttribute("aria-expanded") ||
          /dropdown-toggle/.test(typeof el.className === "string" ? el.className : "") ||
          tag === "summary";

        var rowBucket = Math.round(rect.top / ROW_TOLERANCE);
        var xPos = Math.round(rect.left);

        items.push({
          signature: sig,
          dom_path: domPath,
          css_selector: buildCssPath(el),
          shadow_selectors: buildShadowChain(el),
          frame_path: "",
          tag: tag,
          role: role,
          kind: kind,
          label: label,
          is_icon_only: labelObj.is_icon_only,
          aria_label: ariaLabel,
          title: titleAttr,
          href: href,
          input_type: tag === "input" ? (el.type || "text").toLowerCase() : "",
          ui_regions: uiRegions,
          page_title_label: pageTitleLabel,
          row_context: rowInfo.row_context,
          bbox: {
            x: Math.round(rect.left),
            y: Math.round(rect.top),
            width: Math.round(rect.width),
            height: Math.round(rect.height)
          },
          sort_key: [rowBucket, xPos],
          is_dropdown_trigger: isDropdown,
          is_tab: role === "tab",
          is_modal_close: isModalCloseButton(el, label),
          is_in_modal: !!activeModal || !!findModalContainer(el),
          is_table_row_action: rowInfo.is_row_action,
          table_key: rowInfo.table_key,
          row_index: rowInfo.row_index,
          is_pagination: isPaginationElement(el, label),
          form_fields: extractFormFieldsForTrigger(el)
        });
      }

      // Deterministic visual order: (round(y / 12), x), tie-break by signature
      items.sort(function (a, b) {
        if (a.sort_key[0] !== b.sort_key[0]) return a.sort_key[0] - b.sort_key[0];
        if (a.sort_key[1] !== b.sort_key[1]) return a.sort_key[1] - b.sort_key[1];
        return a.signature < b.signature ? -1 : a.signature > b.signature ? 1 : 0;
      });

      return {
        url: location.href,
        route_epoch: window.__MYTHCRAWL_ROUTE_EPOCH__ || 0,
        page_title_label: pageTitleLabel,
        has_modal: !!activeModal,
        elements: items
      };
    },

    highlightElement: function (shadowSelectors, cssSelector, caption) {
      this.clearHighlight();
      var el = resolveByShadowChain(shadowSelectors, cssSelector);
      if (!el) return false;
      try {
        el.scrollIntoView({ block: "center", inline: "center", behavior: "instant" });
        var rect = el.getBoundingClientRect();
        var box = document.createElement("div");
        box.id = "__mythcrawl_spotlight__";
        box.style.position = "fixed";
        box.style.left = Math.max(0, rect.left - 4) + "px";
        box.style.top = Math.max(0, rect.top - 4) + "px";
        box.style.width = rect.width + 8 + "px";
        box.style.height = rect.height + 8 + "px";
        box.style.border = "3px solid #ef4444";
        box.style.borderRadius = "6px";
        box.style.boxShadow = "0 0 0 9999px rgba(0, 0, 0, 0.18)";
        box.style.zIndex = "2147483647";
        box.style.pointerEvents = "none";

        if (caption) {
          var badge = document.createElement("div");
          badge.textContent = caption;
          badge.style.position = "absolute";
          badge.style.top = "-24px";
          badge.style.left = "0";
          badge.style.background = "#ef4444";
          badge.style.color = "#ffffff";
          badge.style.fontSize = "11px";
          badge.style.fontFamily = "monospace";
          badge.style.padding = "2px 6px";
          badge.style.borderRadius = "4px";
          badge.style.whiteSpace = "nowrap";
          box.appendChild(badge);
        }
        document.body.appendChild(box);
        return true;
      } catch (e) {
        return false;
      }
    },

    clearHighlight: function () {
      var old = document.getElementById("__mythcrawl_spotlight__");
      if (old && old.parentNode) old.parentNode.removeChild(old);
    },

    clickByChain: function (shadowSelectors, cssSelector) {
      var el = resolveByShadowChain(shadowSelectors, cssSelector);
      if (!el || !isVisible(el) || isDisabled(el)) return false;
      try {
        el.scrollIntoView({ block: "center", inline: "center", behavior: "instant" });
        el.click();
        return true;
      } catch (e) {
        return false;
      }
    },

    setInputByChain: function (shadowSelectors, cssSelector, value) {
      var el = resolveByShadowChain(shadowSelectors, cssSelector);
      if (!el) return false;
      try {
        var tag = (el.tagName || "").toUpperCase();
        if (tag === "SELECT") {
          el.value = value;
          el.dispatchEvent(new Event("change", { bubbles: true }));
          return true;
        }
        var proto =
          tag === "TEXTAREA"
            ? window.HTMLTextAreaElement.prototype
            : window.HTMLInputElement.prototype;
        var setter = Object.getOwnPropertyDescriptor(proto, "value");
        if (setter && setter.set) {
          setter.set.call(el, value);
        } else {
          el.value = value;
        }
        el.dispatchEvent(new Event("input", { bubbles: true }));
        el.dispatchEvent(new Event("change", { bubbles: true }));
        return true;
      } catch (e) {
        return false;
      }
    },

    getCompactAriaSummary: function () {
      var state = this.extractState();
      return {
        url: state.url,
        page_title: state.page_title_label,
        has_modal: state.has_modal,
        elements: state.elements.slice(0, 40).map(function (el) {
          return {
            kind: el.kind,
            label: el.label,
            regions: el.ui_regions,
            row: el.row_context
          };
        })
      };
    }
  };
})();
