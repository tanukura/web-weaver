# Architecture

## Design Boundaries

`savage-web` is split into four decoupled layers:

1. **`savage_web.credentials` (Self-Contained Key-Saver Module)**
   - Zero imports from any other `savage_web` module and zero external package dependencies.
   - Exposes `SecretStore` protocol, `KeyringVault`, `check_keys`, `ensure_secret`, and `ephemeral_env`.
   - Can be extracted or reused directly as a standalone secret provider.

2. **`savage_web.registry` (Company & Product Asset Registry)**
   - Backed by `registry/assets.json` and validated against `schemas/asset_registry.schema.json`.
   - Separates **tracked organizational assets** (such as `raccoon`) from **deployable web sites** (such as `fabl-forge-web`).

3. **`savage_web.pipeline` (Git → Google Cloud Run → Cloudflare)**
   - **Git (`git_sync.py`)**: Inspects branch, `HEAD` commit SHA, and dirty status; optionally fetches and fast-forwards clean checkouts.
   - **Google Cloud Run (`cloud_run.py`)**: Runs `gcloud run deploy` (from source or Artifact Registry) and queries `status.url` to obtain the canonical `*.run.app` hostname.
   - **Cloudflare (`cloudflare.py`)**: Because Cloud Run routes incoming requests by `Host` header, bare CNAME records to `*.run.app` return Google 404s. The pipeline uploads an ESM Worker (`templates/cloudflare-worker.js`) with `ORIGIN` and `CANONICAL_HOST` bindings, ensures `<host>/*` Worker routes, creates proxied `AAAA 100::` DNS records (preserving all `MX`, `TXT`, `SPF`, `DMARC`, and non-web records), and applies `always_use_https=on` and `ssl=strict`.

4. **`savage_web.contracts` (Future Dogfooding & Expansion Hooks)**
   - Defines `DeploymentHook`, `WorkspaceBridge`, and `PlatformFacade` protocols so external platforms (such as Raccoon) and `savage-web` can integrate without rewriting core registry or pipeline primitives.
