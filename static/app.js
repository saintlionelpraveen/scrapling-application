document.addEventListener("DOMContentLoaded", () => {
    const form = document.getElementById("scrape-form");
    const btn = document.getElementById("scrape-btn");
    const tbody = document.getElementById("grants-body");
    const countEl = document.getElementById("grant-count");
    const urlInput = document.getElementById("target-url");
    const pageLimitInput = document.getElementById("page-limit");
    const pageHint = document.getElementById("page-hint");

    // ── Page Discovery ──────────────────────────────────────
    let discoverTimer = null;
    let discoverController = null;

    const discoverPages = async (url) => {
        if (discoverController) discoverController.abort();
        discoverController = new AbortController();

        pageHint.className = "label-hint loading";
        pageHint.innerHTML = `<span class="hint-spinner"></span> Detecting…`;

        try {
            const res = await fetch("/api/discover", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ url }),
                signal: discoverController.signal,
            });
            const data = await res.json();

            if (data.success) {
                const pages = data.pagination_pages;
                const content = data.content_pages;

                // Use the larger of pagination pages and content pages as limit
                const maxPages = Math.max(pages, content, 1);

                // Update input constraints
                pageLimitInput.setAttribute("max", maxPages);
                pageLimitInput.placeholder = maxPages;

                // Clamp current value if it exceeds the discovered max
                const current = parseInt(pageLimitInput.value, 10);
                if (current > maxPages) pageLimitInput.value = maxPages;

                // Build descriptive hint text — always show the exact max
                pageHint.className = "label-hint success";
                if (pages > 1 && pages >= content) {
                    pageHint.textContent = `${pages} pages detected`;
                } else if (content > 0) {
                    pageHint.textContent = `${content} linked pages`;
                } else {
                    pageHint.textContent = `1 page`;
                }
            } else {
                pageLimitInput.placeholder = "1";
                pageHint.className = "label-hint error";
                pageHint.textContent = "Could not detect";
            }
        } catch (err) {
            if (err.name === "AbortError") return;
            pageLimitInput.placeholder = "1";
            pageHint.className = "label-hint error";
            pageHint.textContent = "Detection failed";
        }
    };

    const isValidUrl = (str) => {
        try {
            const u = new URL(str);
            return u.protocol === "http:" || u.protocol === "https:";
        } catch { return false; }
    };

    // Debounced: fires 800ms after the user stops typing
    urlInput.addEventListener("input", () => {
        clearTimeout(discoverTimer);
        const url = urlInput.value.trim();
        if (!url || !isValidUrl(url)) {
            pageHint.className = "label-hint";
            pageHint.textContent = "";
            pageLimitInput.placeholder = "1";
            pageLimitInput.setAttribute("max", "1000");
            return;
        }
        discoverTimer = setTimeout(() => discoverPages(url), 800);
    });

    // Also trigger on blur for paste-then-tab
    urlInput.addEventListener("blur", () => {
        clearTimeout(discoverTimer);
        const url = urlInput.value.trim();
        if (url && isValidUrl(url) && !pageHint.classList.contains("success")) {
            discoverPages(url);
        }
    });

    // ── Load Grants ─────────────────────────────────────────
    const loadGrants = async () => {
        try {
            const res = await fetch("/api/grants");
            const data = await res.json();
            renderTable(data.grants);
        } catch (e) {
            console.error("Failed to fetch grants", e);
        }
    };

    const renderTable = (grants) => {
        countEl.textContent = grants.length;
        if (grants.length === 0) {
            tbody.innerHTML = `
                <tr>
                    <td colspan="6">
                        <div class="empty-state">
                            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                                <circle cx="11" cy="11" r="8"></circle>
                                <line x1="21" y1="21" x2="16.65" y2="16.65"></line>
                            </svg>
                            <p>No data extracted yet.</p>
                        </div>
                    </td>
                </tr>`;
            return;
        }

        tbody.innerHTML = grants.map(g => {
            const s = (g.status || "N/A").toLowerCase();
            let statusClass = "status-na";
            if (s === "open") statusClass = "status-open";
            else if (s === "closed") statusClass = "status-closed";
            else if (s === "upcoming") statusClass = "status-upcoming";

            return `
            <tr>
                <td><div class="org-name">${esc(g.organization)}</div></td>
                <td>${esc(g.amount)}</td>
                <td>${esc(g.country)}</td>
                <td>${esc(g.deadline)}</td>
                <td><span class="status-badge ${statusClass}">${esc(g.status || "N/A")}</span></td>
                <td class="actions-cell">
                    ${g.url && g.url !== "N/A" ? `<a href="${esc(g.url)}" target="_blank" rel="noopener" class="link-action">View ↗</a>` : ""}
                    <button class="delete-action" data-id="${g.id}" title="Delete">
                        <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                            <polyline points="3 6 5 6 21 6"></polyline>
                            <path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"></path>
                        </svg>
                    </button>
                </td>
            </tr>`;
        }).join("");

        document.querySelectorAll(".delete-action").forEach(b => {
            b.addEventListener("click", async (e) => {
                const id = e.currentTarget.dataset.id;
                try {
                    await fetch(`/api/grants/${id}`, { method: "DELETE" });
                    loadGrants();
                } catch (err) { console.error("Delete failed", err); }
            });
        });
    };

    // ── Escape helper (XSS protection) ──────────────────────
    const esc = (s) => {
        if (!s) return "";
        const d = document.createElement("div");
        d.textContent = String(s);
        return d.innerHTML;
    };

    // ── Scrape Handler ──────────────────────────────────────
    form.addEventListener("submit", async (e) => {
        e.preventDefault();
        const url = urlInput.value.trim();
        const maxAllowed = parseInt(pageLimitInput.getAttribute("max"), 10) || 500;
        let page_limit = parseInt(pageLimitInput.value, 10) || 1;
        const ai_model = document.getElementById("ai-model").value;

        // Clamp to valid range before sending
        if (page_limit > maxAllowed) page_limit = maxAllowed;
        if (page_limit < 0) page_limit = 0;
        pageLimitInput.value = page_limit;

        btn.classList.add("loading");
        btn.disabled = true;

        tbody.innerHTML = Array(3).fill(0).map(() => `
            <tr>
                <td><div class="skeleton" style="width:80%"></div></td>
                <td><div class="skeleton" style="width:50%"></div></td>
                <td><div class="skeleton" style="width:55%"></div></td>
                <td><div class="skeleton" style="width:45%"></div></td>
                <td><div class="skeleton" style="width:56px;height:16px;border-radius:99px"></div></td>
                <td class="actions-cell"><div class="skeleton" style="width:28px;height:28px;border-radius:4px;display:inline-block"></div></td>
            </tr>
        `).join("");

        try {
            const response = await fetch("/api/scrape", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ url, page_limit, ai_model, api_key: "" }),
            });
            const data = await response.json();
            if (!response.ok) throw new Error(data.detail || "Scrape failed");
            await loadGrants();
        } catch (err) {
            alert("Extraction failed: " + err.message);
            loadGrants();
        } finally {
            btn.classList.remove("loading");
            btn.disabled = false;
        }
    });

    // ── Other Actions ───────────────────────────────────────
    document.getElementById("refresh-btn").addEventListener("click", loadGrants);
    document.getElementById("clear-btn").addEventListener("click", async () => {
        if (confirm("Delete all extracted data? This action cannot be undone.")) {
            try {
                await fetch("/api/grants", { method: "DELETE" });
                loadGrants();
            } catch (err) { console.error("Clear failed", err); }
        }
    });

    loadGrants();
});
