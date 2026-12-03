/* Host console: every mutation carries the expected version so a stale
 * browser cannot overwrite newer configuration. */
(function () {
  "use strict";
  const root = document.getElementById("admin-root");
  if (!root) return;
  const base = "/admin/api";

  async function call(path, options) {
    const res = await fetch(base + path, {
      headers: { "content-type": "application/json" },
      ...(options || {}),
    });
    if (res.redirected) throw new Error("refresh the page and sign in again");
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const err = new Error((data.error && data.error.message) || `Request failed (${res.status})`);
      // The code tells a field-scoped verdict from a whole-form one — the
      // details editor flags the slug input when the server rejects an
      // address, and stays out of the way for anything else.
      err.code = data.error && data.error.code;
      throw err;
    }
    return data;
  }

  function inputOf(type) {
    const node = document.createElement("input");
    node.type = type;
    return node;
  }

  function el(tag, text) {
    const node = document.createElement(tag);
    const controls = { input: "dk-input", textarea: "dk-textarea", select: "dk-select", label: "dk-label" };
    if (controls[tag]) node.classList.add(controls[tag]);
    if (text !== undefined) node.textContent = text;
    return node;
  }

  // A raw browser error ("Failed to fetch") says nothing actionable; every
  // error surface embeds this fragment after its own context prefix. A
  // trailing period is stripped: the embedding contexts supply their own,
  // and server messages often arrive with one attached.
  function why(err) {
    const message = err.message === "Failed to fetch"
      ? "the server could not be reached"
      : (err.message || "something went wrong");
    return message.replace(/\.+$/, "");
  }

  function badge(kind, text) {
    const b = el("span", text);
    const variants = { ok: "success", warn: "warning", danger: "danger", accent: "info" };
    b.className = "badge dk-badge";
    if (kind) b.classList.add("dk-badge--" + variants[kind]);
    return b;
  }

  // The schedule's zone (Settings) governs every time shown here, and the
  // 12/24-hour choice follows the same localStorage key the booking page
  // persists, so the console reads like the pages visitors see.
  let settingsCache = null;
  async function hostSettings() {
    if (!settingsCache) {
      // A failed load must never be cached as an empty result: an empty
      // object here once rendered a blank editable form whose Save would
      // wipe the real config, and quietly degrade every zone-formatted
      // time. Throw instead — each section's failure card offers Retry.
      // The same discipline for a 200 with no host payload: cached, it
      // would pin every later Retry to the empty answer long after the
      // server recovered, so it is judged before it reaches the cache.
      const data = await call("/settings");
      if (!data || !data.host) throw new Error("the server returned an empty settings payload");
      settingsCache = data;
    }
    return settingsCache;
  }

  function fmtWhen(iso) {
    if (!iso) return "";
    // Stored instants always carry a UTC offset; a zoneless value would be
    // read as browser-local and shift with whoever opens the console, so it
    // is pinned to UTC first and the Settings zone below stays authoritative.
    const text = /[zZ]$|[+-]\d{2}:\d{2}$/.test(String(iso)) ? String(iso) : `${iso}Z`;
    const d = new Date(text);
    if (isNaN(d)) return String(iso || "");
    const host = settingsCache && (settingsCache.host || {});
    return d.toLocaleString([], {
      weekday: "short", day: "numeric", month: "short",
      hour: "2-digit", minute: "2-digit",
      hour12: localStorage.getItem("sched_clock") === "12",
      ...(host.timezone ? { timeZone: host.timezone } : {}),
    });
  }

  const cap = (s) => (s ? s[0].toUpperCase() + s.slice(1) : s);

  function fmtDuration(mins) {
    if (mins < 60) return `${mins} min`;
    const hours = mins / 60;
    return hours === 1 ? "1 hour" : `${hours} hours`;
  }

  // Durations render as the landing cards' pills: a chip is one atomic
  // unit, so a narrow cell wraps a whole length to the next line and no
  // separator can strand at either edge of a line — the failure mode of
  // every slash-joined layout ("30 min /" | "/ 1 hour").
  const durationChips = (mins) => {
    const row = el("span");
    row.className = "duration-chips dk-cluster";
    for (const m of mins) {
      const chip = el("span", fmtDuration(m));
      chip.className = "meta-chip dk-chip";
      row.appendChild(chip);
    }
    return row;
  };

  // "Not verified yet" is a neutral state, not a failure: red is reserved
  // for connections that were checked and failed.
  function healthBadge(state) {
    if (state === "ok") return badge("ok", "Connected");
    if (state === "error" || state === "failed") return badge("danger", "Error");
    return badge("", "Not verified");
  }

  function show(section) {
    document.querySelectorAll(".admin-section").forEach((s) => { s.hidden = s.id !== section; });
    document.querySelectorAll("[data-tab]").forEach((b) => {
      const selected = b.dataset.tab === section;
      b.setAttribute("aria-selected", String(selected));
      b.tabIndex = selected ? 0 : -1;
    });
    // A slow or failed fetch must never leave the tab silently blank: show
    // skeletons while loading, and on failure say so with a way back in.
    const box = document.getElementById(section);
    box.innerHTML = "";
    const loading = el("div");
    loading.className = "tab-loading dk-stack dk-stack--tight";
    loading.setAttribute("role", "status");
    loading.setAttribute("aria-label", "Loading");
    for (let i = 0; i < 4; i++) loading.appendChild(el("div", "")).className = "skeleton-row dk-skeleton";
    box.appendChild(loading);
    const settled = loaders[section]();
    settled.catch((err) => {
      box.innerHTML = "";
      const panel = el("div");
      // A failed fetch is an error, not an empty shelf: the .error modifier
      // swaps the dashed "nothing here" frame for a solid, full-width card
      // with recovery as the one visible action.
      panel.className = "empty-state error dk-callout dk-callout--danger";
      panel.setAttribute("role", "alert");
      panel.appendChild(el("p", `Could not load this section. ${cap(why(err))}.`));
      const retry = el("button", "Retry");
      retry.className = "btn sm dk-button dk-button--primary dk-button--sm";
      retry.addEventListener("click", () => {
        const reloading = show(section);
        // The clicked Retry is about to be removed; hold keyboard position
        // on the skeleton that replaces it instead of dumping to <body>,
        // and on success land inside the reloaded section — the section box
        // is the reading start, the next Tab walks its content.
        const skeleton = box.querySelector(".tab-loading");
        if (skeleton) { skeleton.tabIndex = -1; skeleton.focus({ preventScroll: true }); }
        reloading.then(() => {
          const reloaded = document.getElementById(section);
          reloaded.tabIndex = -1;
          reloaded.focus({ preventScroll: true });
        }).catch(() => {});
      });
      panel.appendChild(retry);
      box.appendChild(panel);
      // Same handback for the failure itself: the alert is announced, and
      // the keyboard lands on its recovery action.
      retry.focus({ preventScroll: true });
    });
    return settled;
  }

  function tableView(headers) {
    const wrap = el("div");
    wrap.className = "table-scroll";
    const table = el("table");
    table.className = "admin dk-table";
    const thead = el("thead");
    const head = el("tr");
    headers.forEach(([label, cls]) => {
      const th = el("th", label);
      if (cls) th.className = cls;
      head.appendChild(th);
    });
    thead.appendChild(head);
    table.appendChild(thead);
    const tbody = el("tbody");
    table.appendChild(tbody);
    wrap.appendChild(table);
    return { wrap, tbody };
  }

  // An empty tab wears the landing's dashed empty-state panel instead of a
  // table whose only row is the message: column headers promise data the
  // table never delivers. Same anatomy as the landing's — h2 lead, muted p.
  function emptyPanel(title, hint) {
    const panel = el("div");
    panel.className = "empty-state dk-empty dk-empty--compact";
    panel.appendChild(el("h2", title)).className = "dk-empty__title";
    if (hint) panel.appendChild(el("p", hint)).className = "dk-empty__desc";
    return panel;
  }

  async function loadOverview() {
    const [data, , typeData, upcoming, conn, calOpts, zoom] = await Promise.all([
      call("/overview"),
      hostSettings(),
      call("/event-types").catch(() => ({})),
      // A dead bookings endpoint must reach this builder as a failure, not
      // as {}: null says "the load failed" so the panel can say so too.
      call("/bookings?status=confirmed").catch(() => null),
      call("/dapier").catch(() => ({})),
      call("/calendar/options").catch(() => null),
      call("/zoom").catch(() => ({})),
    ]);
    const titles = new Map((typeData.event_types || []).map((t) => [t.id, t.title]));
    const health = data.health || {};
    const box = document.getElementById("overview");
    box.innerHTML = "";
    const connPanel = el("div");
    connPanel.className = "panel calendar-connection dk-card dk-stack";
    const connHead = el("div");
    connHead.className = "panel-head dk-cluster";
    connHead.appendChild(el("h2", "Connections"));
    if (conn.connection_ref) {
      const auth = el("button", conn.health === "ok" ? "Reauthorize Google" : "Authorize with Google");
      auth.className = "btn sm dk-button dk-button--sm " + (conn.health !== "ok"
        ? "dk-button--primary" : "dk-button--secondary");
      auth.type = "button";
      auth.addEventListener("click", async () => {
        // The consent URL comes from the machine-identity connect flow, so
        // the host approves on Google's own screen — no Dapier sign-in.
        // Locked while in flight; a double click must not fire two starts.
        auth.disabled = true;
        try {
          const res = await call("/dapier/connect", { method: "POST", body: "{}" });
          window.location.href = res.authorize_url;
        } catch (err) {
          auth.disabled = false;
          const note = el("span");
          note.className = "saved-note error visible";
          note.setAttribute("role", "alert");
          note.textContent = `Could not start the authorization. ${cap(why(err))}.`;
          connHead.appendChild(note);
          setTimeout(() => note.remove(), 4000);
        }
      });
      connHead.appendChild(auth);
    }
    connPanel.appendChild(connHead);
    const connLine = el("div");
    connLine.className = "conn-line dk-cluster";
    connLine.appendChild(el("strong", "Google Calendar"));
    connLine.appendChild(healthBadge(conn.health || "unknown"));
    if (conn.expected_account) connLine.appendChild(el("span", conn.expected_account));
    connPanel.appendChild(connLine);

    if (health.calendar !== "ok" && health.last_check) {
      const calendarCheck = el("p", `Last calendar check: ${fmtWhen(health.last_check)}`);
      calendarCheck.className = "hint time-data";
      connPanel.appendChild(calendarCheck);
    }
    // The Zoom line rides in the same connection panel: meetings on
    // auto_zoom event types need this connection authorized, and the badge
    // answers "is it live" the same way the calendar line does.
    const zoomLine = el("div");
    zoomLine.className = "conn-line dk-cluster";
    zoomLine.appendChild(el("strong", "Zoom meetings"));
    zoomLine.appendChild(zoom.health === "not_connected"
      ? badge("warn", "Authorization needed")
      : healthBadge(zoom.health || "unknown"));
    if (zoom.expected_account) {
      zoomLine.appendChild(document.createTextNode(" · "));
      zoomLine.appendChild(document.createTextNode(zoom.expected_account));
    }
    if (zoom.connection_ref && zoom.health !== "ok") {
      const zoomAuthLabel = "Authorize with Zoom";
      const zoomAuth = el("button", zoomAuthLabel);
      zoomAuth.className = "btn sm dk-button dk-button--sm " + (conn.health === "ok"
        ? "dk-button--primary" : "dk-button--secondary");
      zoomAuth.type = "button";
      const zoomError = el("p");
      zoomError.className = "saved-note error visible";
      zoomError.setAttribute("role", "alert");
      function resetZoomAuth() {
        zoomAuth.disabled = false;
        zoomAuth.removeAttribute("aria-busy");
        zoomAuth.textContent = zoomAuthLabel;
      }
      zoomAuth.addEventListener("click", async () => {
        zoomError.remove();
        zoomAuth.disabled = true;
        zoomAuth.setAttribute("aria-busy", "true");
        zoomAuth.textContent = "Opening Zoom…";
        try {
          const res = await call("/zoom/connect", {
            method: "POST", body: "{}", signal: AbortSignal.timeout(15000),
          });
          if (!res.authorize_url) throw new Error("Zoom did not return a sign-in link");
          const url = new URL(res.authorize_url);
          if (url.origin !== "https://zoom.us" || url.pathname !== "/oauth/authorize") {
            throw new Error("Zoom returned an invalid sign-in link");
          }
          window.addEventListener("pageshow", resetZoomAuth, { once: true });
          window.location.assign(url.href);
        } catch (err) {
          resetZoomAuth();
          const detail = err.name === "TimeoutError" ? "The request timed out. Try again" : cap(why(err));
          zoomError.textContent = `Could not open Zoom. ${detail}.`;
          zoomLine.after(zoomError);
          zoomAuth.focus();
        }
      });
      zoomLine.appendChild(zoomAuth);
    }
    connPanel.appendChild(zoomLine);
    if (calOpts) {
      // The shelf of writable calendars follows the connection facts: with
      // no calendar selected every booking attempt fails closed, so the
      // choice is the panel's whole point, not a hidden settings field.
      const picker = el("div");
      picker.className = "conn-picker dk-cluster";
      const label = el("label", "Calendar for bookings");
      label.htmlFor = "calendar-select";
      const select = el("select");
      select.id = "calendar-select";
      const options = calOpts.options || [];
      const selected = calOpts.selected_calendar_id || "";
      let haveSelected = false;
      for (const cal of options) {
        const opt = el("option", cal.primary ? `${cal.summary} (primary)` : cal.summary);
        opt.value = cal.id;
        if (cal.id === selected) haveSelected = true;
        select.appendChild(opt);
      }
      if (selected && !haveSelected) {
        // The stored choice stays visible even when the shelf has moved on.
        const missing = el("option", selected);
        missing.value = selected;
        select.appendChild(missing);
      }
      if (selected) select.value = selected;
      else {
        const placeholder = el("option", "Choose a calendar…");
        placeholder.value = "";
        placeholder.disabled = true;
        placeholder.selected = true;
        select.insertBefore(placeholder, select.firstChild);
      }
      const save = el("button", "Save");
      save.className = "btn sm secondary dk-button dk-button--secondary dk-button--sm";
      save.type = "button";
      save.disabled = select.value === selected;
      select.addEventListener("change", () => { save.disabled = false; });
      save.addEventListener("click", async () => {
        save.disabled = true;
        try {
          await call("/calendar/selected", {
            method: "PUT",
            body: JSON.stringify({ selected_calendar_id: select.value }),
          });
          // The rebuild carries the fresh connection facts; the keyboard
          // lands back on this panel like every other save here.
          loadOverview().then(() => {
            const again = document.querySelector("#overview .calendar-connection");
            if (again) { again.tabIndex = -1; again.focus({ preventScroll: true }); }
          }, () => {});
        } catch (err) {
          save.disabled = false;
          const note = el("span");
          note.className = "saved-note error visible";
          note.setAttribute("role", "alert");
          note.textContent = `Could not save that choice. ${cap(why(err))}.`;
          picker.appendChild(note);
          setTimeout(() => note.remove(), 4000);
        }
      });
      picker.appendChild(label);
      picker.appendChild(select);
      picker.appendChild(save);
      connPanel.appendChild(picker);
    }
    // The pause control lives in the schedule panel's header row: a button
    // floating between the stat tiles and the panel read as an orphan with
    // no object, and it governs exactly what this panel shows.
    const btn = el("button", data.paused ? "Resume new bookings" : "Pause new bookings");
    btn.className = "btn secondary sm dk-button dk-button--secondary dk-button--sm";
    btn.addEventListener("click", async () => {
      // Every other action here speaks when it fails; a dead-looking toggle
      // would be the one silent surface. Locked while in flight so a double
      // click cannot fire two contradictory PUTs.
      btn.disabled = true;
      const note = el("span");
      note.className = "saved-note";
      try {
        await call("/settings", { method: "PUT", body: JSON.stringify({ pause_new_bookings: !data.paused }) });
        // Success rebuilds the whole section, so the pressed button is gone
        // and a keyboard admin would land on <body> right after the state
        // they asked for. The fresh toggle is the same control with the
        // flipped label — put them back on it (and on a failed refetch the
        // old button never left, so re-enable and hold it there).
        loadOverview().then(() => {
          const again = document.querySelector("#overview .next-bookings .panel-head .btn");
          if (again) again.focus();
        }, () => { btn.disabled = false; btn.focus(); });
      } catch (err) {
        btn.disabled = false;
        // Disabling the focused button dropped the keyboard to the body;
        // put it back where the verdict lands.
        btn.focus();
        note.textContent = `Could not save that change. ${cap(why(err))}.`;
        note.className = "saved-note error visible";
        note.setAttribute("role", "alert");
        panelHead.appendChild(note);
        setTimeout(() => note.remove(), 4000);
      }
    });
    const panel = el("div");
    panel.className = "panel next-bookings dk-card dk-stack";
    const panelHead = el("div");
    panelHead.className = "panel-head dk-cluster";
    panelHead.appendChild(el("h2", "Upcoming bookings"));
    const bookingActions = el("div");
    bookingActions.className = "dk-cluster";
    bookingActions.appendChild(badge(data.paused ? "warn" : "ok", data.paused ? "Paused" : "Open"));
    bookingActions.appendChild(btn);
    panelHead.appendChild(bookingActions);
    panel.appendChild(panelHead);
    if (data.pending_operations > 0) {
      const pending = el("p", `${data.pending_operations} calendar updates pending`);
      pending.className = "hint time-data";
      panel.appendChild(pending);
    }
    const list = upcoming ? (upcoming.bookings || []).slice(0, 5) : [];
    if (upcoming === null) {
      // A failed load is an error, not an empty shelf: "Nothing booked
      // ahead." over a dead request would have the admin write off real
      // bookings. The panel keeps its head; the body wears the tab loader's
      // .empty-state.error dress, scoped to this panel.
      const failed = el("div");
      failed.className = "empty-state error dk-callout dk-callout--danger";
      failed.setAttribute("role", "alert");
      failed.appendChild(el("p", "Could not load upcoming bookings."));
      const retry = el("button", "Retry");
      retry.className = "btn sm dk-button dk-button--primary dk-button--sm";
      retry.addEventListener("click", () => {
        // The clicked Retry is rebuilt away by the reload: on success land
        // on the fresh panel, on a still-dead refetch re-enable and hold.
        retry.disabled = true;
        loadOverview().then(() => {
          const again = document.querySelector("#overview .next-bookings");
          if (again) { again.tabIndex = -1; again.focus({ preventScroll: true }); }
        }, () => { retry.disabled = false; retry.focus(); });
      });
      failed.appendChild(retry);
      panel.appendChild(failed);
    } else if (!list.length) {
      // Same dashed grammar as the tabs' empty states: a lone hint line
      // under the head reads as a lesser design system, and the first-run
      // overview should point forward instead of dead-ending.
      panel.appendChild(emptyPanel("No upcoming bookings"));
    }
    const upcomingList = el("ul");
    upcomingList.className = "next-booking-list";
    for (const b of list) {
      const row = el("li");
      row.className = "next-booking-row";
      const when = el("strong", fmtWhen(b.start_iso));
      row.appendChild(when);
      const who = el("span", `${b.invitee_name || ""} · ${titles.get(b.event_type_id) || b.event_type_id}`);
      who.className = "cell-break";
      row.appendChild(who);
      upcomingList.appendChild(row);
    }
    if (list.length) panel.appendChild(upcomingList);
    if (upcoming && (upcoming.bookings || []).length > 5) {
      const more = el("button", "View all bookings");
      more.className = "btn sm secondary dk-button dk-button--secondary dk-button--sm";
      more.addEventListener("click", () => show("bookings"));
      panel.appendChild(more);
    }
    box.append(panel, connPanel);
  }

  // The one open row editor across the table — details or questions — as
  // { button, editorRow, requestClose }.
  let openEditor = null;

  // Every path that dismisses the editor funnels through here: the row
  // goes, the Edit button stops claiming expansion, and the singleton
  // forgets the record. Missing any one of the three strands the button's
  // aria state or makes the next click on it a swallowed no-op, because
  // the stale record still answers "this one was open".
  function closeEditor() {
    if (!openEditor) return;
    openEditor.button.setAttribute("aria-expanded", "false");
    openEditor.editorRow.remove();
    openEditor = null;
  }

  async function loadTypes() {
    openEditor = null;
    const data = await call("/event-types");
    const box = document.getElementById("types");
    box.innerHTML = "";
    const create = dakitCollection.createButton({ label: "New event type" });
    const createNote = el("span");
    createNote.className = "saved-note";
    box.appendChild(dakitCollection.header({
      title: "Event types",
      create,
      actions: [createNote],
    }));
    // Slug pointers are last-write-wins server-side: a colliding slug
    // would silently steal another type's public address, so the create
    // uniquifies against every live slug and alias before it flies.
    const taken = new Set();
    for (const t of data.event_types || []) {
      taken.add(t.slug);
      for (const a of t.aliases || []) taken.add(a);
    }
    create.addEventListener("click", async () => {
      // The create reloads the table, so an editor holding unsaved edits
      // gets the same arm-to-discard chance as any other close.
      if (openEditor && !openEditor.requestClose()) return;
      create.disabled = true;
      let slug = "new-meeting-type";
      for (let n = 2; taken.has(slug); n++) slug = `new-meeting-type-${n}`;
      try {
        const created = await call("/event-types", {
          method: "POST",
          body: JSON.stringify({ title: "New meeting type", slug }),
        });
        loadTypes().then(() => {
          // A fresh type is a placeholder until it is named, so the
          // keyboard lands inside its own details editor, in the title
          // field where the naming happens.
          const freshRow = document.querySelector(`#types tbody tr[data-id="${created.id}"]`);
          const details = freshRow?.querySelector('button[data-editor="details"]');
          if (!details) return;
          details.click();
          const titleField = freshRow.nextElementSibling?.querySelector(".panel input");
          if (titleField) titleField.focus();
        }, () => { create.disabled = false; create.focus(); });
      } catch (err) {
        create.disabled = false;
        create.focus();
        createNote.textContent = `Could not create the type. ${cap(why(err))}.`;
        createNote.className = "saved-note error visible";
        createNote.setAttribute("role", "alert");
        setTimeout(() => {
          createNote.className = "saved-note";
          createNote.textContent = "";
        }, 4000);
      }
    });
    const types = data.event_types || [];
    if (!types.length) {
      box.appendChild(emptyPanel("No event types"));
      return;
    }
    const { wrap, tbody } = tableView([["Title", "col-title"], ["Slug", "col-slug"], ["Duration", "col-fit"], ["Visibility", "col-fit"], ["", "col-actions"]]);
    for (const t of types) {
      const row = el("tr");
      // Post-create and post-duplicate reloads aim the keyboard at the
      // fresh row by id: the clone's sort position is the server's call,
      // not the index this row happens to sit at now.
      row.dataset.id = t.id;
      const titleCell = el("td", t.title);
      // Admin titles are free text: one long word must wrap, not clip.
      titleCell.className = "col-title cell-break";
      titleCell.dataset.label = "Title";
      row.appendChild(titleCell);
      const slug = el("td", t.slug);
      slug.className = "col-slug";
      slug.dataset.label = "Slug";
      row.appendChild(slug);
      const durationCell = el("td");
      durationCell.dataset.label = "Duration";
      durationCell.appendChild(durationChips(t.duration_mode === "fixed"
        ? [t.fixed_duration_min]
        : t.allowed_durations || []));
      row.appendChild(durationCell);
      const vis = el("td");
      vis.dataset.label = "Visibility";
      vis.appendChild(badge(t.visibility === "disabled" ? "" : "ok",
        t.visibility === "disabled" ? "Disabled" : "Listed"));
      row.appendChild(vis);
      const actions = el("td");
      actions.className = "actions";
      const stack = el("div");
      stack.className = "actions-stack dk-cluster";
      const disabling = t.visibility !== "disabled";
      const toggle = el("button", disabling ? "Disable" : "Enable");
      toggle.className = "btn sm dk-button dk-button--sm " + (disabling
        ? "danger dk-button--danger" : "secondary dk-button--secondary");
      // Hiding a type takes bookings off the public site, so it gets the
      // same two-step arm as a cancel. Failure surfaces as a note beside
      // the actions, never inside the button label: buttons stay nowrap,
      // so a long message there would push the button past the card edge
      // on mobile.
      let armTimer = 0, toggleNote = null, toggleNoteTimer = 0;
      const disarm = () => {
        clearTimeout(armTimer);
        delete toggle.dataset.armed;
        toggle.classList.remove("armed");
        toggle.textContent = disabling ? "Disable" : "Enable";
      };
      toggle.addEventListener("click", async () => {
        if (disabling && !toggle.dataset.armed) {
          toggle.dataset.armed = "1";
          toggle.classList.add("armed");
          toggle.textContent = "Really disable?";
          armTimer = setTimeout(disarm, 4000);
          return;
        }
        disarm();
        toggle.disabled = true;
        // Where this row sits in the table: the reload rebuilds every row,
        // and the keyboard must land on the rebuilt row's own toggle, not
        // the top of the document.
        const rowIndex = [...tbody.children].indexOf(row);
        try {
          await call(`/event-types/${t.id}`, {
            method: "PUT",
            body: JSON.stringify({
              visibility: disabling ? "disabled" : "listed",
              expected_version: t.version,
            }),
          });
          const againIn = () => document.querySelectorAll("#types tbody tr")[rowIndex]
            ?.querySelector(".actions-stack button");
          loadTypes().then(() => { const again = againIn(); if (again) again.focus(); },
            () => { toggle.disabled = false; toggle.focus(); });
        } catch (err) {
          toggle.disabled = false;
          // Disabling the focused button dropped the keyboard to the body;
          // the verdict's own button keeps a keyboard admin in the row.
          // One note per row: a repeat failure rewrites, not stacks.
          toggle.focus();
          if (!toggleNote) {
            toggleNote = el("span");
            toggleNote.className = "saved-note error visible row-error";
            toggleNote.setAttribute("role", "alert");
            actions.appendChild(toggleNote);
          }
          toggleNote.textContent = `Could not save that change. ${cap(why(err))}.`;
          clearTimeout(toggleNoteTimer);
          toggleNoteTimer = setTimeout(() => { toggleNote.remove(); toggleNote = null; }, 4000);
        }
      });
      toggle.addEventListener("keydown", (ev) => {
        if (ev.key === "Escape" && toggle.dataset.armed) disarm();
      });
      stack.appendChild(toggle);
      // Two editors share the row now — details and questions — so each
      // toggle names its own editor. The post-save keyboard handbacks aim
      // with this attribute: a bare [aria-expanded] would match whichever
      // expandable button comes first and land the keyboard on the wrong one.
      const details = el("button", "Details");
      details.className = "btn sm secondary dk-button dk-button--secondary dk-button--sm";
      details.dataset.editor = "details";
      details.setAttribute("aria-expanded", "false");
      details.addEventListener("click", () => {
        const wasOpen = openEditor && openEditor.button === details;
        if (openEditor && !openEditor.requestClose()) return;
        closeEditor();
        if (wasOpen) return;
        details.setAttribute("aria-expanded", "true");
        const opened = openDetailsEditor(t, row);
        openEditor = { button: details, editorRow: opened.row, requestClose: opened.requestClose };
      });
      stack.appendChild(details);
      const edit = el("button", "Questions");
      edit.className = "btn sm secondary dk-button dk-button--secondary dk-button--sm";
      edit.dataset.editor = "questions";
      edit.setAttribute("aria-expanded", "false");
      edit.addEventListener("click", () => {
        // One editor per type at a time, enforced: opening another type's
        // editor closes the open one, and clicking this button while its
        // own editor is up toggles it away. A close that would drop
        // unsaved edits stops here once, wearing the arm verdict.
        const wasOpen = openEditor && openEditor.button === edit;
        if (openEditor && !openEditor.requestClose()) return;
        closeEditor();
        if (wasOpen) return;
        edit.setAttribute("aria-expanded", "true");
        const opened = openQuestionsEditor(t, row);
        openEditor = { button: edit, editorRow: opened.row, requestClose: opened.requestClose };
      });
      stack.appendChild(edit);
      const dup = el("button", "Duplicate");
      dup.type = "button";
      dup.className = "btn sm secondary dk-button dk-button--secondary dk-button--sm";
      // A copy destroys nothing, so unlike the disable toggle this flies
      // without an arm step. Failure surfaces beside the actions with the
      // toggle's one-note-per-row grammar.
      let dupNote = null, dupNoteTimer = 0;
      dup.addEventListener("click", async () => {
        if (openEditor && !openEditor.requestClose()) return;
        dup.disabled = true;
        // Where this row sits now, for the reload's fallback aim: the
        // clone usually sorts beside it, and a keyboard admin who misses
        // the clone should not fall off the table.
        const rowIndex = [...tbody.children].indexOf(row);
        try {
          const clone = await call("/event-types", {
            method: "POST",
            body: JSON.stringify({ action: "duplicate", id: t.id }),
          });
          loadTypes().then(() => {
            const again = document.querySelector(`#types tbody tr[data-id="${clone.id}"] .actions-stack button`);
            if (again) { again.focus(); return; }
            const fallback = document.querySelectorAll("#types tbody tr")[rowIndex]
              ?.querySelector(".actions-stack button");
            if (fallback) fallback.focus();
          }, () => { dup.disabled = false; dup.focus(); });
        } catch (err) {
          dup.disabled = false;
          // Disabling the focused button dropped the keyboard to the body;
          // the verdict's own button keeps a keyboard admin in the row.
          dup.focus();
          if (!dupNote) {
            dupNote = el("span");
            dupNote.className = "saved-note error visible row-error";
            dupNote.setAttribute("role", "alert");
            actions.appendChild(dupNote);
          }
          dupNote.textContent = `Could not duplicate that type. ${cap(why(err))}.`;
          clearTimeout(dupNoteTimer);
          dupNoteTimer = setTimeout(() => { dupNote.remove(); dupNote = null; }, 4000);
        }
      });
      stack.appendChild(dup);
      const preview = el("a", "Preview");
      preview.href = `/${t.slug}`;
      preview.className = "btn sm secondary dk-button dk-button--secondary dk-button--sm";
      stack.appendChild(preview);
      actions.appendChild(stack);
      row.appendChild(actions);
      tbody.appendChild(row);
    }
    box.appendChild(wrap);
  }

  // --- type details editor ---------------------------------------------------
  // The server merges every field a PUT carries, so the editor sends only
  // what it owns — name, description, page address, and the length rules —
  // and never a questions or visibility key: those belong to the other
  // editors, and re-sending them here would save a stale copy over a
  // newer one.
  const PICKABLE_DURATIONS = [30, 60, 90, 120, 150, 180]; // mirrors models.ALLOWED_FLEXIBLE_DURATIONS

  // The one open row editor across the table — details or questions — as
  // LOCATION_MODES mirrors models.LOCATION_MODES: an unknown stored mode
  // would silently corrupt the select's state on save.
  const LOCATION_MODES = ["fixed_text", "fixed_url", "auto_zoom", "auto_meet", "provided_later"];

  function openDetailsEditor(t, hostRow) {
    // The row's position among the type rows: the post-save reload rebuilds
    // the table, and the keyboard must land back on this row's Details
    // toggle (now collapsed) instead of the top of the document.
    const rowIndex = [...hostRow.parentNode.children].indexOf(hostRow);
    const editorRow = el("tr");
    const cell = el("td");
    cell.colSpan = 5;
    editorRow.appendChild(cell);
    const panel = el("div");
    panel.className = "panel q-editor dk-card";
    panel.setAttribute("aria-label", `Details for ${t.title}`);
    const seedFixed = Number(t.fixed_duration_min);
    const draft = {
      title: t.title || "",
      description: t.description || "",
      slug: t.slug || "",
      mode: t.duration_mode === "selectable" ? "selectable" : "fixed",
      fixed: Number.isFinite(seedFixed) && seedFixed > 0 ? seedFixed : 30,
      allowed: new Set(t.allowed_durations || []),
      location_mode: LOCATION_MODES.includes(t.location_mode) ? t.location_mode : "fixed_text",
      location_text: t.location_text || "",
    };
    const save = el("button", "Save details");
    save.type = "button";
    save.className = "btn dk-button dk-button--primary";
    const close = el("button", "Close");
    close.type = "button";
    close.className = "btn secondary dk-button dk-button--secondary";
    close.addEventListener("click", () => { if (requestClose()) closeEditor(); });
    const head = el("div");
    head.className = "panel-head dk-cluster";
    head.appendChild(el("h2", "Type details"));
    panel.appendChild(head);
    const intro = el("p", "The name, description, page address, and meeting length visitors see.");
    intro.className = "hint";
    panel.appendChild(intro);
    const fieldError = (field, id) => {
      const err = el("span");
      err.className = "error dk-field-error";
      err.id = id;
      err.setAttribute("role", "alert");
      field.appendChild(err);
      return err;
    };
    // The failing field describes its own error, and typing withdraws the
    // flag — the settings form's grammar, field for field.
    const titleField = el("div");
    titleField.className = "field";
    const titleLab = el("label", "Name");
    titleLab.htmlFor = "det-title";
    const titleInput = el("input");
    titleInput.id = "det-title";
    titleInput.value = draft.title;
    titleInput.setAttribute("aria-describedby", "det-err-title");
    titleField.append(titleLab, titleInput);
    fieldError(titleField, "det-err-title");
    panel.appendChild(titleField);
    const descField = el("div");
    descField.className = "field";
    const descLab = el("label", "Description");
    descLab.htmlFor = "det-description";
    const descInput = el("textarea");
    descInput.id = "det-description";
    descInput.rows = 3;
    descInput.value = draft.description;
    descField.append(descLab, descInput);
    descField.appendChild(el("span", "Shown on the booking page.")).className = "hint";
    panel.appendChild(descField);
    const slugField = el("div");
    slugField.className = "field";
    const slugLab = el("label", "Slug");
    slugLab.htmlFor = "det-slug";
    const slugInput = el("input");
    slugInput.id = "det-slug";
    slugInput.value = draft.slug;
    slugInput.setAttribute("aria-describedby", "det-err-slug det-slug-hint");
    slugField.append(slugLab, slugInput);
    fieldError(slugField, "det-err-slug");
    const slugHint = el("span");
    slugHint.id = "det-slug-hint";
    slugHint.className = "hint";
    const slugCode = el("code", `/${draft.slug || "…"}`);
    slugHint.append("Public page address: ", slugCode, ". Changing it breaks existing links.");
    slugField.appendChild(slugHint);
    // The address hint mirrors the field live: an admin renaming the slug
    // watches the URL move as they type, not after the save.
    slugInput.addEventListener("input", () => {
      slugCode.textContent = `/${slugInput.value.trim() || "…"}`;
    });
    panel.appendChild(slugField);
    // Where the meeting happens: a free-text place, a link, or an
    // automatically created Zoom / Google Meet room. The text input only
    // exists for the modes that actually read it.
    const LOCATION_LABELS = [
      ["fixed_text", "A place or note"],
      ["fixed_url", "A link invitees open"],
      ["auto_zoom", "Zoom (automatic link)"],
      ["auto_meet", "Google Meet (automatic link)"],
      ["provided_later", "Decided later"],
    ];
    const locField = el("div");
    locField.className = "field";
    const locLab = el("label", "Where the meeting happens");
    locLab.htmlFor = "det-location";
    const locSelect = el("select");
    locSelect.id = "det-location";
    for (const [value, label] of LOCATION_LABELS) {
      const opt = el("option", label);
      opt.value = value;
      if (draft.location_mode === value) opt.selected = true;
      locSelect.appendChild(opt);
    }
    const locInput = el("input");
    locInput.id = "det-location-text";
    locInput.value = draft.location_text;
    locInput.setAttribute("aria-label", "Location details");
    const syncLocation = () => {
      draft.location_mode = locSelect.value;
      locInput.hidden = locSelect.value !== "fixed_text" && locSelect.value !== "fixed_url";
      locInput.placeholder = locSelect.value === "fixed_url"
        ? "https://meet.example/room" : "Room 4, phone call, …";
    };
    locSelect.addEventListener("change", syncLocation);
    syncLocation();
    locField.append(locLab, locSelect, locInput);
    panel.appendChild(locField);
    const durField = el("div");
    durField.className = "field";
    const durGroup = el("div");
    durGroup.setAttribute("role", "radiogroup");
    durGroup.setAttribute("aria-label", "Meeting length");
    const fixedRow = el("label");
    fixedRow.className = "q-check dur-row dk-check";
    const fixedRadio = inputOf("radio");
    fixedRadio.name = "det-duration-mode";
    fixedRadio.value = "fixed";
    fixedRadio.checked = draft.mode === "fixed";
    fixedRow.appendChild(fixedRadio);
    fixedRow.appendChild(document.createTextNode("Fixed length"));
    // The dash, the number, and its unit travel together: hiding only the
    // input first stranded "minutes" beside the dash, then the dash beside
    // nothing, when invitee-picks was chosen.
    const fixedWrap = el("span");
    fixedWrap.className = "dur-fixed";
    fixedWrap.appendChild(document.createTextNode(" "));
    const fixedInput = el("input");
    fixedInput.type = "number";
    fixedInput.min = "1";
    fixedInput.max = "180";
    fixedInput.value = String(draft.fixed);
    fixedInput.setAttribute("aria-label", "Fixed length in minutes");
    fixedInput.setAttribute("aria-describedby", "det-err-duration");
    fixedWrap.appendChild(fixedInput);
    fixedWrap.appendChild(document.createTextNode(" minutes"));
    fixedRow.appendChild(fixedWrap);
    durGroup.appendChild(fixedRow);
    const pickRow = el("label");
    pickRow.className = "q-check dur-row dk-check";
    const pickRadio = inputOf("radio");
    pickRadio.name = "det-duration-mode";
    pickRadio.value = "selectable";
    pickRadio.checked = draft.mode === "selectable";
    pickRow.appendChild(pickRadio);
    pickRow.appendChild(document.createTextNode("Invitee picks the length"));
    durGroup.appendChild(pickRow);
    const chips = el("div");
    chips.className = "dur-opts";
    chips.setAttribute("role", "group");
    chips.setAttribute("aria-label", "Lengths invitees can pick");
    for (const min of PICKABLE_DURATIONS) {
      const chip = el("label");
      chip.className = "q-check dk-check";
      const box = inputOf("checkbox");
      box.value = String(min);
      box.checked = draft.allowed.has(min);
      box.addEventListener("change", () => {
        if (box.checked) draft.allowed.add(min); else draft.allowed.delete(min);
      });
      chip.appendChild(box);
      chip.appendChild(document.createTextNode(fmtDuration(min)));
      chips.appendChild(chip);
    }
    durGroup.appendChild(chips);
    const syncDur = () => {
      draft.mode = fixedRadio.checked ? "fixed" : "selectable";
      fixedWrap.hidden = draft.mode !== "fixed";
      chips.hidden = draft.mode !== "selectable";
    };
    fixedRadio.addEventListener("change", syncDur);
    pickRadio.addEventListener("change", syncDur);
    syncDur();
    durField.appendChild(durGroup);
    fieldError(durField, "det-err-duration");
    panel.appendChild(durField);
    const foot = el("div");
    foot.className = "form-actions dk-cluster";
    const note = el("span");
    note.className = "saved-note";
    note.setAttribute("role", "status");
    // Unsaved edits must not vanish on a close: first close arms the
    // verdict, the second goes through — the shared arm grammar.
    let dirty = false, discardArmed = false, disarmTimer = 0;
    panel.addEventListener("input", () => { dirty = true; }, true);
    panel.addEventListener("change", () => { dirty = true; }, true);
    const requestClose = () => {
      if (!dirty) return true;
      if (!discardArmed) {
        discardArmed = true;
        note.textContent = "Unsaved changes. Close again to discard.";
        note.classList.add("error", "visible");
        clearTimeout(disarmTimer);
        disarmTimer = setTimeout(() => {
          discardArmed = false;
          if (note.textContent.startsWith("Unsaved")) {
            note.classList.remove("error", "visible");
            note.textContent = "";
          }
        }, 4000);
        return false;
      }
      return true;
    };
    foot.append(save, close, note);
    panel.appendChild(foot);
    // Every failing field wears its own verdict; firstBad only remembers
    // where the keyboard lands. A `firstBad || flag(...)` short-circuit
    // here left the slug unnamed whenever the name was also bad — the note
    // said "fix the fields" while flagging one of them.
    let firstBad = null;
    const flag = (input, errNode, message) => {
      input.setAttribute("aria-invalid", "true");
      errNode.textContent = message;
      if (!firstBad) firstBad = input;
    };
    const withdraw = (input, errNode) => input.addEventListener("input", () => {
      if (!errNode.textContent) return;
      input.removeAttribute("aria-invalid");
      errNode.textContent = "";
    });
    withdraw(titleInput, titleField.querySelector(".error"));
    withdraw(slugInput, slugField.querySelector(".error"));
    withdraw(fixedInput, durField.querySelector(".error"));
    save.addEventListener("click", async () => {
      save.disabled = true;
      note.classList.remove("error", "visible");
      // The same rules the server enforces, run first so the failing field
      // is named on itself and focus lands on the first offender — the
      // save never flies just to bounce.
      [titleInput, slugInput, fixedInput, pickRadio].forEach((n) => n.removeAttribute("aria-invalid"));
      [titleField, slugField, durField].forEach((f) => { f.querySelector(".error").textContent = ""; });
      // The offender ranking belongs to this attempt alone: a firstBad
      // kept from the last bounce refocused a corrected field and bounced
      // a now-valid save with nothing left to highlight.
      firstBad = null;
      draft.title = titleInput.value.trim();
      draft.slug = slugInput.value.trim();
      const description = descInput.value.trim();
      if (!draft.title) {
        flag(titleInput, titleField.querySelector(".error"), "Give the type a name.");
      }
      if (!draft.slug || /\s/.test(draft.slug) || draft.slug.includes("/")) {
        flag(slugInput, slugField.querySelector(".error"),
          "Use letters, numbers, and hyphens.");
      }
      if (draft.mode === "fixed") {
        const n = Number(fixedInput.value);
        if (!Number.isInteger(n) || n < 1 || n > 180) {
          flag(fixedInput, durField.querySelector(".error"),
            "Set a length between 1 and 180 minutes.");
        } else {
          draft.fixed = n;
        }
      } else if (!draft.allowed.size) {
        flag(pickRadio, durField.querySelector(".error"), "Tick at least one length.");
      }
      if (firstBad) {
        firstBad.focus();
        note.textContent = "Fix the highlighted fields.";
        note.setAttribute("role", "alert");
        note.classList.add("error", "visible");
        save.disabled = false;
        return;
      }
      const payload = {
        title: draft.title, description, slug: draft.slug,
        duration_mode: draft.mode, expected_version: t.version,
        // The location rides with the details: the mode plus the text only
        // for the modes that read it, so an automatic mode never keeps a
        // stale address from an earlier choice.
        location_mode: draft.location_mode,
        location_text: draft.location_mode === "fixed_text" || draft.location_mode === "fixed_url"
          ? locInput.value.trim() : "",
      };
      if (draft.mode === "fixed") payload.fixed_duration_min = draft.fixed;
      else payload.allowed_durations = [...draft.allowed].sort((a, b) => a - b);
      try {
        await call(`/event-types/${t.id}`, {
          method: "PUT",
          body: JSON.stringify(payload),
        });
        note.textContent = "Saved";
        note.classList.add("visible");
        dirty = false;
        setTimeout(() => {
          // Only tear down while this editor is still the open one: an
          // admin who opened another type's editor during the pause must
          // not have it wiped by the trailing table reload.
          if (openEditor && openEditor.editorRow === editorRow) {
            closeEditor();
            // The reload replaced every row; the saved editor's own
            // Details button is where a keyboard admin continues.
            const againIn = () => document.querySelectorAll("#types tbody tr")[rowIndex]
              ?.querySelector('.actions-stack button[data-editor="details"]');
            loadTypes().then(() => { const again = againIn(); if (again) again.focus(); },
              () => { const again = againIn(); if (again) again.focus(); });
          }
        }, 900);
      } catch (err) {
        save.disabled = false;
        if (err.code === "invalid_input" && /The address /.test(err.message)) {
          // The server's collision verdict is the slug field's own error:
          // it wears on the input like the client rules do, the keyboard
          // lands in the field where the fix happens, and the note drops
          // to the same grammar those rules use.
          flag(slugInput, slugField.querySelector(".error"),
            err.message.replace(/\.+$/, ""));
          slugInput.focus();
          note.textContent = "Fix the highlighted fields.";
        } else {
          // Disabling a focused button drops focus to the body; the
          // verdict's own button keeps a keyboard admin in the conversation.
          save.focus();
          note.textContent = `Could not save. ${cap(why(err))}.`;
        }
        note.setAttribute("role", "alert");
        note.classList.add("error", "visible");
      }
    });
    cell.appendChild(panel);
    hostRow.after(editorRow);
    return { row: editorRow, requestClose };
  }

  // --- booking questions editor ---------------------------------------------
  // The questions a visitor answers after picking a time. Everything here is
  // host-owned configuration: labels, answer types, required flags, choice
  // lists, and order, saved as one replacement with the expected version.
  const QUESTION_KINDS = [["text", "Short answer"], ["textarea", "Long text"],
                          ["single_choice", "Single choice"]];

  function normalizeQuestion(raw, index) {
    const limit = Math.min(Math.max(parseInt(raw.max_length, 10) || 2000, 1), 5000);
    return {
      id: raw.id || `q-${index}-${Math.random().toString(36).slice(2, 7)}`,
      label: raw.label || "",
      // A stored type wins; a legacy question with none resolves the way
      // the visitor page resolves it — length decides — so the editor
      // shows, and saves back, the widget the visitor actually gets
      // instead of quietly demoting a 500-character answer to one line.
      type: QUESTION_KINDS.some(([kind]) => kind === raw.type)
        ? raw.type
        : (raw.type == null && limit >= 200 ? "textarea" : "text"),
      required: !!raw.required,
      max_length: limit,
      choices: (raw.choices || []).map((c) => String(c)),
      allow_other: !!raw.allow_other,
    };
  }

  // rerender() rebuilds every card, so keyboard hosts would drop focus to the
  // page after a move or a type switch. Only one editor is ever open, so the
  // Nth .q-card in the document is the Nth question of this editor. A disabled
  // destination (the up button of the first card) swallows focus(), so fall
  // back to the question label instead of dropping focus to the page.
  function refocusCard(index, sel) {
    const card = document.querySelectorAll(".q-card")[index];
    if (!card) return;
    const target = card.querySelector(sel);
    if (target && !target.disabled) { target.focus(); return; }
    const fallback = card.querySelector("input");
    if (fallback) fallback.focus();
  }

  function questionCard(item, index, items, rerender) {
    const card = el("div");
    card.className = "q-card dk-card";
    // Per-card verdict slot: the save pre-flight writes here so a bad
    // config is named on the field it belongs to, not in a footer note.
    const err = el("span");
    err.className = "q-error dk-field-error";
    err.id = `q-err-${item.id}`;
    // Editing the flagged field withdraws the verdict, like the booking form.
    const liveClear = (input) => input.addEventListener("input", () => {
      if (!err.textContent) return;
      err.textContent = "";
      card.querySelectorAll('[aria-invalid="true"]').forEach((n) => n.removeAttribute("aria-invalid"));
    });
    const head = el("div");
    head.className = "q-card-head dk-cluster";
    // Sighted hosts get the same "Question N" anchor the aria-labels speak,
    // so a reorder is visible feedback, not a screen-reader-only event.
    const chip = el("span", `Q${index + 1}`);
    chip.className = "q-index";
    chip.setAttribute("aria-hidden", "true");
    head.appendChild(chip);
    const labelInput = el("input");
    labelInput.value = item.label;
    labelInput.placeholder = "Question visitors see";
    labelInput.setAttribute("aria-label", `Question ${index + 1} label`);
    labelInput.setAttribute("aria-describedby", err.id);
    labelInput.addEventListener("input", () => { item.label = labelInput.value; });
    liveClear(labelInput);
    head.appendChild(labelInput);
    const typeSelect = el("select");
    typeSelect.setAttribute("aria-label", `Question ${index + 1} answer type`);
    for (const [kind, name] of QUESTION_KINDS) typeSelect.appendChild(new Option(name, kind));
    typeSelect.value = item.type;
    typeSelect.addEventListener("change", () => {
      item.type = typeSelect.value;
      rerender();
      refocusCard(index, "select");
    });
    head.appendChild(typeSelect);
    const required = el("label");
    required.className = "q-check dk-check";
    const requiredBox = inputOf("checkbox");
    requiredBox.checked = item.required;
    requiredBox.addEventListener("change", () => { item.required = requiredBox.checked; });
    required.appendChild(requiredBox);
    required.appendChild(document.createTextNode("Required"));
    head.appendChild(required);
    card.appendChild(head);
    if (item.type === "single_choice") {
      const choicesField = el("div");
      choicesField.className = "q-choices";
      const choicesLabel = el("span", "Options (one per line)");
      choicesLabel.className = "hint";
      choicesField.appendChild(choicesLabel);
      const choicesInput = el("textarea");
      choicesInput.rows = Math.max(3, item.choices.length + 1);
      choicesInput.value = item.choices.join("\n");
      choicesInput.setAttribute("aria-label", `Question ${index + 1} options`);
      choicesInput.setAttribute("aria-describedby", err.id);
      choicesInput.addEventListener("input", () => {
        item.choices = choicesInput.value.split("\n");
      });
      liveClear(choicesInput);
      choicesField.appendChild(choicesInput);
      const other = el("label");
      other.className = "q-check dk-check";
      const otherBox = inputOf("checkbox");
      otherBox.checked = item.allow_other;
      otherBox.addEventListener("change", () => { item.allow_other = otherBox.checked; });
      other.appendChild(otherBox);
      other.appendChild(document.createTextNode("Include an \u201cOther\u201d free-text option"));
      choicesField.appendChild(other);
      card.appendChild(choicesField);
    }
    const tail = el("div");
    tail.className = "q-card-tail dk-cluster";
    const limitWrap = el("label");
    limitWrap.className = "q-check dk-check";
    const limitInput = el("input");
    limitInput.type = "number";
    limitInput.min = "1";
    limitInput.max = "5000";
    limitInput.value = String(item.max_length);
    limitInput.setAttribute("aria-label", `Question ${index + 1} maximum answer length`);
    limitInput.setAttribute("aria-describedby", err.id);
    limitInput.addEventListener("input", () => {
      // Zero and negatives must reach the save pre-flight, which flags
      // them on the field; only true garbage falls back to the default.
      // `|| 2000` here silently saved a typed 0 as a 2000 nobody saw.
      const n = parseInt(limitInput.value, 10);
      item.max_length = Number.isNaN(n) ? 2000 : n;
    });
    liveClear(limitInput);
    limitWrap.appendChild(limitInput);
    limitWrap.appendChild(document.createTextNode("Max characters"));
    tail.appendChild(limitWrap);
    const moves = el("div");
    moves.className = "q-card-moves dk-cluster";
    const up = el("button", "↑");
    up.type = "button";
    up.className = "btn sm secondary dk-button dk-button--secondary dk-button--sm";
    up.disabled = index === 0;
    up.addEventListener("click", () => {
      [items[index - 1], items[index]] = [items[index], items[index - 1]];
      rerender();
      refocusCard(index - 1, ".q-card-moves button:nth-child(1)");
    });
    const down = el("button", "↓");
    down.type = "button";
    down.className = "btn sm secondary dk-button dk-button--secondary dk-button--sm";
    down.disabled = index === items.length - 1;
    down.addEventListener("click", () => {
      [items[index + 1], items[index]] = [items[index], items[index + 1]];
      rerender();
      refocusCard(index + 1, ".q-card-moves button:nth-child(2)");
    });
    const remove = el("button", "Remove");
    remove.type = "button";
    remove.className = "btn sm danger dk-button dk-button--danger dk-button--sm";
    remove.addEventListener("click", () => { items.splice(index, 1); rerender(); });
    // "Move question 3 up" names a position, not a question — a screen-reader
    // host hopping these buttons hears numbers with nothing to anchor them.
    // The name carries the question's own label, and follows the typing live
    // since the label input can change without a rerender. An unnamed
    // question falls back to the number the card's Q-chip shows.
    const qName = () => item.label.trim() || `question ${index + 1}`;
    const syncMoves = () => {
      up.setAttribute("aria-label", `Move “${qName()}” up`);
      down.setAttribute("aria-label", `Move “${qName()}” down`);
      remove.setAttribute("aria-label", `Remove “${qName()}”`);
    };
    syncMoves();
    labelInput.addEventListener("input", syncMoves);
    moves.append(up, down, remove);
    tail.appendChild(moves);
    card.appendChild(tail);
    card.appendChild(err);
    return card;
  }

  function openQuestionsEditor(t, hostRow) {
    // The row's position among the type rows: the post-save reload rebuilds
    // the table, and the keyboard must land back on this row's Questions
    // toggle (now collapsed) instead of the top of the document.
    const rowIndex = [...hostRow.parentNode.children].indexOf(hostRow);
    const editorRow = el("tr");
    const cell = el("td");
    cell.colSpan = 5;
    editorRow.appendChild(cell);
    const panel = el("div");
    panel.className = "panel q-editor dk-card";
    panel.setAttribute("aria-label", `Booking questions for ${t.title}`);
    const items = (t.questions || []).map(normalizeQuestion);
    let rerender;
    const save = el("button", "Save questions");
    save.type = "button";
    save.className = "btn dk-button dk-button--primary";
    const close = el("button", "Close");
    close.type = "button";
    close.className = "btn secondary dk-button dk-button--secondary";
    close.addEventListener("click", () => { if (requestClose()) closeEditor(); });
    const list = el("div");
    rerender = () => {
      list.replaceChildren(...items.map((item, i) => questionCard(item, i, items, rerender)));
      if (!items.length) {
        list.appendChild(el("p", "No custom questions."));
      }
    };
    rerender();
    const head = el("div");
    head.className = "panel-head dk-cluster";
    head.appendChild(el("h2", "Booking questions"));
    const add = el("button", "Add question");
    add.type = "button";
    add.className = "btn sm secondary dk-button dk-button--secondary dk-button--sm";
    add.addEventListener("click", () => {
      items.push(normalizeQuestion({}, items.length));
      rerender();
    });
    head.appendChild(add);
    panel.appendChild(head);
    const intro = el("p", "Asked after a visitor picks a time. Answers reach you in the booking email and on the calendar event.");
    intro.className = "hint";
    panel.appendChild(intro);
    panel.appendChild(list);
    const foot = el("div");
    foot.className = "form-actions dk-cluster";
    const note = el("span");
    note.className = "saved-note";
    note.setAttribute("role", "status");
    // Unsaved edits must not vanish on a close. There is no native dialog
    // in this app: the first close attempt arms a verdict ("close again
    // to discard"), the second goes through — the same arm grammar as the
    // danger buttons, expiring after four seconds like they do.
    let dirty = false, discardArmed = false, disarmTimer = 0;
    panel.addEventListener("input", () => { dirty = true; }, true);
    panel.addEventListener("change", () => { dirty = true; }, true);
    const requestClose = () => {
      if (!dirty) return true;
      if (!discardArmed) {
        discardArmed = true;
        note.textContent = "Unsaved changes. Close again to discard.";
        note.classList.add("error", "visible");
        clearTimeout(disarmTimer);
        disarmTimer = setTimeout(() => {
          discardArmed = false;
          if (note.textContent.startsWith("Unsaved")) {
            note.classList.remove("error", "visible");
            note.textContent = "";
          }
        }, 4000);
        return false;
      }
      return true;
    };
    foot.append(save, close, note);
    panel.appendChild(foot);
    save.addEventListener("click", async () => {
      save.disabled = true;
      note.classList.remove("error", "visible");
      // The server bounces a bad config with one positional message in the
      // footer; the same rules run here so the failing card is named on the
      // field itself and keyboard focus lands on the first offender. A card
      // with no label and no options is untouched intent — still dropped
      // below without ceremony.
      let firstBad = null;
      list.querySelectorAll(".q-card").forEach((card, i) => {
        const item = items[i];
        if (!item.label.trim() && !item.choices.some((c) => c.trim())) return;
        const flag = (input, message) => {
          card.querySelector(".q-error").textContent = message;
          input.setAttribute("aria-invalid", "true");
          firstBad = firstBad || input;
        };
        if (!item.label.trim()) {
          return flag(card.querySelector(".q-card-head input"), "Give the question a label.");
        }
        if (item.type === "single_choice" && item.choices.filter((c) => c.trim()).length < 2) {
          const choicesInput = card.querySelector(".q-choices textarea");
          if (choicesInput) return flag(choicesInput, "Enter at least two options, one per line.");
        }
        if (!(item.max_length >= 1 && item.max_length <= 5000)) {
          return flag(card.querySelector(".q-card-tail input"), "Max characters must be between 1 and 5000.");
        }
      });
      if (firstBad) {
        firstBad.focus();
        note.textContent = "Fix the highlighted question cards.";
        note.setAttribute("role", "alert");
        note.classList.add("error", "visible");
        save.disabled = false;
        return;
      }
      const clean = items
        .map((q) => ({ ...q, label: q.label.trim(), choices: q.choices.map((c) => c.trim()).filter(Boolean) }))
        .filter((q) => q.label || q.choices.length);
      try {
        await call(`/event-types/${t.id}`, {
          method: "PUT",
          body: JSON.stringify({ questions: clean, expected_version: t.version }),
        });
        note.textContent = "Saved";
        note.classList.add("visible");
        dirty = false;
        setTimeout(() => {
          // Only tear down while this editor is still the open one: an
          // admin who opened another type's editor during the pause must
          // not have it wiped by the trailing table reload.
          note.classList.remove("visible");
          if (openEditor && openEditor.editorRow === editorRow) {
            closeEditor();
            // The reload replaced every row; the saved editor's own
            // Questions button is where a keyboard admin continues.
            const againIn = () => document.querySelectorAll("#types tbody tr")[rowIndex]
              ?.querySelector('.actions-stack button[data-editor="questions"]');
            loadTypes().then(() => { const again = againIn(); if (again) again.focus(); },
              () => { const again = againIn(); if (again) again.focus(); });
          }
        }, 900);
      } catch (err) {
        save.disabled = false;
        // Disabling a focused button drops focus to the body; putting the
        // keyboard back on the verdict's own button keeps a keyboard admin
        // in the conversation instead of dumping them at the document.
        save.focus();
        note.textContent = `Could not save. ${cap(why(err))}.`;
        note.setAttribute("role", "alert");
        note.classList.add("error", "visible");
      }
    });
    cell.appendChild(panel);
    hostRow.after(editorRow);
    return { row: editorRow, requestClose };
  }

  async function loadBookings() {
    const [data, typeData] = await Promise.all([
      call("/bookings?status=confirmed"),
      Promise.all([hostSettings(), call("/event-types").catch(() => ({}))])
        .then(([, types]) => types),
    ]);
    const titles = new Map((typeData.event_types || []).map((t) => [t.id, t.title]));
    const box = document.getElementById("bookings");
    box.innerHTML = "";
    const bookings = data.bookings || [];
    if (!bookings.length) {
      box.appendChild(emptyPanel("No confirmed bookings"));
      return;
    }
    const { wrap, tbody } = tableView([["When", "col-fit"], ["Type", "col-type"], ["Invitee", "col-name"], ["Status", "col-fit"], ["", "col-actions"]]);
    for (const b of bookings) {
      const row = el("tr");
      const when = el("td", fmtWhen(b.start_iso));
      when.dataset.label = "When";
      row.appendChild(when);
      const type = el("td", titles.get(b.event_type_id) || b.event_type_id);
      type.className = "col-type";
      type.dataset.label = "Type";
      row.appendChild(type);
      const invitee = el("td");
      invitee.className = "col-name";
      invitee.dataset.label = "Invitee";
      const person = el("div");
      person.className = "invitee-main";
      person.appendChild(el("strong", b.invitee_name));
      const email = el("div", b.invitee_email);
      email.className = "cell-break";
      person.appendChild(email);
      invitee.appendChild(person);
      row.appendChild(invitee);
      const status = el("td");
      status.dataset.label = "Status";
      status.appendChild(badge(b.status === "confirmed" ? "ok" : "", cap(b.status)));
      row.appendChild(status);
      const actions = el("td");
      actions.className = "actions";
      const stack = el("div");
      stack.className = "actions-stack dk-cluster";
      const cancel = el("button", "Cancel");
      cancel.className = "btn sm danger dk-button dk-button--danger dk-button--sm";
      // Two-step inline confirm, matching the manage page: the first click
      // arms, the second commits, and the arm expires (or Escape disarms)
      // so a stray double-click cannot cancel a booking.
      const disarm = () => {
        cancel.dataset.armed = "0";
        cancel.classList.remove("armed");
        cancel.textContent = "Cancel";
        cancel.removeAttribute("aria-label");
      };
      // One verdict per row: a repeat failure rewrites the note instead of
      // stacking a crowd of them beside the actions.
      let rowNote = null, rowNoteTimer = 0;
      const showRowNote = (message) => {
        if (!rowNote) {
          rowNote = el("span");
          rowNote.className = "saved-note error visible row-error";
          rowNote.setAttribute("role", "alert");
          actions.appendChild(rowNote);
        }
        rowNote.textContent = message;
        clearTimeout(rowNoteTimer);
        rowNoteTimer = setTimeout(() => { rowNote.remove(); rowNote = null; }, 4000);
      };
      cancel.addEventListener("click", async () => {
        if (cancel.dataset.armed !== "1") {
          cancel.dataset.armed = "1";
          cancel.classList.add("armed");
          cancel.textContent = "Confirm?";
          cancel.setAttribute("aria-label", `Confirm cancel of ${b.reference}`);
          setTimeout(() => { if (cancel.dataset.armed === "1") disarm(); }, 4000);
          return;
        }
        cancel.disabled = true;
        // Same handback as the types table: the reload rebuilds every row,
        // so the keyboard continues on the rebuilt row's own action instead
        // of falling off the page.
        const rowIndex = [...tbody.children].indexOf(row);
        try {
          await call(`/bookings/${b.id}/cancel`, {
            method: "POST",
            body: JSON.stringify({ revision: b.revision, idempotency_key: crypto.randomUUID() }),
          });
          const againIn = () => document.querySelectorAll("#bookings tbody tr")[rowIndex]
            ?.querySelector(".actions-stack button");
          loadBookings().then(() => { const again = againIn(); if (again) again.focus(); },
            () => { cancel.disabled = false; cancel.focus(); });
        } catch (err) {
          disarm();
          cancel.disabled = false;
          // Disabling the focused button drops the keyboard to the body;
          // putting it back on the verdict's own button keeps a keyboard
          // admin in the row they acted on.
          cancel.focus();
          // The verdict belongs to the row the admin acted on — beside the
          // actions, matching the types table — not at the section top,
          // a screen away from a tall table's failing row.
          showRowNote(`Could not cancel that booking. ${cap(why(err))}.`);
        }
      });
      cancel.addEventListener("keydown", (ev) => {
        if (ev.key === "Escape" && cancel.dataset.armed === "1") disarm();
      });
      stack.appendChild(cancel);
      actions.appendChild(stack);
      row.appendChild(actions);
      tbody.appendChild(row);
    }
    box.appendChild(wrap);
  }

  async function loadSettings() {
    const data = await hostSettings();
    // A 200 without a host payload is as dangerous as a failure: rendering
    // it would invite a Save of all-empty settings over the real config.
    if (!data || !data.host) {
      throw new Error("the server returned an empty settings payload");
    }
    const box = document.getElementById("settings");
    box.innerHTML = "";
    const host = data.host || {};
    const card = el("div");
    card.className = "panel settings-card dk-card";
    const form = el("form");
    form.className = "admin-form";
    const fields = [
      ["display_name", "Display name"],
      ["timezone", "Timezone"],
      ["public_base_url", "Public base URL"],
      ["contact_fallback", "Contact fallback", "Shown when booking is paused."],
      ["host_notification_email", "Host notification email"],
    ];
    let zones = [];
    try { zones = JSON.parse(root.dataset.config || "{}").zones || []; } catch (err) { zones = []; }
    for (const [name, label, hint] of fields) {
      const wrap = el("div");
      wrap.className = "field";
      const lab = el("label", label);
      lab.htmlFor = `set-${name}`;
      const input = name === "timezone" ? el("select") : el("input");
      input.id = `set-${name}`;
      input.name = name;
      if (name === "timezone") {
        // A typo in a free-text IANA zone would silently break the schedule;
        // a fixed list cannot be mistyped. Labels speak the booking picker's
        // dialect — the zone plus its current offset — and the list scans in
        // daylight order with the configured zone leading, while each option
        // VALUE stays the bare IANA name the API stores.
        const current = host[name] || "";
        const now = new Date();
        const gmtNames = new Map();
        const gmtName = (zone) => {
          if (!gmtNames.has(zone)) {
            let value = "";
            try {
              value = new Intl.DateTimeFormat("en", {
                timeZone: zone, timeZoneName: "shortOffset",
              }).formatToParts(now).find((p) => p.type === "timeZoneName").value;
            } catch (err) { /* unformattable zone: the bare name still selects */ }
            gmtNames.set(zone, value);
          }
          return gmtNames.get(zone);
        };
        const offsetLabel = (zone) => {
          if (zone === "UTC") return "UTC";
          const m = gmtName(zone).match(/^GMT([+-])(\d{1,2})(?::(\d{2}))?$/);
          return m ? `${zone} (UTC${m[1]}${m[2].padStart(2, "0")}:${m[3] ?? "00"})` : zone;
        };
        const offsetKey = (zone) => {
          const m = gmtName(zone).match(/^GMT([+-])(\d{1,2})(?::(\d{2}))?$/);
          if (!m) return 0;
          return (m[1] === "-" ? -1 : 1) * (Number(m[2]) * 60 + Number(m[3] ?? 0));
        };
        const rest = zones.filter((zone) => zone !== current)
          .sort((a, b) => offsetKey(a) - offsetKey(b) || (a < b ? -1 : 1));
        for (const zone of (current ? [current, ...rest] : rest)) {
          input.appendChild(new Option(offsetLabel(zone), zone));
        }
        input.value = current;
      } else {
        input.value = host[name] || "";
      }
      wrap.appendChild(lab);
      wrap.appendChild(input);
      if (hint) wrap.appendChild(el("span", hint)).className = "hint";
      // The failing field describes its own error, like the booking form:
      // the verdict sits under the input, and typing withdraws the flag.
      const fieldError = el("span");
      fieldError.className = "error dk-field-error";
      fieldError.setAttribute("role", "alert");
      wrap.appendChild(fieldError);
      input.addEventListener("input", () => {
        input.removeAttribute("aria-invalid");
        fieldError.textContent = "";
      });
      form.appendChild(wrap);
    }
    const save = el("button", "Save settings");
    save.type = "submit";
    save.className = "btn dk-button dk-button--primary";
    const note = el("span");
    note.className = "saved-note";
    note.setAttribute("role", "status");
    // Button and verdict live in a .form-actions flex row like every other
    // form here: loose inline children would let a long verdict wrap around
    // the button, splitting the sentence beside and below it.
    const foot = el("div");
    foot.className = "form-actions dk-cluster";
    foot.append(save, note);
    form.appendChild(foot);
    // The same rules the server enforces, run first so the failing field is
    // named on itself and focus lands on the first offender — the save never
    // flies just to bounce. Blank stays legal: an empty notice address means
    // "no notices", not a malformed one.
    function isEmailAddress(value) {
      return value.includes("@") && value.includes(".") && value.length <= 320;
    }
    const RULES = {
      public_base_url: (v) => {
        try { const u = new URL(v); return u.protocol === "http:" || u.protocol === "https:"; }
        catch (err) { return false; }
      },
      contact_fallback: isEmailAddress,
      host_notification_email: isEmailAddress,
    };
    form.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      note.classList.remove("error", "visible");
      note.setAttribute("role", "status");
      fields.forEach(([name]) => {
        const input = form.elements[name];
        input.removeAttribute("aria-invalid");
        input.closest(".field").querySelector(".error").textContent = "";
      });
      let firstBad = null;
      const flag = (input, message) => {
        input.setAttribute("aria-invalid", "true");
        input.closest(".field").querySelector(".error").textContent = message;
        firstBad = firstBad || input;
      };
      fields.forEach(([name]) => {
        const rule = RULES[name];
        const value = form.elements[name].value.trim();
        // The host's name is the one required setting: blank is not "no
        // name", it is every public page losing its host. The booking
        // form's own words keep the grammar one voice across surfaces.
        if (name === "display_name") {
          if (!value) flag(form.elements[name], "This field is required.");
          return;
        }
        if (!rule) return;
        if (value && !rule(value)) {
          flag(form.elements[name], name === "public_base_url"
            ? "Enter a full address starting with https://."
            : "Enter a valid email address.");
        }
      });
      if (firstBad) {
        firstBad.focus();
        note.textContent = "Fix the highlighted fields.";
        note.setAttribute("role", "alert");
        note.classList.add("error", "visible");
        return;
      }
      save.disabled = true;
      const payload = {};
      fields.forEach(([name]) => { payload[name] = form.elements[name].value.trim(); });
      try {
        await call("/settings", { method: "PUT", body: JSON.stringify(payload) });
        settingsCache = null;
        await hostSettings();
        note.textContent = "Saved";
        note.classList.add("visible");
        setTimeout(() => note.classList.remove("visible"), 2400);
      } catch (err) {
        note.textContent = `Could not save. ${cap(why(err))}.`;
        note.setAttribute("role", "alert");
        note.classList.add("error", "visible");
      } finally {
        save.disabled = false;
      }
    });
    card.appendChild(form);
    box.appendChild(card);
  }

  const loaders = { overview: loadOverview, types: loadTypes, bookings: loadBookings, settings: loadSettings };
  document.querySelectorAll("[data-tab]").forEach((b) => {
    b.addEventListener("click", () => show(b.dataset.tab));
  });
  show("overview");
})();
