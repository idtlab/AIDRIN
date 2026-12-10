async function fetchWorkspaceDataset(url, options = {}) {
  const panel = document.getElementById("panels-container");
  const fileId = panel?.dataset.workspaceFileId;
  const revision = panel?.dataset.workspaceRevision;
  if (!fileId || new URL(url, location.href).origin !== location.origin)
    return fetch(url, options);
  const headers = new Headers(options.headers);
  headers.set("X-AIDRIN-Workspace-File", fileId);
  if (revision) headers.set("X-AIDRIN-Workspace-Revision", revision);
  const response = await fetch(url, { ...options, headers });
  if (response.headers.has("X-AIDRIN-Workspace-Stale")) {
    throw new Error((await response.json()).message);
  }
  const nextRevision = response.headers.get("X-AIDRIN-Workspace-Revision");
  if (nextRevision && panel.dataset.workspaceRevision === revision)
    panel.dataset.workspaceRevision = nextRevision;
  return response;
}

function filterWorkspaceFiles(search) {
  const query = search.value.trim().toLowerCase();
  search
    .closest("details")
    .querySelectorAll("[data-workspace-option]")
    .forEach((row) => {
      row.hidden = !row.textContent.toLowerCase().includes(query);
    });
}

async function loadWorkspaceOverview() {
  const panel = document.getElementById("panel-batch-overview");
  if (!panel || panel.dataset.loaded) return;
  panel.dataset.loaded = "true";
  const status = document.getElementById("workspace-batch-status");
  status.textContent = "Loading file summaries…";
  try {
    const response = await fetch(panel.dataset.summaryUrl);
    if (!response.ok) throw new Error("Could not load file summaries.");
    const { files, totals } = await response.json();
    const count = files.length;
    const failed = files.filter((file) => file.error).length;
    const number = new Intl.NumberFormat();
    const size = (bytes) => `${number.format(bytes)} bytes`;
    status.textContent = [
      `${count} ${count === 1 ? "file" : "files"}`,
      `${number.format(totals.records)} rows counted`,
      files.some((file) => file.size == null)
        ? `${size(totals.size)} counted`
        : size(totals.size),
      failed ? `${failed} without a summary` : "",
    ]
      .filter(Boolean)
      .join(" · ");
    const summaries = new Map(files.map((file) => [file.id, file]));
    for (const row of panel.querySelectorAll("[data-workspace-file]")) {
      const file = summaries.get(row.dataset.workspaceFile);
      if (!file) continue;
      for (const cell of row.querySelectorAll("[data-workspace-column]")) {
        const key = cell.dataset.workspaceColumn;
        const value = file[key];
        if (value != null) {
          cell.textContent =
            key === "size"
              ? size(value)
              : typeof value === "number"
                ? number.format(value)
                : value;
        }
      }
    }
  } catch (error) {
    delete panel.dataset.loaded;
    status.textContent =
      "Could not load file summaries. Reopen Batch Overview to retry.";
  }
}

function syncMetricFileScopes(form, scope) {
  const collectionLabels = {
    active: "Active file · supports multiple files",
    all: "All uploaded local files",
    selected: "Selected files",
  };
  for (const input of form.querySelectorAll(
    '#checkboxContainer_quality .material-checkbox > input[type="checkbox"]',
  )) {
    const label = input.parentElement;
    let badge = label.querySelector(".metric-file-scope");
    if (!badge) {
      badge = document.createElement("span");
      badge.className = "metric-file-scope";
      label.append(badge);
    }

    const collectionLabel = input.hasAttribute("data-collection-metric")
      ? collectionLabels[scope]
      : undefined;
    const text = collectionLabel || "Active file only";
    if (badge.textContent !== text) badge.textContent = text;
    badge.toggleAttribute(
      "data-uses-file-collection",
      Boolean(collectionLabel) && scope !== "active",
    );
  }
}

function syncCollectionSelection() {
  const form = document.getElementById("form-data-quality");
  if (!form) return;
  const selection = document.getElementById("collection-selection");
  if (!selection) {
    syncMetricFileScopes(form);
    return;
  }
  const eligible = Boolean(
    form.querySelector("[data-collection-metric]:checked"),
  );
  selection.hidden = !eligible;
  selection.disabled = !eligible;
  const scope = document.getElementById("collection-scope").value;
  syncMetricFileScopes(form, eligible ? scope : "active");
  const mode = document.getElementById("collection-mode").value;
  const settings = document.getElementById("collection-settings");
  settings.hidden = scope === "active";
  document.getElementById("collection-mode").disabled = settings.hidden;
  document.getElementById("collection-file-actions").hidden =
    scope !== "selected";
  const fileList = document.getElementById("collection-file-list");
  fileList.hidden =
    scope === "active" || (scope === "all" && mode !== "stacked");
  for (const row of fileList.children) {
    const checkbox = row.querySelector('input[type="checkbox"]');
    checkbox.disabled = scope !== "selected";
    checkbox.hidden = checkbox.disabled;
    // The input itself is invisible under .material-checkbox; the mark beside it
    // is what the user sees, and `.checkmark`'s display beats the hidden attribute.
    const checkmark = row.querySelector(".checkmark");
    checkmark.style.display = checkbox.disabled ? "none" : "";
    row.querySelector('input[type="hidden"]').disabled = scope !== "all";
    for (const button of row.querySelectorAll("[data-move-file]")) {
      button.hidden = mode !== "stacked";
      button.disabled =
        button.dataset.moveFile === "-1"
          ? !row.previousElementSibling
          : !row.nextElementSibling;
    }
  }
}

