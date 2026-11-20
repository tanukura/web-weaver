(() => {
  const state = {
    data: null,
    filter: "all",
  };

  const el = (id) => document.getElementById(id);

  function setConsole(title, payload) {
    el("consoleTitle").textContent = title;
    el("consoleOutput").textContent =
      typeof payload === "string" ? payload : JSON.stringify(payload, null, 2);
  }

  async function api(url, options = {}) {
    const resp = await fetch(url, {
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      ...options,
    });
    const body = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      throw new Error(body.error || `HTTP ${resp.status}`);
    }
    return body;
  }

  function renderTools(tools) {
    const container = el("toolChips");
    container.innerHTML = "";
    for (const [name, ok] of Object.entries(tools || {})) {
      const span = document.createElement("span");
      span.className = `chip ${ok ? "ok" : "miss"}`;
      span.textContent = `${name}: ${ok ? "ok" : "missing"}`;
      container.appendChild(span);
    }
  }

  function renderProviderLinks(links) {
    const container = el("providerLinks");
    container.innerHTML = "";
    for (const item of links || []) {
      const a = document.createElement("a");
      a.className = "provider-link";
      a.href = item.url;
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      a.textContent = `${item.label} ↗`;
      container.appendChild(a);
    }
  }

  function renderCredentials(credentials, storage) {
    el("vaultMeta").textContent = storage
      ? `${storage.native_backend} (${storage.service})`
      : "Vault status unavailable";
    const list = el("credList");
    list.innerHTML = "";
    for (const item of credentials || []) {
      const row = document.createElement("div");
      row.className = "cred-row";

      const left = document.createElement("div");
      const titleLine = document.createElement("div");
      const name = document.createElement("strong");
      name.textContent = item.key;
      titleLine.appendChild(name);
      if (item.manage_url) {
        const link = document.createElement("a");
        link.className = "cred-inline-link";
        link.href = item.manage_url;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        link.textContent = `${item.provider || "Console"} API ↗`;
        titleLine.appendChild(link);
      }
      const src = document.createElement("div");
      src.className = "muted";
      src.textContent = item.present ? item.source || "present" : "not stored";
      left.appendChild(titleLine);
      left.appendChild(src);
      if (item.scopes_hint) {
        const hint = document.createElement("div");
        hint.className = "cred-hint";
        hint.textContent = item.scopes_hint;
        left.appendChild(hint);
      }

      const right = document.createElement("div");
      right.className = "cred-row-actions";
      const badge = document.createElement("span");
      badge.className = `chip ${item.present ? "ok" : "miss"}`;
      badge.textContent = item.present ? "PRESENT" : "MISSING";
      right.appendChild(badge);

      const useBtn = document.createElement("button");
      useBtn.className = "btn btn-ghost";
      useBtn.textContent = item.present ? "Rotate" : "Set";
      useBtn.addEventListener("click", () => {
        el("keyName").value = item.key;
        el("keyValue").focus();
      });
      right.appendChild(useBtn);

      if (item.present) {
        const delBtn = document.createElement("button");
        delBtn.className = "btn btn-danger";
        delBtn.textContent = "Delete";
        delBtn.addEventListener("click", async () => {
          if (!confirm(`Delete stored credential '${item.key}'?`)) return;
          try {
            const res = await api(`/api/keys/${encodeURIComponent(item.key)}`, {
              method: "DELETE",
            });
            setConsole(`Deleted ${item.key}`, res);
            await refresh();
          } catch (err) {
            setConsole(`Error deleting ${item.key}`, { error: err.message });
          }
        });
        right.appendChild(delBtn);
      }

      row.appendChild(left);
      row.appendChild(right);
      list.appendChild(row);
    }
  }

  function renderAssets(assets) {
    const grid = el("assetGrid");
    grid.innerHTML = "";
    const filtered = (assets || []).filter((a) => {
      if (state.filter === "web-site") return Boolean(a.deployment);
      if (state.filter === "tracked") return !a.deployment;
      return true;
    });

    if (!filtered.length) {
      const empty = document.createElement("p");
      empty.className = "muted";
      empty.textContent = "No assets match this filter.";
      grid.appendChild(empty);
      return;
    }

    for (const asset of filtered) {
      const card = document.createElement("article");
      card.className = "asset-card";

      const top = document.createElement("div");
      top.className = "asset-top";
      const title = document.createElement("div");
      title.className = "asset-title";
      const strong = document.createElement("strong");
      strong.textContent = asset.name;
      const tBadge = document.createElement("span");
      tBadge.className = `badge ${asset.deployment ? "site" : ""}`;
      tBadge.textContent = asset.asset_type;
      const sBadge = document.createElement("span");
      sBadge.className = `badge ${asset.status === "active" ? "active" : ""}`;
      sBadge.textContent = asset.status;
      title.appendChild(strong);
      title.appendChild(tBadge);
      title.appendChild(sBadge);
      top.appendChild(title);

      const idSpan = document.createElement("code");
      idSpan.textContent = asset.id;
      top.appendChild(idSpan);
      card.appendChild(top);

      if (asset.description) {
        const desc = document.createElement("p");
        desc.className = "muted";
        desc.textContent = asset.description;
        card.appendChild(desc);
      }

      const meta = document.createElement("div");
      meta.className = "asset-meta";
      const addMeta = (label, value) => {
        const div = document.createElement("div");
        div.textContent = `${label}: `;
        const code = document.createElement("code");
        code.textContent = value || "-";
        div.appendChild(code);
        meta.appendChild(div);
      };
      addMeta("Repo", `${asset.repo_url} (${asset.default_branch})`);
      if (asset.local_path) addMeta("Local", asset.local_path);
      if (asset.deployment) {
        addMeta("Domain", asset.deployment.cloudflare.domain);
        addMeta(
          "Cloud Run",
          `${asset.deployment.cloud_run.service} (${asset.deployment.cloud_run.region})`
        );
        addMeta("Origin", asset.deployment.cloud_run.origin_host || "auto");
        addMeta("Worker", asset.deployment.cloudflare.worker_name);
      }
      card.appendChild(meta);

      if (asset.deployment) {
        const actions = document.createElement("div");
        actions.className = "asset-actions";

        const mkBtn = (label, cls, fn) => {
          const b = document.createElement("button");
          b.className = `btn ${cls}`;
          b.textContent = label;
          b.addEventListener("click", async () => {
            b.disabled = true;
            try {
              await fn();
            } finally {
              b.disabled = false;
            }
          });
          actions.appendChild(b);
        };

        mkBtn("Plan", "btn-secondary", async () => {
          try {
            const res = await api(`/api/assets/${encodeURIComponent(asset.id)}/plan`);
            setConsole(`Deployment Plan · ${asset.id}`, res);
          } catch (err) {
            setConsole(`Plan Error · ${asset.id}`, { error: err.message });
          }
        });

        mkBtn("Dry-Run", "btn-ghost", async () => {
          try {
            const res = await api(`/api/assets/${encodeURIComponent(asset.id)}/deploy`, {
              method: "POST",
              body: JSON.stringify({ dry_run: true }),
            });
            setConsole(`Dry-Run · ${asset.id}`, res);
          } catch (err) {
            setConsole(`Dry-Run Error · ${asset.id}`, { error: err.message });
          }
        });

        mkBtn("Cloudflare Status", "btn-ghost", async () => {
          try {
            const res = await api(`/api/assets/${encodeURIComponent(asset.id)}/cloudflare/status`);
            setConsole(`Cloudflare Status · ${asset.deployment.cloudflare.domain}`, res);
          } catch (err) {
            setConsole(`Cloudflare Status Error · ${asset.id}`, { error: err.message });
          }
        });

        mkBtn("Sync Cloudflare", "btn-secondary", async () => {
          if (!confirm(`Sync Cloudflare Worker & DNS for ${asset.deployment.cloudflare.domain}?`)) {
            return;
          }
          try {
            const res = await api(`/api/assets/${encodeURIComponent(asset.id)}/cloudflare/deploy`, {
              method: "POST",
              body: JSON.stringify({ dry_run: false }),
            });
            setConsole(`Cloudflare Synced · ${asset.id}`, res);
          } catch (err) {
            setConsole(`Cloudflare Sync Error · ${asset.id}`, { error: err.message });
          }
        });

        mkBtn("Deploy Live", "btn-primary", async () => {
          if (
            !confirm(
              `Run live Git -> Cloud Run -> Cloudflare deployment for '${asset.id}'?`
            )
          ) {
            return;
          }
          try {
            const res = await api(`/api/assets/${encodeURIComponent(asset.id)}/deploy`, {
              method: "POST",
              body: JSON.stringify({ dry_run: false }),
            });
            setConsole(`Deployed · ${asset.id}`, res);
            await refresh();
          } catch (err) {
            setConsole(`Deploy Error · ${asset.id}`, { error: err.message });
          }
        });

        card.appendChild(actions);
      }

      grid.appendChild(card);
    }
  }

  function renderHistory(records) {
    const list = el("historyList");
    list.innerHTML = "";
    if (!records || !records.length) {
      const p = document.createElement("p");
      p.className = "muted";
      p.textContent = "No deployments recorded yet.";
      list.appendChild(p);
      return;
    }
    for (const rec of records) {
      const item = document.createElement("div");
      item.className = "history-item";
      const head = document.createElement("div");
      head.innerHTML = "";
      const title = document.createElement("strong");
      title.textContent = rec.asset_id || "unknown";
      const ts = document.createElement("span");
      ts.className = "muted";
      ts.textContent = ` · ${rec.timestamp || ""}`;
      head.appendChild(title);
      head.appendChild(ts);

      const detail = document.createElement("div");
      detail.className = "muted";
      const sha = rec.git && rec.git.commit_sha ? rec.git.commit_sha.slice(0, 7) : "-";
      const host = rec.cloud_run && rec.cloud_run.origin_host ? rec.cloud_run.origin_host : "-";
      detail.textContent = `commit ${sha} · origin ${host}`;

      item.appendChild(head);
      item.appendChild(detail);
      list.appendChild(item);
    }
  }

  async function refresh() {
    try {
      const data = await api("/api/status");
      state.data = data;
      el("orgMeta").textContent = `${data.organization.name} · ${data.organization.domain}`;
      renderTools(data.tools);
      renderProviderLinks(data.provider_links);
      renderCredentials(data.credentials, data.storage);
      renderAssets(data.assets);
      renderHistory(data.recent_deployments);
    } catch (err) {
      setConsole("Status Error", { error: err.message });
    }
  }

  document.querySelectorAll(".chip-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".chip-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.filter = btn.dataset.filter;
      if (state.data) renderAssets(state.data.assets);
    });
  });

  el("btnRefresh").addEventListener("click", refresh);
  el("btnClearConsole").addEventListener("click", () =>
    setConsole("Operation Output", "Cleared.")
  );

  el("btnVerifyCf").addEventListener("click", async () => {
    try {
      const res = await api("/api/cloudflare/verify", { method: "POST", body: "{}" });
      setConsole("Cloudflare Token Verified", res);
    } catch (err) {
      setConsole("Cloudflare Token Verify Error", { error: err.message });
    }
  });

  el("keyForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const key = el("keyName").value.trim();
    const value = el("keyValue").value.trim();
    if (!key || !value) return;
    try {
      const res = await api("/api/keys", {
        method: "POST",
        body: JSON.stringify({ key, value }),
      });
      el("keyValue").value = "";
      setConsole(`Stored ${key}`, res);
      await refresh();
    } catch (err) {
      setConsole(`Error storing ${key}`, { error: err.message });
    }
  });

  const dialog = el("registerDialog");
  el("btnOpenRegister").addEventListener("click", () => dialog.showModal());
  el("btnCloseRegister").addEventListener("click", () => dialog.close());
  el("btnCancelRegister").addEventListener("click", () => dialog.close());

  el("registerForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    const payload = {
      id: fd.get("id"),
      name: fd.get("name"),
      asset_type: fd.get("asset_type"),
      role: fd.get("role"),
      repo_url: fd.get("repo_url"),
      default_branch: fd.get("default_branch"),
      local_path: fd.get("local_path"),
      domain: fd.get("domain"),
      hosts: fd.get("hosts"),
      service: fd.get("service"),
      region: fd.get("region"),
      worker_name: fd.get("worker_name"),
      port: Number(fd.get("port") || 8080),
      overwrite: fd.get("overwrite") === "on",
    };
    try {
      const created = await api("/api/assets", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      dialog.close();
      e.target.reset();
      setConsole(`Registered ${created.id}`, created);
      await refresh();
    } catch (err) {
      setConsole("Asset Registration Error", { error: err.message });
    }
  });

  refresh();
})();
