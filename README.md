> [!IMPORTANT]
> **This repository has moved into the [`tanukura/tanukura-tools`](https://github.com/tanukura/tanukura-tools) monorepo** under [`web-weaver/`](https://github.com/tanukura/tanukura-tools/tree/main/web-weaver) (MIT licensed). Active development continues there.

# savage-web

**Organization:** Tanukura (`tanukura.com`)  
**Repository:** `https://github.com/savagenights/savage-web.git`

`savage-web` is Tanukura's orderly management platform for web deployments and organizational repository/asset tracking. It provides:

1. **Self-Contained Credential & Key-Saver Module (`savage_web.credentials`)**:
   - Stores and retrieves API tokens via the OS Credential Manager (Windows Credential Manager, macOS Keychain, Linux SecretService) with a pure-stdlib AEAD encrypted fallback outside Git.
   - Implements a **check-or-store** workflow and ephemeral in-memory secret injection—never writing secrets to `.env` files, tracked configs, or logs.
2. **Git → Google Cloud Run → Cloudflare Pipeline (`savage_web.pipeline`)**:
   - Standardizes container/static web builds on Google Cloud Run fronted by a Cloudflare Worker (`templates/cloudflare-worker.js`) that rewrites `Host` headers to `*.run.app`, manages proxied DNS (`AAAA 100::`) while preserving mail records (`MX`/`TXT`/`SPF`/`DMARC`), and enforces canonical domain redirects and HTTPS/Strict SSL.
3. **Company & Product Asset Registry (`registry/assets.json`, `savage_web.registry`)**:
   - Tracks company repositories, flagship products (starting with **Raccoon**), and managed web deployments (starting with **FABL FORGE Web**).
4. **Extension Contracts (`savage_web.contracts`)**:
   - Clean protocol boundaries so future platform tools (such as **Raccoon**) can integrate bidirectionally without refactoring core primitives.

---

## Quick Start

### 1. Install Locally & Store Missing Credentials

Run the PowerShell setup script (installs `savage-web` in editable mode, initializes state, checks stored keys, and securely prompts for any missing credentials):

```powershell
.\scripts\setup.ps1
```

Or install manually:

```powershell
python -m pip install -e .[dev]
```

Or run directly with `PYTHONPATH=src`:

```powershell
python -m savage_web init
```

### 2. Audit Credentials & Store Missing Keys

```powershell
# Check which credentials are already in your OS Credential Manager
savage-web keys check

# Store a missing credential securely (hidden prompt, never written to git)
savage-web keys set CF_API_TOKEN
```

### 3. Inspect Registered Assets & Plan a Deployment

```powershell
savage-web assets list
savage-web pipeline plan fabl-forge-web
savage-web pipeline deploy fabl-forge-web --dry-run
```

### 4. Deploy or Sync Cloudflare

```powershell
# Full Git -> Cloud Run -> Cloudflare run (prompts if any key is missing)
savage-web pipeline deploy fabl-forge-web --prompt-missing-keys

# Cloudflare-only verification or status
savage-web pipeline cloudflare verify
savage-web pipeline cloudflare status fabl-forge-web
```

### 5. Launch the Management Web UI (Local or Docker)

**Local (uses your Windows Credential Manager & local `gcloud`/`git` directly):**

```powershell
savage-web ui --open
```

**Docker (`http://127.0.0.1:8780`):**

```powershell
docker compose up -d --build
```

---

## Project Layout

```text
savage-web/
├── pyproject.toml
├── registry/
│   └── assets.json             # Tracked company repos & web sites
├── schemas/
│   ├── asset_registry.schema.json
│   └── deployment_plan.schema.json
├── templates/
│   ├── cloudflare-worker.js
│   ├── Dockerfile.static
│   ├── nginx.default.conf.template
│   └── github-actions-cloudrun-cloudflare.yml
├── src/savage_web/
│   ├── credentials/            # Self-contained OS keyring + AEAD vault
│   ├── registry/               # Asset registry models & persistence
│   ├── pipeline/               # Git sync, Cloud Run, Cloudflare & orchestrator
│   ├── contracts/              # Extension hooks & control-plane protocols
│   └── cli.py                  # Operator CLI
├── docs/
│   ├── SETUP.md
│   ├── ARCHITECTURE.md
│   └── ADDING_ASSETS.md
└── tests/
```

---

## Documentation

- [Setup & Credentials Guide](docs/SETUP.md)
- [Architecture & Pipeline Design](docs/ARCHITECTURE.md)
- [Adding Sites & Company Repositories](docs/ADDING_ASSETS.md)
