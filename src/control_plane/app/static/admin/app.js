/* ═══════════════════════════════════════════════════════
   Superset Multitenancy Control Plane — Admin Portal JS
   ═══════════════════════════════════════════════════════ */

const state = {
  users: [],
  tenants: [],
  roles: [],
  assignments: [],
  instances: [],
  secrets: [],
  health: [],
  assets: { databases: [], datasets: [], charts: [] },
  tableViews: {},
  actor: null,
};

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

/* ─── Auth ────────────────────────────────────────────── */

function currentActorId() {
  return Number(state.actor?.id || localStorage.getItem("cp_actor_user_id") || "0");
}

function requestId() {
  if (window.crypto?.randomUUID) return window.crypto.randomUUID();
  return `cp-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

function authHeaders() {
  const apiKey = localStorage.getItem("cp_api_key");
  const actorId = localStorage.getItem("cp_actor_user_id");
  return apiKey && actorId ? {
    "X-Control-Plane-API-Key": apiKey,
    "X-Actor-User-Id": actorId,
  } : {};
}

function csrfToken() {
  const cookie = document.cookie.split(";").map((part) => part.trim()).find((part) => part.startsWith("cp_csrf_token="));
  return cookie ? decodeURIComponent(cookie.slice("cp_csrf_token=".length)) : "";
}

/* ─── Toasts ──────────────────────────────────────────── */

function toast(message, kind = "info") {
  const container = $("#toastContainer");
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.textContent = message;
  container.appendChild(el);
  setTimeout(() => {
    el.classList.add("leaving");
    el.addEventListener("animationend", () => el.remove());
  }, 4000);
}

/* ─── Helpers ─────────────────────────────────────────── */

function safe(value) {
  if (value === null || value === undefined) return "";
  return String(value).replace(/[&<>'"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", "'": "&#39;", '"': "&quot;" }[c]));
}

function badge(value) {
  const v = safe(value);
  const cls = ["active", "ok", "error", "deleted", "disabled", "suspended", "provisioning", "requested"].includes(v) ? v : "default";
  return `<span class="badge ${cls}">${v}</span>`;
}

function actorAssignments() {
  const actorId = currentActorId();
  return state.assignments.filter((assignment) => Number(assignment.user_id) === actorId);
}

function roleRank(roleId) {
  return state.roles.find((role) => Number(role.id) === Number(roleId))?.level_rank || 0;
}

function actorMaxRank() {
  return Math.max(0, ...actorAssignments().map((assignment) => roleRank(assignment.role_id)));
}

function actorCanManage() {
  return actorMaxRank() >= 80;
}

function actorCanOperatePlatform() {
  return actorMaxRank() >= 100;
}

function guardedAction(allowed, html) {
  return allowed ? html : "";
}

function deleteButton(type, id, label, disabled = false) {
  if (!actorCanManage()) return "";
  const title = disabled ? "Already deleted" : `Delete ${label}`;
  return `<button class="btn-danger-link" type="button" data-delete-type="${safe(type)}" data-delete-id="${safe(id)}" data-delete-label="${safe(label)}" title="${safe(title)}" ${disabled ? "disabled" : ""}>Delete</button>`;
}

function openInstanceButton(instance) {
  if (!actorCanManage()) return "";
  const disabled = instance.status === "deleted";
  const title = disabled ? "Instance is deleted" : "Start and open Superset";
  return `<button class="open-link" type="button" data-open-instance="${safe(instance.id)}" data-open-url="${safe(instance.url)}" title="${safe(title)}" ${disabled ? "disabled" : ""}>Open ↗</button>`;
}

function payloadFromForm(form) {
  const data = new FormData(form);
  const payload = {};
  const intFields = new Set([
    "tenant_id", "user_id", "role_id", "instance_id", "platform_role_id",
    "superset_admin_secret_id", "parent_tenant_id", "owner_user_id",
    "database_id", "datasource_id", "port",
  ]);
  const boolFields = new Set(["force_new_instance"]);
  for (const [key, value] of data.entries()) {
    if (value === "") continue;
    if (boolFields.has(key)) {
      payload[key] = value === "on" || value === "true" || value === "1";
    } else {
      payload[key] = intFields.has(key) || key.endsWith("_id") ? Number(value) : value;
    }
  }
  return payload;
}

async function api(path, options = {}) {
  const rid = requestId();
  const headers = { "X-Request-ID": rid, ...authHeaders(), ...(options.headers || {}) };
  if (options.body && !headers["content-type"]) headers["content-type"] = "application/json";
  if (["POST", "PUT", "PATCH", "DELETE"].includes((options.method || "GET").toUpperCase())) {
    const token = csrfToken();
    if (token) headers["X-CSRF-Token"] = token;
  }
  const response = await fetch(`/api/v1${path}`, { ...options, headers, cache: "no-store", credentials: "same-origin" });
  const text = await response.text();
  let body = null;
  try { body = text ? JSON.parse(text) : null; } catch { body = text; }
  if (!response.ok) {
    const detail = body && body.detail ? (typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail)) : text || response.statusText;
    const error = new Error(detail);
    error.status = response.status;
    error.requestId = response.headers.get("X-Request-ID") || rid;
    throw error;
  }
  return body;
}

/* ─── Rendering ───────────────────────────────────────── */

function tableText(row, columns) {
  return columns.map((col) => {
    if (col.search) return col.search(row);
    if (col.key) return row[col.key];
    return "";
  }).join(" ").toLowerCase();
}

function renderTable(target, rows, columns) {
  const node = $(target);
  if (!node) return;
  const view = state.tableViews[target] || { q: "", page: 1, pageSize: 10 };
  view.rows = rows || [];
  view.columns = columns;
  state.tableViews[target] = view;
  const allRows = view.rows;
  const query = view.q.trim().toLowerCase();
  const filtered = query ? allRows.filter((row) => tableText(row, columns).includes(query)) : allRows;
  const pageCount = Math.max(1, Math.ceil(filtered.length / view.pageSize));
  view.page = Math.min(Math.max(1, view.page), pageCount);
  const start = (view.page - 1) * view.pageSize;
  const pageRows = filtered.slice(start, start + view.pageSize);
  const toolbar = `
    <div class="table-toolbar">
      <label class="table-search">
        <span>Filter</span>
        <input data-table-filter="${safe(target)}" value="${safe(view.q)}" placeholder="Type to narrow results">
      </label>
      <div class="table-page-controls">
        <span>${safe(filtered.length)} shown</span>
        <button type="button" data-table-page="${safe(target)}" data-page-delta="-1" ${view.page <= 1 ? "disabled" : ""}>Prev</button>
        <strong>${view.page}/${pageCount}</strong>
        <button type="button" data-table-page="${safe(target)}" data-page-delta="1" ${view.page >= pageCount ? "disabled" : ""}>Next</button>
      </div>
    </div>`;
  if (allRows.length === 0) {
    node.innerHTML = `${toolbar}<div class="empty-state"><div class="empty-icon">□</div><p>Nothing here yet</p></div>`;
    return;
  }
  if (pageRows.length === 0) {
    node.innerHTML = `${toolbar}<div class="empty-state"><div class="empty-icon">⌕</div><p>No matches</p></div>`;
    return;
  }
  const head = columns.map((col) => `<th>${col.label}</th>`).join("");
  const body = pageRows
    .map((row) => `<tr>${columns.map((col) => `<td>${col.render ? col.render(row) : safe(row[col.key])}</td>`).join("")}</tr>`)
    .join("");
  node.innerHTML = `${toolbar}<div class="table-wrap"><table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>`;
}

function fillSelect(selector, rows, labelFn, valueKey = "id", emptyLabel = null) {
  $$(selector).forEach((select) => {
    const current = select.value;
    const first = emptyLabel ? `<option value="">${emptyLabel}</option>` : "";
    select.innerHTML = first + rows.map((row) => `<option value="${row[valueKey]}">${safe(labelFn(row))}</option>`).join("");
    if (current) select.value = current;
  });
}

function actorProfile() {
  const actorId = currentActorId();
  return state.users.find((user) => Number(user.id) === actorId) || null;
}

function actorRoleNames() {
  return actorAssignments()
    .map((assignment) => state.roles.find((role) => Number(role.id) === Number(assignment.role_id))?.name)
    .filter(Boolean);
}

function renderOperatorProfile() {
  const node = $("#operatorProfile");
  if (!node) return;
  const actor = actorProfile();
  const roles = actorRoleNames();
  const visibleTenants = actorAssignments()
    .map((assignment) => state.tenants.find((tenant) => Number(tenant.id) === Number(assignment.tenant_id))?.name)
    .filter(Boolean);
  node.innerHTML = `
    <span class="operator-label">Signed in</span>
    <strong>${safe(actor ? actor.display_name : `User #${currentActorId()}`)}</strong>
    <small>${safe(roles.length ? roles.join(", ") : "No role scope loaded")}</small>
    <em>${safe(visibleTenants.length ? visibleTenants.slice(0, 3).join(" · ") : "Tenant scope pending")}</em>
  `;
}

function updateActionVisibility() {
  const canManage = actorCanManage();
  const canOperate = actorCanOperatePlatform();
  $$('[data-requires="admin"]').forEach((node) => { node.hidden = !canManage; });
  $$('[data-requires="platform"]').forEach((node) => { node.hidden = !canOperate; });
  renderOperatorProfile();
}

/* ─── Data Loaders ────────────────────────────────────── */

async function loadUsersRoles() {
  const [users, roles, assignments] = await Promise.all([api("/users"), api("/roles"), api("/role-assignments")]);
  state.users = users;
  state.roles = roles;
  state.assignments = assignments;

  fillSelect('select[name="user_id"]', users, (u) => `${u.display_name} (#${u.id})`);
  fillSelect('select[name="role_id"], select[name="platform_role_id"]', roles, (r) => r.name);

  renderTable("#userTable", users, [
    { label: "ID", key: "id" },
    { label: "Name", key: "display_name", search: (r) => r.display_name },
    { label: "Email", key: "email", search: (r) => r.email },
    { label: "Status", render: (r) => badge(r.status) },
    { label: "Created", render: (r) => formatDate(r.created_at) },
  ]);

  updateActionVisibility();

  renderTable("#assignmentTable", assignments, [
    { label: "Person", render: (r) => { const u = users.find((u) => u.id === r.user_id); return safe(u ? u.display_name : `#${r.user_id}`); } },
    { label: "Org", render: (r) => { const t = state.tenants.find((t) => t.id === r.tenant_id); return safe(t ? t.name : `#${r.tenant_id}`); } },
    { label: "Role", render: (r) => { const role = roles.find((rl) => rl.id === r.role_id); return safe(role ? role.name : `#${r.role_id}`); } },
    { label: "By", render: (r) => { const u = users.find((u) => u.id === r.assigned_by); return safe(u ? u.display_name : r.assigned_by || "—"); } },
    { label: "", render: (r) => {
      const u = users.find((u) => u.id === r.user_id);
      const role = roles.find((rl) => rl.id === r.role_id);
      return deleteButton("role-assignment", r.id, `${u ? u.display_name : `#${r.user_id}`} ${role ? role.name : `role #${r.role_id}`}`);
    } },
  ]);
}

async function loadTenants() {
  state.tenants = await api("/tenants");
  fillSelect('select[name="tenant_id"]', state.tenants, (t) => `${t.name} (${t.slug})`);

  updateActionVisibility();

  renderTable("#tenantTable", state.tenants, [
    { label: "ID", key: "id" },
    { label: "Name", key: "name", search: (r) => r.name },
    { label: "Identifier", key: "slug", search: (r) => r.slug },
    { label: "Parent", render: (r) => { const p = state.tenants.find((t) => t.id === r.parent_tenant_id); return safe(p ? p.name : "—"); } },
    { label: "Status", render: (r) => badge(r.status) },
    { label: "Created", render: (r) => formatDate(r.created_at) },
    { label: "", render: (r) => deleteButton("tenant", r.id, r.name, r.status === "deleted") },
  ]);
}

async function loadInstances() {
  state.instances = await api("/instances");
  fillSelect('select[name="instance_id"]', state.instances, (i) => `${instanceLabel(i)} — ${i.url}`);

  renderTable("#instanceTable", state.instances, [
    { label: "ID", key: "id" },
    { label: "Organization", render: (r) => { const t = state.tenants.find((t) => t.id === r.tenant_id); return safe(t ? t.name : `#${r.tenant_id}`); } },
    { label: "URL", key: "url", search: (r) => r.url },
    { label: "Type", key: "deployment_type" },
    { label: "Status", render: (r) => badge(r.status) },
    { label: "", render: (r) => `<div class="row-actions">${openInstanceButton(r)}${deleteButton("instance", r.id, instanceLabel(r), r.status === "deleted")}</div>` },
  ]);

  if (state.instances[0]) await loadHealth(state.instances[0].id);
}

async function loadHealth(instanceId) {
  state.health = await api(`/instances/${instanceId}/health-checks`);
  renderTable("#healthTable", state.health, [
    { label: "Instance", key: "instance_id" },
    { label: "Result", render: (r) => badge(r.status) },
    { label: "Latency", render: (r) => r.latency_ms != null ? `${r.latency_ms} ms` : "—" },
    { label: "When", render: (r) => formatDate(r.checked_at) },
  ]);
}

async function loadSecrets() {
  state.secrets = await api("/secrets");
  const liveInstanceIds = new Set(state.instances.filter((i) => i.status !== "deleted").map((i) => String(i.id)));
  const adminSecrets = state.secrets.filter((s) =>
    s.name === "superset_admin_credentials" &&
    s.target_type === "superset_instance" &&
    liveInstanceIds.has(String(s.target_id))
  );
  fillSelect(
    'select[name="superset_admin_secret_id"]',
    adminSecrets,
    (s) => `#${s.id} — ${s.name} (instance ${s.target_id})`,
    "id",
    "Enter password instead"
  );

  renderTable("#secretTable", state.secrets, [
    { label: "ID", key: "id" },
    { label: "Name", key: "name", search: (r) => r.name },
    { label: "For Instance", key: "target_id" },
    { label: "Saved By", key: "created_by" },
    { label: "Saved", render: (r) => formatDate(r.created_at) },
    { label: "Last Rotated", render: (r) => r.rotated_at ? formatDate(r.rotated_at) : "—" },
  ]);
  fillAssetCredentialSelect({ autoSelect: true });
  syncAssetFormsFromContext();
}

async function refreshOverview() {
  await Promise.all([loadTenants(), loadUsersRoles(), loadInstances()]);
  await loadSecrets();
  $("#tenantCount").textContent = state.tenants.length;
  $("#userCount").textContent = state.users.length;
  const activeUsers = state.users.filter((user) => user.status === "active").length;
  const activeUserNode = $("#activeUserCount");
  if (activeUserNode) activeUserNode.textContent = activeUsers;
  $("#instanceCount").textContent = state.instances.length;
  $("#secretCount").textContent = state.secrets.length;

  renderTable("#overviewInstances", state.instances.slice(0, 5), [
    { label: "Organization", render: (r) => { const t = state.tenants.find((t) => t.id === r.tenant_id); return safe(t ? t.name : `#${r.tenant_id}`); } },
    { label: "URL", key: "url", search: (r) => r.url },
    { label: "Status", render: (r) => badge(r.status) },
    { label: "", render: (r) => `<a class="open-link" href="${safe(r.url)}" target="_blank" rel="noreferrer">Open ↗</a>` },
  ]);

  renderTable("#overviewHealth", state.health.slice(0, 5), [
    { label: "Instance", key: "instance_id" },
    { label: "Result", render: (r) => badge(r.status) },
    { label: "When", render: (r) => formatDate(r.checked_at) },
  ]);
}

function liveAdminSecrets() {
  const liveInstanceIds = new Set(state.instances.filter((i) => i.status !== "deleted").map((i) => String(i.id)));
  return state.secrets.filter((s) =>
    s.name === "superset_admin_credentials" &&
    s.target_type === "superset_instance" &&
    liveInstanceIds.has(String(s.target_id))
  );
}

function adminSecretsForInstance(instanceId) {
  const secrets = liveAdminSecrets();
  if (!instanceId) return secrets;
  return secrets.filter((s) => String(s.target_id) === String(instanceId));
}

function fillAssetCredentialSelect(options = {}) {
  const select = $("#aa_secret");
  if (!select) return;
  const current = select.value;
  const instanceId = $("#aa_inst")?.value;
  const secrets = adminSecretsForInstance(instanceId);
  select.innerHTML = `<option value="">Use password instead</option>` + secrets
    .map((s) => `<option value="${safe(s.id)}">Saved access #${safe(s.id)}</option>`)
    .join("");
  if (current && secrets.some((s) => String(s.id) === String(current))) {
    select.value = current;
  } else if (options.autoSelect && secrets.length > 0) {
    select.value = String(secrets[0].id);
  }
}

function assetContextPayload() {
  const form = $("#assetAuthForm");
  const payload = form ? payloadFromForm(form) : {};
  if (!payload.instance_id && state.instances[0]) payload.instance_id = state.instances[0].id;
  return payload;
}

function selectedAssetInstance(payload = assetContextPayload()) {
  return state.instances.find((i) => String(i.id) === String(payload.instance_id));
}

function syncAssetFormsFromContext() {
  const payload = assetContextPayload();
  const instanceId = payload.instance_id || "";
  const secretId = payload.superset_admin_secret_id || "";
  const adminPassword = secretId ? "" : (payload.superset_admin_password || "");
  ["db", "ds", "ch"].forEach((prefix) => {
    const instanceInput = $(`#${prefix}_inst`);
    const secretInput = $(`#${prefix}_secret`);
    const passwordInput = $(`#${prefix}_pass`);
    if (instanceInput) instanceInput.value = instanceId;
    if (secretInput) secretInput.value = secretId;
    if (passwordInput) passwordInput.value = adminPassword;
  });
  renderAssetContextSummary(payload);
}

function ensureAssetContext(payload) {
  if (!payload.instance_id) throw new Error("Choose a workspace first");
  if (!payload.superset_admin_secret_id && !payload.superset_admin_password) {
    throw new Error("Choose saved admin access or enter the admin password");
  }
}

function renderAssetContextSummary(payload = assetContextPayload()) {
  const node = $("#assetContextSummary");
  if (!node) return;
  const instance = selectedAssetInstance(payload);
  if (!instance) {
    node.className = "asset-context-summary warning";
    node.textContent = "No workspace selected.";
    return;
  }
  const secret = payload.superset_admin_secret_id
    ? adminSecretsForInstance(instance.id).find((s) => String(s.id) === String(payload.superset_admin_secret_id))
    : null;
  const status = instance.status === "active" ? "ready" : "warning";
  node.className = `asset-context-summary ${status}`;
  if (secret) {
    node.textContent = `${instanceLabel(instance)} is selected with saved admin access #${secret.id}.`;
  } else if (payload.superset_admin_password) {
    node.textContent = `${instanceLabel(instance)} is selected with the entered admin password.`;
  } else {
    node.className = "asset-context-summary warning";
    node.textContent = `${instanceLabel(instance)} is selected. Add admin access before changing assets.`;
  }
}

function setAssetCount(selector, value) {
  const node = $(selector);
  if (node) node.textContent = String(value || 0);
}

function renderAssetCounts() {
  setAssetCount("#assetDatabaseCount", state.assets.databases.length);
  setAssetCount("#assetDatasetCount", state.assets.datasets.length);
  setAssetCount("#assetChartCount", state.assets.charts.length);
}

function setSelectOptions(select, rows, labelFn, emptyLabel) {
  if (!select) return;
  const current = select.value;
  const options = rows.map((row) => `<option value="${safe(row.id)}">${safe(labelFn(row))}</option>`).join("");
  select.innerHTML = `<option value="">${safe(emptyLabel)}</option>` + options;
  if (current && rows.some((row) => String(row.id) === String(current))) {
    select.value = current;
  } else if (rows.length === 1) {
    select.value = String(rows[0].id);
  }
}

function populateAssetReferenceSelects() {
  setSelectOptions(
    $("#ds_dbid"),
    state.assets.databases,
    (db) => db.database_name || `Database #${db.id}`,
    "No connected database yet"
  );
  setSelectOptions(
    $("#ch_dsid"),
    state.assets.datasets,
    (dataset) => {
      const dbName = dataset.database?.database_name || dataset.database?.id || "database";
      return `${dataset.schema ? `${dataset.schema}.` : ""}${dataset.table_name || `Dataset #${dataset.id}`} (${dbName})`;
    },
    "No published dataset yet"
  );
}

function renderAssetResult(kind, data = {}) {
  const node = $("#assetOutput");
  if (!node) return;
  const titleByKind = {
    loaded: "Workspace loaded",
    database: "Database connected",
    dataset: "Dataset published",
    chart: "Chart created",
    preset: "Connection details ready",
  };
  const detailByKind = {
    loaded: `${state.assets.databases.length} databases, ${state.assets.datasets.length} datasets, ${state.assets.charts.length} charts`,
    database: `${data.database_name || data.result?.database_name || "Database"} is available in this workspace.`,
    dataset: `${data.table_name || data.result?.table_name || "Table"} is ready for charts.`,
    chart: `${data.slice_name || data.result?.slice_name || "Chart"} was created.`,
    preset: `${data.database_name || "Database"} values are filled in.`,
  };
  const openUrl = data.open_url;
  node.style.display = "flex";
  node.innerHTML = `
    <div>
      <strong>${safe(titleByKind[kind] || "Done")}</strong>
      <span>${safe(detailByKind[kind] || "The request completed.")}</span>
    </div>
    ${openUrl ? `<a class="open-link" href="${safe(openUrl)}" target="_blank" rel="noreferrer">Open chart ↗</a>` : ""}
  `;
}

async function loadAssets(options = {}) {
  syncAssetFormsFromContext();
  const payload = assetContextPayload();
  ensureAssetContext(payload);

  const response = await api("/superset/assets", { method: "POST", body: JSON.stringify(payload) });
  const result = response.result || {};
  state.assets = {
    databases: result.databases?.result || [],
    datasets: result.datasets?.result || [],
    charts: result.charts?.result || [],
  };

  renderTable("#databaseTable", state.assets.databases, [
    { label: "ID", key: "id" },
    { label: "Name", key: "database_name" },
    { label: "Backend", key: "backend" },
    { label: "SQL Lab", render: (r) => r.expose_in_sqllab ? "Yes" : "No" },
  ]);

  const instanceUrl = selectedAssetInstance(payload)?.url || "http://localhost:8088";

  renderTable("#datasetTable", state.assets.datasets, [
    { label: "ID", key: "id" },
    { label: "Database", render: (r) => safe(r.database?.database_name || r.database?.id) },
    { label: "Schema", key: "schema" },
    { label: "Table", key: "table_name" },
    { label: "", render: (r) => `<a class="open-link" href="${safe(instanceUrl)}/explore/?datasource_type=table&datasource_id=${safe(r.id)}" target="_blank" rel="noreferrer">Explore ↗</a>` },
  ]);

  renderTable("#chartTable", state.assets.charts, [
    { label: "ID", key: "id" },
    { label: "Name", key: "slice_name" },
    { label: "Data Source", key: "datasource_name_text" },
    { label: "", render: (r) => `<a class="open-link" href="${safe(instanceUrl)}/explore/?slice_id=${safe(r.id)}" target="_blank" rel="noreferrer">Open ↗</a>` },
  ]);

  renderAssetCounts();
  populateAssetReferenceSelects();
  if (!options.quiet) renderAssetResult("loaded");
}

async function loadSyncRefs() {
  await Promise.all([loadUsersRoles(), loadTenants(), loadInstances()]);
  await loadSecrets();
}

/* ─── Formatters ──────────────────────────────────────── */

function formatDate(iso) {
  if (!iso) return "—";
  try {
    const d = new Date(iso);
    return d.toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" }) +
      " " + d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
  } catch {
    return safe(iso);
  }
}

function instanceLabel(instance) {
  const t = state.tenants.find((t) => t.id === instance.tenant_id);
  return t ? t.name : `Org #${instance.tenant_id}`;
}

function showOutput(selector, data) {
  const el = $(selector);
  if (!el) return;
  el.style.display = "block";
  el.textContent = JSON.stringify(data, null, 2);
}

function renderLaunchResult(result) {
  const el = $("#launchResult");
  if (!el) return;
  el.removeAttribute("aria-busy");
  const user = state.users.find((row) => row.id === result.user_id);
  const tenant = state.tenants.find((row) => row.id === result.tenant_id);
  el.innerHTML = `
    <div class="result-ready">
      <p class="eyebrow">Ready to use</p>
      <h3>${safe(user ? user.display_name : `User #${result.user_id}`)}</h3>
      <p>${safe(tenant ? tenant.name : `Organization #${result.tenant_id}`)} · ${safe(result.superset_role_name)}</p>
      <a class="launch-link" href="${safe(result.login_url)}" target="_blank" rel="noreferrer">Open Superset</a>
      <div class="credential-grid">
        <div><span>Username</span><strong>${safe(result.superset_username)}</strong></div>
        <div class="secret-reveal" data-secret-value="${safe(result.superset_password)}"><span>Password</span><strong>Concealed</strong><button type="button" data-reveal-secret>Reveal once</button></div>
      </div>
      <p class="result-note">Generated passwords are concealed by default and should be transferred once through an approved channel.</p>
    </div>
  `;
}

function renderLaunchProgress(payload = {}) {
  const el = $("#launchResult");
  if (!el) return;
  const mode = payload.force_new_instance ? "Provisioning a new Superset instance" : "Finding or provisioning the Superset instance";
  el.setAttribute("aria-busy", "true");
  el.innerHTML = `
    <div class="result-progress">
      <div class="launch-spinner" aria-hidden="true"></div>
      <p class="eyebrow">Backend is working</p>
      <h3>${safe(mode)}</h3>
      <p>Keep this page open until credentials appear. Provisioning can take a few minutes while files are generated, containers start, admin login is verified, and the Superset user is synced.</p>
      <ol class="progress-steps">
        <li>Reserve port and metadata database</li>
        <li>Render Docker Compose and Superset config</li>
        <li>Start Superset and validate admin credentials</li>
        <li>Create or update the Superset user and role</li>
      </ol>
    </div>
  `;
}

function renderLaunchError(error) {
  const el = $("#launchResult");
  if (!el) return;
  el.removeAttribute("aria-busy");
  el.innerHTML = `
    <div class="result-error">
      <p class="eyebrow">Launch failed</p>
      <h3>Backend did not finish the request</h3>
      <p>${safe(error.message || error)}</p>
      ${error.requestId ? `<code>Request ${safe(error.requestId)}</code>` : ""}
    </div>
  `;
}

function renderCredentialIssueResult(result) {
  const el = $("#credentialIssueOutput");
  if (!el) return;
  el.style.display = "block";
  el.innerHTML = `
    <div class="result-ready compact">
      <p class="eyebrow">Credential created</p>
      <h3>${safe(result.superset_username)}</h3>
      <a class="launch-link" href="${safe(result.login_url)}" target="_blank" rel="noreferrer">Open Superset</a>
      <div class="credential-grid">
        <div><span>Role</span><strong>${safe(result.superset_role_name)}</strong></div>
        <div class="secret-reveal" data-secret-value="${safe(result.superset_password)}"><span>Password</span><strong>Concealed</strong><button type="button" data-reveal-secret>Reveal once</button></div>
      </div>
      <p class="result-note">Password is hidden after generation; reveal only when handing it to the intended user.</p>
    </div>
  `;
}

function setLaunchFormBusy(form, busy) {
  const submit = form.querySelector("button[type=submit]");
  Array.from(form.elements).forEach((control) => { control.disabled = busy; });
  if (submit) submit.textContent = busy ? "Working... wait for credentials" : "Create Login & Launch Link";
}

async function refreshAfterLaunch(result) {
  await Promise.all([loadTenants(), loadUsersRoles()]);
  await loadInstances();
  await loadSecrets();
  await refreshOverview();
  renderLaunchResult(result);
}

/* ─── Form Submission ─────────────────────────────────── */

async function submitJson(form, path, onDone) {
  const payload = payloadFromForm(form);
  const result = await api(path, { method: "POST", body: JSON.stringify(payload) });
  form.reset();
  if (onDone) await onDone(result);
  return result;
}

/* ─── Run with toast feedback ─────────────────────────── */

async function run(label, work) {
  try {
    toast(`${label}…`, "info");
    await work();
    toast(`${label} — done!`, "ok");
  } catch (error) {
    console.error(error);
    const suffix = error.requestId ? ` (request ${error.requestId})` : "";
    toast(`${label} failed: ${error.message}${suffix}`, "error");
  }
}

/* ─── Form drawer toggle ─────────────────────────────── */

function wireDrawers() {
  $$("[data-toggle]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const drawer = $(`#${btn.dataset.toggle}`);
      if (drawer) drawer.classList.toggle("open");
    });
  });
}

