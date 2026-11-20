# Setup & Credential Workflow

## Prerequisites

- **Python 3.11+** (pure standard library at runtime; zero third-party runtime dependencies)
- **Git** (`git` on `PATH`)
- **Google Cloud SDK (`gcloud`)** authenticated for Cloud Run deployments:
  ```sh
  gcloud auth login
  gcloud config set project YOUR_GCP_PROJECT_ID
  ```
- **GitHub CLI (`gh`)** (optional, for repo checks/automation)

---

## Required Credentials

| Key | Purpose | Where to Create / Manage |
| :--- | :--- | :--- |
| `CF_API_TOKEN` | Cloudflare Worker, Routes & DNS alignment (`Zone > DNS > Edit`, `Zone > Workers Routes > Edit`, `Account > Workers Scripts > Edit`, optional `Zone > Zone Settings > Edit`) | [Cloudflare Account API Tokens](https://dash.cloudflare.com/?to=/:account/api-tokens) / [User Tokens](https://dash.cloudflare.com/profile/api-tokens) |
| `GOOGLE_API_KEY` | Google Cloud Console API key (Cloud Run deploys also use `gcloud auth`) | [Google Cloud Credentials](https://console.cloud.google.com/apis/credentials) |
| `GITHUB_TOKEN` | Private repository automation / API checks (`repo` scope; optional with `gh` CLI) | [GitHub Personal Access Tokens](https://github.com/settings/tokens) |

> **Never commit `.env` files or paste raw tokens into tracked files or logs.**

---

## Automated Local Install & Credential Prompt (Windows PowerShell)

```powershell
.\scripts\setup.ps1
```

Use `-UseVenv` to install into `.venv`, or `-DryRun` to preview actions without modifying your environment or prompting for secrets.

---

## Credential Storage Protocol

`savage-web` uses a self-contained credential module (`savage_web.credentials`) with the following lookup and fallback flow:

1. **Check Existing Keys First:**
   - Lookup order: current process environment → OS-native Credential Manager (`Windows Credential Manager` via `advapi32`, `macOS Keychain` via `security`, `Linux SecretService` via `secret-tool`) → per-user AEAD encrypted store (`vault.enc.json` outside any repo).
   ```sh
   savage-web keys check
   savage-web keys backends
   ```
2. **Store Missing Keys Securely:**
   - If a key is absent, store it via hidden prompt (or pass `--prompt-missing-keys` during deployment):
   ```sh
   savage-web keys set CF_API_TOKEN
   ```
   - Or pipe from a password manager in automation:
   ```sh
   savage-web keys set CF_API_TOKEN --stdin
   ```
3. **Ephemeral Runtime Injection:**
   - When executing `pipeline deploy` or `pipeline cloudflare`, secrets are retrieved into memory only for the active call/subprocess environment and never persisted to disk.
