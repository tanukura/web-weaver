(() => {
  const state = {
    data: null,
    connectivity: null,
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

  function findCredentialMeta(keyName) {
    const list = (state.data && state.data.credentials) || [];
    return list.find((c) => c.key === keyName) || { key: keyName, present: false };
  }

  function openCredModal(keyOrItem) {
    const item = typeof keyOrItem === "string" ? findCredentialMeta(keyOrItem) : keyOrItem;
    const dialog = el("credDialog");
    el("credModalTitle").textContent = item.present
      ? `Manage Credential · ${item.key}`
      : `Fix Missing Credential · ${item.key}`;
    el("credModalKey").value = item.key;
    el("credModalValue").value = "";
    el("credModalValue").required = !item.present;
    el("credSecretReqLabel").textContent = item.present
      ? "(leave blank to update expiration / auto-rotate only)"
      : "(required to fix MISSING status)";
    el("credModalHint").textContent = item.scopes_hint || "Store credential securely in vault.";

    const linkRow = el("credModalLinkRow");
    linkRow.innerHTML = "";
    if (item.manage_url) {
      const a = document.createElement("a");
      a.className = "provider-link";
      a.href = item.manage_url;
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      a.textContent = `Open ${item.provider || "Provider"} API Console ↗`;
      linkRow.appendChild(a);
    }
    if (item.alt_url) {
      const a2 = document.createElement("a");
      a2.className = "provider-link";
      a2.href = item.alt_url;
      a2.target = "_blank";
      a2.rel = "noopener noreferrer";
      a2.textContent = "Alternate Console View ↗";
      linkRow.appendChild(a2);
    }

    el("credModalInterval").value = item.rotation_interval_days
      ? String(item.rotation_interval_days)
      : "";
    el("credModalExpiresAt").value = item.expires_at ? String(item.expires_at).slice(0, 10) : "";
    el("credModalAutoRotate").checked = Boolean(item.auto_rotate);

    const expLabel = item.expires_at
      ? `Expires ${item.expires_at} (${item.days_remaining}d left)`
      : "No expiration set";
    el("credModalCurrentStatus").textContent = `${item.present ? "PRESENT" : "MISSING"} · ${expLabel}`;
    dialog.showModal();
  }

  function openToolModal(toolName) {
    const detail = (state.data && state.data.tools_detail && state.data.tools_detail[toolName]) || {
      title: toolName,
      present: false,
      reason: "Tool status details.",
      fixes: [],
    };
    const dialog = el("toolDialog");
    el("toolModalTitle").textContent = `${detail.title || toolName} · ${detail.present ? "Ready" : "Missing"}`;
    el("toolModalReason").textContent = detail.reason || "";

    const body = el("toolModalBody");
    body.innerHTML = "";
    if (detail.fixes && detail.fixes.length) {
      const ul = document.createElement("ul");
      for (const fix of detail.fixes) {
        const li = document.createElement("li");
        li.textContent = fix;
        ul.appendChild(li);
      }
      body.appendChild(ul);
    }
    if (detail.host_command) {
      const cmd = document.createElement("div");
      cmd.className = "tool-cmd";
      cmd.textContent = detail.host_command;
      body.appendChild(cmd);
    }
    if (detail.manage_url) {
      const links = document.createElement("div");
      links.className = "provider-links";
      const a = document.createElement("a");
      a.className = "provider-link";
      a.href = detail.manage_url;
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      a.textContent = "Open Provider API Console ↗";
      links.appendChild(a);
      body.appendChild(links);
    }

    const fixKeyBtn = el("btnToolFixKey");
    if (detail.fix_key) {
      fixKeyBtn.hidden = false;
      fixKeyBtn.textContent = `Configure ${detail.fix_key}`;
      fixKeyBtn.onclick = () => {
        dialog.close();
        openCredModal(detail.fix_key);
      };
    } else {
      fixKeyBtn.hidden = true;
    }

    dialog.showModal();
  }

  function renderTools(tools) {
    const container = el("toolChips");
    container.innerHTML = "";
    for (const [name, ok] of Object.entries(tools || {})) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `chip ${ok ? "ok" : "miss"}`;
      btn.textContent = `${name}: ${ok ? "ok" : "missing"}`;
      btn.title = ok ? `${name} is ready (click for details)` : `Click to fix missing ${name}`;
      btn.addEventListener("click", () => openToolModal(name));
      container.appendChild(btn);
    }
  }

  function renderConnectivity(conn) {
    const container = el("connectivityPills");
    container.innerHTML = "";
    if (!conn) {
      const span = document.createElement("span");
      span.className = "chip";
      span.textContent = 'Click "Check Connectivity" to verify Cloudflare, Google Cloud, GitHub & live sites';
      container.appendChild(span);
      return;
    }

    const providers = conn.providers || {};
    for (const [name, info] of Object.entries(providers)) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `chip ${info.connected ? "ok" : info.status === "missing_credentials" ? "miss" : "err"}`;
      btn.textContent = `${name.replace("_", " ")}: ${info.connected ? "connected" : info.status}`;
      btn.title = info.detail || "";
      btn.addEventListener("click", () => {
        if (info.fix_key) {
          openCredModal(info.fix_key);
        } else {
          setConsole(`Connectivity · ${name}`, info);
        }
      });
      container.appendChild(btn);
    }

    for (const site of conn.sites || []) {
      const span = document.createElement("span");
      span.className = `chip ${site.domain_reachable ? "ok" : "err"}`;
      span.textContent = `${site.domain}: ${site.domain_reachable ? "HTTP " + site.domain_status : site.domain_status}`;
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

      const metaBadges = document.createElement("div");
      metaBadges.className = "cred-meta-badges";

      const expBtn = document.createElement("button");
      expBtn.type = "button";
      const expStatus = item.expiration_status || "unset";
      expBtn.className = `chip ${
        expStatus === "expired"
          ? "err"
          : expStatus === "expiring_soon"
          ? "miss"
          : expStatus === "ok"
          ? "ok"
          : ""
      }`;
      if (item.expires_at) {
        const dLeft = item.days_remaining;
        expBtn.textContent =
          dLeft < 0
            ? `Expired (${item.expires_at})`
            : `Expires ${item.expires_at} (${dLeft}d)`;
      } else {
        expBtn.textContent = "No expiry set";
      }
      expBtn.addEventListener("click", () => openCredModal(item));
      metaBadges.appendChild(expBtn);

      const rotBtn = document.createElement("button");
      rotBtn.type = "button";
      rotBtn.className = `chip ${item.auto_rotate ? "ok" : ""}`;
      rotBtn.textContent = `Auto-rotate: ${item.auto_rotate ? "ON" : "OFF"}`;
      rotBtn.addEventListener("click", () => openCredModal(item));
      metaBadges.appendChild(rotBtn);

      left.appendChild(metaBadges);

      const right = document.createElement("div");
      right.className = "cred-row-actions";
      const statusBtn = document.createElement("button");
      statusBtn.type = "button";
      statusBtn.className = `chip ${item.present ? "ok" : "miss"}`;
      statusBtn.textContent = item.present ? "PRESENT" : "MISSING";
      statusBtn.title = item.present ? "Click to edit credential or expiry" : "Click to fix missing credential";
      statusBtn.addEventListener("click", () => openCredModal(item));
      right.appendChild(statusBtn);

      const editBtn = document.createElement("button");
      editBtn.type = "button";
      editBtn.className = "btn btn-ghost";
      editBtn.textContent = "Policy / Edit";
      editBtn.addEventListener("click", () => openCredModal(item));
      right.appendChild(editBtn);

      if (item.present) {
        const delBtn = document.createElement("button");
        delBtn.type = "button";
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

  function makeFieldEl(label, value) {
    const div = document.createElement("div");
    div.textContent = `${label}: `;
    const code = document.createElement("code");
    if (value === null || value === undefined || value === "") {
      code.textContent = "null";
      code.className = "is-null";
    } else if (Array.isArray(value)) {
      if (value.length === 0) {
        code.textContent = "null";
        code.className = "is-null";
      } else {
        code.textContent = value.join(", ");
      }
    } else {
      code.textContent = String(value);
    }
    div.appendChild(code);
    return div;
  }

  function openAssetModal(asset = null) {
    const dialog = el("registerDialog");
    const form = el("registerForm");
    form.reset();
    if (asset) {
      el("registerModalTitle").textContent = `Edit Asset · ${asset.id}`;
      form.elements.id.value = asset.id;
      form.elements.name.value = asset.name;
      form.elements.asset_type.value = asset.asset_type;
      form.elements.status.value = asset.status;
      form.elements.role.value = asset.role;
      form.elements.owner.value = asset.owner;
      form.elements.repo_url.value = asset.repo_url;
      form.elements.default_branch.value = asset.default_branch;
      form.elements.local_path.value = asset.local_path || "";
      form.elements.description.value = asset.description || "";
      form.elements.required_credentials.value = (asset.required_credentials || []).join(", ");
      form.elements.tags.value = (asset.tags || []).join(", ");
      if (asset.deployment) {
        const cr = asset.deployment.cloud_run || {};
        const cf = asset.deployment.cloudflare || {};
        form.elements.domain.value = cf.domain || "";
        form.elements.hosts.value = (cf.hosts || []).join(", ");
        form.elements.service.value = cr.service || "";
        form.elements.region.value = cr.region || "us-central1";
        form.elements.project.value = cr.project || "";
        form.elements.origin_host.value = cr.origin_host || "";
        form.elements.worker_name.value = cf.worker_name || "";
        form.elements.port.value = cr.port || 8080;
        form.elements.ssl_mode.value = cf.ssl_mode || "strict";
        form.elements.always_use_https.checked = cf.always_use_https !== false;
      }
      form.elements.overwrite.checked = true;
    } else {
      el("registerModalTitle").textContent = "Register Website or Company Asset";
      form.elements.overwrite.checked = false;
    }
    dialog.showModal();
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

      const sections = document.createElement("div");
      sections.className = "asset-sections";

      // Section 1: Identity & Source (always shown)
      const secSource = document.createElement("div");
      secSource.className = "asset-section";
      secSource.innerHTML = '<div class="asset-section-title">Identity &amp; Source</div>';
      const metaSource = document.createElement("div");
      metaSource.className = "asset-meta";
      metaSource.appendChild(makeFieldEl("Owner", asset.owner));
      metaSource.appendChild(makeFieldEl("Role", asset.role));
      metaSource.appendChild(makeFieldEl("Repo URL", asset.repo_url));
      metaSource.appendChild(makeFieldEl("Default Branch", asset.default_branch));
      metaSource.appendChild(makeFieldEl("Local Path", asset.local_path));
      metaSource.appendChild(makeFieldEl("Description", asset.description || null));
      metaSource.appendChild(makeFieldEl("Tags", asset.tags));
      secSource.appendChild(metaSource);
      sections.appendChild(secSource);

      // Section 2: Credentials & Integration Hooks (always shown)
      const secCreds = document.createElement("div");
      secCreds.className = "asset-section";
      secCreds.innerHTML = '<div class="asset-section-title">Credentials &amp; Integration</div>';
      const metaCreds = document.createElement("div");
      metaCreds.className = "asset-meta";
      const reqDiv = document.createElement("div");
      reqDiv.textContent = "Required Keys: ";
      const reqKeys = asset.required_credentials || [];
      if (reqKeys.length === 0) {
        const c = document.createElement("code");
        c.className = "is-null";
        c.textContent = "null";
        reqDiv.appendChild(c);
      } else {
        for (const k of reqKeys) {
          const km = findCredentialMeta(k);
          const kb = document.createElement("button");
          kb.type = "button";
          kb.className = `chip ${km.present ? "ok" : "miss"}`;
          kb.textContent = `${k}: ${km.present ? "ok" : "missing"}`;
          kb.addEventListener("click", () => openCredModal(km.key ? km : k));
          reqDiv.appendChild(kb);
        }
      }
      metaCreds.appendChild(reqDiv);
      const integ = asset.integration || {};
      metaCreds.appendChild(makeFieldEl("Dogfood With", integ.dogfood_with || null));
      metaCreds.appendChild(makeFieldEl("Control Plane Capable", integ.control_plane_capable ?? null));
      metaCreds.appendChild(makeFieldEl("External Runtime", integ.runtime_managed_externally ?? null));
      secCreds.appendChild(metaCreds);
      sections.appendChild(secCreds);

      // Section 3: Cloud Run & Cloudflare Deployment (always shown even if null!)
      const dep = asset.deployment || null;
      const cr = (dep && dep.cloud_run) || {};
      const cf = (dep && dep.cloudflare) || {};
      const secDep = document.createElement("div");
      secDep.className = "asset-section";
      secDep.innerHTML = '<div class="asset-section-title">Deployment · Cloud Run &amp; Cloudflare</div>';
      const metaDep = document.createElement("div");
      metaDep.className = "asset-meta";
      metaDep.appendChild(makeFieldEl("Provider", dep ? dep.provider : null));
      metaDep.appendChild(makeFieldEl("Enabled", dep ? dep.enabled : null));
      metaDep.appendChild(makeFieldEl("Cloud Run Service", cr.service ?? null));
      metaDep.appendChild(makeFieldEl("Region", cr.region ?? null));
      metaDep.appendChild(makeFieldEl("Port", cr.port ?? null));
      metaDep.appendChild(makeFieldEl("GCP Project", cr.project ?? null));
      metaDep.appendChild(makeFieldEl("Origin Host", cr.origin_host ?? null));
      metaDep.appendChild(makeFieldEl("Domain", cf.domain ?? null));
      metaDep.appendChild(makeFieldEl("Hosts", cf.hosts ?? null));
      metaDep.appendChild(makeFieldEl("Worker Name", cf.worker_name ?? null));
      metaDep.appendChild(makeFieldEl("SSL Mode", cf.ssl_mode ?? null));
      metaDep.appendChild(makeFieldEl("Always HTTPS", cf.always_use_https ?? null));
      secDep.appendChild(metaDep);
      sections.appendChild(secDep);

      card.appendChild(sections);

      const actions = document.createElement("div");
      actions.className = "asset-actions";
      const mkBtn = (label, cls, fn) => {
        const b = document.createElement("button");
        b.type = "button";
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

      mkBtn("Edit Fields", "btn-ghost", async () => openAssetModal(asset));

      if (asset.deployment) {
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
          if (!confirm(`Run live Git -> Cloud Run -> Cloudflare deployment for '${asset.id}'?`)) {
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
      }

      card.appendChild(actions);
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

  async function runConnectivityCheck() {
    const btn = el("btnTestConnectivity");
    btn.disabled = true;
    try {
      const conn = await api("/api/connectivity", { method: "POST", body: "{}" });
      state.connectivity = conn;
      renderConnectivity(conn);
      setConsole("Connectivity Check", conn);
    } catch (err) {
      setConsole("Connectivity Check Error", { error: err.message });
    } finally {
      btn.disabled = false;
    }
  }

  async function refresh() {
    try {
      const data = await api("/api/status");
      state.data = data;
      el("orgMeta").textContent = `${data.organization.name} · ${data.organization.domain}`;
      el("runtimeBadge").textContent = `Runtime: ${data.runtime || "host"}`;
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
  el("btnTestConnectivity").addEventListener("click", runConnectivityCheck);
  el("btnClearConsole").addEventListener("click", () =>
    setConsole("Operation Output", "Cleared.")
  );

  el("btnVerifyCf").addEventListener("click", async () => {
    try {
      const res = await api("/api/cloudflare/verify", { method: "POST", body: "{}" });
      setConsole("Cloudflare Token Verified", res);
      await refresh();
    } catch (err) {
      setConsole("Cloudflare Token Verify Error", { error: err.message });
    }
  });

  el("keyForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const key = el("keyName").value.trim();
    const value = el("keyValue").value.trim();
    const daysRaw = el("keyExpiryPreset").value;
    const autoRotate = el("keyAutoRotate").checked;
    if (!key || !value) return;
    try {
      const res = await api("/api/keys", {
        method: "POST",
        body: JSON.stringify({
          key,
          value,
          rotation_interval_days: daysRaw ? Number(daysRaw) : null,
          auto_rotate: autoRotate,
        }),
      });
      el("keyValue").value = "";
      setConsole(`Stored ${key}`, res);
      await refresh();
    } catch (err) {
      setConsole(`Error storing ${key}`, { error: err.message });
    }
  });

  // Credential Modal events
  el("btnCloseCred").addEventListener("click", () => el("credDialog").close());
  el("btnCancelCred").addEventListener("click", () => el("credDialog").close());
  el("credForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const key = el("credModalKey").value.trim();
    const value = el("credModalValue").value.trim();
    const intervalChoice = el("credModalInterval").value;
    const expiresAt = el("credModalExpiresAt").value.trim();
    const autoRotate = el("credModalAutoRotate").checked;

    const policyPayload = {
      key,
      auto_rotate: autoRotate,
      clear_expiry: intervalChoice === "clear",
      rotation_interval_days:
        intervalChoice && intervalChoice !== "clear" ? Number(intervalChoice) : null,
      expires_at: intervalChoice === "clear" ? null : expiresAt || null,
    };

    try {
      let res;
      if (value) {
        res = await api("/api/keys", {
          method: "POST",
          body: JSON.stringify({ ...policyPayload, value }),
        });
      } else {
        res = await api("/api/keys/policy", {
          method: "POST",
          body: JSON.stringify(policyPayload),
        });
      }
      el("credDialog").close();
      setConsole(`Updated ${key}`, res);
      await refresh();
      await runConnectivityCheck();
    } catch (err) {
      setConsole(`Error updating ${key}`, { error: err.message });
    }
  });

  // Tool / Connectivity Modal events
  el("btnCloseTool").addEventListener("click", () => el("toolDialog").close());
  el("btnDoneTool").addEventListener("click", () => el("toolDialog").close());
  el("btnToolTestConn").addEventListener("click", async () => {
    el("toolDialog").close();
    await runConnectivityCheck();
  });

  // Register / Edit Asset Modal events
  const dialog = el("registerDialog");
  el("btnOpenRegister").addEventListener("click", () => openAssetModal(null));
  el("btnCloseRegister").addEventListener("click", () => dialog.close());
  el("btnCancelRegister").addEventListener("click", () => dialog.close());

  el("registerForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    const payload = {
      id: fd.get("id"),
      name: fd.get("name"),
      asset_type: fd.get("asset_type"),
      status: fd.get("status"),
      role: fd.get("role"),
      owner: fd.get("owner"),
      repo_url: fd.get("repo_url"),
      default_branch: fd.get("default_branch"),
      local_path: fd.get("local_path"),
      description: fd.get("description"),
      required_credentials: fd.get("required_credentials"),
      tags: fd.get("tags"),
      domain: fd.get("domain"),
      hosts: fd.get("hosts"),
      service: fd.get("service"),
      region: fd.get("region"),
      project: fd.get("project"),
      origin_host: fd.get("origin_host"),
      worker_name: fd.get("worker_name"),
      port: Number(fd.get("port") || 8080),
      ssl_mode: fd.get("ssl_mode"),
      always_use_https: fd.get("always_use_https") === "on",
      overwrite: fd.get("overwrite") === "on",
    };
    try {
      const created = await api("/api/assets", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      dialog.close();
      e.target.reset();
      setConsole(`Saved asset ${created.id}`, created);
      await refresh();
    } catch (err) {
      setConsole("Asset Save Error", { error: err.message });
    }
  });

  refresh().then(runConnectivityCheck);
})();