/* ─── Navigation ──────────────────────────────────────── */

function confirmDangerousAction({ title, message, token }) {
  return new Promise((resolve) => {
    const modal = $("#confirmModal");
    const titleNode = $("#confirmTitle");
    const messageNode = $("#confirmMessage");
    const tokenNode = $("#confirmTokenText");
    const input = $("#confirmTokenInput");
    const accept = $("#confirmAccept");
    const cancel = $("#confirmCancel");
    if (!modal || !input || !accept || !cancel) {
      resolve(window.confirm(message));
      return;
    }
    const expected = String(token);
    titleNode.textContent = title;
    messageNode.textContent = message;
    tokenNode.textContent = expected;
    input.value = "";
    accept.disabled = true;
    modal.hidden = false;
    input.focus();

    const cleanup = (value) => {
      modal.hidden = true;
      input.removeEventListener("input", onInput);
      accept.removeEventListener("click", onAccept);
      cancel.removeEventListener("click", onCancel);
      modal.removeEventListener("click", onBackdrop);
      document.removeEventListener("keydown", onKeydown);
      resolve(value);
    };
    const onInput = () => { accept.disabled = input.value !== expected; };
    const onAccept = () => cleanup(true);
    const onCancel = () => cleanup(false);
    const onBackdrop = (event) => { if (event.target === modal) cleanup(false); };
    const onKeydown = (event) => { if (event.key === "Escape") cleanup(false); };
    input.addEventListener("input", onInput);
    accept.addEventListener("click", onAccept);
    cancel.addEventListener("click", onCancel);
    modal.addEventListener("click", onBackdrop);
    document.addEventListener("keydown", onKeydown);
  });
}

