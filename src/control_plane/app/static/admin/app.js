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
};

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

/* ─── Auth ────────────────────────────────────────────── */

function authHeaders() {
  return {
    "X-Control-Plane-API-Key": localStorage.getItem("cp_api_key") || "dev-control-plane-key",
    "X-Actor-User-Id": localStorage.getItem("cp_actor_user_id") || "1",
  };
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

function deleteButton(type, id, label, disabled = false) {
  const title = disabled ? "Already deleted" : `Delete ${label}`;
  return `<button class="btn-danger-link" type="button" data-delete-type="${safe(type)}" data-delete-id="${safe(id)}" data-delete-label="${safe(label)}" title="${safe(title)}" ${disabled ? "disabled" : ""}>Delete</button>`;
}

function openInstanceButton(instance) {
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
  const headers = { ...authHeaders(), ...(options.headers || {}) };
  if (options.body && !headers["content-type"]) headers["content-type"] = "application/json";
  const response = await fetch(`/api/v1${path}`, { ...options, headers, cache: "no-store" });
  const text = await response.text();
  let body = null;
  try { body = text ? JSON.parse(text) : null; } catch { body = text; }
  if (!response.ok) {
    const detail = body && body.detail ? (typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail)) : text || response.statusText;
    throw new Error(detail);
  }
  return body;
}

/* ─── Rendering ───────────────────────────────────────── */

function renderTable(target, rows, columns) {
  const node = $(target);
  if (!node) return;
  if (!rows || rows.length === 0) {
    node.innerHTML = `<div class="empty-state"><div class="empty-icon">📭</div><p>Nothing here yet</p></div>`;
    return;
  }
  const head = columns.map((col) => `<th>${col.label}</th>`).join("");
  const body = rows
    .map((row) => `<tr>${columns.map((col) => `<td>${col.render ? col.render(row) : safe(row[col.key])}</td>`).join("")}</tr>`)
    .join("");
  node.innerHTML = `<div class="table-wrap"><table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>`;
}

function fillSelect(selector, rows, labelFn, valueKey = "id", emptyLabel = null) {
  $$(selector).forEach((select) => {
    const current = select.value;
    const first = emptyLabel ? `<option value="">${emptyLabel}</option>` : "";
    select.innerHTML = first + rows.map((row) => `<option value="${row[valueKey]}">${safe(labelFn(row))}</option>`).join("");
    if (current) select.value = current;
  });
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
    { label: "Name", key: "display_name" },
    { label: "Email", key: "email" },
    { label: "Status", render: (r) => badge(r.status) },
    { label: "Created", render: (r) => formatDate(r.created_at) },
  ]);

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

  renderTable("#tenantTable", state.tenants, [
    { label: "ID", key: "id" },
    { label: "Name", key: "name" },
    { label: "Identifier", key: "slug" },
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
    { label: "URL", key: "url" },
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
    { label: "Name", key: "name" },
    { label: "For Instance", key: "target_id" },
    { label: "Saved By", key: "created_by" },
    { label: "Saved", render: (r) => formatDate(r.created_at) },
    { label: "Last Rotated", render: (r) => r.rotated_at ? formatDate(r.rotated_at) : "—" },
  ]);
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
    { label: "URL", key: "url" },
    { label: "Status", render: (r) => badge(r.status) },
    { label: "", render: (r) => `<a class="open-link" href="${safe(r.url)}" target="_blank" rel="noreferrer">Open ↗</a>` },
  ]);

  renderTable("#overviewHealth", state.health.slice(0, 5), [
    { label: "Instance", key: "instance_id" },
    { label: "Result", render: (r) => badge(r.status) },
    { label: "When", render: (r) => formatDate(r.checked_at) },
  ]);
}

async function loadAssets() {
  const form = $("#assetAuthForm");
  const payload = payloadFromForm(form);
  if (!payload.instance_id && state.instances[0]) payload.instance_id = state.instances[0].id;
  if (!payload.superset_admin_secret_id && state.secrets[0]) payload.superset_admin_secret_id = state.secrets[0].id;
  if (!payload.instance_id) throw new Error("Select or create an instance first");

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

  const instanceUrl = state.instances.find((i) => i.id === payload.instance_id)?.url || "http://localhost:8088";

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

  showOutput("#assetOutput", {
    databases: state.assets.databases.length,
    datasets: state.assets.datasets.length,
    charts: state.assets.charts.length,
  });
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
        <div><span>Password</span><strong>${safe(result.superset_password)}</strong></div>
      </div>
      <p class="result-note">Password is shown once here and stored encrypted for admin recovery.</p>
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
    toast(`${label} failed: ${error.message}`, "error");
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
  if (!window.confirm(`Delete ${names[type]} "${label}"?`)) return;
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

function wireTableActions() {
  document.addEventListener("click", (event) => {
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
      showOutput("#credentialIssueOutput", {
        login_url: result.login_url,
        username: result.superset_username,
        password: result.superset_password,
        person_id: result.user_id,
        instance_id: result.instance_id,
        role: result.superset_role_name,
        stored_secret_id: result.credential_secret_id,
      });
      await Promise.all([loadUsersRoles(), loadSecrets()]);
    });
  });

  $("#assetAuthForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    await run("Loading Superset assets", loadAssets);
  });

  $("#databaseForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    await run("Connecting database", async () => {
      const result = await api("/superset/databases", { method: "POST", body: JSON.stringify(payloadFromForm(e.target)) });
      showOutput("#assetOutput", result);
      closeDrawer("databaseFormDrawer");
      await loadAssets();
    });
  });

  $("#datasetForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    await run("Creating dataset", async () => {
      const result = await api("/superset/datasets", { method: "POST", body: JSON.stringify(payloadFromForm(e.target)) });
      showOutput("#assetOutput", result);
      closeDrawer("datasetFormDrawer");
      await loadAssets();
    });
  });

  $("#chartForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    await run("Creating chart", async () => {
      const payload = payloadFromForm(e.target);
      payload.datasource_type = "table";
      const result = await api("/superset/charts", { method: "POST", body: JSON.stringify(payload) });
      const chartId = result.result?.id;
      const instance = state.instances.find((row) => row.id === payload.instance_id);
      const baseUrl = instance?.url || "http://localhost:8088";
      showOutput("#assetOutput", { ...result, open_url: chartId ? `${baseUrl}/explore/?slice_id=${chartId}` : null });
      closeDrawer("chartFormDrawer");
      await loadAssets();
      if (chartId) window.open(`${baseUrl}/explore/?slice_id=${chartId}`, "_blank", "noopener,noreferrer");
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

function initAuth() {
  $("#apiKey").value = localStorage.getItem("cp_api_key") || "dev-control-plane-key";
  $("#actorUserId").value = localStorage.getItem("cp_actor_user_id") || "1";
  $("#saveAuth").addEventListener("click", () => {
    localStorage.setItem("cp_api_key", $("#apiKey").value);
    localStorage.setItem("cp_actor_user_id", $("#actorUserId").value);
    run("Reconnecting", refreshOverview);
  });
}

/* ─── Boot ────────────────────────────────────────────── */

window.addEventListener("DOMContentLoaded", async () => {
  initAuth();
  wireNavigation();
  wireTableActions();
  wireDrawers();
  wireForms();
  await run("Loading dashboard", refreshOverview);
});
