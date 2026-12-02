// HIGH 5 – site-wide JavaScript (owner: Cross). Loaded on every page.
// IMPORTANT: JavaScript checks are for convenience. All real validation
// (seat availability, prices, permissions) happens on the server.
(() => {
  "use strict";

  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  window.H5 = { reduceMotion, $, $$ };

  /* ---------- nav: solid background after scrolling ---------- */
  const nav = $("#h5Nav");
  if (nav) {
    const update = () => nav.classList.toggle("is-scrolled", window.scrollY > 20);
    window.addEventListener("scroll", update, { passive: true });
    update();
  }

  /* ---------- nav pill: glider follows the hovered link ---------- */
  const pill = $(".h5-pill-nav");
  if (pill) {
    const glider = $(".h5-pill-glider", pill);
    const moveTo = (link) => {
      if (!link) { glider.style.opacity = 0; return; }
      glider.style.width = `${link.offsetWidth}px`;
      glider.style.transform = `translateX(${link.offsetLeft}px)`;
      glider.style.opacity = 1;
    };
    const active = () => $("a.is-active", pill);
    $$("a", pill).forEach((l) => {
      l.addEventListener("mouseenter", () => moveTo(l));
      l.addEventListener("focus", () => moveTo(l));
    });
    pill.addEventListener("mouseleave", () => moveTo(active()));
    window.addEventListener("resize", () => moveTo(active()));
    window.addEventListener("load", () => moveTo(active()));
    window.addEventListener("h5:navchange", () => moveTo(active()));  // a page changed which link is active
    moveTo(active());
  }

  /* ---------- mobile menu ---------- */
  const burger = $(".h5-burger");
  const mobileMenu = $("#h5MobileMenu");
  const closeMobileMenu = () => {
    if (!burger) return;
    burger.setAttribute("aria-expanded", "false");
    mobileMenu.hidden = true;
  };
  burger?.addEventListener("click", () => {
    const open = burger.getAttribute("aria-expanded") === "true";
    burger.setAttribute("aria-expanded", String(!open));
    mobileMenu.hidden = open;
  });

  /* ---------- smooth scroll for links to a section on this page ---------- */
  document.addEventListener("click", (e) => {
    const a = e.target.closest("a[href*='#']");
    if (!a || a.pathname !== location.pathname || !a.hash) return;
    const target = document.getElementById(a.hash.slice(1));
    if (!target) return;
    e.preventDefault();
    closeMobileMenu();
    const changed = location.hash !== a.hash;
    history.replaceState(null, "", a.hash);
    // replaceState does not fire "hashchange"; send it so pages that react to the
    // hash (e.g. My Bookings: History opens the "Past & cancelled" tab) still do.
    if (changed) window.dispatchEvent(new HashChangeEvent("hashchange"));
    const top = target.getBoundingClientRect().top + window.scrollY - 80;
    window.scrollTo({ top, behavior: reduceMotion ? "auto" : "smooth" });
  });

  /* ---------- auto-close success messages ---------- */
  $$(".alert-success.alert-dismissible").forEach((el) => {
    setTimeout(() => window.bootstrap?.Alert.getOrCreateInstance(el).close(), 5000);
  });

  /* ---------- Save buttons appear only once the form is complete ----------
     Forms marked data-save-when-changed (Profile, Change password). The button
     stays hidden (and disabled, so Enter can't submit) until every field is
     filled in (a phone box needs a full 10-digit mobile number) and something
     has changed. The server still validates everything. */
  const fieldValue = (f) => (f.type === "checkbox" ? f.checked : f.value);
  const fieldFilled = (f) => {
    if (f.type === "checkbox") return true;
    if (f.matches("[data-phone]")) return /^[789][01]\d{8}$/.test(f.value.replace(/\D/g, "").replace(/^(234)?0?/, ""));
    return f.value.trim() !== "";
  };
  $$("form[data-save-when-changed]").forEach((form) => {
    const fields = $$("input:not([type=hidden]), select, textarea", form);
    const button = $("[type=submit]", form);
    if (!button) return;
    button.classList.add("h5-save-btn");
    const start = fields.map(fieldValue);
    const check = () => {
      const changed = fields.some((f, i) => fieldValue(f) !== start[i]);
      const ready = changed && fields.every(fieldFilled);
      button.hidden = !ready;
      button.disabled = !ready;
    };
    form.addEventListener("input", check);
    form.addEventListener("change", check);
    check();
  });

  /* ---------- password fields: show / hide button ---------- */
  const eye = '<svg viewBox="0 0 24 24"><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/></svg>';
  const eyeOff = '<svg viewBox="0 0 24 24"><path d="M3 3l18 18M10.6 5.1A10 10 0 0112 5c6.4 0 10 7 10 7a17 17 0 01-3.2 4.1M6.6 6.6A17 17 0 002 12s3.6 7 10 7a9.8 9.8 0 005.4-1.6"/><path d="M9.9 9.9a3 3 0 004.2 4.2"/></svg>';
  $$("input[type='password'].form-control").forEach((input) => {
    const wrap = document.createElement("div");
    wrap.className = "h5-pw";
    input.parentNode.insertBefore(wrap, input);
    wrap.appendChild(input);
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "h5-pw-toggle";
    btn.setAttribute("aria-label", "Show password");
    btn.innerHTML = eye;
    btn.addEventListener("click", () => {
      const show = input.type === "password";
      input.type = show ? "text" : "password";
      btn.innerHTML = show ? eyeOff : eye;
      btn.setAttribute("aria-label", show ? "Hide password" : "Show password");
    });
    wrap.appendChild(btn);
  });

  /* ---------- trip search bar (partials/search_bar.html) ---------- */
  const form = $("#h5Search");
  const flashField = (input) => {
    const field = input.closest(".h5-field");
    field.classList.remove("is-filled");
    void field.offsetWidth; // restart the CSS animation
    field.classList.add("is-filled");
  };
  window.H5.flashField = flashField;
  if (form) {
    const origin = $("#s-origin");
    const dest = $("#s-dest");
    const date = $("#s-date");
    const pax = $("#s-pax");
    const today = new Date();
    const iso = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, "0")}-${String(today.getDate()).padStart(2, "0")}`;
    date.min = iso;
    if (!date.value) date.value = iso;

    // homepage only: friendly date label under the field ("Today · Thu, 19 Nov")
    const dateHint = $("#s-date-hint");
    if (dateHint) {
      const describeDate = () => {
        if (!date.value) { dateHint.textContent = "Pick a day"; return; }
        const d = new Date(`${date.value}T00:00`);
        const diff = Math.round((d - new Date(`${iso}T00:00`)) / 86400000);
        const label = d.toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" });
        dateHint.textContent = diff === 0 ? `Today · ${label}` : diff === 1 ? `Tomorrow · ${label}` : label;
      };
      date.addEventListener("change", describeDate);
      describeDate();
    }

    // City dropdowns: "To" only offers places with a route from "From".
    const pairsEl = document.getElementById("h5-route-pairs");
    const pairs = pairsEl ? JSON.parse(pairsEl.textContent) : null;
    const lower = (v) => (v || "").trim().toLowerCase();
    const limitDestinations = () => {
      if (!pairs || dest.tagName !== "SELECT") return;
      const key = Object.keys(pairs).find((o) => lower(o) === lower(origin.value));
      const ok = key ? pairs[key].map(lower) : null;
      [...dest.options].forEach((opt) => {
        if (!opt.value) return;
        const off = ok !== null && !ok.includes(lower(opt.value));
        opt.hidden = off;
        opt.disabled = off;
      });
      if (dest.selectedOptions[0] && dest.selectedOptions[0].disabled) dest.value = "";
    };
    // a swapped city may be missing from the other list (e.g. no route back): add it
    const ensureOption = (select, value) => {
      if (select.tagName !== "SELECT" || !value) return;
      if (![...select.options].some((o) => lower(o.value) === lower(value))) select.add(new Option(value, value));
    };
    origin.addEventListener("change", () => { limitDestinations(); dest.setCustomValidity(""); });
    limitDestinations();

    let turns = 0;
    $(".h5-swap", form).addEventListener("click", (e) => {
      turns += 1;
      e.currentTarget.style.setProperty("--r", `${turns * 180}deg`);
      const [from, to] = [origin.value, dest.value];
      ensureOption(origin, to);
      ensureOption(dest, from);
      origin.value = to;
      limitDestinations();
      if (from && [...dest.options].some((o) => o.value === from && o.disabled)) {
        dest.value = "";
        dest.setCustomValidity(`No buses from ${to} to ${from}. Pick another destination.`);
        dest.reportValidity();
      } else {
        dest.value = from;
      }
      [origin, dest].forEach(flashField);
    });

    $$(".h5-stepper button", form).forEach((b) => b.addEventListener("click", () => {
      pax.value = Math.min(10, Math.max(1, (parseInt(pax.value, 10) || 1) + Number(b.dataset.step)));
      flashField(pax);
    }));

    form.addEventListener("submit", (e) => {
      if (origin.value.trim() && origin.value.trim().toLowerCase() === dest.value.trim().toLowerCase()) {
        e.preventDefault();
        dest.setCustomValidity("Destination must be different from departure.");
        dest.reportValidity();
      }
    });
    dest.addEventListener("input", () => dest.setCustomValidity(""));
    dest.addEventListener("change", () => dest.setCustomValidity(""));
  }

  /* ---------- click ripple on buttons ---------- */
  if (!reduceMotion) {
    document.addEventListener("pointerdown", (e) => {
      const btn = e.target.closest(".h5-go, .h5-btn-white, .h5-btn-outline, .btn");
      if (!btn) return;
      const r = btn.getBoundingClientRect();
      const size = Math.max(r.width, r.height);
      const dot = document.createElement("span");
      dot.className = "h5-ripple";
      dot.style.cssText = `width:${size}px;height:${size}px;left:${e.clientX - r.left - size / 2}px;top:${e.clientY - r.top - size / 2}px`;
      btn.appendChild(dot);
      dot.addEventListener("animationend", () => dot.remove());
    });
  }

  /* ---------- verification code: digits only, never more than 6 ---------- */
  $$(".h5-code-input").forEach((input) => {
    const max = Number(input.getAttribute("maxlength")) || 6;
    // Let a pasted "251 070" or "Code: 251070" through first, then keep only the
    // first 6 digits (maxlength alone would cut before removing spaces/letters).
    input.removeAttribute("maxlength");
    input.addEventListener("input", () => {
      const digits = input.value.replace(/\D/g, "").slice(0, max);
      if (input.value !== digits) input.value = digits;
    });
  });

  /* ---------- confirm dialog (replaces the browser's confirm() pop-up) ----------
     Forms:  <form data-confirm="Text" data-confirm-title="Delete X?"
                   data-confirm-ok="Delete route" data-confirm-cancel="Keep it"
                   data-confirm-tone="danger|warn">
     Scripts: const ok = await H5.confirm({ title, text, ok, cancel, tone });
     Text may mark **bold** words. Built on <dialog>: Esc and the cancel button
     close it (so does a click outside), focus stays inside. Design: docs/design/confirm-dialog-concept.png */
  const ICONS = {
    danger: '<svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 7h16M10 11v6M14 11v6M6 7l1 12a2 2 0 0 0 2 2h6a2 2 0 0 0 2-2l1-12M9 7V4h6v3"/></svg>',
    warn: '<span aria-hidden="true">!</span>',
  };
  let dialog = null;
  let answer = null; // resolves the open H5.confirm() promise
  const finishDialog = (yes) => {
    const resolve = answer;
    answer = null;
    if (dialog.open) dialog.close();
    if (resolve) resolve(yes);
  };
  const buildDialog = () => {
    dialog = document.createElement("dialog");
    dialog.className = "h5-dialog";
    dialog.setAttribute("aria-labelledby", "h5DialogTitle");
    dialog.setAttribute("aria-describedby", "h5DialogText");
    dialog.innerHTML =
      '<div class="h5-dialog-box">' +
      '<div class="h5-dialog-icon"></div>' +
      '<h2 id="h5DialogTitle"></h2><p id="h5DialogText"></p>' +
      '<div class="h5-dialog-btns">' +
      '<button type="button" class="h5-dialog-cancel"></button>' +
      '<button type="button" class="h5-dialog-ok"></button>' +
      "</div></div>";
    $(".h5-dialog-ok", dialog).addEventListener("click", () => finishDialog(true));
    $(".h5-dialog-cancel", dialog).addEventListener("click", () => finishDialog(false));
    // a click on the dimmed area outside the box, Esc, or any other close = cancel
    dialog.addEventListener("click", (e) => { if (e.target === dialog) finishDialog(false); });
    dialog.addEventListener("cancel", (e) => { e.preventDefault(); finishDialog(false); });
    dialog.addEventListener("close", () => finishDialog(false));
    document.body.appendChild(dialog);
  };
  const setText = (el, text) => {
    el.textContent = "";
    String(text || "").split("**").forEach((part, i) => {
      if (!part) return;
      if (i % 2) { const b = document.createElement("b"); b.textContent = part; el.appendChild(b); }
      else el.appendChild(document.createTextNode(part));
    });
  };
  window.H5.confirm = ({ title = "Are you sure?", text = "", ok = "Yes", cancel = "Go back", tone = "danger" } = {}) => {
    if (!dialog) buildDialog();
    if (typeof dialog.showModal !== "function") return Promise.resolve(window.confirm(`${title}\n\n${text.replaceAll("**", "")}`));
    dialog.dataset.tone = tone;
    $(".h5-dialog-icon", dialog).innerHTML = ICONS[tone] || ICONS.danger;
    setText($("#h5DialogTitle", dialog), title);
    setText($("#h5DialogText", dialog), text);
    $(".h5-dialog-ok", dialog).textContent = ok;
    $(".h5-dialog-cancel", dialog).textContent = cancel;
    if (answer) finishDialog(false); // never two questions at once
    return new Promise((resolve) => {
      answer = resolve;
      dialog.showModal();
      $(".h5-dialog-cancel", dialog).focus(); // the safe choice has focus
    });
  };
  document.addEventListener("submit", async (e) => {
    const form = e.target;
    if (!(form instanceof HTMLFormElement) || !form.dataset.confirm) return;
    if (form.dataset.confirmed === "1") { delete form.dataset.confirmed; return; }
    e.preventDefault();
    const submitter = e.submitter;
    const yes = await window.H5.confirm({
      title: form.dataset.confirmTitle,
      text: form.dataset.confirm,
      ok: form.dataset.confirmOk,
      cancel: form.dataset.confirmCancel,
      tone: form.dataset.confirmTone,
    });
    if (!yes) return;
    form.dataset.confirmed = "1";
    if (submitter && submitter.form === form) form.requestSubmit(submitter);
    else form.requestSubmit();
  });

  /* ---------- phone boxes after a fixed "+234" tag (input[data-phone]) ----------
     Digits only, spaced "803 123 4567", at most 10. A pasted 0803…, +234 803…
     or 234803… is cut to the 10 digits. Checked when leaving the box; the
     server checks again (accounts/phones.py). Same rule: 10 digits, 7/8/9 then 0/1.
     Design: docs/design/phone-prefix-concept.png */
  const PHONE_LOCAL = /^[789][01]\d{8}$/;
  const PHONE_MESSAGE = "Enter a Nigerian mobile number: 10 digits starting with 7, 8 or 9 (e.g. 803 123 4567).";
  // the 10 digits after +234, and how many digits were cut from the front (0 / 234)
  const phoneSplit = (raw) => {
    const all = String(raw || "").replace(/\D/g, "");
    let front = 0;
    if (all.startsWith("234") && all.length > 10) front = 3;
    if (all[front] === "0") front += 1;
    return { digits: all.slice(front, front + 10), front };
  };
  const phoneDigits = (raw) => phoneSplit(raw).digits;
  const phoneFormat = (d) => [d.slice(0, 3), d.slice(3, 6), d.slice(6)].filter(Boolean).join(" ");
  window.H5.phone = {
    digits: phoneDigits,
    format: phoneFormat,
    // "+2348031234567" for a valid number, null otherwise
    full: (raw) => { const d = phoneDigits(raw); return PHONE_LOCAL.test(d) ? `+234${d}` : null; },
    blank: (raw) => phoneDigits(raw) === "",
    message: PHONE_MESSAGE,
  };
  const phoneMessageFor = (input) => {
    const box = input.closest(".h5-phone") || input;
    let msg = box.parentElement.querySelector(":scope > [data-phone-msg]");
    if (!msg) {
      msg = document.createElement("div");
      msg.className = "invalid-feedback d-block h5-phone-msg";
      msg.dataset.phoneMsg = "";
      msg.id = `${input.id || input.name}-phone-msg`;
      box.after(msg);
    }
    return msg;
  };
  const checkPhone = (input) => {
    const d = phoneDigits(input.value);
    const bad = d !== "" && !PHONE_LOCAL.test(d);
    input.classList.toggle("is-invalid", bad);
    input.closest(".h5-phone")?.classList.toggle("is-invalid", bad);
    const msg = phoneMessageFor(input);
    msg.textContent = bad ? PHONE_MESSAGE : "";
    if (bad) input.setAttribute("aria-invalid", "true");
    else input.removeAttribute("aria-invalid");
    return !bad;
  };
  window.H5.checkPhone = checkPhone;
  document.addEventListener("input", (e) => {
    const input = e.target.closest?.("input[data-phone]");
    if (!input) return;
    // keep the caret after the same digit once spaces move or a 0 / 234 is cut
    const raw = input.value;
    const typedBefore = raw.slice(0, input.selectionStart ?? raw.length).replace(/\D/g, "").length;
    const { digits: d, front } = phoneSplit(raw);
    const formatted = phoneFormat(d);
    if (formatted !== raw) {
      input.value = formatted;
      const want = Math.max(0, Math.min(d.length, typedBefore - front));
      let pos = 0;
      for (let seen = 0; pos < formatted.length && seen < want; pos += 1) if (/\d/.test(formatted[pos])) seen += 1;
      input.setSelectionRange(pos, pos);
    }
    if (input.classList.contains("is-invalid") && PHONE_LOCAL.test(d)) checkPhone(input);
  });
  document.addEventListener("focusout", (e) => {
    const input = e.target.closest?.("input[data-phone]");
    if (input) checkPhone(input);
  });
  // clicking the +234 tag puts the cursor in the box
  document.addEventListener("click", (e) => {
    const tag = e.target.closest?.(".h5-phone-pre");
    if (tag) tag.parentElement.querySelector("input")?.focus();
  });
})();