async function confirmAndDelete(type, id, label) {
  const endpoints = {
    tenant: `/tenants/${id}`,
    instance: `/instances/${id}`,
    "role-assignment": `/role-assignments/${id}`,
  };
  const refreshers = {
    tenant: async () => { await Promise.all([loadTenants(), loadUsersRoles(), loadInstances()]); },
    instance: async () => { await Promise.all([loadInstances(), loadSecrets()]); },
    "role-assignment": loadUsersRoles,
  };
  const endpoint = endpoints[type];
  if (!endpoint) return;
  const names = { tenant: "organization", instance: "instance", "role-assignment": "role assignment" };
  const confirmed = await confirmDangerousAction({
    title: `Delete ${names[type]}`,
    message: `This will delete ${names[type]} "${label}" and may remove related access or instance resources.`,
    token: "DELETE",
  });
  if (!confirmed) return;
  await run("Deleting", async () => {
    await api(endpoint, { method: "DELETE" });
    await refreshers[type]();
    await refreshOverview();
  });
}

async function openInstanceFromTable(button) {
  const instanceId = button.dataset.openInstance;
  const url = button.dataset.openUrl;
  if (!instanceId || !url || button.disabled) return;
  const opened = window.open("about:blank", "_blank");
  if (opened) opened.opener = null;
  button.disabled = true;
  try {
    toast("Starting instance…", "info");
    await api(`/instances/${instanceId}/lifecycle`, { method: "POST", body: JSON.stringify({ status: "active" }) });
    await loadInstances();
    if (opened) {
      opened.location.href = url;
    } else {
      window.open(url, "_blank", "noopener,noreferrer");
    }
    toast("Instance started — opening Superset", "ok");
  } catch (error) {
    if (opened) opened.close();
    console.error(error);
    toast(`Open failed: ${error.message}`, "error");
  } finally {
    button.disabled = false;
  }
}

