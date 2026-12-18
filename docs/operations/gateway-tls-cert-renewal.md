# Gateway TLS certificate renewal runbook

Trigger: AIOps incident with root cause `tls_cert_expiring` from
`AihostGatewayCertExpiringSoon`, or `aihost_gateway_tls_not_after_seconds` within
30 days of expiry.

The AIOps remediation policy maps `tls_cert_expiring` to the explicit operator
runbook action `gateway-tls-cert-renewal`. It does not start the model
attestation/qualification canary: that service validates inference attestations
and never renews the gateway TLS leaf.

## Controlled renewal and validation

1. Confirm the incident host (`ai-5820-01` or `ai-ms-s1-max-01`) and current
   expiry from the gateway metric; never paste private key material into logs.
2. From the controller checkout, renew the leaf and reload the gateway through
   the existing gateway role (the PKI helper rotates a leaf with under 30 days
   validity and the role's R5 handler drains/restarts/verifies the gateway):

   ```sh
   ansible-playbook -i inventory/production/hosts.yml playbooks/inference.yml \
     --limit <host> --tags orchestrator
   ```

3. Verify the activated gateway is healthy and the new leaf is valid for more
   than 30 days:

   ```sh
   scripts/aihost-status
   openssl x509 -in evidence/<host>/gateway-server.crt -noout -enddate \
     -checkend 2592000
   ```

4. Confirm the AIOps incident resolves when the alert clears; if it does not,
   inspect `aihost-gateway-tls-cert-renewal` audit records in
   `/var/log/local-ai/remediation/audit.jsonl` and the gateway journal.
