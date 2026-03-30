const state = {
    runs: [],
    selectedRunId: null,
    selectedProjectId: null,
    refreshTimer: null,
    trendMetricKey: "summary.ml_smell_total",
    trendSelectedCommitHash: null,
};

async function fetchJSON(url, options = {}) {
    const response = await fetch(url, options);
    const data = await response.json();
    if (!response.ok) {
        throw new Error(data.detail || "Request failed");
    }
    return data;
}

async function deleteResource(url, confirmationMessage) {
    if (!window.confirm(confirmationMessage)) {
        return false;
    }
    await fetchJSON(url, { method: "DELETE" });
    return true;
}

function statusBadge(status) {
    const normalized = String(status || "unknown").toLowerCase();
    return `<span class="status-badge ${normalized}">${String(status || "unknown").replace("_", " ")}</span>`;
}

function escapeHtml(value) {
    return String(value ?? "")
        .replaceAll("&", "&amp;")
        .replaceAll("<", "&lt;")
        .replaceAll(">", "&gt;")
        .replaceAll('"', "&quot;")
        .replaceAll("'", "&#39;");
}

function sumValues(obj = {}) {
    return Object.values(obj).reduce((acc, value) => acc + Number(value || 0), 0);
}

function shortHash(commitHash) {
    return commitHash ? commitHash.slice(0, 8) : "n/a";
}

function formatDate(value) {
    if (!value) return "n/a";
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
}

function createFrequencyTable(entries) {
    const rows = Object.entries(entries || {})
        .sort((a, b) => b[1] - a[1])
        .map(([name, value]) => `<tr><td>${name}</td><td>${value}</td></tr>`)
        .join("");
    if (!rows) {
        return `<p class="metric-caption">No findings yet.</p>`;
    }
    return `
        <table>
            <thead>
                <tr><th>Item</th><th>Frequency</th></tr>
            </thead>
            <tbody>${rows}</tbody>
        </table>
    `;
}

function getPiePalette(theme) {
    const palettes = {
        ml: ["#d35d2f", "#ef8f5c", "#f3c9ac", "#1e6b63", "#4e9087", "#8ab8b2", "#7d5f49"],
        pythonic: ["#1e6b63", "#3e8b82", "#6daea8", "#9ccdc7", "#d0a44c", "#e0bc72", "#efe0ae"],
        refactorable: ["#d0a44c", "#dfbc72", "#ecd49b", "#7d5f49", "#9f7c61", "#c0a17e", "#e7d0b6"],
        pythonSpecific: ["#9f2d20", "#bf5638", "#d97f56", "#e8a67f", "#746b5e", "#9e9487", "#cfc4b6"],
    };
    return palettes[theme] || palettes.ml;
}

function polarToCartesian(centerX, centerY, radius, angleInDegrees) {
    const angleInRadians = ((angleInDegrees - 90) * Math.PI) / 180;
    return {
        x: centerX + radius * Math.cos(angleInRadians),
        y: centerY + radius * Math.sin(angleInRadians),
    };
}

function describePieSlice(centerX, centerY, radius, startAngle, endAngle) {
    const start = polarToCartesian(centerX, centerY, radius, endAngle);
    const end = polarToCartesian(centerX, centerY, radius, startAngle);
    const largeArcFlag = endAngle - startAngle <= 180 ? "0" : "1";
    return [
        `M ${centerX} ${centerY}`,
        `L ${start.x} ${start.y}`,
        `A ${radius} ${radius} 0 ${largeArcFlag} 0 ${end.x} ${end.y}`,
        "Z",
    ].join(" ");
}