function refreshStoredTable(target) {
  const view = state.tableViews[target];
  if (!view?.columns) return;
  renderTable(target, view.rows || [], view.columns);
}

function wireTableActions() {
  document.addEventListener("input", (event) => {
    const input = event.target.closest("[data-table-filter]");
    if (!input) return;
    const target = input.dataset.tableFilter;
    const cursor = input.selectionStart || input.value.length;
    state.tableViews[target] = { ...(state.tableViews[target] || { pageSize: 10 }), q: input.value, page: 1, pageSize: 10 };
    refreshStoredTable(target);
    const nextInput = $$('[data-table-filter]').find((candidate) => candidate.dataset.tableFilter === target);
    if (nextInput) {
      nextInput.focus();
      nextInput.setSelectionRange(cursor, cursor);
    }
  });

  document.addEventListener("click", (event) => {
    const revealButton = event.target.closest("[data-reveal-secret]");
    if (revealButton) {
      const box = revealButton.closest(".secret-reveal");
      const value = box?.dataset.secretValue || "";
      const output = box?.querySelector("strong");
      if (output) output.textContent = value;
      revealButton.disabled = true;
      revealButton.textContent = "Revealed";
      return;
    }

    const pageButton = event.target.closest("[data-table-page]");
    if (pageButton && !pageButton.disabled) {
      const target = pageButton.dataset.tablePage;
      const delta = Number(pageButton.dataset.pageDelta || 0);
      const current = state.tableViews[target] || { q: "", page: 1, pageSize: 10 };
      state.tableViews[target] = { ...current, page: current.page + delta };
      refreshStoredTable(target);
      return;
    }
    const openButton = event.target.closest("[data-open-instance]");
    if (openButton) {
      event.preventDefault();
      openInstanceFromTable(openButton);
      return;
    }

    const button = event.target.closest("[data-delete-type]");
    if (!button || button.disabled) return;
    confirmAndDelete(button.dataset.deleteType, button.dataset.deleteId, button.dataset.deleteLabel);
  });
}

