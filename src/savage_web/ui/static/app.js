(() => {
  const state = {
    data: null,
    connectivity: null,
    activeTab: "overview", // overview | endpoints | credentials | activity
    selectedOwnerId: null, // null = All Clients
    selectedAssetId: null,
    collapsedOwners: new Set(),
    typeFilter: "all",
    siteHealthFilter: "all", // all | up | down
    credProviderFilter: "all",
    searchQuery: "",
    refreshTimerId: null,
  };

  const el = (id) => document.getElementById(id);

  function setConsole(title, payload, showToast = false) {
    el("consoleTitle").textContent = title;
    el("consoleOutput").textContent =
      typeof payload === "string" ? payload : JSON.stringify(payload, null, 2);
    if (showToast && state.activeTab !== "activity") {
      el("statusToastText").textContent = title;
      el("statusToast").hidden = false;
    }
  }

  function switchTab(tabName) {
    state.activeTab = tabName;
    document.querySelectorAll(".nav-tab").forEach((b) => {
      b.classList.toggle("active", b.dataset.tab === tabName);
    });
    el("tabOverview").hidden = tabName !== "overview";
    el("tabEndpoints").hidden = tabName !== "endpoints";
    el("tabCredentials").hidden = tabName !== "credentials";
    el("tabActivity").hidden = tabName !== "activity";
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
    el("autoRefreshIndicator").textContent = sec > 0 ? `Auto: ${sec}s` : "Auto: Off";
    if (sec > 0) {
      state.refreshTimerId = setInterval(() => {
        refresh().then(runConnectivityCheck);
      }, sec * 1000);
    }
  }

  function getSiteHealthMap() {
    const map = {};
    for (const s of (state.connectivity && state.connectivity.sites) || []) {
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
    optNoneOwner.textContent = "— Global (Shared) —";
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
    optNoneAsset.textContent = "— Owner-Wide —";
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
    const isNew = keyOrItem === null;
    const item = isNew
      ? { key: "CF_API_TOKEN", present: false }
      : typeof keyOrItem === "string"
      ? findCredentialMeta(keyOrItem)
      : keyOrItem;

    const dialog = el("credDialog");
    el("credPresetWrap").hidden = !isNew;
    el("credModalKey").readOnly = !isNew;
    el("credModalKey").value = item.key;

    el("credModalTitle").textContent = isNew
      ? "Add Scoped Credential & AI Policy"
      : item.present
      ? `Manage Credential · ${item.key}`
      : `Fix Missing Credential · ${item.key}`;
    el("credModalValue").value = "";
    el("credModalValue").required = isNew || !item.present;
    el("credSecretReqLabel").textContent =
      isNew || !item.present
        ? "(required)"
        : "(leave blank to update scope, expiry, or AI governance only)";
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

    const scopeType = context.scope_type || item.scope_type || (isNew ? "asset" : "global");
    const ownerId =
      context.owner_id !== undefined ? context.owner_id : item.owner_id || state.selectedOwnerId || "";
    const assetId =
      context.asset_id !== undefined ? context.asset_id : item.asset_id || state.selectedAssetId || "";

    el("credModalScope").value = scopeType;
    populateScopeSelects(el("credModalOwner"), el("credModalAsset"), ownerId, assetId);

    const defDays =
      state.data && state.data.ui_settings && state.data.ui_settings.default_expiry_days;
    el("credModalInterval").value = item.rotation_interval_days
      ? String(item.rotation_interval_days)
      : isNew && defDays
      ? String(defDays)
      : "";
    el("credModalExpiresAt").value = item.expires_at ? String(item.expires_at).slice(0, 10) : "";
    el("credModalAutoRotate").checked = Boolean(item.auto_rotate);
    el("credModalAiAccess").value = item.ai_access || "plan_and_dry_run";
    el("credModalHumanApproval").checked = item.require_human_approval !== false;
    el("credModalCrossTenant").checked = Boolean(item.cross_tenant_allowed);
    el("credModalActions").value = (
      item.allowed_actions || ["verify", "status", "plan", "dry_run"]
    ).join(", ");

    const expLabel = item.expires_at
      ? `Expires ${item.expires_at} (${item.days_remaining}d left)`
      : "No expiration set";
    el("credModalCurrentStatus").textContent = isNew
      ? "New credential"
      : `${item.present ? "PRESENT" : "MISSING"} · ${expLabel}`;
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
    for (const a of assets || []) {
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
      btn.textContent = `${name.replace("_", " ")}: ${info.connected ? "connected" : info.status}`;
      btn.title = info.detail || "";
      btn.addEventListener("click", () => {
        if (name === "oci") {
          switchTab("endpoints");
        } else if (!info.connected && info.fix_key) {
          openCredModal(info.fix_key);
        } else {
          setConsole(`Connectivity · ${name}`, info, true);
        }
      });
      strip.appendChild(btn);
    }
  }

  function renderKpis(owners, assets, credentials) {
    const grid = el("kpiGrid");
    grid.innerHTML = "";
    const siteMap = getSiteHealthMap();
    const websites = assets.filter((a) => Boolean(a.deployment));
    const upSites = websites.filter((a) => isAssetUp(a, siteMap) === true).length;
    const presentCreds = credentials.filter((c) => c.present).length;

    const cards = [
      { label: "Clients / Owners", value: String(owners.length), sub: "Isolated tenant groups" },
      { label: "Tracked Assets", value: String(assets.length), sub: `${websites.length} deployable websites` },
      { label: "Live Websites", value: `${upSites}/${websites.length}`, sub: "HTTPS health checks" },
      { label: "Vault Keys", value: `${presentCreds}/${credentials.length}`, sub: "Encrypted / CredMan" },
    ];
    for (const c of cards) {
      const div = document.createElement("div");
      div.className = "kpi-card";
      div.innerHTML = `<div class="kpi-label">${c.label}</div><div class="kpi-value">${c.value}</div><div class="kpi-sub">${c.sub}</div>`;
      grid.appendChild(div);
    }
  }

  function makeKvItem(label, value) {
    const div = document.createElement("div");
    div.className = "kv-item";
    const lbl = document.createElement("span");
    lbl.className = "kv-label";
    lbl.textContent = label;
    const val = document.createElement("span");
    val.className = "kv-value";
    if (value === null || value === undefined || value === "") {
      val.textContent = "null";
      val.classList.add("is-null");
    } else if (Array.isArray(value)) {
      if (value.length === 0) {
        val.textContent = "null";
        val.classList.add("is-null");
      } else {
        val.textContent = value.join(", ");
        val.title = val.textContent;
      }
    } else {
      val.textContent = String(value);
      val.title = val.textContent;
    }
    div.appendChild(lbl);
    div.appendChild(val);
    return div;
  }

  function renderAssets(assets) {
    const grid = el("assetGrid");
    grid.innerHTML = "";
    const siteMap = getSiteHealthMap();
    const q = state.searchQuery.trim().toLowerCase();

    const filtered = (assets || []).filter((a) => {
      if (state.selectedAssetId && a.id !== state.selectedAssetId) return false;
      if (state.selectedOwnerId && a.owner_id !== state.selectedOwnerId) return false;
      if (state.typeFilter === "web-site" && !a.deployment) return false;
      if (state.typeFilter === "tracked" && a.deployment) return false;
      if (state.siteHealthFilter === "up") return isAssetUp(a, siteMap) === true;
      if (state.siteHealthFilter === "down") {
        return Boolean(a.deployment) && isAssetUp(a, siteMap) === false;
      }
      if (q) {
        const hay = `${a.id} ${a.name} ${a.owner} ${a.repo_url} ${
          (a.deployment && a.deployment.cloudflare.domain) || ""
        }`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    if (state.selectedAssetId) {
      el("scopeBreadcrumb").textContent = `${getOwnerName(state.selectedOwnerId)} / ${state.selectedAssetId}`;
    } else if (state.selectedOwnerId) {
      el("scopeBreadcrumb").textContent = getOwnerName(state.selectedOwnerId);
    } else {
      el("scopeBreadcrumb").textContent = "All Clients";
    }

    if (!filtered.length) {
      const empty = document.createElement("div");
      empty.className = "panel muted";
      empty.textContent = "No assets match the current client, status, or search filter.";
      grid.appendChild(empty);
      return;
    }

    for (const asset of filtered) {
      const card = document.createElement("article");
      card.className = "asset-card";

      // Header
      const header = document.createElement("div");
      header.className = "asset-card-header";

      const identity = document.createElement("div");
      identity.className = "asset-identity";
      const icon = document.createElement("div");
      icon.className = "asset-icon";
      icon.textContent = asset.deployment
        ? "WEB"
        : asset.oci
        ? "OCI"
        : asset.asset_type === "control-plane"
        ? "CP"
        : "APP";

      const titleGroup = document.createElement("div");
      titleGroup.className = "asset-title-group";
      const titleLine = document.createElement("div");
      titleLine.className = "asset-title-line";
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
      titleLine.appendChild(strong);
      titleLine.appendChild(ownerBadge);
      titleLine.appendChild(tBadge);
      titleLine.appendChild(sBadge);
      titleGroup.appendChild(titleLine);

      if (asset.deployment && asset.deployment.cloudflare && asset.deployment.cloudflare.domain) {
        const domLink = document.createElement("a");
        domLink.className = "asset-domain-link";
        domLink.href = `https://${asset.deployment.cloudflare.domain}`;
        domLink.target = "_blank";
        domLink.rel = "noopener noreferrer";
        domLink.textContent = `https://${asset.deployment.cloudflare.domain} ↗`;
        titleGroup.appendChild(domLink);
      } else {
        const sub = document.createElement("span");
        sub.className = "muted";
        sub.textContent = asset.repo_url;
        titleGroup.appendChild(sub);
      }

      identity.appendChild(icon);
      identity.appendChild(titleGroup);

      const headerRight = document.createElement("div");
      headerRight.className = "asset-header-right";
      const probe = siteMap[asset.id];
      if (probe) {
        const upBadge = document.createElement("span");
        upBadge.className = `chip ${probe.domain_reachable ? "ok" : "err"}`;
        upBadge.textContent = probe.domain_reachable
          ? `UP · HTTP ${probe.domain_status}`
          : `DOWN · ${probe.domain_status}`;
        headerRight.appendChild(upBadge);
      }
      const idCode = document.createElement("code");
      idCode.className = "muted";
      idCode.textContent = asset.id;
      headerRight.appendChild(idCode);

      header.appendChild(identity);
      header.appendChild(headerRight);
      card.appendChild(header);

      // Body: All 3 Sections (always rendered cleanly)
      const body = document.createElement("div");
      body.className = "asset-body";

      const secSource = document.createElement("div");
      secSource.className = "asset-section";
      secSource.innerHTML = '<div class="asset-section-title">Identity &amp; Source</div>';
      const kvSource = document.createElement("div");
      kvSource.className = "kv-grid";
      kvSource.appendChild(makeKvItem("Owner", asset.owner));
      kvSource.appendChild(makeKvItem("Role", asset.role));
      kvSource.appendChild(makeKvItem("Repo URL", asset.repo_url));
      kvSource.appendChild(makeKvItem("Default Branch", asset.default_branch));
      kvSource.appendChild(makeKvItem("Local Path", asset.local_path));
      kvSource.appendChild(makeKvItem("Description", asset.description || null));
      kvSource.appendChild(makeKvItem("Tags", asset.tags));
      secSource.appendChild(kvSource);
      body.appendChild(secSource);

      const secCreds = document.createElement("div");
      secCreds.className = "asset-section";
      secCreds.innerHTML = '<div class="asset-section-title">Tenant Keys &amp; Integration</div>';
      const kvCreds = document.createElement("div");
      kvCreds.className = "kv-grid";

      const reqItem = document.createElement("div");
      reqItem.className = "kv-item";
      reqItem.innerHTML = '<span class="kv-label">Required Credentials</span>';
      const reqChips = document.createElement("div");
      reqChips.className = "chips";
      const reqKeys = asset.required_credentials || [];
      if (!reqKeys.length) {
        reqChips.innerHTML = '<span class="kv-value is-null">null</span>';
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
          reqChips.appendChild(kb);
        }
      }
      reqItem.appendChild(reqChips);
      kvCreds.appendChild(reqItem);

      const integ = asset.integration || {};
      kvCreds.appendChild(makeKvItem("Dogfood With", integ.dogfood_with || null));
      kvCreds.appendChild(makeKvItem("Control Plane Capable", integ.control_plane_capable ?? null));
      kvCreds.appendChild(makeKvItem("External Runtime", integ.runtime_managed_externally ?? null));
      secCreds.appendChild(kvCreds);
      body.appendChild(secCreds);

      const dep = asset.deployment || null;
      const cr = (dep && dep.cloud_run) || {};
      const cf = (dep && dep.cloudflare) || {};
      const secDep = document.createElement("div");
      secDep.className = "asset-section";
      secDep.innerHTML = '<div class="asset-section-title">Deployment · Cloud Run &amp; Cloudflare</div>';
      const kvDep = document.createElement("div");
      kvDep.className = "kv-grid";
      kvDep.appendChild(makeKvItem("Provider", dep ? dep.provider : null));
      kvDep.appendChild(makeKvItem("Enabled", dep ? dep.enabled : null));
      kvDep.appendChild(makeKvItem("Cloud Run Service", cr.service ?? null));
      kvDep.appendChild(makeKvItem("Region", cr.region ?? null));
      kvDep.appendChild(makeKvItem("Port", cr.port ?? null));
      kvDep.appendChild(makeKvItem("GCP Project", cr.project ?? null));
      kvDep.appendChild(makeKvItem("Origin Host", cr.origin_host ?? null));
      kvDep.appendChild(makeKvItem("Domain", cf.domain ?? null));
      kvDep.appendChild(makeKvItem("Hosts", cf.hosts ?? null));
      kvDep.appendChild(makeKvItem("Worker Name", cf.worker_name ?? null));
      kvDep.appendChild(makeKvItem("SSL Mode", cf.ssl_mode ?? null));
      kvDep.appendChild(makeKvItem("Always HTTPS", cf.always_use_https ?? null));
      secDep.appendChild(kvDep);
      body.appendChild(secDep);

      if (asset.oci || asset.asset_type === "platform-endpoint") {
        const oci = asset.oci || {};
        const secOci = document.createElement("div");
        secOci.className = "asset-section";
        secOci.innerHTML = '<div class="asset-section-title">Platform Endpoint · Oracle Cloud Infrastructure (OCI)</div>';
        const kvOci = document.createElement("div");
        kvOci.className = "kv-grid";
        kvOci.appendChild(makeKvItem("OCI Enabled", oci.enabled ?? null));
        kvOci.appendChild(makeKvItem("OCI Region", oci.region ?? null));
        kvOci.appendChild(makeKvItem("Compute Shape", oci.shape ?? null));
        kvOci.appendChild(makeKvItem("Tunnel Mode", oci.tunnel_mode ?? null));
        kvOci.appendChild(makeKvItem("Public IPv4", oci.public_ipv4 ?? null));
        kvOci.appendChild(makeKvItem("Ingress Ports", oci.ingress_ports ?? null));
        kvOci.appendChild(makeKvItem("Config Profile", oci.config_profile ?? null));
        secOci.appendChild(kvOci);
        body.appendChild(secOci);
      }

      card.appendChild(body);

      // Footer Toolbar
      const footer = document.createElement("div");
      footer.className = "asset-card-footer";
      const leftBtns = document.createElement("div");
      leftBtns.className = "asset-actions";
      const rightBtns = document.createElement("div");
      rightBtns.className = "asset-actions";

      const mkBtn = (target, label, cls, fn) => {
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
        target.appendChild(b);
      };

      mkBtn(leftBtns, "Edit Fields", "btn-ghost", async () => openAssetModal(asset));
      mkBtn(leftBtns, "+ Scoped Key", "btn-ghost", async () => {
        const defaultBase =
          (asset.required_credentials && asset.required_credentials[0]) || "CF_API_TOKEN";
        const scopedKey = `${asset.owner_id}__${asset.id}__${defaultBase}`;
        openCredModal(findCredentialMeta(scopedKey, asset), {
          scope_type: "asset",
          owner_id: asset.owner_id,
          asset_id: asset.id,
        });
      });

      if (asset.oci) {
        mkBtn(rightBtns, "Plan OCI Tunnel", "btn-secondary", async () => {
          try {
            const res = await api(`/api/assets/${encodeURIComponent(asset.id)}/oci/plan`);
            setConsole(`OCI Tunnel Plan · ${asset.id}`, res, true);
          } catch (err) {
            setConsole(`OCI Plan Error · ${asset.id}`, { error: err.message }, true);
          }
        });
      }

      if (asset.deployment) {
        mkBtn(rightBtns, "Plan", "btn-secondary", async () => {
          try {
            const res = await api(`/api/assets/${encodeURIComponent(asset.id)}/plan`);
            setConsole(`Deployment Plan · ${asset.id}`, res, true);
          } catch (err) {
            setConsole(`Plan Error · ${asset.id}`, { error: err.message }, true);
          }
        });
        mkBtn(rightBtns, "Dry-Run", "btn-ghost", async () => {
          try {
            const res = await api(`/api/assets/${encodeURIComponent(asset.id)}/deploy`, {
              method: "POST",
              body: JSON.stringify({ dry_run: true }),
            });
            setConsole(`Dry-Run · ${asset.id}`, res, true);
          } catch (err) {
            setConsole(`Dry-Run Error · ${asset.id}`, { error: err.message }, true);
          }
        });
        mkBtn(rightBtns, "CF Status", "btn-ghost", async () => {
          try {
            const res = await api(`/api/assets/${encodeURIComponent(asset.id)}/cloudflare/status`);
            setConsole(`Cloudflare Status · ${asset.deployment.cloudflare.domain}`, res, true);
          } catch (err) {
            setConsole(`Cloudflare Status Error · ${asset.id}`, { error: err.message }, true);
          }
        });
        mkBtn(rightBtns, "Sync CF", "btn-secondary", async () => {
          if (!confirm(`Sync Cloudflare Worker & DNS for ${asset.deployment.cloudflare.domain}?`)) return;
          try {
            const res = await api(`/api/assets/${encodeURIComponent(asset.id)}/cloudflare/deploy`, {
              method: "POST",
              body: JSON.stringify({ dry_run: false }),
            });
            setConsole(`Cloudflare Synced · ${asset.id}`, res, true);
          } catch (err) {
            setConsole(`Cloudflare Sync Error · ${asset.id}`, { error: err.message }, true);
          }
        });
        mkBtn(rightBtns, "Deploy Live", "btn-primary", async () => {
          if (!confirm(`Run live Git -> Cloud Run -> Cloudflare deployment for '${asset.id}'?`)) return;
          try {
            const res = await api(`/api/assets/${encodeURIComponent(asset.id)}/deploy`, {
              method: "POST",
              body: JSON.stringify({ dry_run: false }),
            });
            setConsole(`Deployed · ${asset.id}`, res, true);
            await refresh();
          } catch (err) {
            setConsole(`Deploy Error · ${asset.id}`, { error: err.message }, true);
          }
        });
      }

      footer.appendChild(leftBtns);
      footer.appendChild(rightBtns);
      card.appendChild(footer);
      grid.appendChild(card);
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
      banner.textContent = `Scope: Asset ${state.selectedAssetId} (+ Owner & Global)`;
    } else if (state.selectedOwnerId) {
      banner.textContent = `Scope: Client ${getOwnerName(state.selectedOwnerId)} (+ Global)`;
    } else {
      banner.textContent = "Scope: All Clients & Global";
    }

    const q = state.searchQuery.trim().toLowerCase();
    const filtered = (credentials || []).filter((item) => {
      if (state.credProviderFilter !== "all" && item.provider !== state.credProviderFilter) {
        return false;
      }
      if (q && !`${item.key} ${item.provider || ""}`.toLowerCase().includes(q)) return false;
      if (!state.selectedOwnerId && !state.selectedAssetId) return true;
      if (item.scope_type === "global" || !item.scope_type) return true;
      if (state.selectedAssetId && item.scope_type === "asset") return item.asset_id === state.selectedAssetId;
      if (state.selectedOwnerId && item.owner_id) return item.owner_id === state.selectedOwnerId;
      return true;
    });

    const list = el("credList");
    list.innerHTML = "";
    for (const item of filtered) {
      const card = document.createElement("div");
      card.className = "cred-card";

      const top = document.createElement("div");
      top.className = "cred-card-top";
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

      const statusBtn = document.createElement("button");
      statusBtn.type = "button";
      statusBtn.className = `chip ${item.present ? "ok" : "miss"}`;
      statusBtn.textContent = item.present ? "PRESENT" : "MISSING";
      statusBtn.addEventListener("click", () => openCredModal(item));

      top.appendChild(left);
      top.appendChild(statusBtn);
      card.appendChild(top);

      if (item.scopes_hint) {
        const hint = document.createElement("div");
        hint.className = "muted";
        hint.textContent = item.scopes_hint;
        card.appendChild(hint);
      }

      const badges = document.createElement("div");
      badges.className = "cred-meta-badges";

      const scopeBadge = document.createElement("button");
      scopeBadge.type = "button";
      scopeBadge.className = "chip";
      scopeBadge.textContent =
        item.scope_type === "asset" && item.asset_id
          ? `Asset: ${item.asset_id}`
          : item.scope_type === "owner" && item.owner_id
          ? `Client: ${item.owner_id}`
          : "Global";
      scopeBadge.addEventListener("click", () => openCredModal(item));
      badges.appendChild(scopeBadge);

      const aiBadge = document.createElement("button");
      aiBadge.type = "button";
      aiBadge.className = `chip ${
        item.ai_access === "deny" ? "err" : item.ai_access === "autonomous" ? "miss" : "ok"
      }`;
      aiBadge.textContent = `AI: ${item.ai_access || "plan_and_dry_run"}`;
      aiBadge.addEventListener("click", () => openCredModal(item));
      badges.appendChild(aiBadge);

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
      expBtn.textContent = item.expires_at
        ? item.days_remaining < 0
          ? `Expired (${item.expires_at})`
          : `Expires ${item.expires_at} (${item.days_remaining}d)`
        : "No expiry set";
      expBtn.addEventListener("click", () => openCredModal(item));
      badges.appendChild(expBtn);

      const rotBtn = document.createElement("button");
      rotBtn.type = "button";
      rotBtn.className = `chip ${item.auto_rotate ? "ok" : ""}`;
      rotBtn.textContent = `Auto-rotate: ${item.auto_rotate ? "ON" : "OFF"}`;
      rotBtn.addEventListener("click", () => openCredModal(item));
      badges.appendChild(rotBtn);

      card.appendChild(badges);

      const foot = document.createElement("div");
      foot.className = "cred-card-footer";
      const approvalNote = document.createElement("span");
      approvalNote.className = "muted";
      approvalNote.textContent = item.require_human_approval !== false ? "Human approval required" : "Autonomous mutations allowed";
      const btns = document.createElement("div");
      btns.className = "asset-actions";

      const editBtn = document.createElement("button");
      editBtn.type = "button";
      editBtn.className = "btn btn-ghost btn-sm";
      editBtn.textContent = "Policy / Edit";
      editBtn.addEventListener("click", () => openCredModal(item));
      btns.appendChild(editBtn);

      if (item.present) {
        const delBtn = document.createElement("button");
        delBtn.type = "button";
        delBtn.className = "btn btn-danger btn-sm";
        delBtn.textContent = "Delete";
        delBtn.addEventListener("click", async () => {
          if (!confirm(`Delete stored credential '${item.key}'?`)) return;
          try {
            const res = await api(`/api/keys/${encodeURIComponent(item.key)}`, { method: "DELETE" });
            setConsole(`Deleted ${item.key}`, res, true);
            await refresh();
          } catch (err) {
            setConsole(`Error deleting ${item.key}`, { error: err.message }, true);
          }
        });
        btns.appendChild(delBtn);
      }

      foot.appendChild(approvalNote);
      foot.appendChild(btns);
      card.appendChild(foot);
      list.appendChild(card);
    }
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
      if (asset.oci) {
        mkBtn(rightBtns, "Plan OCI Tunnel", "btn-secondary", async () => {
          try {
            const res = await api(`/api/assets/${encodeURIComponent(asset.id)}/oci/plan`);
            setConsole(`OCI Tunnel Plan · ${asset.id}`, res, true);
          } catch (err) {
            setConsole(`OCI Plan Error · ${asset.id}`, { error: err.message }, true);
          }
        });
      }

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
      if (state.selectedOwnerId) form.elements.owner.value = getOwnerName(state.selectedOwnerId);
      const defReg = state.data && state.data.ui_settings && state.data.ui_settings.default_region;
      if (defReg) form.elements.region.value = defReg;
      form.elements.overwrite.checked = false;
    }
    dialog.showModal();
  }

  function renderHistory(records) {
    el("navDeployCount").textContent = String((records || []).length);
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
      item.innerHTML = `<strong>${rec.asset_id || "unknown"}</strong> <span class="muted">· ${rec.timestamp || ""}</span>`;
      const detail = document.createElement("div");
      detail.className = "muted";
      const sha = rec.git && rec.git.commit_sha ? rec.git.commit_sha.slice(0, 7) : "-";
      const host = rec.cloud_run && rec.cloud_run.origin_host ? rec.cloud_run.origin_host : "-";
      detail.textContent = `commit ${sha} · origin ${host}`;
      item.appendChild(detail);
      list.appendChild(item);
    }
  }

  function renderEndpoints(data, conn) {
    const grid = el("endpointGrid");
    grid.innerHTML = "";
    const providers = (conn && conn.providers) || {};
    const defs = [
      {
        id: "cloudflare",
        title: "Cloudflare",
        role: "Edge Workers, Canonical Routing & Proxied DNS",
        url: "https://dash.cloudflare.com/?to=/:account/api-tokens",
        fixKey: "CF_API_TOKEN",
      },
      {
        id: "google_cloud",
        title: "Google Cloud",
        role: "Cloud Run Builds, Deploys & Origin Routing",
        url: "https://console.cloud.google.com/apis/credentials",
        fixKey: "GOOGLE_API_KEY",
      },
      {
        id: "github",
        title: "GitHub",
        role: "Git Repository Sources & CI Workflows",
        url: "https://github.com/settings/tokens",
        fixKey: "GITHUB_TOKEN",
      },
      {
        id: "oci",
        title: "Oracle Cloud (OCI)",
        role: "Always Free Compute, Public IPv4 Ingress & Tunnel Relays",
        url: "https://cloud.oracle.com/identity/domains/my-profile/api-keys",
        fixKey: "OCI_TENANCY_OCID",
      },
    ];

    for (const d of defs) {
      const info = providers[d.id] || { status: "unknown", connected: false, detail: "Click Verify All Endpoints to probe." };
      const card = document.createElement("div");
      card.className = "cred-card";
      card.innerHTML = `
        <div class="cred-card-top">
          <div>
            <strong>${d.title}</strong>
            <div class="muted">${d.role}</div>
          </div>
          <span class="chip ${info.connected ? "ok" : info.status === "missing_credentials" ? "miss" : info.status === "disabled" ? "" : "err"}">${info.connected ? "CONNECTED" : (info.status || "PENDING").toUpperCase()}</span>
        </div>
        <div class="muted">${info.detail || ""}</div>
      `;
      const foot = document.createElement("div");
      foot.className = "cred-card-footer";
      const link = document.createElement("a");
      link.className = "cred-inline-link";
      link.href = d.url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = "Provider Console ↗";
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "btn btn-ghost btn-sm";
      btn.textContent = "Configure Key";
      btn.addEventListener("click", () => openCredModal(d.fixKey));
      foot.appendChild(link);
      foot.appendChild(btn);
      card.appendChild(foot);
      grid.appendChild(card);
    }

    const ociEp = (data.platform_endpoints && data.platform_endpoints.oci) || {};
    const ociRes = data.oci_resolved || {};
    el("ociEnabled").checked = Boolean(ociEp.enabled);
    el("ociRegion").value = ociEp.region || "us-ashburn-1";
    el("ociShape").value = ociEp.shape || "VM.Standard.A1.Flex";
    el("ociTunnelMode").value = ociEp.tunnel_mode || "wireguard";
    el("ociPublicIpv4").value = ociEp.public_ipv4 || "";
    el("ociIngressPorts").value = (ociEp.ingress_ports || [80, 443, 51820]).join(", ");
    el("ociProfile").value = ociEp.config_profile || "DEFAULT";

    const missing = ociRes.missing_fields || [];
    el("ociResolvedSummary").textContent = ociRes.ready
      ? `OCI Ready (${ociRes.region}) · Key file ${ociRes.key_file_exists ? "found" : "in vault"}`
      : `Missing: ${missing.join(", ") || "none"}`;
  }

  function updateView() {
    if (!state.data) return;
    el("navAssetCount").textContent = String(state.data.assets.length);
    const presentCreds = state.data.credentials.filter((c) => c.present).length;
    el("navCredCount").textContent = `${presentCreds}/${state.data.credentials.length}`;

    renderOwnerTree(state.data.owners, state.data.assets);
    renderConnectivityStrip(state.connectivity, state.data.assets);
    renderKpis(state.data.owners, state.data.assets, state.data.credentials);
    renderAssets(state.data.assets);
    renderEndpoints(state.data, state.connectivity);
    renderCredentials(state.data.credentials, state.data.storage);
  }

  async function runConnectivityCheck() {
    const btn = el("btnProbeNow");
    btn.disabled = true;
    try {
      const conn = await api("/api/connectivity", { method: "POST", body: "{}" });
      state.connectivity = conn;
      updateView();
    } catch (err) {
      setConsole("Probe Error", { error: err.message }, true);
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
      el("orgMeta").textContent = `${data.organization.name} · ${data.organization.domain}`;
      el("runtimeMeta").textContent = `Runtime: ${data.runtime || "host"}`;
      renderProviderLinks(data.provider_links);
      renderHistory(data.recent_deployments);
      updateView();
    } catch (err) {
      setConsole("Status Error", { error: err.message }, true);
    }
  }

  // Navigation & Filters
  document.querySelectorAll(".nav-tab").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });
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
  document.querySelectorAll("[data-cred-provider]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("[data-cred-provider]").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.credProviderFilter = btn.dataset.credProvider;
      updateView();
    });
  });

  el("btnEndpointProbe").addEventListener("click", runConnectivityCheck);
  el("btnOciPlan").addEventListener("click", async () => {
    try {
      const res = await api("/api/endpoints/oci/plan");
      setConsole("OCI Always Free Tunnel Plan", res, true);
    } catch (err) {
      setConsole("OCI Plan Error", { error: err.message }, true);
    }
  });
  el("btnOciKeys").addEventListener("click", () => {
    state.credProviderFilter = "Oracle Cloud";
    document.querySelectorAll("[data-cred-provider]").forEach((b) => {
      b.classList.toggle("active", b.dataset.credProvider === "Oracle Cloud");
    });
    updateView();
    switchTab("credentials");
  });
  el("ociEndpointForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const saved = await api("/api/endpoints/oci", {
        method: "POST",
        body: JSON.stringify({
          enabled: el("ociEnabled").checked,
          region: el("ociRegion").value.trim(),
          shape: el("ociShape").value,
          tunnel_mode: el("ociTunnelMode").value,
          public_ipv4: el("ociPublicIpv4").value.trim() || null,
          ingress_ports: el("ociIngressPorts").value,
          config_profile: el("ociProfile").value.trim() || "DEFAULT",
        }),
      });
      setConsole("Saved OCI Endpoint Settings", saved, true);
      await refresh();
      await runConnectivityCheck();
    } catch (err) {
      setConsole("OCI Settings Error", { error: err.message }, true);
    }
  });

  el("quickSearch").addEventListener("input", (e) => {
    state.searchQuery = e.target.value || "";
    updateView();
  });

  el("btnRefresh").addEventListener("click", () => refresh().then(runConnectivityCheck));
  el("btnProbeNow").addEventListener("click", runConnectivityCheck);
  el("btnClearConsole").addEventListener("click", () => setConsole("Operation Output", "Cleared."));
  el("btnToastViewOutput").addEventListener("click", () => {
    el("statusToast").hidden = true;
    switchTab("activity");
  });
  el("btnToastDismiss").addEventListener("click", () => {
    el("statusToast").hidden = true;
  });

  // Credentials Modal events
  el("btnNewKeyModal").addEventListener("click", () => openCredModal(null));
  el("credModalBaseSelect").addEventListener("change", () => {
    const val = el("credModalBaseSelect").value;
    if (val === "CUSTOM") {
      el("credModalKey").value = "";
      el("credModalKey").focus();
    } else {
      el("credModalKey").value = val;
    }
  });
  el("credModalOwner").addEventListener("change", () => {
    populateScopeSelects(el("credModalOwner"), el("credModalAsset"), el("credModalOwner").value, "");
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
      setConsole(`Updated Policy · ${res.key || key}`, res, true);
      await refresh();
      await runConnectivityCheck();
    } catch (err) {
      setConsole(`Error updating ${key}`, { error: err.message }, true);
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
      setConsole("Platform Settings Saved", updated, true);
      await refresh();
    } catch (err) {
      setConsole("Settings Error", { error: err.message }, true);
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
        body: JSON.stringify({ name: fd.get("name"), id: fd.get("id"), domain: fd.get("domain") }),
      });
      el("ownerDialog").close();
      e.target.reset();
      state.selectedOwnerId = created.id;
      state.selectedAssetId = null;
      setConsole(`Added Client ${created.name}`, created, true);
      await refresh();
    } catch (err) {
      setConsole("Add Client Error", { error: err.message }, true);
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
      const created = await api("/api/assets", { method: "POST", body: JSON.stringify(payload) });
      dialog.close();
      e.target.reset();
      setConsole(`Saved asset ${created.id}`, created, true);
      await refresh();
    } catch (err) {
      setConsole("Asset Save Error", { error: err.message }, true);
    }
  });

  try {
    const savedTheme = localStorage.getItem("savage-web-theme");
    if (savedTheme) applyTheme(savedTheme);
  } catch (_) {}

  refresh().then(runConnectivityCheck);
})();