function createPieChart(entries, theme) {
    const palette = getPiePalette(theme);
    const positiveEntries = Object.entries(entries || {})
        .map(([name, value]) => [name, Number(value || 0)])
        .filter(([, value]) => value > 0)
        .sort((a, b) => b[1] - a[1]);

    if (!positiveEntries.length) {
        return `
            <div class="pie-empty-state">
                <span>No non-zero findings to plot.</span>
            </div>
        `;
    }

    const chartEntries = positiveEntries.slice(0, 6);
    const otherTotal = positiveEntries.slice(6).reduce((sum, [, value]) => sum + value, 0);
    if (otherTotal > 0) {
        chartEntries.push(["Other", otherTotal]);
    }

    const total = chartEntries.reduce((sum, [, value]) => sum + value, 0);
    const slices = [];
    const legendItems = [];
    let startAngle = 0;

    chartEntries.forEach(([name, value], index) => {
        const percentage = total === 0 ? 0 : (value / total) * 100;
        const endAngle = startAngle + (percentage / 100) * 360;
        const color = palette[index % palette.length];
        const path = percentage >= 99.999
            ? `<circle cx="100" cy="100" r="82" fill="${color}"></circle>`
            : `<path d="${describePieSlice(100, 100, 82, startAngle, endAngle)}" fill="${color}"></path>`;
        slices.push(path);
        legendItems.push(`
            <li>
                <span class="pie-legend-swatch" style="background:${color}"></span>
                <span class="pie-legend-label">${escapeHtml(name)}</span>
                <strong>${percentage.toFixed(1)}%</strong>
            </li>
        `);
        startAngle = endAngle;
    });

    return `
        <div class="pie-chart-layout">
            <div class="pie-chart-shell">
                <svg viewBox="0 0 200 200" class="pie-chart" aria-label="Pie chart distribution">
                    ${slices.join("")}
                    <circle cx="100" cy="100" r="22" fill="#fffaf1"></circle>
                    <text x="100" y="96" text-anchor="middle" class="pie-chart-total-label">Total</text>
                    <text x="100" y="116" text-anchor="middle" class="pie-chart-total-value">${total}</text>
                </svg>
            </div>
            <ul class="pie-legend">
                ${legendItems.join("")}
            </ul>
        </div>
    `;
}

function createFrequencyPanel(entries, options = {}) {
    const rows = Object.entries(entries || {}).sort((a, b) => b[1] - a[1]);
    if (!rows.length) {
        return `<p class="metric-caption">No findings yet.</p>`;
    }
    return `
        <div class="frequency-panel">
            <div class="frequency-chart-card">
                ${createPieChart(Object.fromEntries(rows), options.theme)}
            </div>
            <div class="frequency-table-card">
                ${createFrequencyTable(Object.fromEntries(rows))}
            </div>
        </div>
    `;
}

function createCommitTable(commits) {
    if (!commits.length) {
        return `<p class="metric-caption">No commit results available yet.</p>`;
    }
    const rows = commits
        .slice()
        .reverse()
        .map((commit) => `
            <tr>
                <td>${commit.commit_index}</td>
                <td><code>${shortHash(commit.commit_hash)}</code></td>
                <td>${formatDate(commit.committed_at)}</td>
                <td>${commit.message || ""}</td>
                <td>${commit.summary.ml_smell_total || 0}</td>
                <td>${commit.summary.pythonic_total || 0}</td>
                <td>${commit.summary.refactorable_total || 0}</td>
                <td>${commit.control_metrics.complexity || 0}</td>
            </tr>
        `)
        .join("");
    return `
        <table>
            <thead>
                <tr>
                    <th>#</th>
                    <th>Commit</th>
                    <th>Date</th>
                    <th>Message</th>
                    <th>ML Smells</th>
                    <th>Pythonic</th>
                    <th>Refactorable</th>
                    <th>Complexity</th>
                </tr>
            </thead>
            <tbody>${rows}</tbody>
        </table>
    `;
}

function createGranularTable(columns, rows) {
    if (!rows.length) {
        return `<p class="metric-caption">No commit-level observations available yet.</p>`;
    }
    const header = columns.map((column) => `<th>${escapeHtml(column)}</th>`).join("");
    const body = rows
        .map((row) => `
            <tr>
                ${columns.map((column) => `<td>${escapeHtml(row[column])}</td>`).join("")}
            </tr>
        `)
        .join("");
    return `
        <table class="granular-table">
            <thead><tr>${header}</tr></thead>
            <tbody>${body}</tbody>
        </table>
    `;
}