function wireNavigation() {
  $$(".nav-btn").forEach((button) => {
    button.addEventListener("click", () => {
      $$(".nav-btn").forEach((n) => n.classList.remove("active"));
      $$(".section").forEach((n) => n.classList.remove("active"));
      button.classList.add("active");
      const section = $(`#${button.dataset.section}`);
      if (section) section.classList.add("active");
      // Close mobile sidebar
      $("#sidebar").classList.remove("mobile-open");
      $("#mobileOverlay").classList.remove("show");
    });
  });

  $$("[data-action]").forEach((button) => {
    button.addEventListener("click", () => {
      const actions = { refreshAll: refreshOverview, loadTenants, loadUsersRoles, loadInstances, loadSecrets, loadSyncRefs, loadAssets };
      const fn = actions[button.dataset.action];
      if (fn) run("Refreshing", fn);
    });
  });

  // Mobile
  const toggle = $("#mobileMenuToggle");
  const overlay = $("#mobileOverlay");
  if (toggle) {
    toggle.addEventListener("click", () => {
      $("#sidebar").classList.toggle("mobile-open");
      overlay.classList.toggle("show");
    });
  }
  if (overlay) {
    overlay.addEventListener("click", () => {
      $("#sidebar").classList.remove("mobile-open");
      overlay.classList.remove("show");
    });
  }
}

