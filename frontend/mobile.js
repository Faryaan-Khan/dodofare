// Copyright (c) 2026 Faryaan Khan
// SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
// Phone-only touches (760px and narrower). On bigger screens this file changes nothing.
// Long lists show their first few rows with a "Show all" button, so the page isn't a mile long.
(function () {
  var phone = window.matchMedia("(max-width: 760px)");
  var opened = new Set();   // lists the visitor expanded stay expanded, even when prices refresh
  var lists = [
    { box: "#fare-body", after: ".table-wrap", limit: 6, noun: "dates" },
    { box: "#return-body", after: ".table-wrap", limit: 6, noun: "round trips" },
    { box: "#combo-body", after: ".table-wrap", limit: 6, noun: "combinations" },
    { box: "#airline-body", after: ".table-wrap", limit: 6, noun: "airlines" },
    { box: "#known-airlines .known-grid", after: null, limit: 4, noun: "airlines" },
  ];

  function rows(el) { return [].filter.call(el.children, function (c) { return !c.querySelector("td.empty"); }).length; }

  function apply(cfg) {
    var el = document.querySelector(cfg.box);
    if (!el) return;
    var anchor = cfg.after ? el.closest(cfg.after) : el;
    var btn = anchor.nextElementSibling && anchor.nextElementSibling.classList.contains("m-more") ? anchor.nextElementSibling : null;
    var n = rows(el);
    var clip = phone.matches && n > cfg.limit && !opened.has(cfg.box);
    el.classList.toggle("m-clip", clip);
    if (!clip) { if (btn) btn.remove(); return; }
    if (!btn) {
      btn = document.createElement("button");
      btn.type = "button"; btn.className = "m-more";
      btn.addEventListener("click", function () {
        opened.add(cfg.box); apply(cfg);
      });
      anchor.after(btn);
    }
    var label = "Show all " + n + " " + cfg.noun;
    if (btn.textContent !== label) btn.textContent = label;
  }

  function applyAll() { lists.forEach(apply); }
  // re-check whenever the app re-renders one of these lists
  var mo = new MutationObserver(applyAll);
  ["fare-body", "return-body", "combo-body", "airline-body", "known-airlines"].forEach(function (id) {
    var el = document.getElementById(id);
    if (el) mo.observe(el, { childList: true });
  });
  (phone.addEventListener ? phone.addEventListener("change", applyAll) : phone.addListener(applyAll));
  applyAll();

  // Compare menus open as bottom sheets on phones: tapping the dimmed backdrop closes them,
  // and so does Escape on a keyboard.
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape" && phone.matches) document.querySelectorAll("details.book[open]").forEach(function (d) { d.open = false; });
  });
})();
