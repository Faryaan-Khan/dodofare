// Copyright (c) 2026 Faryaan Khan
// SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
/* "Manage my alerts": works from an emailed magic link (#t=...), no sign-in. */
"use strict";
(function () {
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const toast = (m) => { const t = $("toast"); t.textContent = m; t.classList.add("show"); clearTimeout(toast._t); toast._t = setTimeout(() => t.classList.remove("show"), 3200); };
  const token = new URLSearchParams(location.hash.slice(1)).get("t");
  const COMMON = ["MYR", "USD", "EUR", "GBP", "SGD", "AUD", "JPY", "CNY", "HKD", "INR", "IDR", "THB", "PHP", "VND", "KRW", "AED", "SAR", "QAR", "PKR", "BDT", "CAD", "NZD", "CHF"];
  let MODES = {}, currencies = COMMON;

  async function call(method, path, body) {
    const r = await fetch(path, { method, headers: { "Content-Type": "application/json", "X-Manage-Token": token || "" },
      body: body ? JSON.stringify(body) : undefined });
    if (r.status === 401) { show("expired"); throw new Error("expired"); }
    if (r.status === 204) return null;
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Something went wrong");
    return data;
  }
  function show(id) { ["ask", "list-wrap", "expired"].forEach((x) => { $(x).hidden = x !== id; }); }
  const fmtDay = (iso) => new Date(iso + "T00:00:00").toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short", year: "numeric" });

  function card(w) {
    const cur = w.currency;
    const opts = [...new Set([cur, ...currencies])].map((c) => `<option${c === cur ? " selected" : ""}>${esc(c)}</option>`).join("");
    const modes = Object.entries(MODES).map(([k, label]) =>
      `<label class="check"><input type="checkbox" name="mode" value="${esc(k)}"${w.modes.includes(k) ? " checked" : ""}> <span>${esc(label)}</span></label>`).join("");
    const tg = w.has_telegram ? `<span class="chip good">Telegram connected</span>`
      : w.telegram_link ? `<details class="tg"><summary>Connect Telegram</summary>
          <div class="tg-box"><img src="/api/qr?data=${encodeURIComponent(w.telegram_link)}" alt="QR code to connect Telegram" width="150" height="150">
          <p class="muted small">Scan with your phone's camera, then press <b>Start</b> in Telegram.<br>
          On this device? <a href="${esc(w.telegram_link)}" target="_blank" rel="noopener">Open Telegram ↗</a></p></div></details>` : "";
    return `<article class="manage-card${w.paused ? " is-paused" : ""}" data-id="${esc(w.id)}">
      <header><div><b>${esc(w.origin_name || w.route.slice(0, 3))} → ${esc(w.dest_name || w.route.slice(4))}</b>
        <small class="muted">${esc(w.route)} · ${esc(fmtDay(w.depart))}</small></div>
        <span class="chip ${w.paused ? "" : "gold"}">${w.paused ? "Paused" : "Active"}</span></header>
      <div class="mc-stats">
        <div><small>Price now</small><b>${esc(w.price_now_display || "–")}</b></div>
        <div><small>Lowest seen</small><b>${esc(w.lowest_seen_display || "–")}</b></div>
        <div><small>Alerts sent</small><b>${esc(w.alerts_sent)}</b></div>
      </div>
      <div class="mc-edit">
        <label class="field"><span>Target price</span>
          <span class="target-row"><select name="currency" aria-label="Currency">${opts}</select>
          <input name="target" type="number" min="1" step="1" value="${w.target != null ? Math.round(w.target) : ""}" placeholder="none"></span></label>
        <fieldset class="modes"><legend>Tell me when…</legend>${modes}</fieldset>
      </div>
      <footer>
        <button class="btn gold sm" data-act="save" type="button">Save changes</button>
        <button class="btn ghost sm" data-act="pause" type="button">${w.paused ? "Resume" : "Pause"}</button>
        <button class="btn ghost sm danger" data-act="delete" type="button">Delete</button>
        ${tg}
      </footer></article>`;
  }

  async function load() {
    const data = await call("GET", "/api/manage");
    MODES = data.modes;
    $("who").textContent = `Alerts for ${data.email}. This page is private to you; don't share the link.`;
    $("tg-status").hidden = !data.telegram;
    $("tg-status").innerHTML = data.telegram_connected
      ? `<span class="chip good">Telegram connected</span> <span class="muted small">All alerts for this email, including new ones, also go to your Telegram.</span>
         <button class="btn ghost sm" type="button" id="tg-unlink">Disconnect Telegram</button>`
      : `<span class="chip">Telegram not connected</span> <span class="muted small">Use "Connect Telegram" on any alert below once; after that, every alert for this email goes there too.</span>`;
    $("list").innerHTML = data.watches.length ? data.watches.map(card).join("")
      : `<div class="how-card"><p>You have no active alerts. <a href="/">Search a flight</a> and press "Watch this trip".</p></div>`;
    window.enhanceNumberInputs && window.enhanceNumberInputs($("list"));
    show("list-wrap");
  }

  $("tg-status").addEventListener("click", async (e) => {
    const btn = e.target.closest("#tg-unlink"); if (!btn) return;
    if (!btn.dataset.armed) {
      btn.dataset.armed = "1"; btn.textContent = "Tap again to disconnect";
      setTimeout(() => { delete btn.dataset.armed; btn.textContent = "Disconnect Telegram"; }, 3000);
      return;
    }
    try { await call("DELETE", "/api/manage/telegram"); toast("Telegram disconnected"); load(); }
    catch (err) { if (err.message !== "expired") toast(err.message); }
  });

  $("list").addEventListener("click", async (e) => {
    const btn = e.target.closest("button[data-act]"); if (!btn) return;
    const el = btn.closest(".manage-card"), id = el.dataset.id;
    try {
      if (btn.dataset.act === "delete") {
        if (!confirmDelete(btn)) return;
        await call("DELETE", `/api/manage/watches/${id}`); toast("Alert deleted"); return load();
      }
      if (btn.dataset.act === "pause") {
        await call("PATCH", `/api/manage/watches/${id}`, { paused: !el.classList.contains("is-paused") });
        toast(el.classList.contains("is-paused") ? "Alert resumed" : "Alert paused"); return load();
      }
      const target = el.querySelector("[name=target]").value;
      const body = { currency: el.querySelector("[name=currency]").value,
        modes: [...el.querySelectorAll("[name=mode]:checked")].map((x) => x.value) };
      if (target) body.target = Number(target); else body.clear_target = true;
      await call("PATCH", `/api/manage/watches/${id}`, body); toast("Saved"); load();
    } catch (err) { if (err.message !== "expired") toast(err.message); }
  });
  // two-step delete without a blocking confirm() dialog
  function confirmDelete(btn) {
    if (btn.dataset.armed) return true;
    btn.dataset.armed = "1"; btn.textContent = "Tap again to delete";
    setTimeout(() => { delete btn.dataset.armed; btn.textContent = "Delete"; }, 3000);
    return false;
  }

  $("ask-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const r = await fetch("/api/manage/request", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email: $("ask-email").value.trim() }) });
    const data = await r.json().catch(() => ({}));
    $("ask-msg").textContent = r.ok ? data.message : (r.status === 429 ? "Too many requests. Try again in a minute." : "Please check the email address.");
  });

  fetch("/api/rates").then((r) => r.json()).then((d) => { currencies = [...new Set([...COMMON, ...Object.keys(d.rates || {}).sort()])]; })
    .catch(() => {}).finally(() => { if (token) load().catch(() => {}); else show("ask"); });
})();
