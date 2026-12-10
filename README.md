# offline-2fa-service

Self-deployed web service of local two-factor authentication for isolated (air-gapped) corporate networks.
Student's diploma project from group SE-2401. Yerbolatov Ali.

## Problem

Cloud-based MFA services, SMS, and push notifications require external communication channels.
They can not be used in closed networks of state, banking,
industrial, defense and research organizations. Therefore, such
organizations may be forced to rely only on a password that
is prone to phishing, reuse, and credential theft.

The project solves this problem with the help of a local service that works
inside the corporate network and does not depend on the Internet or third-party cloud
providers. It is assumed that there is an internal NTP server and an internal
certification Authority (CA).

## Targeted Users

- **System administrators and information security specialists** —
deploy the service, manage users and control the audit.
- **Employees of the organization** — are authenticated using
password and the second factor.
- **Internal application developers** — connect applications via REST
API or endpoint forward-auth.

## Objective and expected outcome

The purpose of the project is to design and implement the independently
deployable two-factor authentication service suitable for
completely isolated corporate network.

Expected Result:

- a working local service with password authentication and TOTP;
- TOTP connection via QR code and backup recovery codes;
- administrative panel with RBAC and audit log;
- REST API and integration with reverse proxy via forward-auth;
- safe keeping of secrets and protection against brute force and reuse of codes;
- deployment with HTTPS and internal CA without external CDNs and services;
- automatic tests, API specification and operation documentation.

## Project scope:

### Included in MVP

The service provides local authentication by login, password and TOTP without
access to the Internet, SMS, push notifications and cloud MFA providers.
Intended closed network infrastructure includes internal NTP and CA.

- username and password authentication
- TOTP connection via QR code;
- verification of a one-time code and protection against reuse;
- backup recovery codes;
- user and administrator roles;
- audit log;
- REST API and endpoint forward-auth;
- HTTPS with certificates of the internal certification center;
- autonomous deployment without external CDNs and services.

## More Destinations

WebAuthn/FIDO2, OIDC, LDAP/Active Directory, RADIUS and log export to SIEM
are considered as areas for further development and are not
mandatory parts of the current MVP.

The project does not include SMS, e-mail and push notifications through external services,
biometrics and a separate mobile application.

## Current status

At this stage, an analysis of the subject area and project documentation have been prepared:

- proposal and project boundaries;
- literature review and analysis of sources;
- comparison of existing systems and technologies;
- specification of requirements with acceptance criteria;
- architectural diagrams and ADR;
- an interactive HTML prototype of user and administrative scenarios.
- verification and evaluation plan
- project management plan and risks

The FastAPI scaffold now starts locally and provides a health endpoint with an
automated smoke test.

## Selected technologies

- **Backend:** Python and FastAPI
- **MVP storage:** SQLite
- **Integration:** REST API and forward-auth for reverse proxy;
- **Second MVP factor:** TOTP according to RFC 6238;
- **Password hashing:** Argon2id;
- **Encryption of TOTP secrets:** AES-256-GCM with a separate key;
- **Deployment:** stand-alone installation in an isolated network;
- **Diagrams:** draw.io.

## YouTrack & Documentation

- [Project in YouTrack](https://offline2fa.youtrack.cloud/)

## Documentation

- [Project Proposal and Project Scope](docs/proposal.md)
- [Requirements specification](docs/requirements/requirements.md)
- [Verification and Evaluation Plan](docs/verification/plan.md)
- [Project Management Plan and Risks](docs/management/plan-and-risks.md)
- [Bibliography](docs/references.md)
- [Source analysis table](docs/literature-review/sources-table.md)
- [Critical literature review](docs/literature-review/review.md)
- [Comparison of existing systems](docs/literature-review/systems-comparisons.md)
- [Technology Comparison](docs/literature-review/technologies.md)
- [Architecture and diagrams](docs/architecture/architecture.md)
- [Architectural Solutions (ADR)](docs/architecture/adr/)
- [Open HTML prototype in browser](https://yerbolatov.github.io/offline-2fa-service/prototype/serviceprototype.html)
- [Prototype source file](docs/prototype/serviceprototype.html)

## Repository Structure

```text
config/       configuration examples
diagrams/     architecture diagram sources and exports
docs/         project and technical documentation
src/          backend and frontend source code
tests/        automated tests
```

## Installation, launch and testing

Use Python 3.14 and run the commands from the repository root. For local setup
in PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
$env:OFFLINE_2FA_TOTP_KEY = .\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(32) + '=')"
.\.venv\Scripts\python.exe -m uvicorn offline_2fa.main:app --app-dir src
```

Open <http://127.0.0.1:8000/health> to check that the service responds with
`{"status":"ok"}`. This endpoint checks that the application is running.
For a persistent installation, save the generated key as
`OFFLINE_2FA_TOTP_KEY` in the local `.env` or supply the same value through an
external secret store after each restart. Existing enrollments require the
same key. The key is generated outside SQLite.

The app reads `OFFLINE_2FA_DATABASE_PATH` from `.env` in the repository root
or from the process environment, which takes precedence. Startup creates the database and applies the initial SQLite migration. Restarting keeps existing data.

Run the automated smoke, configuration, and database tests from a second PowerShell:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
$env:PYTHONPATH = "src"
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

On macOS or Linux, use `.venv/bin/python`, `cp .env.example .env`, and
`PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -v`.

## Local password login

Provision a test user from the repository root using the same database path
configured in `.env`. The command prompts for the password twice.

```powershell
$env:PYTHONPATH = "src"
.\.venv\Scripts\python.exe -m offline_2fa.create_user alice --database data/offline-2fa.sqlite3
```

1. Send `POST /auth/login` with JSON fields `username` and `password`. A valid
   password returns a `challenge_token` that expires after five minutes.
2. For first-time enrollment, send the challenge token to
   `POST /auth/totp/enroll`. Display the returned `qr_png_base64` locally for
   scanning, or import the `otpauth_uri` into an offline authenticator. Both
   values contain the enrollment secret.
3. Send `challenge_token` and the six-digit `code` to
   `POST /auth/totp/verify`. A successful response returns `204`, confirms a
   pending enrollment, and sets an HTTPS-only session cookie.
4. For subsequent logins, repeat steps 1 and 3 with an unused code.

TOTP uses six digits and 30-second steps. `OFFLINE_2FA_TOTP_DRIFT_STEPS`
defaults to `1` (one step on either side) and accepts `0`, `1`, or `2`.

- `GET /auth/session` returns the authenticated user's ID, name, and role.
- `POST /auth/logout` revokes the session and clears the cookie.
- Invalid credentials and invalid sessions return `401`. Invalid login input
  returns `422`. Request bodies over 8 KiB return `413` on write routes.
- Usernames are limited to 128 characters and passwords to 256 characters.

## Team

| Role | Participant | Responsibility |
|---|---|---|
| Student, author and developer | Yerbolatov Ali, SE-2401 | Analysis, design, implementation and testing |
| Supervisor | Almas Myrzakhmetov, School of Software Engineering | Supervisor |
