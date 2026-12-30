// Tells the visitor their demo session ended. T3 Code's page outlives the
// Machine in the browser and only says "Reconnecting", so this script, added
// to that page by fly/Dockerfile, watches the Machine from there.
//
// It reads the clock the reporter publishes (reporter.py) and, once the Machine
// stops answering while the broker still does, shows a dialog that links to
// the broker's end page. It stays on the page: the Machine is wiped, so the
// open chat is the visitor's only copy of it.
(() => {
  "use strict";
  const CLOCK = "/booley-demo-clock.json";
  const POLL_MS = 5000;
  const TIMEOUT_MS = 5000; // Fly holds a request to a stopped Machine open
  // How long the Machine must stay silent: longer than the T3 Code restart of
  // booley-demo-own-key, unless the session was due to end.
  const LOST_MS = 60000;
  const LOST_WHEN_DUE_MS = 5000;
  const WHY = {
    idle: "It stopped because nothing happened in it for a while.",
    cap: "It reached its time limit.",
  };

  let clock = null, endsAt = Infinity, lostAt = null, dialog = null;

  const get = (url, options) =>
    fetch(url, { cache: "no-store", signal: AbortSignal.timeout(TIMEOUT_MS), ...options });

  // Whether the Machine answers; keeps the newest clock it gave.
  async function machineAnswers() {
    let response;
    try {
      response = await get(CLOCK);
    } catch {
      return false;
    }
    if (response.status >= 500) return false; // Fly's proxy, or T3 Code starting
    try {
      const next = await response.json();
      if (next.end_page_url && next.received_at !== clock?.received_at) {
        clock = next;
        endsAt = Date.now() + next.remaining_s * 1000;
      }
    } catch {
      // No clock yet: T3 Code answers an unknown path with its own page.
    }
    return true;
  }

  // Whether the visitor is online: the broker's page loads (unreadable from here).
  const brokerAnswers = () =>
    get(clock.end_page_url, { mode: "no-cors" }).then(() => true, () => false);

  function show(due) {
    dialog = document.createElement("dialog");
    dialog.setAttribute("aria-labelledby", "booley-demo-ended");
    dialog.innerHTML = `
      <style>
        #booley-demo-ended { margin: 0 0 10px; font: 700 22px/1.25 system-ui, sans-serif; }
        .booley-demo-end { color-scheme: light dark; margin: auto; padding: 24px 26px;
          max-width: min(30rem, calc(100vw - 32px)); border: 0; border-top: 6px solid #0b5a43;
          background: light-dark(#fff, #181d21); color: light-dark(#15191e, #e4e8eb);
          font: 400 15px/1.55 system-ui, sans-serif; box-shadow: 0 12px 48px #0008; }
        .booley-demo-end::backdrop { background: #000a; }
        .booley-demo-end p { margin: 0 0 12px; }
        .booley-demo-end form { display: flex; flex-wrap: wrap; gap: 10px; margin-top: 18px; }
        .booley-demo-end :is(a, button) { padding: 9px 16px; cursor: pointer; text-decoration: none;
          border: 1px solid #0b5a43; font: 600 15px/1.3 system-ui, sans-serif; }
        .booley-demo-end a { background: #0b5a43; color: #fff; }
        .booley-demo-end button { background: none; color: inherit; }
        .booley-demo-end :focus-visible { outline: 3px solid #4fbf93; outline-offset: 2px; }
      </style>
      <h2 id="booley-demo-ended">Your demo session has ended</h2>
      <p><span></span> Its machine is gone, so nothing you send from this page arrives.</p>
      <p>This page is all that is left of the chat. Copy what you want to keep before you
      close it.</p>
      <form method="dialog"><a>Start a new session</a><button>Keep reading this page</button></form>`;
    dialog.className = "booley-demo-end";
    dialog.querySelector("span").textContent = (due && WHY[clock.ends_by]) || "";
    const link = dialog.querySelector("a");
    link.href = clock.end_page_url;
    link.target = "_blank";
    link.rel = "noopener";
    document.body.append(dialog);
    dialog.showModal();
  }

  async function watch() {
    if (await machineAnswers()) {
      lostAt = null;
      dialog?.remove();
      dialog = null;
    } else if (clock && !dialog) { // once: a closed dialog stays closed
      lostAt ??= Date.now();
      const due = Date.now() >= endsAt;
      if (Date.now() - lostAt >= (due ? LOST_WHEN_DUE_MS : LOST_MS) && (await brokerAnswers())) {
        show(due);
      }
    }
    setTimeout(watch, POLL_MS);
  }
  watch();
})();