function getTrendMetricOptions() {
    return [
        { key: "summary.ml_smell_total", label: "ML smell total", color: "#d35d2f" },
        { key: "summary.pythonic_total", label: "Pythonic total", color: "#1e6b63" },
        { key: "summary.refactorable_total", label: "Refactorable total", color: "#d0a44c" },
        { key: "summary.python_specific_total", label: "Python-specific total", color: "#9f2d20" },
        { key: "control_metrics.complexity", label: "Complexity", color: "#5c4b8a" },
        { key: "control_metrics.loc", label: "LOC", color: "#355c7d" },
        { key: "control_metrics.nloc", label: "NLOC", color: "#6c8d38" },
        { key: "control_metrics.functions", label: "Functions", color: "#7a5230" },
        { key: "control_metrics.classes", label: "Classes", color: "#a8682a" },
        { key: "control_metrics.files", label: "Files", color: "#557a95" },
    ];
}

function getNestedValue(object, path) {
    return path.split(".").reduce((current, segment) => current && current[segment], object);
}

function getActiveTrendMetric() {
    return getTrendMetricOptions().find((option) => option.key === state.trendMetricKey) || getTrendMetricOptions()[0];
}

function ensureTrendControls(commits) {
    const select = document.getElementById("trend-metric-select");
    if (!select) return;
    const options = getTrendMetricOptions();
    select.innerHTML = options.map((option) => `
        <option value="${option.key}" ${option.key === state.trendMetricKey ? "selected" : ""}>${option.label}</option>
    `).join("");
    select.onchange = () => {
        state.trendMetricKey = select.value;
        state.trendSelectedCommitHash = commits.length ? commits[commits.length - 1].commit_hash : null;
        renderTrendChart(commits);
    };
}

function hideTrendTooltip() {
    const tooltip = document.getElementById("trend-tooltip");
    if (!tooltip) return;
    tooltip.classList.add("hidden");
}

function showTrendTooltip(content, x, y) {
    const tooltip = document.getElementById("trend-tooltip");
    if (!tooltip) return;
    tooltip.innerHTML = content;
    tooltip.style.left = `${x}px`;
    tooltip.style.top = `${y}px`;
    tooltip.classList.remove("hidden");
}

function renderTrendPeakList(commits, metricOption) {
    const container = document.getElementById("trend-peak-list");
    if (!container) return;
    const ranked = commits
        .map((commit) => ({
            commit,
            value: Number(getNestedValue(commit, metricOption.key) || 0),
        }))
        .sort((a, b) => b.value - a.value)
        .slice(0, 5);
    container.innerHTML = ranked.map(({ commit, value }) => `
        <button
            type="button"
            class="trend-peak-button ${commit.commit_hash === state.trendSelectedCommitHash ? "active" : ""}"
            data-commit-hash="${commit.commit_hash}"
        >
            <strong>#${commit.commit_index}</strong><br>
            <small>${metricOption.label}: ${value}</small>
        </button>
    `).join("");
    container.querySelectorAll(".trend-peak-button").forEach((button) => {
        button.addEventListener("click", () => {
            state.trendSelectedCommitHash = button.dataset.commitHash;
            renderTrendChart(commits);
        });
    });
}

function renderTrendDetail(commits, metricOption) {
    const container = document.getElementById("trend-detail");
    if (!container) return;
    const selectedCommit = commits.find((commit) => commit.commit_hash === state.trendSelectedCommitHash) || commits[commits.length - 1];
    if (!selectedCommit) {
        container.innerHTML = `<p class="metric-caption">No commit selected.</p>`;
        return;
    }
    const metricValue = Number(getNestedValue(selectedCommit, metricOption.key) || 0);
    container.innerHTML = `
        <div class="trend-detail-card">
            <span>Selected Commit</span>
            <strong>#${selectedCommit.commit_index} · ${shortHash(selectedCommit.commit_hash)}</strong>
        </div>
        <div class="trend-detail-card">
            <span>${metricOption.label}</span>
            <strong>${metricValue}</strong>
        </div>
        <div class="trend-detail-card">
            <span>Date</span>
            <strong>${formatDate(selectedCommit.committed_at)}</strong>
        </div>
        <div class="trend-detail-card">
            <span>Message</span>
            <strong>${escapeHtml(selectedCommit.message || "n/a")}</strong>
        </div>
        <div class="trend-detail-card">
            <span>ML / Pythonic / Refactorable</span>
            <strong>${selectedCommit.summary.ml_smell_total || 0} / ${selectedCommit.summary.pythonic_total || 0} / ${selectedCommit.summary.refactorable_total || 0}</strong>
        </div>
        <div class="trend-detail-card">
            <span>Control Metrics</span>
            <strong>LOC ${selectedCommit.control_metrics.loc || 0} · Complexity ${selectedCommit.control_metrics.complexity || 0}</strong>
        </div>
    `;
    const summaryChip = document.getElementById("trend-summary-chip");
    if (summaryChip) {
        summaryChip.textContent = `Selected #${selectedCommit.commit_index} · ${metricOption.label}: ${metricValue}`;
    }
}

