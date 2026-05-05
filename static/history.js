document.addEventListener("DOMContentLoaded", () => {
    const tbody = document.getElementById("history-body");
    const countEl = document.getElementById("history-count");
    
    // Stats elements
    const statScrapes = document.getElementById("stat-scrapes");
    const statGrants = document.getElementById("stat-grants");
    const statPages = document.getElementById("stat-pages");
    const statTokens = document.getElementById("stat-tokens");

    // Modal elements
    const modal = document.getElementById("detail-modal");
    const modalBody = document.getElementById("modal-body");
    const modalClose = document.getElementById("modal-close");

    // ── Number Formatter ────────────────────────────────────
    const fmt = new Intl.NumberFormat('en-US');

    // ── Load History ────────────────────────────────────────
    const loadHistory = async () => {
        try {
            // Load stats
            const statsRes = await fetch("/api/history/stats");
            const statsData = await statsRes.json();
            if (statsData.success && statsData.stats) {
                const s = statsData.stats;
                statScrapes.textContent = fmt.format(s.total_scrapes || 0);
                statGrants.textContent = fmt.format(s.total_grants || 0);
                statPages.textContent = fmt.format(s.total_pages || 0);
                statTokens.textContent = fmt.format(s.total_tokens || 0);
            }

            // Load records
            const res = await fetch("/api/history");
            const data = await res.json();
            renderTable(data.records || []);
        } catch (e) {
            console.error("Failed to fetch history", e);
        }
    };

    const renderTable = (records) => {
        countEl.textContent = records.length;
        if (records.length === 0) {
            tbody.innerHTML = `
                <tr>
                    <td colspan="8">
                        <div class="empty-state">
                            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                                <circle cx="11" cy="11" r="8"></circle>
                                <line x1="21" y1="21" x2="16.65" y2="16.65"></line>
                            </svg>
                            <p>No scraping history yet.</p>
                        </div>
                    </td>
                </tr>`;
            return;
        }

        tbody.innerHTML = records.map(r => {
            const date = new Date(r.created_at);
            const timeStr = date.toLocaleString([], {
                month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit'
            });

            // Domain extraction for display
            let domain = r.source_url;
            try {
                domain = new URL(r.source_url).hostname.replace('www.', '');
            } catch (e) {}

            const methodClass = r.extraction_method.startsWith("ai") ? "status-upcoming" : "status-open";
            const methodDisplay = r.extraction_method.replace("ai-", "AI: ").replace("pattern-matching", "Pattern Match");

            // Store details as data attribute
            const detailsJson = JSON.stringify(r.ai_details || []).replace(/"/g, '&quot;');
            const errorsJson = JSON.stringify(r.errors || []).replace(/"/g, '&quot;');

            return `
            <tr>
                <td>
                    <div class="org-name" title="${esc(r.source_url)}">${esc(domain)}</div>
                    <div style="font-size: 0.7rem; color: var(--text-tertiary); max-width: 200px; overflow: hidden; text-overflow: ellipsis;">
                        ${esc(r.source_url)}
                    </div>
                </td>
                <td>${fmt.format(r.pages_scraped)}</td>
                <td>${fmt.format(r.grants_found)}</td>
                <td><span class="status-badge ${methodClass}">${esc(methodDisplay)}</span></td>
                <td>
                    ${r.total_tokens > 0 ? 
                        `<a href="#" class="view-tokens-link" data-details="${detailsJson}">
                            ${fmt.format(r.total_tokens)} <span style="font-size:0.7em;color:var(--text-tertiary)">(${r.ai_calls} calls)</span>
                         </a>` 
                        : '<span style="color:var(--text-tertiary)">0</span>'
                    }
                </td>
                <td>${r.duration_sec.toFixed(1)}s</td>
                <td>${timeStr}</td>
                <td class="actions-cell">
                    ${r.errors && r.errors.length > 0 ? 
                        `<button class="view-errors-btn link-action" style="background:none;border:none;cursor:pointer;color:var(--amber-600)" data-errors="${errorsJson}">Errors</button>` 
                        : ''
                    }
                    <button class="delete-action" data-id="${r.id}" title="Delete">
                        <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                            <polyline points="3 6 5 6 21 6"></polyline>
                            <path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"></path>
                        </svg>
                    </button>
                </td>
            </tr>`;
        }).join("");

        // Attach event listeners for delete
        document.querySelectorAll(".delete-action").forEach(b => {
            b.addEventListener("click", async (e) => {
                const id = e.currentTarget.dataset.id;
                try {
                    await fetch(`/api/history/${id}`, { method: "DELETE" });
                    loadHistory();
                } catch (err) { console.error("Delete failed", err); }
            });
        });

        // Attach event listeners for modals
        document.querySelectorAll(".view-tokens-link").forEach(a => {
            a.addEventListener("click", (e) => {
                e.preventDefault();
                const details = JSON.parse(e.currentTarget.dataset.details || "[]");
                showDetailsModal(details);
            });
        });

        document.querySelectorAll(".view-errors-btn").forEach(btn => {
            btn.addEventListener("click", (e) => {
                const errors = JSON.parse(e.currentTarget.dataset.errors || "[]");
                showErrorsModal(errors);
            });
        });
    };

    // ── Modals ──────────────────────────────────────────────
    const showDetailsModal = (details) => {
        if (!details || details.length === 0) return;
        
        let html = '<div class="ai-details-list">';
        details.forEach((d, i) => {
            html += `
                <div class="ai-detail-item">
                    <div class="ai-detail-header">
                        <strong>Call ${i + 1}</strong>: <span class="badge" style="background:var(--purple-50);color:var(--purple-600)">${esc(d.provider)} / ${esc(d.model)}</span>
                    </div>
                    <div class="ai-detail-grid">
                        <div class="ai-detail-stat">
                            <span>Prompt Tokens</span>
                            <strong>${fmt.format(d.prompt_tokens)}</strong>
                        </div>
                        <div class="ai-detail-stat">
                            <span>Completion Tokens</span>
                            <strong>${fmt.format(d.completion_tokens)}</strong>
                        </div>
                        <div class="ai-detail-stat">
                            <span>Total Tokens</span>
                            <strong>${fmt.format(d.total_tokens)}</strong>
                        </div>
                    </div>
                </div>
            `;
        });
        html += '</div>';
        
        modalBody.innerHTML = html;
        document.querySelector('.modal-header h3').textContent = 'AI Usage Details';
        modal.classList.add('active');
    };

    const showErrorsModal = (errors) => {
        if (!errors || errors.length === 0) return;
        
        let html = '<ul class="error-list">';
        errors.forEach(err => {
            html += `<li>${esc(err)}</li>`;
        });
        html += '</ul>';
        
        modalBody.innerHTML = html;
        document.querySelector('.modal-header h3').textContent = 'Extraction Errors';
        modal.classList.add('active');
    };

    modalClose.addEventListener("click", () => {
        modal.classList.remove("active");
    });

    modal.addEventListener("click", (e) => {
        if (e.target === modal) modal.classList.remove("active");
    });

    // ── Escape helper (XSS protection) ──────────────────────
    const esc = (s) => {
        if (!s) return "";
        const d = document.createElement("div");
        d.textContent = String(s);
        return d.innerHTML;
    };

    // ── Other Actions ───────────────────────────────────────
    document.getElementById("refresh-btn").addEventListener("click", loadHistory);
    document.getElementById("clear-btn").addEventListener("click", async () => {
        if (confirm("Delete all scrape history? This action cannot be undone.")) {
            try {
                await fetch("/api/history", { method: "DELETE" });
                loadHistory();
            } catch (err) { console.error("Clear failed", err); }
        }
    });

    loadHistory();
});
