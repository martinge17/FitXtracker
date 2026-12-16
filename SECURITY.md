# Security Policy

## Reporting a vulnerability

Please report vulnerabilities privately via GitHub Security Advisories:
<https://github.com/martinge17/fitxexporter/security/advisories/new>

Do not open a public issue for a security report. You will get a response
within 7 days.

## Scope

FitX Tracker is a local, loopback-bound proxy. It handles your FitX account
credentials and session cookie, so the following are in scope:

- Any way the server could leak credentials, cookie values, or upstream
  response bodies (in responses or logs).
- Any way a crafted `FITX_SESSION` or request could make the
  server contact hosts other than `mein.fitx.de` or inject headers.
- Secrets or personal data ending up in the container image or build context.

By design: credentials are read only from the server environment and sent only
to FitX's login endpoint; logs exclude credentials, cookies, authorization
headers, and upstream bodies; HAR captures are git-ignored and excluded from
the Docker build context.