function renderTrendChart(commits) {
    const chart = document.getElementById("trend-chart");
    const contextNote = document.getElementById("trend-context-note");
    if (!chart) return;
    chart.innerHTML = "";
    ensureTrendControls(commits);
    if (!commits.length) {
        chart.innerHTML = `<text x="50%" y="50%" dominant-baseline="middle" text-anchor="middle" fill="#746b5e">No commit data yet</text>`;
        if (contextNote) {
            contextNote.textContent = "No commit observations available yet.";
        }
        hideTrendTooltip();
        return;
    }
    if (!state.trendSelectedCommitHash || !commits.some((commit) => commit.commit_hash === state.trendSelectedCommitHash)) {
        state.trendSelectedCommitHash = commits[commits.length - 1].commit_hash;
    }

    const padding = { top: 20, right: 30, bottom: 30, left: 40 };
    const width = 800;
    const height = 260;
    const metricOption = getActiveTrendMetric();
    if (contextNote) {
        contextNote.textContent = `Timeline above: ${commits.length} analyzed commits. Ranked cards below: top 5 commits by ${metricOption.label}.`;
    }
    const values = commits.map((commit) => Number(getNestedValue(commit, metricOption.key) || 0));
    const maxValue = Math.max(...values, 1);
    const innerWidth = width - padding.left - padding.right;
    const innerHeight = height - padding.top - padding.bottom;
    const xStep = commits.length === 1 ? innerWidth : innerWidth / (commits.length - 1);

    const grid = [];
    for (let i = 0; i <= 4; i += 1) {
        const y = padding.top + (innerHeight / 4) * i;
        grid.push(`<line x1="${padding.left}" y1="${y}" x2="${width - padding.right}" y2="${y}" stroke="rgba(29,27,22,0.08)" />`);
    }

    const pointCoordinates = values.map((value, index) => {
        const x = padding.left + xStep * index;
        const y = padding.top + innerHeight - (value / maxValue) * innerHeight;
        return { x, y, value, commit: commits[index] };
    });
    const polyline = `<polyline fill="none" stroke="${metricOption.color}" stroke-width="3.2" points="${pointCoordinates.map((point) => `${point.x},${point.y}`).join(" ")}" />`;
    const area = `<polygon fill="${metricOption.color}18" points="${padding.left},${padding.top + innerHeight} ${pointCoordinates.map((point) => `${point.x},${point.y}`).join(" ")} ${padding.left + innerWidth},${padding.top + innerHeight}" />`;
    const points = pointCoordinates.map((point) => `
        <circle
            class="trend-point"
            data-commit-hash="${point.commit.commit_hash}"
            cx="${point.x}"
            cy="${point.y}"
            r="${point.commit.commit_hash === state.trendSelectedCommitHash ? 6 : 4.2}"
            fill="${point.commit.commit_hash === state.trendSelectedCommitHash ? metricOption.color : "white"}"
            stroke="${metricOption.color}"
            stroke-width="2.4"
        ></circle>
    `).join("");

    const labels = commits.map((commit, index) => {
        const x = padding.left + xStep * index;
        return `<text x="${x}" y="${height - 8}" text-anchor="middle" fill="#746b5e" font-size="11">${commit.commit_index}</text>`;
    });

    const legend = `
        <g transform="translate(${padding.left}, 12)">
            <circle cx="0" cy="0" r="5" fill="${metricOption.color}"></circle>
            <text x="12" y="4" fill="#1d1b16" font-size="12">${metricOption.label}</text>
        </g>
    `;

    chart.innerHTML = `
        ${grid.join("")}
        ${area}
        ${polyline}
        ${points}
        ${labels.join("")}
        ${legend}
    `;
    chart.querySelectorAll(".trend-point").forEach((pointNode, index) => {
        const point = pointCoordinates[index];
        pointNode.addEventListener("mouseenter", () => {
            showTrendTooltip(
                `<strong>#${point.commit.commit_index} · ${shortHash(point.commit.commit_hash)}</strong><div>${metricOption.label}: ${point.value}</div><div>${escapeHtml(point.commit.message || "n/a")}</div>`,
                Math.min(point.x + 18, 560),
                Math.max(point.y - 18, 18),
            );
        });
        pointNode.addEventListener("mouseleave", hideTrendTooltip);
        pointNode.addEventListener("click", () => {
            state.trendSelectedCommitHash = point.commit.commit_hash;
            renderTrendChart(commits);
        });
    });
    renderTrendPeakList(commits, metricOption);
    renderTrendDetail(commits, metricOption);
}

