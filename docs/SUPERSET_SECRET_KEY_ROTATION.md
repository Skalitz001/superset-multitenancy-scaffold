# Superset SECRET_KEY Rotation Runbook

Use this runbook for a planned Superset metadata-key rotation. It assumes the
control plane and tenant runtime use a managed secret backend such as Vault.
Do not paste either key into a shell command, ticket, chat message, Compose
file, generated config, or log.

## Preconditions

- Schedule a maintenance window and identify the operator, approver, and
  rollback owner.
- Take and verify a control-plane backup and a tenant Superset metadata backup.
- Confirm the supported Superset version documents `PREVIOUS_SECRET_KEY` and
  `superset re-encrypt-secrets` behavior.
- Confirm the new key is available only to the rotation job and the intended
  tenant runtime through the approved secret backend policy.
- Record the current image digest, metadata database identity, current key
  reference, and target key reference without recording key values.

## Rotation

Repeat the following sequence per tenant or controlled tenant batch:

1. Pause provisioning and destructive lifecycle actions for the tenant.
2. Generate a cryptographically random key in the approved secret manager or
   protected job workspace. Use at least 32 random bytes and grant access only
   to the rotation job and tenant runtime.
3. Write the new key as the next secret-manager version. Keep the old key
   available as `PREVIOUS_SECRET_KEY`; do not overwrite it in place.
4. Deploy the tenant migration/maintenance job with:
   - `SUPERSET_SECRET_KEY` set to the new key reference/value through the secret
     delivery mechanism.
   - `PREVIOUS_SECRET_KEY` set to the prior key through the same mechanism.
   - The tenant metadata database URL supplied without embedding credentials in
     command arguments.
5. Run Superset metadata migrations if the target image requires them.
6. Run the re-encryption command as a one-shot job using the same config and
   metadata database:

   ```bash
   superset re-encrypt-secrets
   ```

   The command must run inside the pinned Superset image with the production
   config loaded. Capture exit status and redacted command output only.
7. Roll the tenant web, worker, and beat services with the new key and the old
   key still available as `PREVIOUS_SECRET_KEY` for the documented overlap.
8. Verify login, CSRF, dashboard access, data-source access, worker execution,
   scheduled tasks, and control-plane asset operations.
9. Review audit and error logs for decryption failures. Do not test by printing
   a decrypted credential.
10. After the maximum session lifetime, task retry window, and rollback window,
    revoke the previous key version and remove `PREVIOUS_SECRET_KEY` from the
    runtime. Confirm that no generated Compose or config artifact contains the
    old or new plaintext key.
11. Resume provisioning and record the tenant batch result.

## Rollback

- Before `re-encrypt-secrets` completes, restore the previous runtime image and
  key reference, then restart the tenant services.
- After re-encryption, keep the new key as primary and the previous key as
  `PREVIOUS_SECRET_KEY` while investigating. Do not roll back only application
  code against metadata that was already re-encrypted.
- If metadata corruption or key loss is suspected, stop writes, preserve audit
  logs, restore the verified metadata backup into an isolated database, and
  validate the restore before any promotion.
- Revoke a key only after confirming all tenants, workers, maintenance jobs,
  and rollback artifacts have moved to the new key.

## Evidence

Record the tenant batch, start/end timestamps, image digest, metadata backup
identifiers, secret-manager version identifiers, migration result,
`re-encrypt-secrets` result, smoke-test results, previous-key revocation time,
and operator approvals. Evidence must contain references and outcomes, never
secret values.
