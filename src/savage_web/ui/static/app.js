(() => {
  const state = {
    data: null,
    connectivity: null,
    selectedOwnerId: null, // null = All Clients
    selectedAssetId: null,
    collapsedOwners: new Set(),
    typeFilter: "all",
    siteHealthFilter: "all", // all | up | down
    refreshTimerId: null,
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

  function applyTheme(theme) {
    document.documentElement.setAttribute("data-theme", theme === "light" ? "light" : "dark");
    try {
      localStorage.setItem("savage-web-theme", theme);
    } catch (_) {}
  }

  function configureAutoRefresh(seconds) {
    if (state.refreshTimerId) {
      clearInterval(state.refreshTimerId);
      state.refreshTimerId = null;
    }
    const sec = Number(seconds || 0);
    el("autoRefreshIndicator").textContent =
      sec > 0 ? `Auto-refresh: every ${sec}s` : "Auto-refresh: Off";
    if (sec > 0) {
      state.refreshTimerId = setInterval(() => {
        refresh().then(runConnectivityCheck);
      }, sec * 1000);
    }
  }

  function getSiteHealthMap() {
    const map = {};
    const sites = (state.connectivity && state.connectivity.sites) || [];
    for (const s of sites) {
      map[s.asset_id] = s;
    }
    return map;
  }

  function isAssetUp(asset, siteMap) {
    if (!asset.deployment) return null;
    const probe = siteMap[asset.id];
    if (!probe) return null;
    return Boolean(probe.domain_reachable);
  }

  function getOwnerName(ownerId) {
    const owners = (state.data && state.data.owners) || [];
    const found = owners.find((o) => o.id === ownerId);
    return found ? found.name : ownerId;
  }

  function findCredentialMeta(keyName, asset = null) {
    const list = (state.data && state.data.credentials) || [];
    if (asset) {
      const assetKey = `${asset.owner_id}__${asset.id}__${keyName}`;
      const ownerKey = `${asset.owner_id}__${keyName}`;
      const match =
        list.find((c) => c.key === assetKey) ||
        list.find((c) => c.key === ownerKey) ||
        list.find((c) => c.key === keyName);
      if (match) return match;
    }
    return list.find((c) => c.key === keyName) || { key: keyName, present: false };
  }

  function populateScopeSelects(ownerSelect, assetSelect, selectedOwnerId, selectedAssetId) {
    const owners = (state.data && state.data.owners) || [];
    const assets = (state.data && state.data.assets) || [];

    ownerSelect.innerHTML = "";
    const optNoneOwner = document.createElement("option");
    optNoneOwner.value = "";
    optNoneOwner.textContent = "— No Owner (Global) —";
    ownerSelect.appendChild(optNoneOwner);
    for (const o of owners) {
      const opt = document.createElement("option");
      opt.value = o.id;
      opt.textContent = o.name;
      ownerSelect.appendChild(opt);
    }
    ownerSelect.value = selectedOwnerId || "";

    assetSelect.innerHTML = "";
    const optNoneAsset = document.createElement("option");
    optNoneAsset.value = "";
    optNoneAsset.textContent = "— Any / Owner-Wide —";
    assetSelect.appendChild(optNoneAsset);
    for (const a of assets) {
      if (!selectedOwnerId || a.owner_id === selectedOwnerId) {
        const opt = document.createElement("option");
        opt.value = a.id;
        opt.textContent = `${a.name} (${a.id})`;
        assetSelect.appendChild(opt);
      }
    }
    assetSelect.value = selectedAssetId || "";
  }

  function openCredModal(keyOrItem, context = {}) {
    const item = typeof keyOrItem === "string" ? findCredentialMeta(keyOrItem) : keyOrItem;
    const dialog = el("credDialog");
    el("credModalTitle").textContent = item.present
      ? `Manage Credential · ${item.key}`
      : `Fix Missing Credential · ${item.key}`;
    el("credModalKey").value = item.key;
    el("credModalValue").value = "";
    el("credModalValue").required = !item.present;
    el("credSecretReqLabel").textContent = item.present
      ? "(leave blank to update scope, expiry, or AI governance only)"
      : "(required to fix MISSING status)";
    el("credModalHint").textContent =
      item.scopes_hint || "Store credential securely with tenant/asset isolation.";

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

    const scopeType = context.scope_type || item.scope_type || "global";
    const ownerId = context.owner_id !== undefined ? context.owner_id : item.owner_id || state.selectedOwnerId || "";
    const assetId = context.asset_id !== undefined ? context.asset_id : item.asset_id || state.selectedAssetId || "";

    el("credModalScope").value = scopeType;
    populateScopeSelects(el("credModalOwner"), el("credModalAsset"), ownerId, assetId);

    el("credModalInterval").value = item.rotation_interval_days
      ? String(item.rotation_interval_days)
      : "";
    el("credModalExpiresAt").value = item.expires_at ? String(item.expires_at).slice(0, 10) : "";
    el("credModalAutoRotate").checked = Boolean(item.auto_rotate);
    el("credModalAiAccess").value = item.ai_access || "plan_and_dry_run";
    el("credModalHumanApproval").checked = item.require_human_approval !== false;
    el("credModalCrossTenant").checked = Boolean(item.cross_tenant_allowed);
    el("credModalActions").value = (item.allowed_actions || ["verify", "status", "plan", "dry_run"]).join(", ");

    const expLabel = item.expires_at
      ? `Expires ${item.expires_at} (${item.days_remaining}d left)`
      : "No expiration set";
    el("credModalCurrentStatus").textContent = `${item.present ? "PRESENT" : "MISSING"} · ${expLabel}`;
    dialog.showModal();
  }

  function renderOwnerTree(owners, assets) {
    const tree = el("ownerTree");
    tree.innerHTML = "";
    const siteMap = getSiteHealthMap();

    const rootBtn = document.createElement("button");
    rootBtn.type = "button";
    rootBtn.className = `tree-root-btn ${!state.selectedOwnerId && !state.selectedAssetId ? "active" : ""}`;
    rootBtn.innerHTML = `<span>All Clients</span><span class="tree-count">${assets.length}</span>`;
    rootBtn.addEventListener("click", () => {
      state.selectedOwnerId = null;
      state.selectedAssetId = null;
      updateView();
    });
    tree.appendChild(rootBtn);

    for (const owner of owners || []) {
      const ownedAssets = assets.filter((a) => a.owner_id === owner.id);
      const isCollapsed = state.collapsedOwners.has(owner.id);

      const group = document.createElement("div");
      const row = document.createElement("div");
      row.className = `tree-owner-row ${
        state.selectedOwnerId === owner.id && !state.selectedAssetId ? "active" : ""
      }`;

      const left = document.createElement("div");
      left.className = "tree-owner-left";

      const chev = document.createElement("button");
      chev.type = "button";
      chev.className = "tree-chevron";
      chev.textContent = isCollapsed ? "▸" : "▾";
      chev.title = isCollapsed ? "Expand" : "Collapse";
      chev.addEventListener("click", (ev) => {
        ev.stopPropagation();
        if (state.collapsedOwners.has(owner.id)) state.collapsedOwners.delete(owner.id);
        else state.collapsedOwners.add(owner.id);
        renderOwnerTree(owners, assets);
      });

      const label = document.createElement("span");
      label.className = "tree-owner-label";
      label.textContent = owner.name;

      left.appendChild(chev);
      left.appendChild(label);

      const count = document.createElement("span");
      count.className = "tree-count";
      count.textContent = String(ownedAssets.length);

      row.appendChild(left);
      row.appendChild(count);
      row.addEventListener("click", () => {
        state.selectedOwnerId = owner.id;
        state.selectedAssetId = null;
        updateView();
      });
      group.appendChild(row);

      const children = document.createElement("div");
      children.className = `tree-children ${isCollapsed ? "collapsed" : ""}`;
      for (const asset of ownedAssets) {
        const aBtn = document.createElement("button");
        aBtn.type = "button";
        aBtn.className = `tree-asset-btn ${state.selectedAssetId === asset.id ? "active" : ""}`;

        const aLeft = document.createElement("div");
        aLeft.className = "tree-asset-left";
        const dot = document.createElement("span");
        const up = isAssetUp(asset, siteMap);
        dot.className = `dot ${
          up === true ? "ok" : up === false ? "err" : asset.status === "active" ? "ok" : "warn"
        }`;
        const aName = document.createElement("span");
        aName.className = "tree-asset-name";
        aName.textContent = asset.name;
        aLeft.appendChild(dot);
        aLeft.appendChild(aName);

        const tag = document.createElement("span");
        tag.className = "tree-count";
        tag.textContent = asset.deployment ? "web" : "repo";

        aBtn.appendChild(aLeft);
        aBtn.appendChild(tag);
        aBtn.addEventListener("click", () => {
          state.selectedOwnerId = owner.id;
          state.selectedAssetId = asset.id;
          updateView();
        });
        children.appendChild(aBtn);
      }
      group.appendChild(children);
      tree.appendChild(group);
    }
  }

  function renderConnectivityStrip(conn, assets) {
    const strip = el("providerStatusStrip");
    strip.innerHTML = "";
    const siteMap = getSiteHealthMap();

    let upCount = 0;
    let downCount = 0;
    const deployables = (assets || []).filter((a) => Boolean(a.deployment));
    for (const a of deployables) {
      const up = isAssetUp(a, siteMap);
      if (up === true) upCount++;
      else if (up === false) downCount++;
    }

    el("siteFilterAll").textContent = `All (${(assets || []).length})`;
    el("siteFilterUp").textContent = `Up (${upCount})`;
    el("siteFilterDown").textContent = `Down (${downCount})`;

    if (!conn) return;
    for (const [name, info] of Object.entries(conn.providers || {})) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `chip ${
        info.connected ? "ok" : info.status === "missing_credentials" ? "miss" : "err"
      }`;
      btn.textContent = `${name.replace("_", " ")}: ${info.connected ? "ok" : info.status}`;
      btn.title = info.detail || "";
      btn.addEventListener("click", () => {
        if (!info.connected && info.fix_key) openCredModal(info.fix_key);
        else setConsole(`Connectivity · ${name}`, info);
      });
      strip.appendChild(btn);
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
      : "Vault unavailable";

    const banner = el("credScopeBanner");
    if (state.selectedAssetId) {
      banner.textContent = `Showing keys for Asset: ${state.selectedAssetId} (+ Owner & Global fallback)`;
    } else if (state.selectedOwnerId) {
      banner.textContent = `Showing keys for Client: ${getOwnerName(state.selectedOwnerId)} (+ Global fallback)`;
    } else {
      banner.textContent = "Showing all Global, Client-Scoped, and Asset-Scoped keys";
    }

    const list = el("credList");
    list.innerHTML = "";

    const filtered = (credentials || []).filter((item) => {
      if (!state.selectedOwnerId && !state.selectedAssetId) return true;
      if (item.scope_type === "global" || !item.scope_type) return true;
      if (state.selectedAssetId && item.scope_type === "asset") {
        return item.asset_id === state.selectedAssetId;
      }
      if (state.selectedOwnerId && item.owner_id) {
        return item.owner_id === state.selectedOwnerId;
      }
      return true;
    });

    for (const item of filtered) {
      const row = document.createElement("div");
      row.className = "cred-row";

      const top = document.createElement("div");
      top.className = "cred-row-top";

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

      const statusBtn = document.createElement("button");
      statusBtn.type = "button";
      statusBtn.className = `chip ${item.present ? "ok" : "miss"}`;
      statusBtn.textContent = item.present ? "PRESENT" : "MISSING";
      statusBtn.title = item.present ? "Click to edit policy" : "Click to fix missing credential";
      statusBtn.addEventListener("click", () => openCredModal(item));

      top.appendChild(left);
      top.appendChild(statusBtn);
      row.appendChild(top);

      const metaBadges = document.createElement("div");
      metaBadges.className = "cred-meta-badges";

      const scopeBadge = document.createElement("button");
      scopeBadge.type = "button";
      scopeBadge.className = "chip";
      if (item.scope_type === "asset" && item.asset_id) {
        scopeBadge.textContent = `Scope: Asset (${item.asset_id})`;
      } else if (item.scope_type === "owner" && item.owner_id) {
        scopeBadge.textContent = `Scope: Client (${item.owner_id})`;
      } else {
        scopeBadge.textContent = "Scope: Global";
      }
      scopeBadge.addEventListener("click", () => openCredModal(item));
      metaBadges.appendChild(scopeBadge);

      const aiBadge = document.createElement("button");
      aiBadge.type = "button";
      aiBadge.className = `chip ${item.ai_access === "deny" ? "err" : item.ai_access === "autonomous" ? "miss" : "ok"}`;
      aiBadge.textContent = `AI: ${item.ai_access || "plan_and_dry_run"}`;
      aiBadge.addEventListener("click", () => openCredModal(item));
      metaBadges.appendChild(aiBadge);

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
          dLeft < 0 ? `Expired (${item.expires_at})` : `Expires ${item.expires_at} (${dLeft}d)`;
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

      row.appendChild(metaBadges);

      const actions = document.createElement("div");
      actions.className = "cred-row-actions";
      const editBtn = document.createElement("button");
      editBtn.type = "button";
      editBtn.className = "btn btn-ghost btn-sm";
      editBtn.textContent = "Policy / Edit";
      editBtn.addEventListener("click", () => openCredModal(item));
      actions.appendChild(editBtn);

      if (item.present) {
        const delBtn = document.createElement("button");
        delBtn.type = "button";
        delBtn.className = "btn btn-danger btn-sm";
        delBtn.textContent = "Delete";
        delBtn.addEventListener("click", async () => {
          if (!confirm(`Delete stored credential '${item.key}'?`)) return;
          try {
            const res = await api(`/api/keys/${encodeURIComponent(item.key)}`, { method: "DELETE" });
            setConsole(`Deleted ${item.key}`, res);
            await refresh();
          } catch (err) {
            setConsole(`Error deleting ${item.key}`, { error: err.message });
          }
        });
        actions.appendChild(delBtn);
      }
      row.appendChild(actions);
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
    const dl = el("ownerDatalist");
    dl.innerHTML = "";
    for (const o of (state.data && state.data.owners) || []) {
      const opt = document.createElement("option");
      opt.value = o.name;
      dl.appendChild(opt);
    }

    if (asset) {
      el("registerModalTitle").textContent = `Edit Asset · ${asset.id}`;
      form.elements.id.value = asset.id;
      form.elements.name.value = asset.name;
      form.elements.asset_type.value = asset.asset_type;
      form.elements.status.value = asset.status;
      form.elements.owner.value = asset.owner;
      form.elements.role.value = asset.role;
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
      el("registerModalTitle").textContent = "Register Website or Asset";
      if (state.selectedOwnerId) {
        form.elements.owner.value = getOwnerName(state.selectedOwnerId);
      }
      const defReg = state.data && state.data.ui_settings && state.data.ui_settings.default_region;
      if (defReg) form.elements.region.value = defReg;
      form.elements.overwrite.checked = false;
    }
    dialog.showModal();
  }

  function renderAssets(assets) {
    const grid = el("assetGrid");
    grid.innerHTML = "";
    const siteMap = getSiteHealthMap();

    const filtered = (assets || []).filter((a) => {
      if (state.selectedAssetId && a.id !== state.selectedAssetId) return false;
      if (state.selectedOwnerId && a.owner_id !== state.selectedOwnerId) return false;
      if (state.typeFilter === "web-site" && !a.deployment) return false;
      if (state.typeFilter === "tracked" && a.deployment) return false;
      if (state.siteHealthFilter === "up") return isAssetUp(a, siteMap) === true;
      if (state.siteHealthFilter === "down") {
        return Boolean(a.deployment) && isAssetUp(a, siteMap) === false;
      }
      return true;
    });

    if (state.selectedAssetId) {
      el("canvasTitle").textContent = `Asset · ${state.selectedAssetId}`;
      el("scopeBreadcrumb").textContent = `${getOwnerName(state.selectedOwnerId)} / ${state.selectedAssetId}`;
    } else if (state.selectedOwnerId) {
      el("canvasTitle").textContent = `${getOwnerName(state.selectedOwnerId)} · Assets`;
      el("scopeBreadcrumb").textContent = getOwnerName(state.selectedOwnerId);
    } else {
      el("canvasTitle").textContent = "All Clients & Assets";
      el("scopeBreadcrumb").textContent = "All Clients";
    }

    if (!filtered.length) {
      const empty = document.createElement("p");
      empty.className = "muted";
      empty.textContent = "No assets match the current client / status filter.";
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
      const ownerBadge = document.createElement("span");
      ownerBadge.className = "badge";
      ownerBadge.textContent = asset.owner;
      const tBadge = document.createElement("span");
      tBadge.className = `badge ${asset.deployment ? "site" : ""}`;
      tBadge.textContent = asset.asset_type;
      const sBadge = document.createElement("span");
      sBadge.className = `badge ${asset.status === "active" ? "active" : ""}`;
      sBadge.textContent = asset.status;
      title.appendChild(strong);
      title.appendChild(ownerBadge);
      title.appendChild(tBadge);
      title.appendChild(sBadge);

      const probe = siteMap[asset.id];
      if (probe) {
        const upBadge = document.createElement("span");
        upBadge.className = `chip ${probe.domain_reachable ? "ok" : "err"}`;
        upBadge.textContent = probe.domain_reachable ? `UP · ${probe.domain_status}` : `DOWN · ${probe.domain_status}`;
        title.appendChild(upBadge);
      }

      top.appendChild(title);
      const idSpan = document.createElement("code");
      idSpan.textContent = asset.id;
      top.appendChild(idSpan);
      card.appendChild(top);

      const sections = document.createElement("div");
      sections.className = "asset-sections";

      // Section 1: Identity & Source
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

      // Section 2: Credentials & Integration
      const secCreds = document.createElement("div");
      secCreds.className = "asset-section";
      secCreds.innerHTML = '<div class="asset-section-title">Tenant Keys &amp; Integration</div>';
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
          const km = findCredentialMeta(k, asset);
          const kb = document.createElement("button");
          kb.type = "button";
          kb.className = `chip ${km.present ? "ok" : "miss"}`;
          kb.textContent = `${k}: ${km.present ? "ok" : "missing"}`;
          kb.addEventListener("click", () =>
            openCredModal(km.key ? km : k, {
              scope_type: "asset",
              owner_id: asset.owner_id,
              asset_id: asset.id,
            })
          );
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

      // Section 3: Deployment (always rendered even if null)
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
        b.className = `btn ${cls} btn-sm`;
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
      mkBtn("+ Scoped Key", "btn-ghost", async () => {
        const defaultBase = (asset.required_credentials && asset.required_credentials[0]) || "CF_API_TOKEN";
        const scopedKey = `${asset.owner_id}__${asset.id}__${defaultBase}`;
        openCredModal(findCredentialMeta(scopedKey, asset), {
          scope_type: "asset",
          owner_id: asset.owner_id,
          asset_id: asset.id,
        });
      });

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

  function updateView() {
    if (!state.data) return;
    renderOwnerTree(state.data.owners, state.data.assets);
    renderConnectivityStrip(state.connectivity, state.data.assets);
    renderCredentials(state.data.credentials, state.data.storage);
    renderAssets(state.data.assets);
    populateScopeSelects(
      el("keyOwnerSelect"),
      el("keyAssetSelect"),
      state.selectedOwnerId,
      state.selectedAssetId
    );
  }

  async function runConnectivityCheck() {
    const btn = el("btnProbeNow");
    btn.disabled = true;
    try {
      const conn = await api("/api/connectivity", { method: "POST", body: "{}" });
      state.connectivity = conn;
      updateView();
    } catch (err) {
      setConsole("Site & Provider Probe Error", { error: err.message });
    } finally {
      btn.disabled = false;
    }
  }

  async function refresh() {
    try {
      const data = await api("/api/status");
      state.data = data;
      const settings = data.ui_settings || {};
      applyTheme(settings.theme || "dark");
      configureAutoRefresh(settings.refresh_interval_sec || 0);
      el("orgMeta").textContent = `${data.organization.name} (${data.organization.domain}) · Multi-Tenant Control Plane`;
      renderProviderLinks(data.provider_links);
      renderHistory(data.recent_deployments);
      updateView();
    } catch (err) {
      setConsole("Status Error", { error: err.message });
    }
  }

  // Filters
  document.querySelectorAll("[data-type-filter]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("[data-type-filter]").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.typeFilter = btn.dataset.typeFilter;
      updateView();
    });
  });

  document.querySelectorAll("[data-site-filter]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("[data-site-filter]").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.siteHealthFilter = btn.dataset.siteFilter;
      updateView();
    });
  });

  el("btnRefresh").addEventListener("click", () => refresh().then(runConnectivityCheck));
  el("btnProbeNow").addEventListener("click", runConnectivityCheck);
  el("btnClearConsole").addEventListener("click", () => setConsole("Operation Output", "Cleared."));

  // Quick-add scoped key form
  el("keyBaseSelect").addEventListener("change", () => {
    const isCustom = el("keyBaseSelect").value === "CUSTOM";
    el("keyName").hidden = !isCustom;
    el("keyName").required = isCustom;
  });
  el("keyScopeType").addEventListener("change", () => {
    const sc = el("keyScopeType").value;
    el("keyTargetRow").hidden = sc === "global";
  });
  el("keyOwnerSelect").addEventListener("change", () => {
    populateScopeSelects(
      el("keyOwnerSelect"),
      el("keyAssetSelect"),
      el("keyOwnerSelect").value,
      ""
    );
  });

  el("keyForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const baseChoice = el("keyBaseSelect").value;
    const key = baseChoice === "CUSTOM" ? el("keyName").value.trim() : baseChoice;
    const value = el("keyValue").value.trim();
    const scopeType = el("keyScopeType").value;
    const ownerId = el("keyOwnerSelect").value;
    const assetId = el("keyAssetSelect").value;
    const daysRaw = el("keyExpiryPreset").value;

    if (!key || !value) return;
    if (scopeType === "asset" && (!ownerId || !assetId)) {
      setConsole("Validation Error", { error: "Select both Client and Asset for Asset-Scoped keys." });
      return;
    }
    if (scopeType === "owner" && !ownerId) {
      setConsole("Validation Error", { error: "Select a Client for Client-Scoped keys." });
      return;
    }

    try {
      const res = await api("/api/keys", {
        method: "POST",
        body: JSON.stringify({
          key,
          value,
          scope_type: scopeType,
          owner_id: ownerId || null,
          asset_id: scopeType === "asset" ? assetId || null : null,
          rotation_interval_days: daysRaw ? Number(daysRaw) : null,
          auto_rotate: el("keyAutoRotate").checked,
          ai_access: el("keyAiAccess").value,
          require_human_approval: el("keyHumanApproval").checked,
        }),
      });
      el("keyValue").value = "";
      setConsole(`Stored ${res.key}`, res);
      await refresh();
    } catch (err) {
      setConsole(`Error storing ${key}`, { error: err.message });
    }
  });

  // Credential Fix / Governance Modal events
  el("credModalOwner").addEventListener("change", () => {
    populateScopeSelects(
      el("credModalOwner"),
      el("credModalAsset"),
      el("credModalOwner").value,
      ""
    );
  });
  el("btnCloseCred").addEventListener("click", () => el("credDialog").close());
  el("btnCancelCred").addEventListener("click", () => el("credDialog").close());
  el("credForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const key = el("credModalKey").value.trim();
    const value = el("credModalValue").value.trim();
    const intervalChoice = el("credModalInterval").value;
    const expiresAt = el("credModalExpiresAt").value.trim();

    const payload = {
      key,
      scope_type: el("credModalScope").value,
      owner_id: el("credModalOwner").value || null,
      asset_id: el("credModalAsset").value || null,
      clear_scope: el("credModalScope").value === "global",
      auto_rotate: el("credModalAutoRotate").checked,
      ai_access: el("credModalAiAccess").value,
      require_human_approval: el("credModalHumanApproval").checked,
      cross_tenant_allowed: el("credModalCrossTenant").checked,
      allowed_actions: el("credModalActions").value,
      clear_expiry: intervalChoice === "clear",
      rotation_interval_days:
        intervalChoice && intervalChoice !== "clear" ? Number(intervalChoice) : null,
      expires_at: intervalChoice === "clear" ? null : expiresAt || null,
    };

    try {
      const res = value
        ? await api("/api/keys", { method: "POST", body: JSON.stringify({ ...payload, value }) })
        : await api("/api/keys/policy", { method: "POST", body: JSON.stringify(payload) });
      el("credDialog").close();
      setConsole(`Updated Policy · ${key}`, res);
      await refresh();
      await runConnectivityCheck();
    } catch (err) {
      setConsole(`Error updating ${key}`, { error: err.message });
    }
  });

  // Settings Modal events
  el("btnOpenSettings").addEventListener("click", () => {
    const s = (state.data && state.data.ui_settings) || {};
    el("setTheme").value = s.theme || "dark";
    el("setRefresh").value = String(s.refresh_interval_sec ?? 0);
    el("setTimeout").value = String(s.probe_timeout_sec ?? 8);
    el("setRegion").value = s.default_region || "us-central1";
    el("setExpiryDays").value = String(s.default_expiry_days ?? 90);
    el("setRuntimeInfo").value = (state.data && state.data.runtime) || "host";
    const st = (state.data && state.data.storage) || {};
    el("settingsStorageInfo").textContent = `Vault: ${st.native_backend || "-"} · Shared Vault: ${st.shared_vault_dir || "-"}`;
    el("settingsDialog").showModal();
  });
  el("btnCloseSettings").addEventListener("click", () => el("settingsDialog").close());
  el("btnCancelSettings").addEventListener("click", () => el("settingsDialog").close());
  el("settingsForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const updated = await api("/api/settings", {
        method: "POST",
        body: JSON.stringify({
          theme: el("setTheme").value,
          refresh_interval_sec: Number(el("setRefresh").value),
          probe_timeout_sec: Number(el("setTimeout").value),
          default_region: el("setRegion").value.trim(),
          default_expiry_days: Number(el("setExpiryDays").value),
        }),
      });
      el("settingsDialog").close();
      applyTheme(updated.theme);
      configureAutoRefresh(updated.refresh_interval_sec);
      setConsole("Platform Settings Saved", updated);
      await refresh();
    } catch (err) {
      setConsole("Settings Error", { error: err.message });
    }
  });

  // Add Owner Modal events
  el("btnAddOwner").addEventListener("click", () => el("ownerDialog").showModal());
  el("btnCloseOwner").addEventListener("click", () => el("ownerDialog").close());
  el("btnCancelOwner").addEventListener("click", () => el("ownerDialog").close());
  el("ownerForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    try {
      const created = await api("/api/owners", {
        method: "POST",
        body: JSON.stringify({
          name: fd.get("name"),
          id: fd.get("id"),
          domain: fd.get("domain"),
        }),
      });
      el("ownerDialog").close();
      e.target.reset();
      state.selectedOwnerId = created.id;
      state.selectedAssetId = null;
      setConsole(`Added Client ${created.name}`, created);
      await refresh();
    } catch (err) {
      setConsole("Add Client Error", { error: err.message });
    }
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
      owner: fd.get("owner"),
      role: fd.get("role"),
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

  try {
    const savedTheme = localStorage.getItem("savage-web-theme");
    if (savedTheme) applyTheme(savedTheme);
  } catch (_) {}

  refresh().then(runConnectivityCheck);
})();