function renderSummary(project, dashboard) {
    const commits = dashboard.commits || [];
    const latestCommit = commits.length ? commits[commits.length - 1] : null;
    const summary = [
        ["Status", project.status],
        ["Commits", `${project.analyzed_commits}/${project.total_commits}`],
        ["ML Smells", sumValues(dashboard.totals.ml_smells)],
        ["Pythonic", sumValues(dashboard.totals.pythonic)],
        ["Refactorable", sumValues(dashboard.totals.refactorable_pythonic)],
        ["Latest Commit", latestCommit ? shortHash(latestCommit.commit_hash) : "n/a"],
    ];
    const container = document.getElementById("project-summary");
    container.innerHTML = summary.map(([label, value]) => `
        <div class="summary-card">
            <span class="metric-caption">${label}</span>
            <strong>${label === "Status" ? statusBadge(value) : value}</strong>
        </div>
    `).join("");
}

function renderMetrics(metrics) {
    const container = document.getElementById("metrics-list");
    const entries = Object.entries(metrics || {});
    if (!entries.length) {
        container.innerHTML = `<p class="metric-caption">Metrics will appear after the first analyzed commit.</p>`;
        return;
    }
    container.innerHTML = entries.map(([key, value]) => `
        <div class="metric-chip">
            <span>${key.replace(/_/g, " ")}</span>
            <strong>${value}</strong>
        </div>
    `).join("");
}

function renderMetadata(metadata) {
    const container = document.getElementById("metadata-list");
    const entries = Object.entries(metadata || {});
    if (!entries.length) {
        container.innerHTML = `<p class="metric-caption">Analyzer status will appear after the first analyzed commit.</p>`;
        return;
    }
    container.innerHTML = entries.map(([key, value]) => `
        <div class="metadata-item">
            <strong>${key.replace(/_/g, " ")}</strong>
            <span>${value}</span>
        </div>
    `).join("");
}

function getSelectedRun() {
    return state.runs.find((run) => run.id === state.selectedRunId) || null;
}

function getSelectedProject() {
    const run = getSelectedRun();
    if (!run) return null;
    return run.projects.find((project) => project.id === state.selectedProjectId) || null;
}

function renderRuns() {
    const list = document.getElementById("runs-list");
    if (!state.runs.length) {
        list.innerHTML = `<p class="metric-caption">No analysis runs yet.</p>`;
        return;
    }
    list.innerHTML = state.runs.map((run) => `
        <article class="run-card ${run.id === state.selectedRunId ? "active" : ""}" data-run-id="${run.id}">
            <div class="panel-heading">
                <div class="run-card-title">
                    <h3>${run.name}</h3>
                    <p class="metric-caption">${run.projects.length} project(s)</p>
                </div>
                <div class="run-card-actions">
                    ${statusBadge(run.status)}
                    <button type="button" class="run-delete-button" data-run-delete="${run.id}">Delete</button>
                </div>
            </div>
            <div class="run-meta">
                <span>Created</span>
                <span>${formatDate(run.created_at)}</span>
            </div>
        </article>
    `).join("");

    list.querySelectorAll(".run-card").forEach((card) => {
        card.addEventListener("click", () => {
            state.selectedRunId = Number(card.dataset.runId);
            const run = getSelectedRun();
            state.selectedProjectId = run && run.projects.length ? run.projects[0].id : null;
            renderRuns();
            renderTabs();
            renderDashboard();
        });
    });
    list.querySelectorAll(".run-delete-button").forEach((button) => {
        button.addEventListener("click", async (event) => {
            event.stopPropagation();
            try {
                const deleted = await deleteResource(
                    `/api/runs/${button.dataset.runDelete}`,
                    "Delete this analysis run permanently?",
                );
                if (!deleted) return;
                if (state.selectedRunId === Number(button.dataset.runDelete)) {
                    state.selectedRunId = null;
                    state.selectedProjectId = null;
                }
                await refreshRuns();
                await renderDashboard();
            } catch (error) {
                alert(error.message);
            }
        });
    });
}

