// Copyright (c) 2026 Faryaan Khan
// SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
/* Number inputs: digits only (no "-", "+", "e", ".", pasted junk), min 1, and themed gold
   up/down steppers instead of the browser's default spinner arrows. */
"use strict";
window.enhanceNumberInputs = function (root) {
  (root || document).querySelectorAll('input[type="number"]:not([data-enhanced])').forEach((input) => {
    input.dataset.enhanced = "1";
    if (!input.min || Number(input.min) < 1) input.min = "1";
    input.step = input.step || "1";
    input.inputMode = "numeric";
    const min = () => Number(input.min) || 1;
    const max = () => (input.max ? Number(input.max) : Infinity);
    input.addEventListener("keydown", (e) => {
      if (["e", "E", "+", "-", ".", ","].includes(e.key)) e.preventDefault();
    });
    input.addEventListener("paste", (e) => {
      e.preventDefault();
      const digits = (e.clipboardData || window.clipboardData).getData("text").replace(/\D/g, "").slice(0, 9);
      if (digits) { input.value = String(Math.min(max(), Math.max(min(), Number(digits)))); input.dispatchEvent(new Event("input", { bubbles: true })); }
    });
    input.addEventListener("input", () => {
      const clean = input.value.replace(/\D/g, "");
      if (clean !== input.value) input.value = clean;
    });
    input.addEventListener("blur", () => {
      if (input.value !== "" && Number(input.value) < min()) input.value = String(min());
    });
    // gold steppers
    const wrap = document.createElement("span");
    wrap.className = "num-wrap";
    input.parentNode.insertBefore(wrap, input);
    wrap.appendChild(input);
    const box = document.createElement("span");
    box.className = "steppers";
    box.innerHTML = '<button type="button" tabindex="-1" aria-label="Increase" data-d="1">▲</button>' +
                    '<button type="button" tabindex="-1" aria-label="Decrease" data-d="-1">▼</button>';
    wrap.appendChild(box);
    const bump = (d) => {
      const step = Number(input.step) || 1;
      const cur = input.value === "" ? (d > 0 ? min() - step : min()) : Number(input.value);
      input.value = String(Math.min(max(), Math.max(min(), cur + d * step)));
      input.dispatchEvent(new Event("input", { bubbles: true }));
    };
    let timer;
    box.addEventListener("mousedown", (e) => {
      const b = e.target.closest("button"); if (!b) return;
      e.preventDefault(); bump(Number(b.dataset.d));
      timer = setTimeout(function rep() { bump(Number(b.dataset.d)); timer = setTimeout(rep, 60); }, 400);  // hold to repeat
    });
    ["mouseup", "mouseleave"].forEach((ev) => box.addEventListener(ev, () => clearTimeout(timer)));
    box.addEventListener("click", (e) => { if (e.detail === 0) { const b = e.target.closest("button"); if (b) bump(Number(b.dataset.d)); } });  // keyboard
  });
};
document.addEventListener("DOMContentLoaded", () => window.enhanceNumberInputs());
