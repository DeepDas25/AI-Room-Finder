(() => {
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

  const EQUIPMENT_LIST = [
    "AC",
    "Smartboard",
    "Projector",
    "Computers",
    "Wi-Fi",
    "Power sockets",
  ];

  const resultsPanel = $("#results");
  const resultsTitle = $("#results-title");
  const resultsMeta = $("#results-meta");
  const parsedSlotsEl = $("#parsed-slots");
  const resultsList = $("#results-list");
  const busyList = $("#busy-list");
  const busyHeading = $("#busy-heading");
  const resultsEmpty = $("#results-empty");
  const resultsError = $("#results-error");
  const clarification = $("#clarification");
  const nlpInput = $("#nlp-input");
  const nlpSubmit = $("#nlp-submit");
  const refNowInput = $("#reference-now");

  // Default date setup (local calendar date)
  const today = new Date();
  const defaultDate = [
    today.getFullYear(),
    String(today.getMonth() + 1).padStart(2, "0"),
    String(today.getDate()).padStart(2, "0"),
  ].join("-");

  $$('input[type="date"]').forEach((el) => {
    if (!el.value) el.value = defaultDate;
  });

  $("#reset-clock").addEventListener("click", () => {
    refNowInput.value = "";
  });

  // Sticky topbar & subtle background parallax
  const topbar = $(".topbar");
  const atmo = $("#atmosphere");
  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  window.addEventListener("scroll", () => {
    topbar.classList.toggle("is-scrolled", window.scrollY > 8);
  });

  if (atmo && !reduceMotion) {
    window.addEventListener(
      "pointermove",
      (ev) => {
        const xPx = ((ev.clientX / window.innerWidth) - 0.5) * -18;
        const yPx = ((ev.clientY / window.innerHeight) - 0.5) * -14;
        atmo.style.setProperty("--px", `${xPx.toFixed(1)}px`);
        atmo.style.setProperty("--py", `${yPx.toFixed(1)}px`);
      },
      { passive: true }
    );
  }

  // Example NLP chips
  $$("#example-chips button").forEach((btn) => {
    btn.addEventListener("click", () => {
      nlpInput.value = btn.dataset.query;
      nlpInput.focus();
      $("#nlp-form").requestSubmit();
    });
  });

  // Tool tabs
  function activateTab(tabName) {
    $$(".tab").forEach((t) => {
      const on = t.dataset.tab === tabName;
      t.classList.toggle("is-active", on);
      t.setAttribute("aria-selected", on ? "true" : "false");
    });
    $$(".tool-panel").forEach((panel) => {
      const on = panel.dataset.panel === tabName;
      panel.hidden = !on;
      panel.classList.toggle("is-active", on);
    });
  }

  $$(".tab").forEach((tab) => {
    tab.addEventListener("click", () => activateTab(tab.dataset.tab));
  });

  function escapeHtml(str) {
    return String(str)
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;");
  }

  function normalizeTime(value) {
    return value ? String(value).slice(0, 5) : "";
  }

  function weekdayName(isoDate) {
    if (!isoDate) return "";
    const d = new Date(`${isoDate}T12:00:00`);
    if (Number.isNaN(d.getTime())) return "";
    return d.toLocaleDateString("en-US", { weekday: "long" });
  }

  async function postJSON(url, body) {
    const res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    let data;
    try {
      data = await res.json();
    } catch (_) {
      throw new Error(`Server error (${res.status}). Refresh the page and try again.`);
    }
    if (!res.ok || data.status === "ERROR") {
      const err = new Error(data.error_message || `Request failed (${res.status})`);
      err.payload = data;
      throw err;
    }
    return data;
  }

  function showResultsShell(title, meta = "") {
    resultsPanel.hidden = false;
    resultsTitle.textContent = title;
    resultsMeta.textContent = meta;
    parsedSlotsEl.hidden = true;
    parsedSlotsEl.innerHTML = "";
    resultsList.innerHTML = "";
    busyList.innerHTML = "";
    busyHeading.hidden = true;
    busyList.hidden = true;
    resultsEmpty.hidden = true;
    resultsError.hidden = true;
    clarification.hidden = true;
    clarification.innerHTML = "";
    resultsPanel.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  $("#clear-results").addEventListener("click", () => {
    resultsPanel.hidden = true;
  });

  function renderParsedSlots(queryObj, slotsObj) {
    const src = queryObj || slotsObj;
    if (!src) return;
    const pills = [];
    if (src.date) {
      const wd = weekdayName(src.date);
      pills.push(`Date: ${src.date}${wd ? ` (${wd})` : ""}`);
    }
    if (src.start_time && src.end_time) {
      pills.push(`Window: ${src.start_time}–${src.end_time}`);
    }
    if (src.filter_building) pills.push(`Only in: ${src.filter_building}`);
    if (src.preferred_building) pills.push(`Near (A*): ${src.preferred_building}`);
    if (src.min_capacity && Number(src.min_capacity) > 0) {
      pills.push(`Min seats: ${src.min_capacity}`);
    }
    if (src.required_room_type) pills.push(`Type: ${src.required_room_type}`);
    if (src.required_equipment && src.required_equipment.length) {
      pills.push(`Equipment: ${src.required_equipment.join(", ")}`);
    }
    if (!pills.length) return;

    parsedSlotsEl.hidden = false;
    parsedSlotsEl.innerHTML =
      `<span class="parsed-label">AI interpreted</span>` +
      pills.map((p) => `<span class="slot-chip">${escapeHtml(p)}</span>`).join("");
  }

  function renderBusy(busy) {
    busyList.innerHTML = "";
    if (!busy || !busy.length) {
      busyHeading.hidden = true;
      busyList.hidden = true;
      return;
    }
    busyHeading.hidden = false;
    busyList.hidden = false;
    busyHeading.textContent = `Booked in this slot (${busy.length})`;
    const frag = document.createDocumentFragment();
    busy.forEach((item) => {
      const row = document.createElement("article");
      row.className = "result-row is-busy";
      row.innerHTML = `
        <div>
          <div class="room-id">${escapeHtml(item.room_number || "—")}</div>
          <div class="room-meta">${escapeHtml(item.start_time || "")}–${escapeHtml(item.end_time || "")}${
            item.semester ? ` · ${escapeHtml(item.semester)}` : ""
          }</div>
        </div>
        <div class="room-meta">${escapeHtml((item.subject || "Scheduled class").slice(0, 100))}</div>
        <div class="row-end">
          <span class="tag tag-busy">Booked</span>
          <button type="button" class="mini-action" data-schedule-room="${escapeHtml(item.room_number)}">Schedule</button>
        </div>
      `;
      frag.appendChild(row);
    });
    busyList.appendChild(frag);
  }

  function renderRooms(rooms, { title = "Recommendations", meta = "", busy = [], queryObj = null, slotsObj = null } = {}) {
    const freeCount = rooms.length;
    const busyCount = (busy || []).length;
    showResultsShell(title, meta || `${freeCount} free · ${busyCount} booked`);
    renderParsedSlots(queryObj, slotsObj);
    renderBusy(busy);

    if (!rooms.length) {
      resultsEmpty.hidden = false;
      return;
    }

    const frag = document.createDocumentFragment();
    rooms.forEach((room, index) => {
      const row = document.createElement("article");
      row.className = "result-row";

      const left = document.createElement("div");
      left.innerHTML = `
        <div class="room-id">${index === 0 ? '<span class="best-pill">Best</span>' : ""}${escapeHtml(room.room_number || "—")}</div>
        <div class="room-meta">${escapeHtml(room.building || "")}${
          room.campus_node ? ` · Block ${escapeHtml(room.campus_node)}` : " · Unmapped"
        }</div>
      `;

      const mid = document.createElement("div");
      mid.className = "room-tags";
      if (room.room_type) {
        const t = document.createElement("span");
        t.className = "tag";
        t.textContent = room.room_type;
        mid.appendChild(t);
      }
      if (room.capacity != null) {
        const cap = document.createElement("span");
        cap.className = "tag tag-cap";
        cap.textContent = `${room.capacity} seats`;
        mid.appendChild(cap);
      }
      if (room.equipment) {
        String(room.equipment)
          .split(",")
          .map((e) => e.trim())
          .filter(Boolean)
          .forEach((eq) => {
            const span = document.createElement("span");
            span.className = "tag";
            span.textContent = eq;
            mid.appendChild(span);
          });
      }

      const right = document.createElement("div");
      right.className = "row-end";

      const dist = document.createElement("div");
      dist.className = "distance";
      if (room.walking_distance != null) {
        dist.innerHTML = `${room.walking_distance} m${
          room.walking_route && room.walking_route.length
            ? `<small>${escapeHtml(room.walking_route.join(" → "))}</small>`
            : ""
        }`;
      } else {
        dist.innerHTML = `<small>Available</small>`;
      }
      right.appendChild(dist);

      const btns = document.createElement("div");
      btns.className = "row-btns";
      if (room.walking_route && room.walking_route.length) {
        const routeBtn = document.createElement("button");
        routeBtn.type = "button";
        routeBtn.className = "mini-action";
        routeBtn.textContent = "Show route";
        routeBtn.addEventListener("click", () => {
          highlightRoute(room.walking_route, room.walking_distance);
          $("#campus").scrollIntoView({ behavior: "smooth", block: "start" });
        });
        btns.appendChild(routeBtn);
      }
      const schedBtn = document.createElement("button");
      schedBtn.type = "button";
      schedBtn.className = "mini-action";
      schedBtn.dataset.scheduleRoom = room.room_number;
      schedBtn.textContent = "Schedule";
      btns.appendChild(schedBtn);

      right.appendChild(btns);
      row.append(left, mid, right);
      frag.appendChild(row);
    });
    resultsList.appendChild(frag);
  }

  // Event delegation for schedule buttons inside results/timetable
  document.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-schedule-room]");
    if (btn) {
      openRoomSchedule(btn.dataset.scheduleRoom);
    }
  });

  // NLP search
  $("#nlp-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const query = nlpInput.value.trim();
    if (!query) return;

    nlpSubmit.disabled = true;
    nlpSubmit.textContent = "Searching…";
    try {
      const payload = {
        query,
        include_unmapped_buildings: $("#nlp-include-unmapped").checked,
      };
      if (refNowInput.value) {
        payload.reference_now = refNowInput.value;
      }
      const data = await postJSON("/api/nlp", payload);

      if (data.status === "NEEDS_CLARIFICATION") {
        showResultsShell("Clarification needed");
        clarification.hidden = false;
        clarification.innerHTML = `<strong>${escapeHtml(data.clarification_prompt || "Which building?")}</strong>`;
        const opts = document.createElement("div");
        opts.className = "clarification-options";
        (data.options || []).forEach((opt) => {
          const b = document.createElement("button");
          b.type = "button";
          b.textContent = opt;
          b.addEventListener("click", () => {
            const replaced = query.replace(
              /\b(?:in\s+this\s+building|this\s+building|in\s+here|here|my\s+building|current\s+building)\b/i,
              `in ${opt}`
            );
            nlpInput.value = replaced === query ? `${query} in ${opt}` : replaced;
            $("#nlp-form").requestSubmit();
          });
          opts.appendChild(b);
        });
        clarification.appendChild(opts);
        return;
      }

      const slots = data.parsed_slots || {};
      const qObj = data.query || null;
      const d = (qObj && qObj.date) || slots.date;
      const st = (qObj && qObj.start_time) || slots.start_time;
      const et = (qObj && qObj.end_time) || slots.end_time;

      const metaParts = [];
      if (d) {
        const wd = weekdayName(d);
        metaParts.push(wd ? `${d} (${wd})` : d);
      }
      if (st && et) metaParts.push(`${st}–${et}`);
      if (wdIsWeekend(d)) {
        metaParts.push("weekend (Mon–Fri timetable)");
      }
      metaParts.push(`${data.recommendations?.length || 0} free`);
      metaParts.push(`${(data.busy || []).length} booked`);

      renderRooms(data.recommendations || [], {
        title: "Natural Language Results",
        meta: metaParts.join(" · "),
        busy: data.busy || [],
        queryObj: qObj,
        slotsObj: slots,
      });

      // If results carry an A* walking route, preview the top route on the campus map
      const firstRoute = (data.recommendations || []).find((r) => r.walking_route && r.walking_route.length);
      if (firstRoute) {
        highlightRoute(firstRoute.walking_route, firstRoute.walking_distance);
      }
    } catch (err) {
      showResultsShell("Search error");
      resultsError.hidden = false;
      resultsError.textContent = err.message;
    } finally {
      nlpSubmit.disabled = false;
      nlpSubmit.textContent = "Find rooms";
    }
  });

  function wdIsWeekend(isoDate) {
    const wd = weekdayName(isoDate);
    return wd === "Saturday" || wd === "Sunday";
  }

  // Recommend form
  $("#panel-recommend").addEventListener("submit", async (e) => {
    e.preventDefault();
    const form = e.currentTarget;
    const fd = new FormData(form);
    const equipment = $$('#recommend-equipment input[type="checkbox"]:checked').map((c) => c.value);
    const body = {
      date: fd.get("date"),
      start_time: normalizeTime(fd.get("start_time")),
      end_time: normalizeTime(fd.get("end_time")),
      min_capacity: Number(fd.get("min_capacity") || 0),
      preferred_building: fd.get("preferred_building") || null,
      filter_building: fd.get("filter_building") || null,
      required_room_type: fd.get("required_room_type") || null,
      required_equipment: equipment,
      include_unmapped_buildings: Boolean(fd.get("include_unmapped_buildings")),
    };
    try {
      const data = await postJSON("/api/recommend", body);
      const day = weekdayName(body.date);
      renderRooms(data.recommendations || [], {
        title: "Recommended Rooms",
        meta: `${body.date} (${day}) · ${body.start_time}–${body.end_time} · ${data.count || 0} free · ${(data.busy || []).length} booked`,
        busy: data.busy || [],
        queryObj: body,
      });
      const firstRoute = (data.recommendations || []).find((r) => r.walking_route && r.walking_route.length);
      if (firstRoute) {
        highlightRoute(firstRoute.walking_route, firstRoute.walking_distance);
      }
    } catch (err) {
      showResultsShell("Recommendation error");
      resultsError.hidden = false;
      resultsError.textContent = err.message;
    }
  });

  // Availability form
  $("#panel-availability").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.currentTarget);
    const body = {
      date: fd.get("date"),
      start_time: normalizeTime(fd.get("start_time")),
      end_time: normalizeTime(fd.get("end_time")),
      min_capacity: Number(fd.get("min_capacity") || 0),
      building: fd.get("building") || null,
    };
    try {
      const data = await postJSON("/api/availability", body);
      const day = weekdayName(body.date);
      renderRooms(data.rooms || [], {
        title: "Available Rooms",
        meta: `${body.date} (${day}) · ${body.start_time}–${body.end_time} · ${data.count || 0} free · ${(data.busy || []).length} booked`,
        busy: data.busy || [],
      });
    } catch (err) {
      showResultsShell("Availability error");
      resultsError.hidden = false;
      resultsError.textContent = err.message;
    }
  });

  // A* Route form & interactive SVG map
  const routeStartSel = $("#route-start");
  const routeGoalSel = $("#route-goal");

  async function runRouteQuery(start, goal) {
    const out = $("#route-output");
    try {
      const data = await postJSON("/api/route", { start, goal });
      out.hidden = false;
      const hops = data.path.length > 1 ? `${data.path.length - 1} hop${data.path.length > 2 ? "s" : ""}` : "Same building";
      out.innerHTML = `
        <div class="route-path">${escapeHtml(data.path.join(" → "))}</div>
        <p class="tool-hint">${data.total_distance} metres · ${hops} · A* optimal path</p>
      `;
      highlightRoute(data.path, data.total_distance);
    } catch (err) {
      out.hidden = false;
      out.innerHTML = `<p class="status-bad">${escapeHtml(err.message)}</p>`;
    }
  }

  $("#panel-route").addEventListener("submit", async (e) => {
    e.preventDefault();
    runRouteQuery(routeStartSel.value, routeGoalSel.value);
  });

  $("#swap-route").addEventListener("click", () => {
    const tmp = routeStartSel.value;
    routeStartSel.value = routeGoalSel.value;
    routeGoalSel.value = tmp;
    runRouteQuery(routeStartSel.value, routeGoalSel.value);
  });

  let mapClickStart = null;
  $$(".campus-svg .map-node").forEach((nodeEl) => {
    const handlePick = () => {
      const code = nodeEl.dataset.node;
      if (!mapClickStart) {
        mapClickStart = code;
        $$(".campus-svg .map-node").forEach((g) => g.classList.remove("is-selected"));
        nodeEl.classList.add("is-selected");
        $("#route-highlight").textContent = `Start selected: ${code} — now click a destination building on the map.`;
      } else {
        const start = mapClickStart;
        const goal = code;
        mapClickStart = null;
        $$(".campus-svg .map-node").forEach((g) => g.classList.remove("is-selected"));
        routeStartSel.value = start;
        routeGoalSel.value = goal;
        runRouteQuery(start, goal);
      }
    };
    nodeEl.addEventListener("click", handlePick);
    nodeEl.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter" || ev.key === " ") {
        ev.preventDefault();
        handlePick();
      }
    });
  });

  function highlightRoute(path, distance = null) {
    $$(".campus-svg .edges line").forEach((line) => line.classList.remove("is-active"));
    $$(".campus-svg .map-node").forEach((g) => g.classList.remove("is-active"));
    (path || []).forEach((node) => {
      const g = $(`.campus-svg [data-node="${node}"]`);
      if (g) g.classList.add("is-active");
    });
    for (let i = 0; i < (path || []).length - 1; i += 1) {
      const a = path[i];
      const b = path[i + 1];
      const edge =
        $(`.campus-svg [data-edge="${a}-${b}"]`) ||
        $(`.campus-svg [data-edge="${b}-${a}"]`);
      if (edge) edge.classList.add("is-active");
    }
    if (path && path.length) {
      const distTxt = distance != null ? ` (${distance} m)` : "";
      $("#route-highlight").textContent = `Active A* route: ${path.join(" → ")}${distTxt}`;
    }
  }

  // CSP Allocator
  const sessionList = $("#session-list");

  function createSessionCard({
    session_id = "Session-1",
    date = defaultDate,
    start_time = "11:00",
    end_time = "11:50",
    expected_students = 40,
    required_room_type = "",
    required_equipment = [],
  } = {}) {
    const card = document.createElement("div");
    card.className = "session-card";
    const eqSet = new Set(required_equipment.map((e) => e.toLowerCase()));

    card.innerHTML = `
      <div class="session-card-head">
        <strong>Session Request</strong>
        <button type="button" class="remove-session" title="Remove session">Remove</button>
      </div>
      <div class="session-fields">
        <label>Session ID
          <input type="text" name="session_id" value="${escapeHtml(session_id)}" required />
        </label>
        <label>Date
          <input type="date" name="date" value="${escapeHtml(date)}" required />
        </label>
        <label>Expected students
          <input type="number" name="expected_students" min="0" value="${Number(expected_students)}" />
        </label>
        <label>Start
          <input type="time" name="start_time" value="${escapeHtml(start_time)}" required />
        </label>
        <label>End
          <input type="time" name="end_time" value="${escapeHtml(end_time)}" required />
        </label>
        <label>Room type
          <select name="required_room_type">
            <option value="" ${required_room_type === "" ? "selected" : ""}>Any</option>
            <option value="Classroom" ${required_room_type === "Classroom" ? "selected" : ""}>Classroom</option>
            <option value="Computer Lab" ${required_room_type === "Computer Lab" ? "selected" : ""}>Computer Lab</option>
            <option value="Seminar Room" ${required_room_type === "Seminar Room" ? "selected" : ""}>Seminar Room</option>
          </select>
        </label>
      </div>
      <div class="session-equip">
        <span>Equipment:</span>
        ${EQUIPMENT_LIST.map(
          (eq) =>
            `<label><input type="checkbox" name="req_eq" value="${escapeHtml(eq)}" ${
              eqSet.has(eq.toLowerCase()) ? "checked" : ""
            } />${escapeHtml(eq)}</label>`
        ).join("")}
      </div>
    `;

    $(".remove-session", card).addEventListener("click", () => {
      if (sessionList.children.length > 1) {
        card.remove();
      }
    });
    return card;
  }

  function loadSessions(items) {
    sessionList.innerHTML = "";
    items.forEach((item) => sessionList.appendChild(createSessionCard(item)));
  }

  loadSessions([
    {
      session_id: "CS301_Lab",
      date: "2026-08-10",
      start_time: "11:00",
      end_time: "11:50",
      expected_students: 45,
      required_room_type: "Computer Lab",
      required_equipment: ["Computers", "Projector"],
    },
    {
      session_id: "MATH101_Lec",
      date: "2026-08-10",
      start_time: "11:00",
      end_time: "11:50",
      expected_students: 75,
      required_room_type: "Classroom",
      required_equipment: ["Smartboard", "AC"],
    },
  ]);

  $("#preset-demo").addEventListener("click", () => {
    loadSessions([
      {
        session_id: "CS301_Lab",
        date: "2026-08-10",
        start_time: "11:00",
        end_time: "11:50",
        expected_students: 45,
        required_room_type: "Computer Lab",
        required_equipment: ["Computers", "Projector"],
      },
      {
        session_id: "MATH101_Lec",
        date: "2026-08-10",
        start_time: "11:00",
        end_time: "11:50",
        expected_students: 75,
        required_room_type: "Classroom",
        required_equipment: ["Smartboard", "AC"],
      },
    ]);
  });

  $("#preset-tb").addEventListener("click", () => {
    loadSessions([
      { session_id: "Batch_A_75", date: "2026-08-10", start_time: "09:00", end_time: "09:50", expected_students: 75, required_room_type: "Classroom", required_equipment: ["Smartboard", "AC"] },
      { session_id: "Batch_B_75", date: "2026-08-10", start_time: "09:00", end_time: "09:50", expected_students: 75, required_room_type: "Classroom", required_equipment: ["Smartboard", "AC"] },
      { session_id: "Batch_C_75", date: "2026-08-10", start_time: "09:00", end_time: "09:50", expected_students: 75, required_room_type: "Classroom", required_equipment: ["Smartboard", "AC"] },
    ]);
  });

  $("#add-session").addEventListener("click", () => {
    sessionList.appendChild(
      createSessionCard({
        session_id: `Session-${sessionList.children.length + 1}`,
        date: "2026-08-10",
      })
    );
  });

  $("#run-allocate").addEventListener("click", async () => {
    const sessions = [...sessionList.querySelectorAll(".session-card")].map((card) => ({
      session_id: $('[name="session_id"]', card).value,
      date: $('[name="date"]', card).value,
      start_time: normalizeTime($('[name="start_time"]', card).value),
      end_time: normalizeTime($('[name="end_time"]', card).value),
      expected_students: Number($('[name="expected_students"]', card).value || 0),
      required_room_type: $('[name="required_room_type"]', card).value || null,
      required_equipment: $$('[name="req_eq"]:checked', card).map((c) => c.value),
    }));

    const out = $("#allocate-output");
    try {
      const data = await postJSON("/api/allocate", { sessions });
      out.hidden = false;
      const metricsHtml = renderMetrics(data.metrics);
      if (data.status === "SUCCESS") {
        const rows = Object.entries(data.allocations || {})
          .map(
            ([id, alloc]) => `
            <div class="alloc-row">
              <div>
                <strong>${escapeHtml(id)}</strong>
                <div class="alloc-sub">${escapeHtml(alloc.date || "")} · ${escapeHtml(alloc.time_slot || "")}</div>
              </div>
              <div style="text-align:right">
                <strong>${escapeHtml(alloc.room_number)}</strong>
                <div class="alloc-sub">${escapeHtml(alloc.building || "")} · ${alloc.capacity ?? "—"} seats · ${escapeHtml(alloc.room_type || "")}</div>
              </div>
            </div>`
          )
          .join("");
        out.innerHTML = `<p class="status-ok">Conflict-free CSP allocation found</p>${rows}${metricsHtml}`;
      } else if (data.status === "INFEASIBLE") {
        out.innerHTML = `<p class="status-bad">Infeasible allocation</p><p class="tool-hint">${escapeHtml(
          data.reason || "No conflict-free assignment found."
        )}</p>${metricsHtml}`;
      } else {
        out.innerHTML = `<p class="status-bad">${escapeHtml(data.error_message || "Failed")}</p>`;
      }
    } catch (err) {
      out.hidden = false;
      out.innerHTML = `<p class="status-bad">${escapeHtml(err.message)}</p>`;
    }
  });

  function renderMetrics(metrics) {
    if (!metrics) return "";
    const items = [];
    if (metrics.sessions_count != null) items.push(`Sessions: ${metrics.sessions_count}`);
    if (metrics.recursive_calls != null) items.push(`Search nodes: ${metrics.recursive_calls}`);
    if (metrics.backtracks != null) items.push(`Backtracks: ${metrics.backtracks}`);
    if (metrics.forward_checking_prunings != null) items.push(`FC prunings: ${metrics.forward_checking_prunings}`);
    if (metrics.time_ms != null) items.push(`Time: ${metrics.time_ms} ms`);
    if (!items.length) return "";
    return `<div class="metrics-strip">${items.map((m) => `<span class="metric-chip">${escapeHtml(m)}</span>`).join("")}</div>`;
  }

  // Timetable Explorer
  async function loadTimetable() {
    const form = $("#timetable-filter-form");
    const fd = new FormData(form);
    const params = new URLSearchParams();
    for (const [k, v] of fd.entries()) {
      if (String(v).trim()) params.set(k, String(v).trim());
    }
    const container = $("#timetable-results");
    const countEl = $("#timetable-count");
    container.innerHTML = `<p class="tool-hint" style="padding:0.75rem 0;">Loading timetable…</p>`;
    try {
      const res = await fetch(`/api/timetable?${params.toString()}`);
      const data = await res.json();
      if (data.status !== "SUCCESS") throw new Error(data.error_message || "Failed");
      countEl.textContent = `Showing ${data.entries.length} of ${data.total} matching timetable entries`;
      if (!data.entries.length) {
        container.innerHTML = `<p class="tool-hint" style="padding:0.75rem 0;">No timetable entries match these filters.</p>`;
        return;
      }
      container.innerHTML = `
        <table class="tt-table">
          <thead>
            <tr>
              <th>Day</th>
              <th>Time</th>
              <th>Room</th>
              <th>Subject / Course</th>
              <th>Batch</th>
            </tr>
          </thead>
          <tbody>
            ${data.entries
              .map(
                (e) => `
              <tr>
                <td>${escapeHtml(e.day || "")}</td>
                <td>${escapeHtml(e.start_time || "")}–${escapeHtml(e.end_time || "")}</td>
                <td><button type="button" class="tt-room-btn" data-schedule-room="${escapeHtml(e.room_number)}">${escapeHtml(e.room_number)}</button></td>
                <td>${escapeHtml(e.subject || "—")}</td>
                <td>${escapeHtml([e.semester, e.section].filter(Boolean).join(" · ") || "—")}</td>
              </tr>`
              )
              .join("")}
          </tbody>
        </table>
      `;
    } catch (err) {
      container.innerHTML = `<p class="status-bad">${escapeHtml(err.message)}</p>`;
    }
  }

  $("#load-timetable").addEventListener("click", loadTimetable);
  $("#timetable-filter-form").addEventListener("submit", (e) => {
    e.preventDefault();
    loadTimetable();
  });

  // Room Inventory Browser
  let allRooms = [];
  let activeBuildingFilter = "";

  async function loadInventory() {
    const grid = $("#room-grid");
    const countEl = $("#inventory-count");
    grid.innerHTML = `<p class="room-meta">Loading campus rooms…</p>`;
    try {
      const res = await fetch("/api/rooms");
      const data = await res.json();
      if (data.status !== "SUCCESS") throw new Error(data.error_message || "Failed");
      allRooms = data.rooms || [];
      renderInventory();
    } catch (err) {
      countEl.textContent = "Error";
      grid.innerHTML = `<p class="error-banner">${escapeHtml(err.message)}</p>`;
    }
  }

  function renderInventory() {
    const grid = $("#room-grid");
    const countEl = $("#inventory-count");
    const q = ($("#room-search").value || "").trim().toLowerCase();
    const typeFilter = $("#room-type-filter").value;

    const filtered = allRooms.filter((r) => {
      if (activeBuildingFilter === "UNMAPPED") {
        if (r.campus_node !== null) return false;
      } else if (activeBuildingFilter && r.campus_node !== activeBuildingFilter) {
        return false;
      }
      if (typeFilter && r.room_type !== typeFilter) return false;
      if (q) {
        const hay = `${r.room_number} ${r.building} ${r.room_type} ${r.equipment} ${(r.aliases || []).join(" ")}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    countEl.textContent = `${filtered.length} of ${allRooms.length} physical rooms`;
    grid.innerHTML = "";
    if (!filtered.length) {
      grid.innerHTML = `<p class="empty">No rooms match your filter.</p>`;
      return;
    }

    const frag = document.createDocumentFragment();
    filtered.forEach((room) => {
      const tile = document.createElement("button");
      tile.type = "button";
      tile.className = "room-tile";
      tile.dataset.scheduleRoom = room.room_number;

      const eqTags = String(room.equipment || "")
        .split(",")
        .map((e) => e.trim())
        .filter(Boolean)
        .slice(0, 4)
        .map((e) => `<span class="tag">${escapeHtml(e)}</span>`)
        .join("");

      const nodeLabel = room.campus_node || "Unmapped";
      const aliasNote = room.aliases && room.aliases.length ? ` · alias ${room.aliases.join(", ")}` : "";

      tile.innerHTML = `
        <div class="room-tile-top">
          <strong>${escapeHtml(room.room_number)}</strong>
          <span class="node-badge ${room.campus_node ? "" : "is-unmapped"}">${escapeHtml(nodeLabel)}</span>
        </div>
        <div class="room-tile-meta">${escapeHtml(room.room_type || "")} · ${room.capacity ?? "—"} seats${escapeHtml(aliasNote)}</div>
        <div class="room-tile-tags">${eqTags}</div>
        <div class="room-tile-foot">
          <span>${room.booking_count} weekly slots</span>
          <span>View schedule →</span>
        </div>
      `;
      frag.appendChild(tile);
    });
    grid.appendChild(frag);
  }

  $$("#building-filter-pills .filter-pill").forEach((pill) => {
    pill.addEventListener("click", () => {
      activeBuildingFilter = pill.dataset.building;
      $$("#building-filter-pills .filter-pill").forEach((p) =>
        p.classList.toggle("is-active", p === pill)
      );
      renderInventory();
    });
  });

  $("#room-search").addEventListener("input", renderInventory);
  $("#room-type-filter").addEventListener("change", renderInventory);

  // Room Weekly Schedule Modal
  const modal = $("#schedule-modal");
  const modalTitle = $("#modal-room-title");
  const modalMeta = $("#modal-room-meta");
  const modalTags = $("#modal-room-tags");
  const modalBody = $("#modal-schedule-body");

  async function openRoomSchedule(roomNumber) {
    modal.hidden = false;
    modalTitle.textContent = roomNumber;
    modalMeta.textContent = "Loading weekly schedule…";
    modalTags.innerHTML = "";
    modalBody.innerHTML = "";

    try {
      const res = await fetch(`/api/room/${encodeURIComponent(roomNumber)}/schedule`);
      const data = await res.json();
      if (data.status !== "SUCCESS") throw new Error(data.error_message || "Failed to load schedule");

      const rm = data.room;
      const aliasText = rm.aliases && rm.aliases.length ? ` · Aliases: ${rm.aliases.join(", ")}` : "";
      modalMeta.textContent = `${rm.building || ""}${rm.campus_node ? ` (Node ${rm.campus_node})` : ""}${aliasText}`;

      const tags = [];
      if (rm.room_type) tags.push(rm.room_type);
      if (rm.capacity) tags.push(`${rm.capacity} seats`);
      if (rm.equipment) {
        rm.equipment.split(",").map((e) => e.trim()).filter(Boolean).forEach((e) => tags.push(e));
      }
      modalTags.innerHTML = tags.map((t) => `<span class="tag">${escapeHtml(t)}</span>`).join("");

      if (!data.entries.length) {
        modalBody.innerHTML = `<p class="tool-hint">No recurring timetable bookings found for this room — available across weekdays.</p>`;
        return;
      }

      const byDay = {};
      data.entries.forEach((entry) => {
        const day = entry.day || "Other";
        if (!byDay[day]) byDay[day] = [];
        byDay[day].push(entry);
      });

      modalBody.innerHTML = Object.entries(byDay)
        .map(
          ([day, items]) => `
          <div class="day-group">
            <h4>${escapeHtml(day)} (${items.length})</h4>
            ${items
              .map(
                (it) => `
              <div class="sched-item">
                <span class="sched-time">${escapeHtml(it.start_time)}–${escapeHtml(it.end_time)}</span>
                <span class="sched-info">
                  ${escapeHtml(it.subject || "Scheduled session")}
                  ${it.semester || it.section ? ` — ${escapeHtml([it.semester, it.section].filter(Boolean).join(" "))}` : ""}
                  ${it.effective_start_date ? ` (${escapeHtml(it.effective_start_date)} to ${escapeHtml(it.effective_end_date)})` : ""}
                </span>
              </div>`
              )
              .join("")}
          </div>`
        )
        .join("");
    } catch (err) {
      modalBody.innerHTML = `<p class="status-bad">${escapeHtml(err.message)}</p>`;
    }
  }

  $("#modal-close").addEventListener("click", () => {
    modal.hidden = true;
  });
  modal.addEventListener("click", (e) => {
    if (e.target === modal) modal.hidden = true;
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !modal.hidden) modal.hidden = true;
  });

  // Initial loads
  loadInventory();
  loadTimetable();
})();
