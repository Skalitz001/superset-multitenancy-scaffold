# 2026-06-20 Session Log

Timestamp: 2026-06-20 18:53:11 IST

## Summary

This session focused on cleanup and admin-control-plane behavior for organizations, Superset instances, role assignments, and credential generation.

Completed work:

- Committed the previously dirty control-plane/provisioning work as `cd05e84 Preserve control plane provisioning work`.
- Added delete actions for organizations, Superset instances, and role assignments in the backend and admin UI.
- Corrected delete behavior so normal list endpoints hide deleted organizations and instances.
- Updated instance deletion so Docker-backed instances call deprovision before being marked deleted.
- Released deleted organization slugs by renaming deleted rows to `deleted-{id}-{old_slug}`, then reconciled existing deleted rows:
  - `tenant-c` -> `deleted-3-tenant-c`
  - `tenant-d` -> `deleted-4-tenant-d`
- Added validation before saving Superset admin credentials so invalid admin passwords are rejected instead of being stored.
- Removed invalid saved admin secrets found during debugging for the newly created tenant-c instances.
- Updated Superset user sync so issuing credentials for an existing Superset username updates that user password/role instead of failing before credentials can be shown.
- Ran the control-plane test suite successfully after the latest backend changes: `35 passed`.

## Current Unresolved Issue

The user reports that the issue is still not solved:

- The new instance credential validation still does not work as expected.
- The UI is still not showing generated Superset credentials and the login link after the launch/access flow.

Observed during debugging:

- Active `tenant-c` instance was at `http://localhost:8089`.
- Saved admin credentials for the new tenant-c instance returned `401 Unauthorized` from Superset login.
- Invalid saved admin secrets were removed, leaving the active tenant-c instance without a saved admin credential.
- The backend was restarted with fixes, but the user still reports the same problem.

## Next Investigation Steps

- Reproduce the exact UI operation the user is running and capture the failing `/api/v1/superset/launch-access` or `/api/v1/superset/issue-credentials` response.
- Check browser console/network output for the request that should populate the result panel.
- Confirm which instance ID the UI selected when storing admin credentials and launching access.
- Verify the real Superset admin credential directly against `POST /api/v1/security/login` for the selected instance.
- If Superset admin login succeeds but launch still fails, trace user creation/update in Superset and inspect the backend response body.

## 2026-06-21 follow-up: provisioning credential issue resolved

The persistent new-instance credential/link failure was traced to Docker tenant provisioning reusing an existing Superset metadata database. The init container ran `superset fab create-admin ... || true`, so when the `admin` user already existed, the command failed harmlessly and did not update the password. The control plane then saved a newly generated admin password that Superset never accepted, causing Launch Access to fail before returning generated credentials/link.

Fixes applied:
- The tenant Docker compose template now falls back to `superset fab reset-password --username admin --password ...` when `create-admin` finds an existing admin user.
- Provisioning now waits for a real Superset admin login with the generated password before saving the admin secret and marking the instance active.
- The live tenant-c instance was reconciled: instance 15 is marked Docker-backed, its Superset admin password was reset to match saved secret 15, and the stale deleted tenant-c-12 stack was deprovisioned.

Verification:
- `pytest tests/control_plane` passes: 35 passed.
- `POST /api/v1/superset/launch-access` for tenant-c returned `201`, `http://localhost:8089/login/`, generated username `tenant_c_smoke`, and a generated password.
- The generated `tenant_c_smoke` Superset credential successfully logged in against `http://localhost:8089`.

## 2026-06-21 follow-up: provisioning mismatch root cause fixed

The provisioning issue persisted because Superset `fab create-admin` prints `Error! User already exists admin` but exits successfully in the current Superset image. The previous compose fallback used `create-admin || reset-password`, so `reset-password` did not run when the admin already existed. That left the core Superset metadata DB with an older admin password while the control plane stored the newly generated password.

Final fixes:
- The tenant compose template now always runs `superset fab reset-password --username admin --password ...` after `create-admin || true`.
- Launch Access and `/instances/provision` now store newly provisioned instances as `docker`, not `dedicated`.
- Launch Access now passes user-provided initial admin passwords through to Docker provisioning and uses the newly saved, instance-scoped admin secret when issuing user credentials.
- The UI now exposes admin credential fields in Launch Access and refreshes the dashboard/instance lists immediately after a launch succeeds.
- Instance 16 was reconciled to `docker`/`active`; saved admin secret 17 was created and verified against `http://localhost:8089`.

Verification:
- Full control-plane suite passed: 35 tests.
- Live smoke provisioned a fresh tenant on port 8096 using user-provided admin password `SmokeAdmin123!`, returned generated user credentials/link, and then cleaned up the smoke instance and tenant.
- Current Docker state has only tenant-c plus the base Superset stack running; no smoke stack remains.

## 2026-06-21 follow-up: duplicate Superset email handling fixed

After the provisioning credential fix, tenant-c Launch Access still returned 502 for the same control-plane person when a different Superset username was requested. Superset rejected `POST /api/v1/security/users/` with 422 because the email already existed from an earlier generated user. The sync layer only matched existing Superset users by username.

Fixes applied:
- Superset client can now find users by email.
- Superset user sync now updates an existing user when either username or email matches, then resets password/role and returns the generated credential payload.

Verification:
- Tenant-c Launch Access returned 201 for active instance 16 with username `tenant_c_final_check` and credential secret 20.
- Secret 20 was decrypted locally and the generated credential successfully logged into `http://localhost:8089`.
- Full control-plane suite passed: 36 tests.

## 2026-06-22 follow-up: Launch Access wait state and new-instance option

The UI still looked stuck because users could submit Launch Access while the backend was doing slow provisioning work without a clear in-page wait state. Browsers were also still requesting the older `launch-refresh-fix` asset until the static query string changed.

Fixes applied:
- Launch Access now renders an explicit backend-working panel before calling `/api/v1/superset/launch-access`.
- The Launch Access form is disabled while the backend provisions files, starts Superset, validates admin login, and syncs the Superset user.
- Generated credentials remain visible even if the dashboard refresh fails afterward.
- The admin portal exposes `Provision a new Superset instance for this launch`, which sends `force_new_instance=true` so an existing organization can intentionally get a new Docker-backed Superset instance instead of reusing the latest active one.
- Superset user updates now preserve existing role ids and append the new role, preventing a second issued role from replacing the previous role list.

Verification:
- `node --check src/control_plane/app/static/admin/app.js` passed.
- Full control-plane suite passed: 40 tests.
- Restarted `http://localhost:8080/admin`; the served page loads `20260622-launch-wait-instance-fix`, and OpenAPI exposes `force_new_instance` on `SupersetLaunchAccessRequest`.