function renderTabs() {
    const run = getSelectedRun();
    const tabs = document.getElementById("project-tabs");
    if (!run || !run.projects.length) {
        tabs.innerHTML = "";
        return;
    }
    tabs.innerHTML = run.projects.map((project) => `
        <button class="tab-button ${project.id === state.selectedProjectId ? "active" : ""}" type="button" data-project-id="${project.id}">
            <strong>${project.name}</strong><br>
            <small>${project.analyzed_commits}/${project.total_commits} commits</small>
        </button>
    `).join("");
    tabs.querySelectorAll(".tab-button").forEach((button) => {
        button.addEventListener("click", () => {
            state.selectedProjectId = Number(button.dataset.projectId);
            renderTabs();
            renderDashboard();
        });
    });
}

async function invokeProjectAction(projectId, action) {
    await fetchJSON(`/api/projects/${projectId}/${action}`, { method: "POST" });
    await refreshRuns();
    await renderDashboard();
}

function renderActions(project) {
    const container = document.getElementById("project-actions");
    const buttons = [];
    if (project.status === "RUNNING") {
        buttons.push(`<button type="button" data-action="pause">Pause</button>`);
    }
    if (["PAUSED", "FAILED", "CANCELLED"].includes(project.status)) {
        buttons.push(`<button type="button" data-action="resume">Resume</button>`);
    }
    if (["QUEUED", "RUNNING", "PAUSED", "FAILED"].includes(project.status)) {
        buttons.push(`<button type="button" class="danger-button" data-action="cancel">Cancel</button>`);
    }
    if (!["RUNNING", "PAUSING"].includes(project.status)) {
        buttons.push(`<button type="button" class="danger-button" data-action="delete">Delete Project</button>`);
    }
    container.innerHTML = buttons.join("");
    container.querySelectorAll("button").forEach((button) => {
        button.addEventListener("click", async () => {
            try {
                if (button.dataset.action === "delete") {
                    const deleted = await deleteResource(
                        `/api/projects/${project.id}`,
                        "Delete this project and all its commit results permanently?",
                    );
                    if (!deleted) return;
                    state.selectedProjectId = null;
                    await refreshRuns();
                    await renderDashboard();
                    return;
                }
                await invokeProjectAction(project.id, button.dataset.action);
            } catch (error) {
                alert(error.message);
            }
        });
    });
}

function renderExportActions(run, project) {
    const container = document.getElementById("export-actions");
    if (!run || !project) {
        container.innerHTML = "";
        return;
    }
    container.innerHTML = `
        <a class="export-link" href="/api/projects/${project.id}/export.csv">Export This Project CSV</a>
        <a class="export-link" href="/api/runs/${run.id}/export.csv">Export All Projects CSV</a>
    `;
}