document.addEventListener("DOMContentLoaded", () => {
  syncCollectionSelection();
  const form = document.getElementById("form-data-quality");
  const selection = document.getElementById("collection-selection");
  if (!selection) return;
  form.addEventListener("change", syncCollectionSelection);
  selection.addEventListener("click", (event) => {
    const bulk = event.target.closest("[data-select-collection-files]");
    const move = event.target.closest("[data-move-file]");
    if (bulk) {
      for (const checkbox of selection.querySelectorAll(
        '[name="collection_file_id"]',
      )) {
        checkbox.checked = bulk.dataset.selectCollectionFiles === "all";
      }
    } else if (move) {
      const row = move.closest("[data-collection-file]");
      if (move.dataset.moveFile === "-1")
        row.previousElementSibling?.before(row);
      else row.nextElementSibling?.after(row);
    } else {
      return;
    }
    selection.dispatchEvent(new Event("change", { bubbles: true }));
  });
});

function renderWorkspaceCollection(result) {
  const stacked = result.mode === "stacked";
  const count = result.summary.selected_files;
  const scope = `${stacked ? "Stacked rows" : "Independent"} · ${count} ${count === 1 ? "file" : "files"}`;
  let html = `<p class="mb-2 text-sm">${escapeHtml(scope)}</p>`;
  if (stacked) {
    html +=
      '<details class="mb-2 text-sm"><summary class="cursor-pointer">Source rows in stack order</summary>' +
      '<p class="mt-1 text-gray-500 dark:text-gray-400">Order decides which rows come from which file. The scores below are totals over every row, so reordering does not change them.</p>' +
      '<ol class="list-decimal pl-5">';
    for (const source of result.datasets[0].sources) {
      const row = `${source.name} · ${source.row_count} rows starting at data row ${source.start_row + 1}`;
      html += `<li>${escapeHtml(row)}</li>`;
    }
    html += "</ol></details>";
  }
  for (const dataset of result.datasets) {
    const name = stacked ? "Stacked dataset" : dataset.sources[0].name;
    html += `<details class="mb-2 rounded border border-gray-200 p-3 dark:border-gray-700" ${stacked || result.datasets.length === 1 ? "open" : ""}>
      <summary class="cursor-pointer font-medium">${escapeHtml(name)}${dataset.status !== "ok" ? " · Check errors" : ""}</summary>`;
    for (const [metric, values] of Object.entries(dataset.metrics)) {
      html += `<section class="mt-3"><h4 class="mb-2 font-medium">${escapeHtml(prettyResultTitle(metric))}</h4>${renderScoresSection(values)}</section>`;
    }
    for (const [metric, error] of Object.entries(dataset.errors)) {
      html += `<p class="mt-2 text-sm text-red-700 dark:text-red-400">${escapeHtml(`${prettyResultTitle(metric)}: ${error}`)}</p>`;
    }
    html += "</details>";
  }
  return html;
}

async function importGlobusDirectory() {
  const button = document.getElementById("globus-import-directory");
  const status = document.getElementById("globus-import-status");
  const endpoint = document.getElementById("globus-endpoint-id");
  const path = document.getElementById("globus-file-path");
  const directory = path.value.trim();
  const endpointId = endpoint.value.trim();
  if (!directory || !endpointId) {
    status.textContent = "Enter an endpoint and a directory path.";
    (endpointId ? path : endpoint).focus();
    return;
  }

  const controls = [...button.form.querySelectorAll("button, input, select")];
  for (const control of controls) control.disabled = true;
  status.textContent = "Finding and summarizing files on the Compute endpoint…";
  try {
    const response = await fetch("/globus/import-directory", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ endpoint_id: endpointId, directory }),
    });
    const started = await response.json();
    if (!response.ok)
      throw new Error(started.error || "Unable to start directory discovery.");
    while (true) {
      await new Promise((resolve) => setTimeout(resolve, 1500));
      const poll = await fetch(
        `/globus/check-task/${encodeURIComponent(started.task_id)}`,
      );
      const result = await poll.json();
      if (!poll.ok || result.status === "failed")
        throw new Error(result.error || "Unable to import the directory.");
      if (result.status === "completed") {
        window.history.replaceState(null, "", "/inspector#batch-overview");
        window.location.reload();
        return;
      }
    }
  } catch (error) {
    status.textContent = error.message;
    for (const control of controls) control.disabled = false;
  }
}

function restoreCollectionSelection(state) {
  const list = document.getElementById("collection-file-list");
  const order =
    state.collection_scope === "all"
      ? state.collection_file_order
      : state.collection_file_id;
  if (list && order) {
    const ids = Array.isArray(order) ? order : [order];
    const rows = new Map(
      [...list.children].map((row) => [
        row.querySelector('[name="collection_file_id"]').value,
        row,
      ]),
    );
    list.prepend(...ids.map((id) => rows.get(id)).filter(Boolean));
  }
  syncCollectionSelection();
}
