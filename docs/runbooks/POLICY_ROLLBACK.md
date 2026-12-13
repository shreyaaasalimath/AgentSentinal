# Runbook: roll back a policy

1. Policies → choose the previous version → **Roll back to this** with a note (roles owner or security_admin).
2. Pending approvals issued under the rolled-back version become invalid at execution time because approvals are bound
   to the policy version; requesters must resubmit.
3. Confirm with the twin that the restored version behaves as expected on recent history.