async function renderDashboard() {
    const empty = document.getElementById("dashboard-empty");
    const content = document.getElementById("dashboard-content");
    const run = getSelectedRun();
    const project = getSelectedProject();
    if (!run || !project) {
        empty.classList.remove("hidden");
        content.classList.add("hidden");
        return;
    }

    const dashboard = await fetchJSON(`/api/projects/${project.id}/dashboard`);
    empty.classList.add("hidden");
    content.classList.remove("hidden");
    document.getElementById("selected-run-label").textContent = `${run.name} · ${statusBadge(run.status).replace(/<[^>]+>/g, "")}`;
    document.getElementById("project-title").textContent = project.name;
    renderActions(project);
    renderExportActions(run, project);
    renderSummary(project, dashboard);
    document.getElementById("ml-table").innerHTML = createFrequencyPanel(dashboard.totals.ml_smells, { theme: "ml" });
    document.getElementById("pythonic-table").innerHTML = createFrequencyPanel(dashboard.totals.pythonic, { theme: "pythonic" });
    document.getElementById("refactorable-table").innerHTML = createFrequencyPanel(dashboard.totals.refactorable_pythonic, { theme: "refactorable" });
    document.getElementById("python-specific-table").innerHTML = createFrequencyPanel(dashboard.totals.python_specific_smells, { theme: "pythonSpecific" });
    renderTrendChart(dashboard.commits);
    renderMetrics(dashboard.latest_metrics);
    renderMetadata(dashboard.latest_metadata);
    document.getElementById("granular-table").innerHTML = createGranularTable(
        dashboard.granular_columns || [],
        dashboard.granular_rows || [],
    );
    document.getElementById("commit-table").innerHTML = createCommitTable(dashboard.commits);
}

async function refreshRuns() {
    const data = await fetchJSON("/api/runs");
    state.runs = data.runs || [];
    if (state.selectedRunId && !state.runs.some((run) => run.id === state.selectedRunId)) {
        state.selectedRunId = null;
        state.selectedProjectId = null;
    }
    if (!state.selectedRunId && state.runs.length) {
        state.selectedRunId = state.runs[0].id;
    }
    const run = getSelectedRun();
    if (run && run.projects.length && !run.projects.some((project) => project.id === state.selectedProjectId)) {
        state.selectedProjectId = run.projects[0].id;
    }
    renderRuns();
    renderTabs();
}

async function handleUpload(event) {
    event.preventDefault();
    const input = document.getElementById("csv-file");
    const feedback = document.getElementById("upload-feedback");
    if (!input.files.length) return;

    const formData = new FormData();
    formData.append("file", input.files[0]);

    feedback.className = "feedback";
    feedback.textContent = "Uploading CSV and queuing projects...";

    try {
        await fetchJSON("/api/runs/upload", { method: "POST", body: formData });
        feedback.className = "feedback success";
        feedback.textContent = "Analysis queued successfully.";
        input.value = "";
        await refreshRuns();
        await renderDashboard();
    } catch (error) {
        feedback.className = "feedback error";
        feedback.textContent = error.message;
    }
}

async function handleDirectorySubmit(event) {
    event.preventDefault();
    const input = document.getElementById("directory-path");
    const feedback = document.getElementById("upload-feedback");
    const directoryPath = input.value.trim();
    if (!directoryPath) return;

    feedback.className = "feedback";
    feedback.textContent = "Scanning local folder and queuing Git projects...";

    try {
        await fetchJSON("/api/runs/from-directory", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ directory_path: directoryPath }),
        });
        feedback.className = "feedback success";
        feedback.textContent = "Local projects queued successfully.";
        input.value = "";
        await refreshRuns();
        await renderDashboard();
    } catch (error) {
        feedback.className = "feedback error";
        feedback.textContent = error.message;
    }
}

async function handleDirectoryBrowse() {
    const feedback = document.getElementById("upload-feedback");
    const input = document.getElementById("directory-path");
    feedback.className = "feedback";
    feedback.textContent = "Opening the native folder picker...";
    try {
        const data = await fetchJSON("/api/system/pick-directory", { method: "POST" });
        input.value = data.directory_path || "";
        feedback.className = "feedback success";
        feedback.textContent = "Folder selected.";
    } catch (error) {
        feedback.className = "feedback error";
        feedback.textContent = error.message;
    }
}

async function bootstrap() {
    document.getElementById("upload-form").addEventListener("submit", handleUpload);
    document.getElementById("directory-form").addEventListener("submit", handleDirectorySubmit);
    document.getElementById("browse-directory").addEventListener("click", handleDirectoryBrowse);
    document.getElementById("refresh-runs").addEventListener("click", async () => {
        await refreshRuns();
        await renderDashboard();
    });
    await refreshRuns();
    await renderDashboard();
    state.refreshTimer = window.setInterval(async () => {
        await refreshRuns();
        await renderDashboard();
    }, 5000);
}

bootstrap().catch((error) => {
    const feedback = document.getElementById("upload-feedback");
    feedback.className = "feedback error";
    feedback.textContent = error.message;
});