/* ─── Wire Forms ──────────────────────────────────────── */

function wireForms() {
  const logoutButton = $("#logoutButton");
  if (logoutButton) {
    logoutButton.addEventListener("click", async () => {
      await api("/auth/logout", { method: "POST" });
      window.location.assign("/api/v1/auth/oidc/login?next=/admin");
    });
  }

  $("#launchAccessForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    await run("Creating login and launch link", async () => {
      const form = e.target;
      const payload = payloadFromForm(form);
      renderLaunchProgress(payload);
      setLaunchFormBusy(form, true);
      try {
        const result = await api("/superset/launch-access", { method: "POST", body: JSON.stringify(payload) });
        renderLaunchResult(result);
        form.reset();
        $("#la_length").value = "14";
        $("#la_admin_user").value = "admin";
        try {
          await refreshAfterLaunch(result);
        } catch (error) {
          console.error(error);
          toast(`Dashboard refresh failed: ${error.message}`, "error");
        }
      } catch (error) {
        renderLaunchError(error);
        throw error;
      } finally {
        setLaunchFormBusy(form, false);
      }
    });
  });

  $("#tenantForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    await run("Creating organization", async () => {
      await submitJson(e.target, "/tenants", loadTenants);
      closeDrawer("tenantFormDrawer");
    });
  });

  $("#userForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    await run("Creating person", async () => {
      await submitJson(e.target, "/users", loadUsersRoles);
      closeDrawer("userFormDrawer");
    });
  });

  $("#roleAssignmentForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    await run("Assigning role", async () => {
      await submitJson(e.target, "/role-assignments", loadUsersRoles);
      closeDrawer("roleFormDrawer");
    });
  });

  $("#prepareLocalForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    await run("Setting up local instance", async () => {
      await submitJson(e.target, "/provisioning/prepare-local", loadInstances);
      closeDrawer("prepareFormDrawer");
    });
  });

  $("#instanceForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    await run("Registering instance", async () => {
      await submitJson(e.target, "/instances", loadInstances);
      closeDrawer("instanceFormDrawer");
    });
  });

  $("#lifecycleForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const payload = payloadFromForm(e.target);
    const instance = state.instances.find((row) => Number(row.id) === Number(payload.instance_id));
    if (["suspended", "disabled", "deleted"].includes(payload.status)) {
      const confirmed = await confirmDangerousAction({
        title: `Change instance to ${payload.status}`,
        message: `${instance ? instanceLabel(instance) : `Instance #${payload.instance_id}`} will be marked ${payload.status}. Active users may lose access until an operator restores the instance.`,
        token: payload.status.toUpperCase(),
      });
      if (!confirmed) return;
    }
    await run("Updating status", async () => {
      await api(`/instances/${payload.instance_id}/lifecycle`, { method: "POST", body: JSON.stringify({ status: payload.status }) });
      await loadInstances();
    });
  });

  $("#checkHealth").addEventListener("click", async () => {
    const instanceId = $('select[name="instance_id"]')?.value;
    if (!instanceId) return toast("Select an instance first", "error");
    await run("Health check", async () => {
      await api(`/instances/${instanceId}/health-checks`, { method: "POST" });
      await loadHealth(instanceId);
    });
  });

  $("#secretForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    await run("Saving credentials", async () => {
      await submitJson(e.target, "/secrets/superset-admin", loadSecrets);
      closeDrawer("secretFormDrawer");
    });
  });

  $("#credentialIssueForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    await run("Generating login", async () => {
      const result = await api("/superset/issue-credentials", { method: "POST", body: JSON.stringify(payloadFromForm(e.target)) });
      renderCredentialIssueResult(result);
      await Promise.all([loadUsersRoles(), loadSecrets()]);
    });
  });

  ["#aa_inst", "#aa_secret", "#aa_pass"].forEach((selector) => {
    const control = $(selector);
    if (!control) return;
    const eventName = selector === "#aa_pass" ? "input" : "change";
    control.addEventListener(eventName, () => {
      if (selector === "#aa_inst") {
        const passwordInput = $("#aa_pass");
        if (passwordInput) passwordInput.value = "";
        fillAssetCredentialSelect({ autoSelect: true });
      }
      syncAssetFormsFromContext();
    });
  });

  const mockButton = $("#useMockDatabase");
  if (mockButton) {
    mockButton.addEventListener("click", () => {
      $("#db_name").value = "Mock Pagila Local";
      $("#db_uri").value = "postgresql+psycopg2://superset:superset@superset-db-1:5432/mock_pagila";
      $("#ds_schema").value = "public";
      $("#ds_table").value = "rental";
      $("#ch_name").value = "Mock Pagila Rentals Table";
      renderAssetResult("preset", { database_name: "Mock Pagila Local" });
    });
  }

  $("#assetAuthForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    await run("Loading workspace", loadAssets);
  });

  $("#databaseForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    await run("Connecting database", async () => {
      syncAssetFormsFromContext();
      const payload = payloadFromForm(e.target);
      ensureAssetContext(payload);
      const result = await api("/superset/databases", { method: "POST", body: JSON.stringify(payload) });
      await loadAssets({ quiet: true });
      renderAssetResult("database", result.result || result);
    });
  });

  $("#datasetForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    await run("Publishing dataset", async () => {
      syncAssetFormsFromContext();
      const payload = payloadFromForm(e.target);
      ensureAssetContext(payload);
      const result = await api("/superset/datasets", { method: "POST", body: JSON.stringify(payload) });
      await loadAssets({ quiet: true });
      renderAssetResult("dataset", result.result?.result || payload);
    });
  });

  $("#chartForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    await run("Creating chart", async () => {
      syncAssetFormsFromContext();
      const payload = payloadFromForm(e.target);
      ensureAssetContext(payload);
      payload.datasource_type = "table";
      const result = await api("/superset/charts", { method: "POST", body: JSON.stringify(payload) });
      const chartId = result.result?.id;
      const instance = state.instances.find((row) => row.id === payload.instance_id);
      const baseUrl = instance?.url || "http://localhost:8088";
      await loadAssets({ quiet: true });
      const openUrl = chartId ? `${baseUrl}/explore/?slice_id=${chartId}` : null;
      renderAssetResult("chart", { ...(result.result?.result || payload), open_url: openUrl });
      if (chartId) window.open(openUrl, "_blank", "noopener,noreferrer");
    });
  });

  $("#syncUserForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    await run("Syncing person to Superset", async () => {
      const result = await api("/superset/sync-user", { method: "POST", body: JSON.stringify(payloadFromForm(e.target)) });
      showOutput("#syncOutput", result);
    });
  });

  $("#permissionSyncForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    await run("Copying permissions", async () => {
      const result = await api("/superset/sync-role-permissions-local", { method: "POST", body: JSON.stringify(payloadFromForm(e.target)) });
      showOutput("#syncOutput", result);
    });
  });
}

function closeDrawer(id) {
  const drawer = $(`#${id}`);
  if (drawer) drawer.classList.remove("open");
}

/* ─── Auth Init ───────────────────────────────────────── */

async function initAuth() {
  try {
    state.actor = await api("/auth/session");
  } catch (error) {
    const localDevelopment = ["localhost", "127.0.0.1", "::1"].includes(window.location.hostname);
    if (error.status === 401 && localDevelopment) {
      localStorage.setItem("cp_api_key", "dev-control-plane-key");
      localStorage.setItem("cp_actor_user_id", "1");
      state.actor = await api("/auth/session");
    } else if (error.status === 401) {
      window.location.assign("/api/v1/auth/oidc/login?next=/admin");
      return false;
    } else {
      throw error;
    }
  }
  const logoutButton = $("#logoutButton");
  if (logoutButton) logoutButton.hidden = state.actor?.auth_mode !== "browser_session";
  renderOperatorProfile();
  return true;
}

/* ─── Boot ────────────────────────────────────────────── */

window.addEventListener("DOMContentLoaded", async () => {
  if (!await initAuth()) return;
  wireNavigation();
  wireTableActions();
  wireDrawers();
  wireForms();
  await run("Loading dashboard", refreshOverview);
});
