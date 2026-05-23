/* WMW Reference Formatter — Frontend Logic */

(function () {
  "use strict";

  // ── Element refs ─────────────────────────────────────────────────────────

  const stepEl   = (n) => document.querySelectorAll(".step")[n - 1];
  const connEl   = (n) => document.querySelectorAll(".step-connector")[n - 1];

  const sectionForm    = document.getElementById("section-form");
  const sectionLoading = document.getElementById("section-loading");
  const sectionReview  = document.getElementById("section-review");
  const sectionSuccess = document.getElementById("section-success");

  const formEl          = document.getElementById("process-form");
  const docUrlInput     = document.getElementById("doc-url");
  const styleInput      = document.getElementById("style-search");
  const styleHidden     = document.getElementById("style-id");
  const styleDropdown   = document.getElementById("style-dropdown");
  const formatSelect    = document.getElementById("format-type");
  const linkTitlesCheck = document.getElementById("link-titles");
  const submitBtn       = document.getElementById("submit-btn");

  const progressLog = document.getElementById("progress-log");
  const loadingMsg  = document.getElementById("loading-msg");

  const reviewTitle     = document.getElementById("review-title");
  const reviewStats     = document.getElementById("review-stats");
  const citationList    = document.getElementById("citation-list");
  const nextBtn         = document.getElementById("next-btn");
  const backBtn         = document.getElementById("back-btn");
  const reviewAlert     = document.getElementById("review-alert");

  const successContent   = document.getElementById("success-content");
  const startOverBtn     = document.getElementById("start-over-btn");

  let currentSessionId = null;
  let allStyles = [];

  // ── Step display ──────────────────────────────────────────────────────────

  function showStep(n) {
    [sectionForm, sectionLoading, sectionReview, sectionSuccess].forEach(
      (el) => el && el.classList.add("hidden")
    );

    if (n === 1) {
      sectionForm.classList.remove("hidden");
      setStepActive(1);
    } else if (n === "loading-1") {
      sectionLoading.classList.remove("hidden");
      setStepActive(1);
    } else if (n === "loading-2") {
      sectionLoading.classList.remove("hidden");
      setStepActive(2);
    } else if (n === 2) {
      sectionReview.classList.remove("hidden");
      setStepActive(2);
    } else if (n === 3) {
      sectionSuccess.classList.remove("hidden");
      setStepDone(1);
      setStepDone(2);
      setStepActive(3);
    }
  }

  function setStepActive(n) {
    document.querySelectorAll(".step").forEach((el, i) => {
      el.classList.remove("active", "done");
      if (i + 1 < n) el.classList.add("done");
      if (i + 1 === n) el.classList.add("active");
    });
  }

  function setStepDone(n) {
    const el = stepEl(n);
    if (el) { el.classList.remove("active"); el.classList.add("done"); }
  }

  // ── Style autocomplete ────────────────────────────────────────────────────

  async function loadStyles(q = "") {
    try {
      const res = await fetch(`/api/styles?q=${encodeURIComponent(q)}`);
      allStyles = await res.json();
      renderDropdown(allStyles);
    } catch (_) {}
  }

  function renderDropdown(styles) {
    styleDropdown.innerHTML = "";
    styles.slice(0, 60).forEach((s) => {
      const div = document.createElement("div");
      div.className = "style-option";
      if (s.id === styleHidden.value) div.classList.add("selected");
      div.textContent = s.name;
      div.dataset.id = s.id;
      div.addEventListener("mousedown", (e) => {
        e.preventDefault();
        selectStyle(s);
      });
      styleDropdown.appendChild(div);
    });
  }

  function selectStyle(s) {
    styleInput.value  = s.name;
    styleHidden.value = s.id;
    styleDropdown.classList.remove("open");
  }

  styleInput.addEventListener("focus", () => {
    loadStyles(styleInput.value);
    styleDropdown.classList.add("open");
  });

  styleInput.addEventListener("input", () => {
    loadStyles(styleInput.value);
    styleDropdown.classList.add("open");
    // If user clears the field, reset hidden value
    if (!styleInput.value.trim()) styleHidden.value = "";
  });

  styleInput.addEventListener("blur", () => {
    setTimeout(() => styleDropdown.classList.remove("open"), 150);
    // If text doesn't match any selected style, keep current hidden value
  });

  // ── Progress log ──────────────────────────────────────────────────────────

  const STEPS_1 = [
    "Downloading document from Google Drive…",
    "Parsing citations from document…",
    "Validating sources (CrossRef / PubMed)…",
    "Syncing with Zotero library…",
  ];

  const STEPS_2 = [
    "Generating bibliography…",
    "Building ZoteroRefLinked document…",
    "Building ZoteroCleanCopy document…",
    "Uploading files to Google Drive…",
  ];

  function buildProgressLog(steps) {
    progressLog.innerHTML = "";
    progressLog.classList.add("visible");
    steps.forEach((txt, i) => {
      const line = document.createElement("div");
      line.className = "progress-line pending";
      line.id = `pline-${i}`;
      line.textContent = txt;
      progressLog.appendChild(line);
    });
  }

  function advanceProgress(steps, index, interval = 1800) {
    return new Promise((resolve) => {
      let i = index;
      function tick() {
        if (i >= steps.length) { resolve(); return; }
        // Mark previous done
        if (i > 0) {
          const prev = document.getElementById(`pline-${i - 1}`);
          if (prev) { prev.classList.remove("active"); prev.classList.add("done"); }
        }
        const cur = document.getElementById(`pline-${i}`);
        if (cur) { cur.classList.remove("pending"); cur.classList.add("active"); }
        i++;
        if (i < steps.length) setTimeout(tick, interval);
        else {
          // Mark last as active; resolve signals API returned
          resolve();
        }
      }
      tick();
    });
  }

  function finishProgress(steps) {
    steps.forEach((_, i) => {
      const line = document.getElementById(`pline-${i}`);
      if (line) { line.classList.remove("active", "pending"); line.classList.add("done"); }
    });
  }

  // ── Alert helper ──────────────────────────────────────────────────────────

  function showAlert(container, type, msg) {
    container.className = `alert alert-${type}`;
    container.textContent = msg;
    container.classList.remove("hidden");
  }

  // ── Step 1: Process ───────────────────────────────────────────────────────

  formEl.addEventListener("submit", async (e) => {
    e.preventDefault();

    const docUrl = docUrlInput.value.trim();
    if (!docUrl) { alert("Please enter a Google Docs URL."); return; }
    if (!styleHidden.value) {
      // Default to APA if nothing selected
      styleHidden.value = "apa";
      styleInput.value  = "APA 7th edition";
    }

    showStep("loading-1");
    loadingMsg.textContent = "Processing your document…";
    buildProgressLog(STEPS_1);

    // Start visual ticker (won't wait for API)
    const tickerPromise = advanceProgress(STEPS_1, 0);

    let result;
    try {
      const res = await fetch("/api/process", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          doc_url:     docUrl,
          style_id:    styleHidden.value,
          format_type: formatSelect.value,
          link_titles: linkTitlesCheck.checked,
        }),
      });
      result = await res.json();
      if (!res.ok) throw new Error(result.error || "Unknown error");
    } catch (err) {
      showStep(1);
      showAlert(
        document.getElementById("form-alert"),
        "error",
        err.message || "Processing failed. Check your network and try again."
      );
      return;
    }

    finishProgress(STEPS_1);

    currentSessionId = result.session_id;

    // Handle "no citations" soft warning
    if (result.warning) {
      showStep(1);
      showAlert(document.getElementById("form-alert"), "warning", result.warning);
      return;
    }

    // Render review step
    renderReview(result);
    showStep(2);
  });

  // ── Review step rendering ─────────────────────────────────────────────────

  function renderReview(data) {
    reviewAlert.classList.add("hidden");

    const fmt = data.detected_format === 1
      ? "Format 1 [R]"
      : data.detected_format === 3
        ? "Format 3 [1][2]"
        : "Format 2 (bib-only)";

    reviewTitle.textContent = `Detected ${fmt} · ${data.bib_count || data.citations_found} entries in bibliography`;

    // Stats bar
    const unvCount = data.unverified ? data.unverified.length : 0;
    reviewStats.innerHTML = `
      <div class="stat orange">
        <div class="stat-num">${data.bib_count || data.citations_found}</div>
        <div class="stat-label">Found</div>
      </div>
      <div class="stat">
        <div class="stat-num" style="color:var(--green)">${data.raw_resolved_count || data.resolved_count}</div>
        <div class="stat-label">Resolved</div>
      </div>
      <div class="stat">
        <div class="stat-num" style="color:var(--navy)">${data.resolved_count}</div>
        <div class="stat-label">Unique</div>
      </div>
      <div class="stat red">
        <div class="stat-num">${unvCount}</div>
        <div class="stat-label">Not found</div>
      </div>
    `;

    citationList.innerHTML = "";

    // ── Panel builder helper ───────────────────────────────────────────────
    function makePanel(id, label, count, colorClass, bodyHtml, openByDefault) {
      const wrap = document.createElement("div");
      wrap.className = "review-panel";
      wrap.innerHTML = `
        <div class="review-panel-header ${openByDefault ? "open" : ""}" data-target="panel-body-${id}">
          <span class="panel-label">${label}</span>
          <span class="panel-count ${colorClass}">${count}</span>
          <span class="panel-chevron">${openByDefault ? "▴" : "▾"}</span>
        </div>
        <div class="review-panel-body ${openByDefault ? "open" : ""}" id="panel-body-${id}">
          ${bodyHtml}
        </div>
      `;
      wrap.querySelector(".review-panel-header").addEventListener("click", function () {
        const body = document.getElementById(`panel-body-${id}`);
        const isOpen = body.classList.toggle("open");
        this.classList.toggle("open", isOpen);
        this.querySelector(".panel-chevron").textContent = isOpen ? "▴" : "▾";
      });
      return wrap;
    }

    const rawResolved = data.raw_resolved_preview || data.preview || [];
    const unverified  = data.unverified || [];

    // ── Panel 1: Found in bibliography ────────────────────────────────────
    const bibItems = (data.bib_preview || []).map((b, i) => `
      <div class="citation-item">
        <div class="citation-badge badge-neutral">${i + 1}</div>
        <div class="citation-body">
          <div class="citation-title">${esc(b.text || "(empty entry)")}</div>
          ${b.doi ? `<div class="citation-doi">DOI: ${esc(b.doi)}</div>` : ""}
          ${!b.doi && b.url ? `<div class="citation-doi">${esc(b.url)}</div>` : ""}
        </div>
      </div>`).join("");

    citationList.appendChild(makePanel(
      "bib", "📋 Found in bibliography",
      data.bib_count || data.citations_found,
      "count-neutral", bibItems, false
    ));

    // ── Panel 2: Resolved by Zotero ───────────────────────────────────────
    const resolvedItems = rawResolved.map((ref, i) => `
      <div class="citation-item">
        <div class="citation-badge badge-verified">${i + 1}</div>
        <div class="citation-body">
          <div class="citation-title">${esc(ref.title || "(unknown title)")}</div>
          <div class="citation-meta">${esc([ref.authors, ref.year, ref.journal].filter(Boolean).join(" · "))}</div>
          ${ref.doi ? `<div class="citation-doi">DOI: ${esc(ref.doi)}</div>` : ""}
        </div>
      </div>`).join("");

    citationList.appendChild(makePanel(
      "resolved", "✅ Resolved by Zotero",
      rawResolved.length,
      "count-green", resolvedItems || "<div class='panel-empty'>None resolved yet.</div>", true
    ));

    // ── Panel 3: Final (after deduplication) ──────────────────────────────
    const dedupItems = (data.preview || []).map((ref, i) => `
      <div class="citation-item">
        <div class="citation-badge badge-verified">${i + 1}</div>
        <div class="citation-body">
          <div class="citation-title">${esc(ref.title || "(unknown title)")}</div>
          <div class="citation-meta">${esc([ref.authors, ref.year, ref.journal].filter(Boolean).join(" · "))}</div>
          ${ref.doi ? `<div class="citation-doi">DOI: ${esc(ref.doi)}</div>` : ""}
        </div>
      </div>`).join("");

    citationList.appendChild(makePanel(
      "dedup", "🔗 Final (after deduplication)",
      data.resolved_count,
      "count-navy", dedupItems, false
    ));

    // ── Panel 4: Not found / invalid ──────────────────────────────────────
    if (unverified.length > 0) {
      const notFoundItems = unverified.map((ref) => `
        <div class="citation-item">
          <div class="citation-badge badge-notfound">✕</div>
          <div class="citation-body">
            <div class="citation-title">${esc(ref.raw_text || "(unknown source)")}</div>
            <div class="citation-meta citation-notfound-hint">
              Could not resolve — check the URL or add to Zotero manually
            </div>
            ${ref.url ? `<div class="citation-doi">
              <a href="${esc(ref.url)}" target="_blank" rel="noopener"
                 style="color:var(--orange);text-decoration:underline;">${esc(ref.url)}</a>
            </div>` : ""}
          </div>
        </div>`).join("");

      citationList.appendChild(makePanel(
        "notfound", "❌ Not found / invalid",
        unverified.length,
        "count-red", notFoundItems, true
      ));
    }

    // Format warnings
    if (data.format_warnings && data.format_warnings.length) {
      showAlert(reviewAlert, "warning", data.format_warnings.join(" | "));
    }
  }

  function esc(str) {
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  // ── Back button ───────────────────────────────────────────────────────────

  backBtn && backBtn.addEventListener("click", () => {
    currentSessionId = null;
    document.getElementById("form-alert").classList.add("hidden");
    showStep(1);
  });

  // ── Step 2: Upload ────────────────────────────────────────────────────────

  nextBtn && nextBtn.addEventListener("click", async () => {
    if (!currentSessionId) return;

    showStep("loading-2");
    loadingMsg.textContent = "Formatting and uploading…";
    buildProgressLog(STEPS_2);
    advanceProgress(STEPS_2, 0);

    let result;
    try {
      const res = await fetch("/api/upload", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ session_id: currentSessionId }),
      });
      result = await res.json();
      if (!res.ok) throw new Error(result.error || "Upload failed");
    } catch (err) {
      // Go back to review with error
      showStep(2);
      showAlert(reviewAlert, "error", err.message || "Upload failed. Please try again.");
      return;
    }

    finishProgress(STEPS_2);
    renderSuccess(result);
    showStep(3);
  });

  // ── Success rendering ─────────────────────────────────────────────────────

  function renderSuccess(data) {
    const unv        = data.unverified || [];
    const driveOk    = !data.drive_warning;
    const titleText  = driveOk ? "Done! Files uploaded to Google Drive" : "Done! Files ready for download";

    function fileCard(file, icon, desc) {
      const href = driveOk && file.link ? file.link : file.local_url;
      const target = driveOk && file.link ? 'target="_blank" rel="noopener"' : "";
      const badge  = driveOk && file.link ? "↗" : "⬇";
      return `
        <a class="file-link-card" href="${esc(href)}" ${target}>
          <div class="file-icon">${icon}</div>
          <div class="file-info">
            <div class="file-name">${esc(file.name)}</div>
            <div class="file-desc">${desc}</div>
          </div>
          <div class="file-size">${file.size_kb} KB</div>
          <div class="file-arrow">${badge}</div>
        </a>`;
    }

    successContent.innerHTML = `
      <div class="success-icon">
        <svg viewBox="0 0 24 24"><polyline points="20 6 9 17 4 12"/></svg>
      </div>
      <div class="success-title">${titleText}</div>
      <div class="success-sub">
        Original: <strong>${esc(data.orig_filename || "")}</strong> &nbsp;·&nbsp;
        ${data.elapsed}s &nbsp;·&nbsp; ${data.citations_resolved} citation(s) formatted
      </div>

      ${data.drive_warning ? `<div class="alert alert-warning" style="margin-bottom:16px;">${esc(data.drive_warning)}</div>` : `
      <div class="folder-row">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/>
        </svg>
        Saved to: <strong>${esc(data.folder_name || "My Drive")}</strong>
      </div>`}

      <div class="file-links">
        ${fileCard(data.ref_linked, "🔗", "In-text citations hyperlinked to bibliography")}
        ${fileCard(data.clean_copy, "📄", "Study titles hyperlinked to DOI / source URL")}
      </div>

      ${
        unv.length > 0
          ? `
        <div class="collapsible-trigger" id="unv-trigger">
          ⚠ ${unv.length} unverified source(s) — could not auto-resolve
          <span class="chevron">▾</span>
        </div>
        <div class="collapsible-body" id="unv-body">
          ${unv.map((u) => `<div class="unverified-item">${esc(u.raw_text || u.url || "(unknown)")}</div>`).join("")}
        </div>
      `
          : ""
      }
    `;

    // Wire collapsible
    const trigger = document.getElementById("unv-trigger");
    const body    = document.getElementById("unv-body");
    if (trigger && body) {
      trigger.addEventListener("click", () => {
        trigger.classList.toggle("open");
        body.classList.toggle("open");
      });
    }
  }

  // ── Start over ────────────────────────────────────────────────────────────

  startOverBtn && startOverBtn.addEventListener("click", () => {
    currentSessionId = null;
    formEl.reset();
    styleInput.value  = "APA 7th edition";
    styleHidden.value = "apa";
    document.getElementById("form-alert").classList.add("hidden");
    showStep(1);
  });

  // ── Init ──────────────────────────────────────────────────────────────────

  showStep(1);
  loadStyles();  // pre-load full list on page load

})();
