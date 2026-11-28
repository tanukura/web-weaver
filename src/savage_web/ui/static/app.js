(() => {
  const state = {
    data: null,
    connectivity: null,
    activeTab: "overview", // overview | endpoints | workflows | credentials | activity
    selectedOwnerId: null, // null = All Clients
    selectedAssetId: null,
    collapsedOwners: new Set(),
    typeFilter: "all",
    siteHealthFilter: "all", // all | up | down
    nodeGroupFilter: "all", // all | edge | origin | mesh | platform
    credProviderFilter: "all",
    searchQuery: "",
    paletteSearch: "",
    collapsedPaletteGroups: new Set(),
    refreshTimerId: null,
    mxLastPlan: null,
    mxArtifactKey: "edge_nginx_stream_conf",
    canvasGraph: { id: "default-build", name: "Tanukura Core Stack", owner_id: "tanukura", nodes: [], edges: [] },
    canvasGraphs: [],
    canvasPalette: [],
    smartMenu: [],
    selectedCanvasNodeId: null,
    selectedCanvasNodeIds: new Set(),
    canvasDiscoverCache: {},
    wireDrag: null,
    nodeDrag: null,
    panDrag: null,
    zoomDrag: null,
    marqueeDrag: null,
    panX: 0,
    panY: 0,
    zoom: 1,
    minimapTimer: null,
    smartActiveCat: "cloud_provider",
  };

  const el = (id) => document.getElementById(id);

  function setConsole(title, payload) {
    el("consoleTitle").textContent = title;
    el("consoleOutput").textContent =
      typeof payload === "string" ? payload : JSON.stringify(payload, null, 2);
  }

  function switchTab(tabName) {
    state.activeTab = tabName;
    document.querySelectorAll(".nav-tab").forEach((b) => {
      b.classList.toggle("active", b.dataset.tab === tabName);
    });
    el("tabOverview").hidden = tabName !== "overview";
    el("tabEndpoints").hidden = tabName !== "endpoints";
    el("tabWorkflows").hidden = tabName !== "workflows";
    el("tabCredentials").hidden = tabName !== "credentials";
    el("tabActivity").hidden = tabName !== "activity";
    if (tabName === "endpoints") {
      requestAnimationFrame(() => {
        applyCanvasTransform();
        renderCanvasWires();
      });
    }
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
        if (!info.connected && info.fix_key) {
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

  function renderHistory(records, workflowRuns = []) {
    const total = (records || []).length + (workflowRuns || []).length;
    el("navDeployCount").textContent = String(total);
    const list = el("historyList");
    list.innerHTML = "";
    if (!total) {
      const p = document.createElement("p");
      p.className = "muted";
      p.textContent = "No deployments or workflow runs recorded yet.";
      list.appendChild(p);
      return;
    }
    for (const run of workflowRuns || []) {
      const item = document.createElement("div");
      item.className = "history-item";
      item.innerHTML = `<strong>[workflow] ${run.workflow_id || "workflow"} · ${run.action || "run"}</strong> <span class="muted">· ${run.timestamp || ""}</span>`;
      const detail = document.createElement("div");
      detail.className = "muted";
      detail.textContent = `${run.mx_fqdn || run.domain_name || "-"} · status: ${run.status || "ok"}`;
      item.appendChild(detail);
      list.appendChild(item);
    }
    for (const rec of records || []) {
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

  function openNodeModal(node = null) {
    const dialog = el("nodeDialog");
    const form = el("nodeForm");
    form.reset();
    if (node) {
      el("nodeModalTitle").textContent = `Edit Node · ${node.id}`;
      form.elements.id.value = node.id;
      form.elements.name.value = node.name;
      form.elements.group.value = node.group || "edge";
      form.elements.role.value = node.role || "mx-proxy";
      form.elements.owner.value = node.owner || "Tanukura";
      form.elements.provider.value = node.provider || "gcp_free_tier";
      form.elements.region.value = node.region || "";
      form.elements.status.value = node.status || "planned";
      form.elements.public_ipv4.value = node.public_ipv4 || "";
      form.elements.vpn_provider.value = (node.vpn && node.vpn.provider) || "tailscale";
      form.elements.overlay_ip.value = (node.vpn && node.vpn.overlay_ip) || "";
      form.elements.upstream_node_id.value = node.upstream_node_id || "";
      form.elements.domain.value = node.domain || "";
      form.elements.mx_subdomain.value = node.mx_subdomain || "";
      form.elements.mta_type.value = node.mta_type || "";
      form.elements.listen_ports.value = (node.listen_ports || [25]).join(", ");
      form.elements.description.value = node.description || "";
      form.elements.proxy_protocol.checked = node.proxy_protocol !== false;
      form.elements.overwrite.checked = true;
    } else {
      el("nodeModalTitle").textContent = "Register Infrastructure Node";
      if (state.selectedOwnerId) form.elements.owner.value = getOwnerName(state.selectedOwnerId);
      form.elements.overwrite.checked = false;
    }
    dialog.showModal();
  }

  function loadEdgeNodeIntoMxForm(edgeNode) {
    const nodes = (state.data && state.data.nodes) || [];
    const origin = nodes.find((n) => n.id === edgeNode.upstream_node_id);
    if (edgeNode.owner) el("mxOwner").value = edgeNode.owner;
    if (edgeNode.domain) el("mxDomain").value = edgeNode.domain;
    if (edgeNode.mx_subdomain) el("mxSubdomain").value = edgeNode.mx_subdomain;
    if (edgeNode.provider === "gcp_free_tier" || edgeNode.provider === "generic_vps") {
      el("mxEdgeProvider").value = edgeNode.provider;
    }
    if (edgeNode.region) el("mxEdgeRegion").value = edgeNode.region;
    if (edgeNode.vpn && (edgeNode.vpn.provider === "tailscale" || edgeNode.vpn.provider === "wireguard")) {
      el("mxVpnProvider").value = edgeNode.vpn.provider;
    }
    if (edgeNode.public_ipv4) el("mxEdgePublicIp").value = edgeNode.public_ipv4;
    if (origin && origin.vpn && origin.vpn.overlay_ip) {
      el("mxOriginVpnIp").value = origin.vpn.overlay_ip;
    }
    if (edgeNode.mta_type) el("mxOriginMta").value = edgeNode.mta_type;
    el("mxProxyProtocol").checked = edgeNode.proxy_protocol !== false;
  }

  function renderWorkflows(data) {
    const workflows = data.workflows || [];
    el("navWorkflowCount").textContent = String(workflows.length);

    const grid = el("workflowCatalogGrid");
    grid.innerHTML = "";
    for (const wf of workflows) {
      const card = document.createElement("div");
      card.className = "cred-card";
      card.innerHTML = `
        <div class="cred-card-top">
          <div>
            <strong>${wf.name}</strong>
            <div class="muted">${wf.id} · v${wf.version} · ${wf.category}</div>
          </div>
          <span class="chip ok">${(wf.providers || []).join(" + ")}</span>
        </div>
        <div class="muted">${wf.description}</div>
      `;
      const badges = document.createElement("div");
      badges.className = "cred-meta-badges";
      for (const nr of wf.node_roles || []) {
        const b = document.createElement("span");
        b.className = "node-group-badge";
        b.textContent = nr;
        badges.appendChild(b);
      }
      card.appendChild(badges);
      grid.appendChild(card);
    }

    const sel = el("mxEdgeNodeSelect");
    const prev = sel.value;
    sel.innerHTML = '<option value="">— New / Custom Edge Node —</option>';
    for (const node of (data.nodes || []).filter((n) => n.group === "edge")) {
      const opt = document.createElement("option");
      opt.value = node.id;
      opt.textContent = `${node.name} (${node.domain || node.id})`;
      sel.appendChild(opt);
    }
    if (prev) sel.value = prev;
  }

  function renderMxArtifact() {
    const plan = state.mxLastPlan;
    if (!plan) return;
    el("mxPlanOutput").hidden = false;
    el("mxPipelineBanner").textContent = plan.topology ? plan.topology.diagram : "";

    const pre = plan.preflight || {};
    const badges = el("mxPreflightBadges");
    badges.innerHTML = "";
    const addBadge = (text, cls) => {
      const s = document.createElement("span");
      s.className = `chip ${cls}`;
      s.textContent = text;
      badges.appendChild(s);
    };
    addBadge(
      pre.free_tier_compliant ? "GCP Free Tier: Compliant" : "Paid Region Warning",
      pre.free_tier_compliant ? "ok" : "miss"
    );
    addBadge(
      pre.cf_token_present ? "Cloudflare Token: Ready" : "Cloudflare Token: Missing",
      pre.cf_token_present ? "ok" : "miss"
    );
    addBadge(
      `PROXY Protocol: ${plan.topology && plan.topology.effective_proxy_protocol ? "ON" : "OFF"}`,
      "ok"
    );
    for (const b of pre.blockers || []) addBadge(`Blocker: ${b}`, "err");
    for (const w of pre.warnings || []) addBadge(`Note: ${w}`, "miss");

    const art = plan.artifacts || {};
    const key = state.mxArtifactKey;
    let text = "";
    if (key === "edge_compute_commands") {
      text = (art.edge_compute_commands || []).join("\n\n") || "# Generic VPS selected (no gcloud commands needed)";
    } else if (key === "origin_mta_config") {
      const mta = art.origin_mta_config || {};
      text = [
        `# Origin MTA: ${mta.mta_type || "-"} | File: ${mta.config_file || "-"}`,
        mta.snippet || "",
        mta.reload_command ? `# Reload:\n${mta.reload_command}` : "",
        mta.verify_log_command ? `# Verify logs:\n${mta.verify_log_command}` : "",
      ].filter(Boolean).join("\n\n");
    } else if (key === "dns_and_verify") {
      text = JSON.stringify(
        {
          dns_records: art.dns_records || [],
          verification_commands: art.verification_commands || [],
          rollback_plan: art.rollback_plan || [],
        },
        null,
        2
      );
    } else {
      text = art[key] || "";
    }
    el("mxArtifactCode").textContent = text;
  }

  function getMxFormPayload() {
    return {
      owner: el("mxOwner").value.trim() || "Tanukura",
      domain_name: el("mxDomain").value.trim(),
      mx_subdomain: el("mxSubdomain").value.trim() || "mx",
      edge_provider: el("mxEdgeProvider").value,
      edge_region: el("mxEdgeRegion").value.trim() || "us-central1",
      vpn_provider: el("mxVpnProvider").value,
      origin_vpn_ip: el("mxOriginVpnIp").value.trim(),
      origin_mta_type: el("mxOriginMta").value,
      edge_public_ip: el("mxEdgePublicIp").value.trim() || null,
      gcp_project: el("mxGcpProject").value.trim() || null,
      enable_proxy_protocol: el("mxProxyProtocol").checked,
      allow_paid_region: el("mxAllowPaidRegion").checked,
    };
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
    el("navNodeCount").textContent = String((state.data.nodes || []).length);
    renderCanvasStudio();
    renderWorkflows(state.data);
    renderCredentials(state.data.credentials, state.data.storage);
  }

  const GROUP_HEX = {
    vault: "#f59e0b",
    platform: "#6366f1",
    ai: "#a855f7",
    edge: "#06b6d4",
    mesh: "#10b981",
    origin: "#f43f5e",
  };

  function getCanvasCenterOffset() {
    const wrap = el("nodeCanvasWrap");
    const w = (wrap && wrap.clientWidth) || 760;
    const h = (wrap && wrap.clientHeight) || 580;
    return { cx: w / 2, cy: h / 2, w, h };
  }

  function screenToWorld(clientX, clientY) {
    const wrap = el("nodeCanvasWrap");
    const wr = wrap.getBoundingClientRect();
    const { cx, cy } = getCanvasCenterOffset();
    const sx = clientX - wr.left;
    const sy = clientY - wr.top;
    return {
      x: (sx - cx - state.panX) / state.zoom,
      y: -(sy - cy - state.panY) / state.zoom,
      sx,
      sy,
    };
  }

  function applyCanvasTransform() {
    const world = el("canvasWorld");
    const wrap = el("nodeCanvasWrap");
    const hud = el("canvasHud");
    if (!world || !wrap) return;
    const { cx, cy } = getCanvasCenterOffset();
    const tx = cx + state.panX;
    const ty = cy + state.panY;
    world.style.transform = `translate(${tx}px, ${ty}px) scale(${state.zoom})`;

    const gridStep = Math.max(8, 20 * state.zoom);
    wrap.style.backgroundSize = `${gridStep}px ${gridStep}px`;
    wrap.style.backgroundPosition = `${tx}px ${ty}px`;

    if (hud) {
      const centerWorldX = Math.round(-state.panX / state.zoom);
      const centerWorldY = Math.round(state.panY / state.zoom);
      hud.textContent = `${centerWorldX}, ${centerWorldY}`;
    }
    const zRead = el("btnZoomReadout");
    if (zRead) {
      zRead.textContent = `${Math.round(state.zoom * 100)}%`;
    }
  }

  function zoomByFactor(factor) {
    state.zoom = Math.max(0.28, Math.min(2.4, state.zoom * factor));
    applyCanvasTransform();
    showMinimap();
  }

  function showMinimap() {
    const mm = el("canvasMinimap");
    if (!mm) return;
    mm.hidden = false;
    mm.style.opacity = "1";
    drawMinimap();
    if (state.minimapTimer) clearTimeout(state.minimapTimer);
    state.minimapTimer = setTimeout(() => {
      mm.style.opacity = "0";
      setTimeout(() => {
        if (mm.style.opacity === "0") mm.hidden = true;
      }, 220);
    }, 2400);
  }

  function drawMinimap() {
    const mm = el("canvasMinimap");
    if (!mm) return;
    const ctx = mm.getContext("2d");
    const mw = mm.width;
    const mh = mm.height;
    ctx.clearRect(0, 0, mw, mh);
    ctx.fillStyle = "rgba(12, 12, 16, 0.94)";
    ctx.fillRect(0, 0, mw, mh);

    const { w, h } = getCanvasCenterOffset();
    const viewX = -state.panX / state.zoom - w / (2 * state.zoom);
    const viewY = -state.panY / state.zoom - h / (2 * state.zoom);
    const viewW = w / state.zoom;
    const viewH = h / state.zoom;

    let minX = Math.min(-500, viewX);
    let minY = Math.min(-350, viewY);
    let maxX = Math.max(500, viewX + viewW);
    let maxY = Math.max(350, viewY + viewH);

    for (const n of state.canvasGraph.nodes || []) {
      const domY = -n.y;
      minX = Math.min(minX, n.x - 60);
      minY = Math.min(minY, domY - 60);
      maxX = Math.max(maxX, n.x + 280);
      maxY = Math.max(maxY, domY + 180);
    }

    const spanW = Math.max(1, maxX - minX);
    const spanH = Math.max(1, maxY - minY);
    const scale = Math.min((mw - 16) / spanW, (mh - 16) / spanH);
    const ox = (mw - spanW * scale) / 2 - minX * scale;
    const oy = (mh - spanH * scale) / 2 - minY * scale;

    // Origin (0,0) crosshairs
    const zx = ox;
    const zy = oy;
    ctx.strokeStyle = "rgba(161, 161, 170, 0.35)";
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(zx - 6, zy);
    ctx.lineTo(zx + 6, zy);
    ctx.moveTo(zx, zy - 6);
    ctx.lineTo(zx, zy + 6);
    ctx.stroke();

    // Edges
    const nodesById = {};
    for (const n of state.canvasGraph.nodes || []) nodesById[n.id] = n;
    ctx.strokeStyle = "rgba(99, 102, 241, 0.5)";
    for (const edge of state.canvasGraph.edges || []) {
      const a = nodesById[edge.from_node];
      const b = nodesById[edge.to_node];
      if (!a || !b) continue;
      ctx.beginPath();
      ctx.moveTo(ox + (a.x + 112) * scale, oy + (-a.y + 55) * scale);
      ctx.lineTo(ox + (b.x + 112) * scale, oy + (-b.y + 55) * scale);
      ctx.stroke();
    }

    // Nodes colored by group
    for (const n of state.canvasGraph.nodes || []) {
      ctx.fillStyle = GROUP_HEX[n.group] || "#6366f1";
      ctx.fillRect(
        ox + n.x * scale,
        oy + (-n.y) * scale,
        Math.max(5, 224 * scale),
        Math.max(4, 110 * scale)
      );
    }

    // Focused viewport box
    ctx.strokeStyle = "#fafafa";
    ctx.lineWidth = 1.4;
    ctx.strokeRect(ox + viewX * scale, oy + viewY * scale, viewW * scale, viewH * scale);
  }

  function findPaletteMeta(templateId) {
    for (const grp of state.canvasPalette || []) {
      for (const item of grp.items || []) {
        if (item.template_id === templateId) return item;
      }
    }
    return { template_id: templateId, title: templateId, group: "platform", badge: "NODE", inputs: ["in"], outputs: ["out"], default_config: {} };
  }

  function nextCanvasNodeId(templateId) {
    const clean = String(templateId).replace(/_/g, "-");
    const existing = new Set((state.canvasGraph.nodes || []).map((n) => n.id));
    let idx = 1;
    while (existing.has(`node-${clean}-${idx}`)) idx++;
    return `node-${clean}-${idx}`;
  }

  async function saveCanvasGraph() {
    try {
      const res = await api("/api/canvas", {
        method: "POST",
        body: JSON.stringify({ graph: state.canvasGraph }),
      });
      if (res.graph) state.canvasGraph = res.graph;
      if (res.graphs) state.canvasGraphs = res.graphs;
      renderBuildGraphsBar();
    } catch (err) {
      setConsole("Canvas Save Error", { error: err.message }, true);
    }
  }

  async function loadCanvasGraphById(graphId) {
    try {
      const res = await api(`/api/canvas?graph_id=${encodeURIComponent(graphId)}`);
      if (res.graph) state.canvasGraph = res.graph;
      if (res.graphs) state.canvasGraphs = res.graphs;
      state.selectedCanvasNodeId = null;
      state.selectedCanvasNodeIds.clear();
      state.panX = 0;
      state.panY = 0;
      state.zoom = 1;
      renderCanvasStudio();
    } catch (err) {
      setConsole("Load Graph Error", { error: err.message }, true);
    }
  }

  async function runCanvasDiscover(nodeId) {
    const node = (state.canvasGraph.nodes || []).find((n) => n.id === nodeId);
    if (!node) return null;
    try {
      const res = await api("/api/canvas/discover", {
        method: "POST",
        body: JSON.stringify({ node, graph: state.canvasGraph }),
      });
      state.canvasDiscoverCache[nodeId] = res;
      renderCanvasNodes();
      renderCanvasInspector();
      return res;
    } catch (err) {
      setConsole("Discovery Error", { error: err.message }, true);
      return null;
    }
  }

  async function runCanvasAction(nodeId, actionId) {
    const node = (state.canvasGraph.nodes || []).find((n) => n.id === nodeId);
    if (!node) return null;
    try {
      const res = await api("/api/canvas/action", {
        method: "POST",
        body: JSON.stringify({ node, action: actionId, graph: state.canvasGraph }),
      });
      setConsole(`Canvas Action · ${actionId}`, res, true);
      await runCanvasDiscover(nodeId);
      await refresh();
      return res;
    } catch (err) {
      setConsole("Canvas Action Error", { error: err.message }, true);
      return null;
    }
  }

  function spawnCanvasNode(templateId, x, y, connectFrom = null) {
    const meta = findPaletteMeta(templateId);
    const id = nextCanvasNodeId(templateId);
    const node = {
      id,
      template_id: templateId,
      title: meta.title || templateId,
      group: meta.group || "platform",
      x: Math.round(x),
      y: Math.round(y),
      config: JSON.parse(JSON.stringify(meta.default_config || {})),
    };
    state.canvasGraph.nodes.push(node);
    if (connectFrom && connectFrom.fromNodeId) {
      state.canvasGraph.edges.push({
        id: `${connectFrom.fromNodeId}->${id}`,
        from_node: connectFrom.fromNodeId,
        from_port: connectFrom.fromPort || "out",
        to_node: id,
        to_port: (meta.inputs && meta.inputs[0]) || "in",
        relation: "provides",
      });
    }
    state.selectedCanvasNodeId = id;
    state.selectedCanvasNodeIds = new Set([id]);
    renderCanvasStudio();
    saveCanvasGraph();
    runCanvasDiscover(id);
    return node;
  }

  function connectCanvasNodes(fromNodeId, fromPort, toNodeId, toPort) {
    if (!fromNodeId || !toNodeId || fromNodeId === toNodeId) return;
    const exists = (state.canvasGraph.edges || []).some(
      (e) => e.from_node === fromNodeId && e.to_node === toNodeId
    );
    if (!exists) {
      state.canvasGraph.edges.push({
        id: `${fromNodeId}->${toNodeId}`,
        from_node: fromNodeId,
        from_port: fromPort || "out",
        to_node: toNodeId,
        to_port: toPort || "in",
        relation: "provides",
      });
    }
    state.selectedCanvasNodeId = toNodeId;
    state.selectedCanvasNodeIds = new Set([toNodeId]);
    renderCanvasStudio();
    saveCanvasGraph();
    runCanvasDiscover(toNodeId);
  }

  function getPortWorldCenter(nodeId, kind) {
    const node = (state.canvasGraph.nodes || []).find((n) => n.id === nodeId);
    const nodeEl = document.querySelector(`.canvas-node[data-node-id="${CSS.escape(nodeId)}"]`);
    if (!node) return null;
    const h = nodeEl ? nodeEl.offsetHeight : 112;
    const w = nodeEl ? nodeEl.offsetWidth : 224;
    return {
      x: node.x + (kind === "out" ? w - 14 : 14),
      y: -node.y + h - 16,
    };
  }

  function bezierPath(x1, y1, x2, y2) {
    const dx = Math.max(48, Math.abs(x2 - x1) * 0.55);
    return `M ${x1} ${y1} C ${x1 + dx} ${y1}, ${x2 - dx} ${y2}, ${x2} ${y2}`;
  }

  function renderCanvasWires() {
    const svg = el("canvasWireSvg");
    if (!svg) return;
    svg.innerHTML = "";
    const ox = 4000;
    const oy = 4000;
    const nodesById = {};
    for (const n of state.canvasGraph.nodes || []) nodesById[n.id] = n;

    for (const edge of state.canvasGraph.edges || []) {
      const p1 = getPortWorldCenter(edge.from_node, "out");
      const p2 = getPortWorldCenter(edge.to_node, "in");
      if (!p1 || !p2) continue;
      const srcNode = nodesById[edge.from_node];
      const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
      path.setAttribute("d", bezierPath(ox + p1.x, oy + p1.y, ox + p2.x, oy + p2.y));
      path.setAttribute("class", "canvas-wire-path");
      if (srcNode && GROUP_HEX[srcNode.group]) {
        path.style.stroke = GROUP_HEX[srcNode.group];
      }
      path.setAttribute("title", `${edge.from_node} -> ${edge.to_node} (click to disconnect)`);
      path.addEventListener("click", (ev) => {
        ev.stopPropagation();
        state.canvasGraph.edges = state.canvasGraph.edges.filter((e) => e.id !== edge.id);
        renderCanvasStudio();
        saveCanvasGraph();
      });
      svg.appendChild(path);
    }
    if (state.wireDrag) {
      const { startX, startY, curX, curY } = state.wireDrag;
      const preview = document.createElementNS("http://www.w3.org/2000/svg", "path");
      preview.setAttribute("d", bezierPath(ox + startX, oy + startY, ox + curX, oy + curY));
      preview.setAttribute("class", "canvas-wire-preview");
      svg.appendChild(preview);
    }
  }

  function renderBuildGraphsBar() {
    const list = el("buildGraphsList");
    const scopeBadge = el("buildGraphsScopeBadge");
    const nameInput = el("activeGraphName");
    const ownerSel = el("activeGraphOwner");
    if (!list || !ownerSel) return;

    const owners = (state.data && state.data.owners) || [];
    ownerSel.innerHTML = "";
    for (const o of owners) {
      const opt = document.createElement("option");
      opt.value = o.id;
      opt.textContent = o.name;
      ownerSel.appendChild(opt);
    }
    ownerSel.value = state.canvasGraph.owner_id || "tanukura";
    if (nameInput) nameInput.value = state.canvasGraph.name || state.canvasGraph.id || "Build Graph";

    if (scopeBadge) {
      scopeBadge.textContent = state.selectedOwnerId
        ? `Client: ${getOwnerName(state.selectedOwnerId)}`
        : "All Clients";
    }

    const graphs = (state.canvasGraphs || []).filter(
      (g) => !state.selectedOwnerId || g.owner_id === state.selectedOwnerId
    );
    list.innerHTML = "";
    if (!graphs.length) {
      const msg = document.createElement("span");
      msg.className = "muted";
      msg.textContent = "No build graphs for this client yet. Click '+ New Build Graph' to create one.";
      list.appendChild(msg);
      return;
    }

    for (const g of graphs) {
      const pill = document.createElement("div");
      pill.className = `build-graph-pill ${g.id === state.canvasGraph.id ? "active" : ""}`;
      const label = document.createElement("span");
      label.textContent = `${g.name} · ${getOwnerName(g.owner_id)} (${g.node_count}n/${g.edge_count}w)`;
      pill.appendChild(label);
      pill.addEventListener("click", () => loadCanvasGraphById(g.id));

      if ((state.canvasGraphs || []).length > 1) {
        const del = document.createElement("button");
        del.type = "button";
        del.className = "build-graph-del";
        del.textContent = "✕";
        del.title = "Delete build graph";
        del.addEventListener("click", async (ev) => {
          ev.stopPropagation();
          if (!confirm(`Delete build graph '${g.name}'?`)) return;
          const res = await api(`/api/canvas/${encodeURIComponent(g.id)}`, { method: "DELETE" });
          if (res.graph) state.canvasGraph = res.graph;
          if (res.graphs) state.canvasGraphs = res.graphs;
          renderCanvasStudio();
        });
        pill.appendChild(del);
      }
      list.appendChild(pill);
    }
  }

  function renderCanvasPalette() {
    const container = el("canvasPalette");
    if (!container) return;
    container.innerHTML = "";
    const q = (state.paletteSearch || "").trim().toLowerCase();

    for (const grp of state.canvasPalette || []) {
      const matchingItems = (grp.items || []).filter((item) => {
        if (!q) return true;
        const hay = `${item.title} ${item.subtitle} ${item.template_id} ${item.badge || ""} ${grp.label}`.toLowerCase();
        return hay.includes(q);
      });
      if (q && !matchingItems.length) continue;

      const isCollapsed = !q && state.collapsedPaletteGroups.has(grp.id);
      const gWrap = document.createElement("div");
      gWrap.className = "palette-group";
      gWrap.dataset.group = grp.id;

      const gHead = document.createElement("button");
      gHead.type = "button";
      gHead.className = "palette-group-head";
      gHead.innerHTML = `<span>${isCollapsed ? "▸" : "▾"} ${grp.label}</span><span class="muted">${matchingItems.length}</span>`;
      gHead.addEventListener("click", () => {
        if (state.collapsedPaletteGroups.has(grp.id)) state.collapsedPaletteGroups.delete(grp.id);
        else state.collapsedPaletteGroups.add(grp.id);
        renderCanvasPalette();
      });
      gWrap.appendChild(gHead);

      const itemsWrap = document.createElement("div");
      itemsWrap.className = `palette-group-items ${isCollapsed ? "collapsed" : ""}`;

      for (const item of matchingItems) {
        const card = document.createElement("div");
        card.className = "palette-card";
        card.draggable = true;
        card.dataset.templateId = item.template_id;
        card.dataset.group = item.group || grp.id;
        card.innerHTML = `
          <div class="palette-card-meta">
            <span class="palette-card-title">${item.title}</span>
            <span class="palette-card-sub">${item.subtitle}</span>
          </div>
          <span class="node-group-badge">${item.badge || grp.id}</span>
        `;
        card.addEventListener("dragstart", (ev) => {
          ev.dataTransfer.setData("text/plain", item.template_id);
        });
        card.addEventListener("click", () => {
          const count = (state.canvasGraph.nodes || []).length;
          if (count === 0) {
            // Center the very first node on (-200, +200)
            spawnCanvasNode(item.template_id, -200 - 112, 200 + 56);
          } else {
            spawnCanvasNode(
              item.template_id,
              -312 + (count % 3) * 255,
              256 - Math.floor(count / 3) * 155
            );
          }
        });
        itemsWrap.appendChild(card);
      }
      gWrap.appendChild(itemsWrap);
      container.appendChild(gWrap);
    }
  }

  function renderCanvasNodes() {
    const layer = el("canvasNodesLayer");
    if (!layer) return;
    layer.innerHTML = "";

    const delSelBtn = el("btnCanvasDeleteSelected");
    if (delSelBtn) {
      delSelBtn.hidden = state.selectedCanvasNodeIds.size === 0;
      delSelBtn.textContent = `Delete Selected (${state.selectedCanvasNodeIds.size})`;
    }

    for (const node of state.canvasGraph.nodes || []) {
      const meta = findPaletteMeta(node.template_id);
      const disc = state.canvasDiscoverCache[node.id];
      const isSelected =
        state.selectedCanvasNodeId === node.id || state.selectedCanvasNodeIds.has(node.id);
      const card = document.createElement("div");
      card.className = `canvas-node ${isSelected ? "selected" : ""}`;
      card.dataset.nodeId = node.id;
      card.dataset.group = node.group || meta.group || "platform";
      card.style.left = `${node.x}px`;
      card.style.top = `${-node.y}px`;

      const head = document.createElement("div");
      head.className = "canvas-node-head";
      const dotClass = disc ? (disc.connected ? "ok" : "miss") : "warn";
      head.innerHTML = `
        <div class="canvas-node-title">
          <span class="dot ${dotClass}"></span>
          <span class="node-group-badge">${meta.badge || node.group}</span>
          <span>${node.title}</span>
        </div>
      `;
      const rmBtn = document.createElement("button");
      rmBtn.type = "button";
      rmBtn.className = "canvas-node-remove";
      rmBtn.textContent = "✕";
      rmBtn.title = "Remove node";
      rmBtn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        state.canvasGraph.nodes = state.canvasGraph.nodes.filter((n) => n.id !== node.id);
        state.canvasGraph.edges = state.canvasGraph.edges.filter(
          (e) => e.from_node !== node.id && e.to_node !== node.id
        );
        state.selectedCanvasNodeIds.delete(node.id);
        if (state.selectedCanvasNodeId === node.id) state.selectedCanvasNodeId = null;
        renderCanvasStudio();
        saveCanvasGraph();
      });
      head.appendChild(rmBtn);
      card.appendChild(head);

      const body = document.createElement("div");
      body.className = "canvas-node-body";
      const cfg = node.config || {};
      const preview =
        (disc && disc.summary) ||
        cfg.domain ||
        cfg.origin_vpn_ip ||
        cfg.model ||
        cfg.region ||
        meta.subtitle ||
        "";
      const sumDiv = document.createElement("div");
      sumDiv.className = "muted";
      sumDiv.textContent = preview;
      body.appendChild(sumDiv);
      card.appendChild(body);

      // Drag anywhere on card (outside buttons/ports) to move single or multi-selected cards
      card.addEventListener("mousedown", (ev) => {
        if (ev.button !== 0) return;
        if (ev.target.closest("button, input, select")) return;
        ev.stopPropagation();
        ev.preventDefault();
        if (ev.shiftKey) {
          if (state.selectedCanvasNodeIds.has(node.id)) {
            state.selectedCanvasNodeIds.delete(node.id);
          } else {
            state.selectedCanvasNodeIds.add(node.id);
            state.selectedCanvasNodeId = node.id;
          }
        } else if (!state.selectedCanvasNodeIds.has(node.id)) {
          state.selectedCanvasNodeIds = new Set([node.id]);
          state.selectedCanvasNodeId = node.id;
        } else {
          state.selectedCanvasNodeId = node.id;
        }

        const wp = screenToWorld(ev.clientX, ev.clientY);
        const movingIds = state.selectedCanvasNodeIds.size
          ? Array.from(state.selectedCanvasNodeIds)
          : [node.id];
        const origins = {};
        for (const n of state.canvasGraph.nodes || []) {
          if (movingIds.includes(n.id)) origins[n.id] = { x: n.x, y: n.y };
        }
        state.nodeDrag = {
          startWorldX: wp.x,
          startWorldY: wp.y,
          origins,
          moved: false,
        };
        card.classList.add("dragging");
        renderCanvasNodes();
        renderCanvasInspector();
        if (!state.canvasDiscoverCache[node.id]) runCanvasDiscover(node.id);
      });

      const ports = document.createElement("div");
      ports.className = "canvas-node-ports";

      const inGroup = document.createElement("div");
      inGroup.className = "port-group";
      if ((meta.inputs || []).length) {
        const inBtn = document.createElement("button");
        inBtn.type = "button";
        inBtn.className = "node-port port-in";
        inBtn.dataset.nodeId = node.id;
        inBtn.dataset.port = meta.inputs[0];
        inBtn.title = "Drop wire here to connect";
        inGroup.appendChild(inBtn);
        const lbl = document.createElement("span");
        lbl.textContent = "in";
        inGroup.appendChild(lbl);
      }
      ports.appendChild(inGroup);

      const outGroup = document.createElement("div");
      outGroup.className = "port-group";
      if ((meta.outputs || []).length) {
        const lbl = document.createElement("span");
        lbl.textContent = meta.smart_connector ? "pull wire" : "out";
        outGroup.appendChild(lbl);
        const outBtn = document.createElement("button");
        outBtn.type = "button";
        outBtn.className = "node-port port-out";
        outBtn.dataset.nodeId = node.id;
        outBtn.dataset.port = meta.outputs[0];
        outBtn.title = "Drag to another card or empty canvas";
        outBtn.addEventListener("mousedown", (ev) => {
          ev.stopPropagation();
          ev.preventDefault();
          const c = getPortWorldCenter(node.id, "out");
          const wp = screenToWorld(ev.clientX, ev.clientY);
          state.wireDrag = {
            fromNodeId: node.id,
            fromPort: meta.outputs[0],
            startX: c ? c.x : wp.x,
            startY: c ? c.y : -wp.y,
            curX: wp.x,
            curY: -wp.y,
          };
        });
        outGroup.appendChild(outBtn);
      }
      ports.appendChild(outGroup);

      card.appendChild(ports);
      layer.appendChild(card);
    }

    applyCanvasTransform();
    requestAnimationFrame(renderCanvasWires);
  }

  function showSmartConnectPopover(worldX, worldY, sx, sy, fromNodeId, fromPort) {
    const pop = el("smartConnectPopover");
    if (!pop) return;
    pop.innerHTML = "";
    const wrap = el("nodeCanvasWrap");
    const maxL = Math.max(12, ((wrap && wrap.clientWidth) || 640) - 335);
    const maxT = Math.max(12, ((wrap && wrap.clientHeight) || 560) - 290);
    pop.style.left = `${Math.max(12, Math.min(sx, maxL))}px`;
    pop.style.top = `${Math.max(12, Math.min(sy, maxT))}px`;
    pop.hidden = false;

    const head = document.createElement("div");
    head.className = "smart-popover-head";
    head.innerHTML = `<span>Smart Connect from <code>${fromNodeId}</code></span>`;
    const closeBtn = document.createElement("button");
    closeBtn.type = "button";
    closeBtn.className = "canvas-node-remove";
    closeBtn.textContent = "✕";
    closeBtn.addEventListener("click", () => (pop.hidden = true));
    head.appendChild(closeBtn);
    pop.appendChild(head);

    const menu = state.smartMenu || [];
    const catList = document.createElement("div");
    catList.className = "smart-cat-list";

    for (const cat of menu) {
      const catBtn = document.createElement("button");
      catBtn.type = "button";
      catBtn.className = `smart-cat-btn ${state.smartActiveCat === cat.id ? "active" : ""}`;
      catBtn.innerHTML = `<strong>${cat.label}</strong><span class="muted">▸</span>`;
      catBtn.addEventListener("click", () => {
        state.smartActiveCat = cat.id;
        showSmartConnectPopover(worldX, worldY, sx, sy, fromNodeId, fromPort);
      });
      catList.appendChild(catBtn);

      if (state.smartActiveCat === cat.id) {
        const opts = document.createElement("div");
        opts.className = "smart-opt-list";
        for (const opt of cat.options || []) {
          const ob = document.createElement("button");
          ob.type = "button";
          ob.className = "smart-cat-btn";
          ob.innerHTML = `<span>${opt.label}</span><span class="muted">${opt.key_name || "node"}</span>`;
          ob.addEventListener("click", () => {
            pop.hidden = true;
            spawnCanvasNode(opt.template_id, worldX, worldY + 45, { fromNodeId, fromPort });
          });
          opts.appendChild(ob);
        }
        catList.appendChild(opts);
      }
    }
    pop.appendChild(catList);
  }

  function renderCanvasInspector() {
    const pane = el("canvasInspector");
    if (!pane) return;
    const node = (state.canvasGraph.nodes || []).find((n) => n.id === state.selectedCanvasNodeId);
    if (!node) {
      pane.innerHTML = '<div class="muted">Select a node card on the canvas (or pull a wire from <code>savage-keys</code>) to run live discovery &amp; configure it.</div>';
      return;
    }
    const meta = findPaletteMeta(node.template_id);
    const disc = state.canvasDiscoverCache[node.id];
    const cfg = node.config || {};

    pane.innerHTML = "";
    const topSec = document.createElement("div");
    topSec.className = "inspector-section";
    topSec.innerHTML = `
      <div style="display:flex; justify-content:space-between; align-items:center; gap:0.4rem;">
        <strong>${node.title}</strong>
        <span class="node-group-badge">${node.group}</span>
      </div>
      <div class="muted">${node.id}</div>
      <div class="muted">${(disc && disc.summary) || meta.subtitle || ""}</div>
    `;
    const btnRow = document.createElement("div");
    btnRow.className = "asset-actions";
    const discBtn = document.createElement("button");
    discBtn.type = "button";
    discBtn.className = "btn btn-secondary btn-sm";
    discBtn.textContent = "Run Discovery";
    discBtn.addEventListener("click", () => runCanvasDiscover(node.id));
    btnRow.appendChild(discBtn);

    if (meta.key_name || (disc && disc.needs_key)) {
      const keyName = (disc && disc.needs_key) || meta.key_name;
      const keyBtn = document.createElement("button");
      keyBtn.type = "button";
      keyBtn.className = "btn btn-primary btn-sm";
      keyBtn.textContent = `Bind ${keyName}`;
      keyBtn.addEventListener("click", () => openCredModal(keyName));
      btnRow.appendChild(keyBtn);
    }
    if (disc && Array.isArray(disc.actions)) {
      for (const act of disc.actions) {
        const ab = document.createElement("button");
        ab.type = "button";
        ab.className = `btn ${act.style === "primary" ? "btn-primary" : "btn-ghost"} btn-sm`;
        ab.textContent = act.label || act.id;
        ab.addEventListener("click", () => runCanvasAction(node.id, act.id));
        btnRow.appendChild(ab);
      }
    }
    if (disc && disc.console_url) {
      const link = document.createElement("a");
      link.href = disc.console_url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.className = "btn btn-ghost btn-sm";
      link.textContent = "GCP Console";
      btnRow.appendChild(link);
    }
    topSec.appendChild(btnRow);
    pane.appendChild(topSec);

    // Editable node config fields
    const cfgKeys = Object.keys(cfg);
    if (cfgKeys.length) {
      const cfgSec = document.createElement("div");
      cfgSec.className = "inspector-section";
      cfgSec.innerHTML = '<div class="asset-section-title">Node Configuration</div>';
      for (const k of cfgKeys) {
        const lbl = document.createElement("label");
        lbl.style.fontSize = "0.73rem";
        lbl.style.color = "var(--muted)";
        lbl.textContent = k;
        if (typeof cfg[k] === "boolean") {
          const chk = document.createElement("input");
          chk.type = "checkbox";
          chk.checked = Boolean(cfg[k]);
          chk.style.width = "auto";
          chk.addEventListener("change", () => {
            node.config[k] = chk.checked;
            saveCanvasGraph();
          });
          lbl.appendChild(chk);
        } else {
          const inp = document.createElement("input");
          inp.value = cfg[k] == null ? "" : String(cfg[k]);
          inp.addEventListener("change", () => {
            node.config[k] = inp.value.trim();
            saveCanvasGraph();
            renderCanvasNodes();
          });
          lbl.appendChild(inp);
        }
        cfgSec.appendChild(lbl);
      }
      pane.appendChild(cfgSec);
    }

    // Live discovery results
    if (disc) {
      if (disc.zones && disc.zones.length) {
        const zSec = document.createElement("div");
        zSec.className = "inspector-section";
        zSec.innerHTML = '<div class="asset-section-title">Discovered Cloudflare Zones</div>';
        const list = document.createElement("div");
        list.className = "inspector-list";
        for (const z of disc.zones) {
          const b = document.createElement("button");
          b.type = "button";
          b.className = "inspector-pick-btn";
          b.innerHTML = `<span>${z.name}</span><span class="chip ok">${z.status}</span>`;
          b.addEventListener("click", () => {
            node.config.domain = z.name;
            saveCanvasGraph();
            runCanvasDiscover(node.id);
          });
          list.appendChild(b);
        }
        zSec.appendChild(list);
        pane.appendChild(zSec);
      }
      if (disc.records && disc.records.length) {
        const rSec = document.createElement("div");
        rSec.className = "inspector-section";
        rSec.innerHTML = `<div class="asset-section-title">DNS Records (${disc.selected_domain || ""})</div>`;
        const list = document.createElement("div");
        list.className = "inspector-list";
        for (const r of disc.records) {
          const row = document.createElement("div");
          row.className = "muted";
          row.textContent = `${r.type} ${r.name} -> ${r.content} (proxied=${r.proxied})`;
          list.appendChild(row);
        }
        rSec.appendChild(list);
        pane.appendChild(rSec);
      } else if (disc.records_note) {
        const rnSec = document.createElement("div");
        rnSec.className = "inspector-section";
        rnSec.innerHTML = `<div class="asset-section-title">DNS Records</div><div class="muted">${disc.records_note}</div>`;
        pane.appendChild(rnSec);
      }
      if (disc.repos && disc.repos.length) {
        const gSec = document.createElement("div");
        gSec.className = "inspector-section";
        gSec.innerHTML = '<div class="asset-section-title">Discovered GitHub Repos</div>';
        const list = document.createElement("div");
        list.className = "inspector-list";
        for (const r of disc.repos) {
          const b = document.createElement("button");
          b.type = "button";
          b.className = "inspector-pick-btn";
          const label = typeof r === "string" ? r : r.full_name;
          b.innerHTML = `<span>${label}</span><span class="muted">${r.default_branch || "main"}</span>`;
          b.addEventListener("click", () => {
            node.config.repo = typeof r === "string" ? r : r.clone_url;
            node.config.branch = r.default_branch || "main";
            saveCanvasGraph();
            renderCanvasInspector();
          });
          list.appendChild(b);
        }
        gSec.appendChild(list);
        pane.appendChild(gSec);
      }
      if (disc.keys && disc.keys.length) {
        const kSec = document.createElement("div");
        kSec.className = "inspector-section";
        kSec.innerHTML = '<div class="asset-section-title">Vault Keys (savage-keys)</div>';
        const list = document.createElement("div");
        list.className = "inspector-list";
        for (const k of disc.keys) {
          const b = document.createElement("button");
          b.type = "button";
          b.className = "inspector-pick-btn";
          b.innerHTML = `<span>${k.key}</span><span class="chip ${k.present ? "ok" : "miss"}">${k.present ? "OK" : "SET"}</span>`;
          b.addEventListener("click", () => openCredModal(k.key));
          list.appendChild(b);
        }
        kSec.appendChild(list);
        pane.appendChild(kSec);
      }
      if (disc.models && disc.models.length) {
        const mSec = document.createElement("div");
        mSec.className = "inspector-section";
        mSec.innerHTML = '<div class="asset-section-title">Available Models</div>';
        const list = document.createElement("div");
        list.className = "inspector-list";
        for (const m of disc.models) {
          const b = document.createElement("button");
          b.type = "button";
          b.className = "inspector-pick-btn";
          b.innerHTML = `<span>${m}</span><span class="muted">select</span>`;
          b.addEventListener("click", () => {
            node.config.model = m;
            saveCanvasGraph();
            renderCanvasInspector();
          });
          list.appendChild(b);
        }
        mSec.appendChild(list);
        pane.appendChild(mSec);
      }
      if (disc.free_tier_regions && disc.free_tier_regions.length) {
        const regSec = document.createElement("div");
        regSec.className = "inspector-section";
        regSec.innerHTML = '<div class="asset-section-title">GCP Always Free Regions</div>';
        const chips = document.createElement("div");
        chips.className = "chips";
        for (const reg of disc.free_tier_regions) {
          const b = document.createElement("button");
          b.type = "button";
          b.className = `chip ${cfg.region === reg ? "ok" : ""}`;
          b.textContent = reg;
          b.addEventListener("click", () => {
            node.config.region = reg;
            saveCanvasGraph();
            renderCanvasInspector();
          });
          chips.appendChild(b);
        }
        regSec.appendChild(chips);
        pane.appendChild(regSec);
      }
      if (disc.latest_commit || (disc.local_git && disc.local_git.exists)) {
        const ghSec = document.createElement("div");
        ghSec.className = "inspector-section";
        ghSec.innerHTML = '<div class="asset-section-title">Git Sync State</div>';
        const list = document.createElement("div");
        list.className = "inspector-list";
        if (disc.latest_commit) {
          const r = document.createElement("div");
          r.className = "muted";
          r.textContent = `Remote HEAD: ${disc.latest_commit.short_sha || ""} · ${disc.latest_commit.message || ""}`;
          list.appendChild(r);
        }
        if (disc.local_git && disc.local_git.exists) {
          const l = document.createElement("div");
          l.className = "muted";
          l.textContent = `Local: ${disc.local_git.current_branch || ""} · ${String(disc.local_git.commit_sha || "").slice(0, 7)} (${disc.local_git.dirty ? "dirty edits" : "clean"})`;
          list.appendChild(l);
        }
        ghSec.appendChild(list);
        pane.appendChild(ghSec);
      }
      if (disc.probe) {
        const pSec = document.createElement("div");
        pSec.className = "inspector-section";
        pSec.innerHTML = '<div class="asset-section-title">Live HTTPS Probe</div>';
        const row = document.createElement("div");
        row.className = "inspector-pick-btn";
        const u = document.createElement("span");
        u.textContent = disc.probe.url || "";
        const badge = document.createElement("span");
        badge.className = `chip ${disc.probe.reachable ? "ok" : "miss"}`;
        badge.textContent = disc.probe.status ? `HTTP ${disc.probe.status}` : (disc.probe.error || "DOWN");
        row.append(u, badge);
        pSec.appendChild(row);
        if (disc.service_info && disc.service_info.latest_ready_revision) {
          const rev = document.createElement("div");
          rev.className = "muted";
          rev.textContent = `Revision: ${disc.service_info.latest_ready_revision}`;
          pSec.appendChild(rev);
        }
        pane.appendChild(pSec);
      }
      if (disc.recent_builds && disc.recent_builds.length) {
        const bSec = document.createElement("div");
        bSec.className = "inspector-section";
        bSec.innerHTML = '<div class="asset-section-title">Recent Cloud Builds</div>';
        const list = document.createElement("div");
        list.className = "inspector-list";
        for (const b of disc.recent_builds) {
          const row = document.createElement("div");
          row.className = "inspector-pick-btn";
          const left = document.createElement("span");
          left.textContent = `${String(b.commit_sha || b.id || "").slice(0, 7)} · ${b.branch || "main"}`;
          const right = document.createElement("span");
          right.className = `chip ${b.status === "SUCCESS" ? "ok" : "miss"}`;
          right.textContent = b.status || "UNKNOWN";
          row.append(left, right);
          list.appendChild(row);
        }
        bSec.appendChild(list);
        pane.appendChild(bSec);
      }
      if (disc.images && disc.images.length) {
        const iSec = document.createElement("div");
        iSec.className = "inspector-section";
        iSec.innerHTML = '<div class="asset-section-title">Artifact Registry Images</div>';
        const list = document.createElement("div");
        list.className = "inspector-list";
        for (const img of disc.images) {
          const row = document.createElement("div");
          row.className = "muted";
          const tags = Array.isArray(img.tags) && img.tags.length ? img.tags.join(", ") : String(img.digest || "").slice(0, 14);
          row.textContent = tags;
          list.appendChild(row);
        }
        iSec.appendChild(list);
        pane.appendChild(iSec);
      }
      if (disc.commands && disc.commands.length) {
        const cSec = document.createElement("div");
        cSec.className = "inspector-section";
        cSec.innerHTML = '<div class="asset-section-title">Host / CLI Commands</div>';
        const list = document.createElement("div");
        list.className = "inspector-list";
        for (const cmd of disc.commands) {
          const code = document.createElement("code");
          code.style.fontSize = "0.7rem";
          code.style.wordBreak = "break-all";
          code.textContent = Array.isArray(cmd) ? cmd.join(" ") : String(cmd);
          list.appendChild(code);
        }
        cSec.appendChild(list);
        pane.appendChild(cSec);
      }
    }
  }

  function renderCanvasStudio() {
    renderBuildGraphsBar();
    renderCanvasPalette();
    renderCanvasNodes();
    renderCanvasInspector();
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
      if (data.canvas) {
        state.canvasGraph = data.canvas.graph || { id: "default-build", name: "Tanukura Core Stack", owner_id: "tanukura", nodes: [], edges: [] };
        state.canvasGraphs = data.canvas.graphs || [];
        state.canvasPalette = data.canvas.palette_groups || [];
        state.smartMenu = data.canvas.smart_connect_menu || [];
      }
      const settings = data.ui_settings || {};
      applyTheme(settings.theme || "dark");
      configureAutoRefresh(settings.refresh_interval_sec || 0);
      el("orgMeta").textContent = `${data.organization.name} · ${data.organization.domain}`;
      el("runtimeMeta").textContent = `Runtime: ${data.runtime || "host"}`;
      renderProviderLinks(data.provider_links);
      renderHistory(data.recent_deployments, data.recent_workflow_runs);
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

  el("btnAddNode").addEventListener("click", () => openNodeModal(null));
  el("btnCloseNode").addEventListener("click", () => el("nodeDialog").close());
  el("btnCancelNode").addEventListener("click", () => el("nodeDialog").close());

  // Build Graph controls
  el("btnSaveBuildGraph").addEventListener("click", async () => {
    const newName = el("activeGraphName").value.trim() || state.canvasGraph.name || "Build Graph";
    state.canvasGraph.name = newName;
    state.canvasGraph.owner_id = el("activeGraphOwner").value || state.canvasGraph.owner_id || "tanukura";
    await saveCanvasGraph();
    setConsole(`Saved Build Graph · ${state.canvasGraph.name}`, { id: state.canvasGraph.id, owner_id: state.canvasGraph.owner_id }, true);
  });

  el("btnNewBuildGraph").addEventListener("click", async () => {
    const ownerId = state.selectedOwnerId || el("activeGraphOwner").value || "tanukura";
    const ownerName = getOwnerName(ownerId);
    const count = (state.canvasGraphs || []).length + 1;
    const gid = `${ownerId}-build-${count}`;
    state.canvasGraph = {
      schema_version: "1.0",
      id: gid,
      name: `${ownerName} Stack #${count}`,
      owner_id: ownerId,
      nodes: [],
      edges: [],
    };
    state.selectedCanvasNodeId = null;
    state.selectedCanvasNodeIds = new Set();
    state.panX = 0;
    state.panY = 0;
    state.zoom = 1;
    renderCanvasStudio();
    await saveCanvasGraph();
  });

  el("paletteSearch").addEventListener("input", (e) => {
    state.paletteSearch = e.target.value || "";
    renderCanvasPalette();
  });

  el("btnZoomIn").addEventListener("click", () => zoomByFactor(1.15));
  el("btnZoomOut").addEventListener("click", () => zoomByFactor(1 / 1.15));
  el("btnZoomReadout").addEventListener("click", () => {
    state.zoom = 1;
    applyCanvasTransform();
    showMinimap();
  });

  // Canvas Pan, Middle-Mouse Zoom, Shift+Drag Marquee & Drag/Drop
  const canvasWrap = el("nodeCanvasWrap");

  canvasWrap.addEventListener("dragover", (ev) => {
    ev.preventDefault();
    canvasWrap.classList.add("drag-over");
  });
  canvasWrap.addEventListener("dragleave", () => canvasWrap.classList.remove("drag-over"));
  canvasWrap.addEventListener("drop", (ev) => {
    ev.preventDefault();
    canvasWrap.classList.remove("drag-over");
    const tpl = ev.dataTransfer.getData("text/plain");
    if (!tpl) return;
    if ((state.canvasGraph.nodes || []).length === 0) {
      // First dropped node centers on (-200, 200)
      spawnCanvasNode(tpl, -200 - 112, 200 + 56);
    } else {
      const wp = screenToWorld(ev.clientX, ev.clientY);
      spawnCanvasNode(tpl, wp.x - 112, wp.y + 56);
    }
  });

  canvasWrap.addEventListener(
    "wheel",
    (ev) => {
      ev.preventDefault();
      const wr = canvasWrap.getBoundingClientRect();
      const { cx, cy } = getCanvasCenterOffset();
      const sx = ev.clientX - wr.left;
      const sy = ev.clientY - wr.top;
      const beforeX = (sx - cx - state.panX) / state.zoom;
      const beforeY = -(sy - cy - state.panY) / state.zoom;

      const factor = ev.deltaY < 0 ? 1.1 : 0.9;
      state.zoom = Math.max(0.28, Math.min(2.4, state.zoom * factor));
      state.panX = sx - cx - beforeX * state.zoom;
      state.panY = sy - cy + beforeY * state.zoom;
      applyCanvasTransform();
      showMinimap();
    },
    { passive: false }
  );

  canvasWrap.addEventListener("mousedown", (ev) => {
    if (ev.target.closest(".smart-popover")) return;
    el("smartConnectPopover").hidden = true;

    // Middle-mouse drag zoom
    if (ev.button === 1) {
      ev.preventDefault();
      const wr = canvasWrap.getBoundingClientRect();
      state.zoomDrag = {
        startY: ev.clientY,
        startZoom: state.zoom,
        anchorSx: ev.clientX - wr.left,
        anchorSy: ev.clientY - wr.top,
      };
      return;
    }

    if (ev.button !== 0) return;
    if (ev.target.closest(".canvas-node")) return;

    const wr = canvasWrap.getBoundingClientRect();
    const sx = ev.clientX - wr.left;
    const sy = ev.clientY - wr.top;

    // Shift + Left-Click & Drag => Multi-select marquee
    if (ev.shiftKey) {
      ev.preventDefault();
      state.marqueeDrag = { startSx: sx, startSy: sy, curSx: sx, curSy: sy };
      const mq = el("canvasMarquee");
      mq.hidden = false;
      mq.style.left = `${sx}px`;
      mq.style.top = `${sy}px`;
      mq.style.width = "0px";
      mq.style.height = "0px";
      return;
    }

    // Left-Click on empty canvas & Drag => Pan canvas
    ev.preventDefault();
    state.selectedCanvasNodeId = null;
    state.selectedCanvasNodeIds.clear();
    renderCanvasNodes();
    renderCanvasInspector();
    state.panDrag = {
      startClientX: ev.clientX,
      startClientY: ev.clientY,
      origPanX: state.panX,
      origPanY: state.panY,
    };
    canvasWrap.classList.add("panning");
  });

  window.addEventListener("mousemove", (ev) => {
    if (state.panDrag) {
      state.panX = state.panDrag.origPanX + (ev.clientX - state.panDrag.startClientX);
      state.panY = state.panDrag.origPanY + (ev.clientY - state.panDrag.startClientY);
      applyCanvasTransform();
      showMinimap();
    }
    if (state.zoomDrag) {
      const { cx, cy } = getCanvasCenterOffset();
      const beforeX = (state.zoomDrag.anchorSx - cx - state.panX) / state.zoom;
      const beforeY = -(state.zoomDrag.anchorSy - cy - state.panY) / state.zoom;
      const dy = state.zoomDrag.startY - ev.clientY;
      state.zoom = Math.max(0.28, Math.min(2.4, state.zoomDrag.startZoom * Math.exp(dy * 0.008)));
      state.panX = state.zoomDrag.anchorSx - cx - beforeX * state.zoom;
      state.panY = state.zoomDrag.anchorSy - cy + beforeY * state.zoom;
      applyCanvasTransform();
      showMinimap();
    }
    if (state.marqueeDrag) {
      const wr = canvasWrap.getBoundingClientRect();
      state.marqueeDrag.curSx = ev.clientX - wr.left;
      state.marqueeDrag.curSy = ev.clientY - wr.top;
      const x1 = Math.min(state.marqueeDrag.startSx, state.marqueeDrag.curSx);
      const y1 = Math.min(state.marqueeDrag.startSy, state.marqueeDrag.curSy);
      const w = Math.abs(state.marqueeDrag.curSx - state.marqueeDrag.startSx);
      const h = Math.abs(state.marqueeDrag.curSy - state.marqueeDrag.startSy);
      const mq = el("canvasMarquee");
      mq.style.left = `${x1}px`;
      mq.style.top = `${y1}px`;
      mq.style.width = `${w}px`;
      mq.style.height = `${h}px`;

      // Partial-overlap selection (AABB intersection in screen space)
      const wrLeft = wr.left;
      const wrTop = wr.top;
      const nextSel = new Set();
      document.querySelectorAll(".canvas-node").forEach((nodeEl) => {
        const nr = nodeEl.getBoundingClientRect();
        const nx1 = nr.left - wrLeft;
        const ny1 = nr.top - wrTop;
        const nx2 = nr.right - wrLeft;
        const ny2 = nr.bottom - wrTop;
        const overlaps = nx1 <= x1 + w && nx2 >= x1 && ny1 <= y1 + h && ny2 >= y1;
        if (overlaps && nodeEl.dataset.nodeId) nextSel.add(nodeEl.dataset.nodeId);
      });
      state.selectedCanvasNodeIds = nextSel;
      state.selectedCanvasNodeId = nextSel.size ? Array.from(nextSel)[0] : null;
      document.querySelectorAll(".canvas-node").forEach((nodeEl) => {
        nodeEl.classList.toggle("selected", nextSel.has(nodeEl.dataset.nodeId));
      });
    }
    if (state.nodeDrag) {
      const wp = screenToWorld(ev.clientX, ev.clientY);
      const dx = wp.x - state.nodeDrag.startWorldX;
      const dy = wp.y - state.nodeDrag.startWorldY;
      if (Math.abs(dx) > 2 || Math.abs(dy) > 2) state.nodeDrag.moved = true;
      for (const [nid, orig] of Object.entries(state.nodeDrag.origins)) {
        const node = (state.canvasGraph.nodes || []).find((n) => n.id === nid);
        if (!node) continue;
        node.x = Math.round(orig.x + dx);
        node.y = Math.round(orig.y + dy);
        const nodeEl = document.querySelector(`.canvas-node[data-node-id="${CSS.escape(nid)}"]`);
        if (nodeEl) {
          nodeEl.style.left = `${node.x}px`;
          nodeEl.style.top = `${-node.y}px`;
        }
      }
      renderCanvasWires();
      showMinimap();
    }
    if (state.wireDrag) {
      const wp = screenToWorld(ev.clientX, ev.clientY);
      state.wireDrag.curX = wp.x;
      state.wireDrag.curY = -wp.y;
      renderCanvasWires();
    }
  });

  window.addEventListener("mouseup", (ev) => {
    if (state.panDrag) {
      state.panDrag = null;
      canvasWrap.classList.remove("panning");
    }
    if (state.zoomDrag) {
      state.zoomDrag = null;
    }
    if (state.marqueeDrag) {
      state.marqueeDrag = null;
      el("canvasMarquee").hidden = true;
      renderCanvasNodes();
      renderCanvasInspector();
    }
    if (state.nodeDrag) {
      const moved = state.nodeDrag.moved;
      state.nodeDrag = null;
      document.querySelectorAll(".canvas-node.dragging").forEach((n) => n.classList.remove("dragging"));
      if (moved) saveCanvasGraph();
    }
    if (state.wireDrag) {
      const drag = state.wireDrag;
      state.wireDrag = null;
      const targetNodeEl = ev.target && ev.target.closest ? ev.target.closest(".canvas-node") : null;
      if (targetNodeEl && targetNodeEl.dataset.nodeId && targetNodeEl.dataset.nodeId !== drag.fromNodeId) {
        connectCanvasNodes(drag.fromNodeId, drag.fromPort, targetNodeEl.dataset.nodeId, "in");
      } else if (canvasWrap.contains(ev.target)) {
        const wp = screenToWorld(ev.clientX, ev.clientY);
        showSmartConnectPopover(wp.x, wp.y, wp.sx, wp.sy, drag.fromNodeId, drag.fromPort);
        renderCanvasWires();
      } else {
        renderCanvasWires();
      }
    }
  });

  el("btnCanvasCenter").addEventListener("click", () => {
    state.panX = 0;
    state.panY = 0;
    state.zoom = 1;
    applyCanvasTransform();
    showMinimap();
  });

  el("btnCanvasDeleteSelected").addEventListener("click", () => {
    if (!state.selectedCanvasNodeIds.size) return;
    const doomed = state.selectedCanvasNodeIds;
    state.canvasGraph.nodes = state.canvasGraph.nodes.filter((n) => !doomed.has(n.id));
    state.canvasGraph.edges = state.canvasGraph.edges.filter(
      (e) => !doomed.has(e.from_node) && !doomed.has(e.to_node)
    );
    state.selectedCanvasNodeIds.clear();
    state.selectedCanvasNodeId = null;
    renderCanvasStudio();
    saveCanvasGraph();
  });

  el("btnCanvasTplMx").addEventListener("click", () => {
    const ownerId = state.canvasGraph.owner_id || "fabl-forge";
    state.canvasGraph = {
      ...state.canvasGraph,
      schema_version: "1.0",
      nodes: [
        { id: "node-savage-keys-1", template_id: "savage-keys", title: "savage-keys", group: "vault", x: -460, y: 60, config: { scope_type: "global", owner: ownerId } },
        { id: "node-cloudflare-1", template_id: "cloudflare", title: "Cloudflare", group: "platform", x: -190, y: 170, config: { domain: "fablforge.com", mx_subdomain: "mx", ssl_mode: "strict" } },
        { id: "node-google-cloud-1", template_id: "google_cloud", title: "Google Cloud", group: "platform", x: -190, y: -40, config: { region: "us-central1", project: "", machine_type: "e2-micro" } },
        { id: "node-edge-mx-proxy-1", template_id: "edge_mx_proxy", title: "Edge MX Proxy", group: "edge", x: 80, y: 60, config: { domain: "fablforge.com", mx_subdomain: "mx", edge_provider: "gcp_free_tier", edge_region: "us-central1", edge_public_ip: "", proxy_protocol: true } },
        { id: "node-overlay-mesh-1", template_id: "overlay_mesh", title: "Overlay Mesh", group: "mesh", x: 350, y: 60, config: { vpn_provider: "tailscale", subnet: "100.64.0.0/10" } },
        { id: "node-origin-mta-1", template_id: "origin_mta", title: "Origin MTA", group: "origin", x: 620, y: 60, config: { origin_vpn_ip: "100.64.0.10", origin_mta_type: "postfix", enable_proxy_protocol: true } },
      ],
      edges: [
        { id: "k-cf", from_node: "node-savage-keys-1", from_port: "key_out", to_node: "node-cloudflare-1", to_port: "key_in", relation: "provides" },
        { id: "k-gcp", from_node: "node-savage-keys-1", from_port: "key_out", to_node: "node-google-cloud-1", to_port: "key_in", relation: "provides" },
        { id: "cf-mx", from_node: "node-cloudflare-1", from_port: "dns_out", to_node: "node-edge-mx-proxy-1", to_port: "dns_in", relation: "routes" },
        { id: "gcp-mx", from_node: "node-google-cloud-1", from_port: "compute_out", to_node: "node-edge-mx-proxy-1", to_port: "cloud_in", relation: "hosts" },
        { id: "mx-vpn", from_node: "node-edge-mx-proxy-1", from_port: "tunnel_out", to_node: "node-overlay-mesh-1", to_port: "tunnel_in", relation: "tunnels" },
        { id: "vpn-mta", from_node: "node-overlay-mesh-1", from_port: "origin_out", to_node: "node-origin-mta-1", to_port: "tunnel_in", relation: "delivers" },
      ],
    };
    state.selectedCanvasNodeId = "node-cloudflare-1";
    state.selectedCanvasNodeIds = new Set(["node-cloudflare-1"]);
    state.panX = 0;
    state.panY = 0;
    state.zoom = 0.85;
    renderCanvasStudio();
    saveCanvasGraph();
    runCanvasDiscover("node-cloudflare-1");
  });

  el("btnCanvasTplWeb").addEventListener("click", () => {
    const ownerId = state.canvasGraph.owner_id || "fabl-forge";
    state.canvasGraph = {
      ...state.canvasGraph,
      schema_version: "1.0",
      nodes: [
        { id: "node-savage-keys-1", template_id: "savage-keys", title: "savage-keys", group: "vault", x: -520, y: 140, config: { scope_type: "owner", owner: ownerId } },
        { id: "node-github-1", template_id: "github", title: "GitHub · fabl-forge-web", group: "platform", x: -250, y: 270, config: { repo: "fablforge/fabl-forge-web", branch: "main", local_path: "F:/FABL_FORGE/fabl-forge-web" } },
        { id: "node-google-cloud-1", template_id: "google_cloud", title: "Google Cloud · fabl-forge", group: "platform", x: -250, y: 60, config: { region: "us-central1", project: "fabl-forge", machine_type: "cloud-run" } },
        { id: "node-cloudflare-1", template_id: "cloudflare", title: "Cloudflare · fablforge.com", group: "platform", x: -250, y: -150, config: { domain: "fablforge.com", mx_subdomain: "mx", ssl_mode: "strict" } },
        { id: "node-cloud-build-1", template_id: "cloud_build", title: "Cloud Build Trigger", group: "platform", x: 30, y: 270, config: { project: "fabl-forge", region: "us-central1", trigger_id: "bb75824e-4821-4b18-b234-b0b65f00784f", trigger_name: "cloudrun-web-us-central1-fablforge-fabl-forge-web-mook", branch: "main", service_name: "web", dockerfile: "Dockerfile" } },
        { id: "node-artifact-registry-1", template_id: "artifact_registry", title: "Artifact Registry", group: "platform", x: 310, y: 270, config: { project: "fabl-forge", region: "us-central1", repository: "cloud-run-source-deploy", image_path: "fablforge-fabl-forge-web/web" } },
        { id: "node-cloud-run-1", template_id: "cloud_run", title: "Cloud Run · web", group: "edge", x: 310, y: 40, config: { project: "fabl-forge", service: "web", region: "us-central1", port: 8080, origin_host: "web-240276940413.us-central1.run.app" } },
        { id: "node-cloudflare-worker-1", template_id: "cloudflare_worker", title: "Cloudflare Worker · fablforge-web", group: "edge", x: 590, y: -40, config: { domain: "fablforge.com", hosts: "fablforge.com, www.fablforge.com", worker_name: "fablforge-web", origin_host: "web-240276940413.us-central1.run.app", ssl_mode: "strict" } },
      ],
      edges: [
        { id: "cd-k-gh", from_node: "node-savage-keys-1", from_port: "key_out", to_node: "node-github-1", to_port: "key_in", relation: "provides" },
        { id: "cd-k-gcp", from_node: "node-savage-keys-1", from_port: "key_out", to_node: "node-google-cloud-1", to_port: "key_in", relation: "provides" },
        { id: "cd-k-cf", from_node: "node-savage-keys-1", from_port: "key_out", to_node: "node-cloudflare-1", to_port: "key_in", relation: "provides" },
        { id: "cd-gh-cb", from_node: "node-github-1", from_port: "repo_out", to_node: "node-cloud-build-1", to_port: "repo_in", relation: "triggers" },
        { id: "cd-cb-ar", from_node: "node-cloud-build-1", from_port: "image_out", to_node: "node-artifact-registry-1", to_port: "build_in", relation: "pushes" },
        { id: "cd-ar-cr", from_node: "node-artifact-registry-1", from_port: "image_out", to_node: "node-cloud-run-1", to_port: "image_in", relation: "deploys" },
        { id: "cd-gcp-cr", from_node: "node-google-cloud-1", from_port: "compute_out", to_node: "node-cloud-run-1", to_port: "image_in", relation: "hosts" },
        { id: "cd-cf-cw", from_node: "node-cloudflare-1", from_port: "dns_out", to_node: "node-cloudflare-worker-1", to_port: "dns_in", relation: "zones" },
        { id: "cd-cr-cw", from_node: "node-cloud-run-1", from_port: "origin_out", to_node: "node-cloudflare-worker-1", to_port: "origin_in", relation: "fronts" },
      ],
    };
    state.selectedCanvasNodeId = "node-cloud-run-1";
    state.selectedCanvasNodeIds = new Set(["node-cloud-run-1"]);
    state.panX = 0;
    state.panY = 0;
    state.zoom = 0.78;
    renderCanvasStudio();
    saveCanvasGraph();
    runCanvasDiscover("node-cloud-run-1");
    runCanvasDiscover("node-github-1");
  });

  el("btnCanvasTplAi").addEventListener("click", () => {
    const ownerId = state.canvasGraph.owner_id || "tanukura";
    state.canvasGraph = {
      ...state.canvasGraph,
      schema_version: "1.0",
      nodes: [
        { id: "node-savage-keys-1", template_id: "savage-keys", title: "savage-keys", group: "vault", x: -300, y: 60, config: { scope_type: "global", owner: ownerId } },
        { id: "node-claude-1", template_id: "claude", title: "Anthropic (Claude)", group: "ai", x: 30, y: 220, config: { model: "claude-sonnet-4-5", endpoint: "https://api.anthropic.com/v1" } },
        { id: "node-chatgpt-1", template_id: "chatgpt", title: "OpenAI (ChatGPT)", group: "ai", x: 30, y: 80, config: { model: "gpt-4.1", endpoint: "https://api.openai.com/v1" } },
        { id: "node-xai-1", template_id: "xai", title: "xAI (Grok)", group: "ai", x: 30, y: -60, config: { model: "grok-3", endpoint: "https://api.x.ai/v1" } },
        { id: "node-local-llm-1", template_id: "local_llm", title: "Local LLM", group: "ai", x: 30, y: -200, config: { model: "qwen2.5:14b", endpoint: "http://127.0.0.1:11434/v1" } },
      ],
      edges: [
        { id: "k-claude", from_node: "node-savage-keys-1", from_port: "key_out", to_node: "node-claude-1", to_port: "key_in", relation: "provides" },
        { id: "k-gpt", from_node: "node-savage-keys-1", from_port: "key_out", to_node: "node-chatgpt-1", to_port: "key_in", relation: "provides" },
        { id: "k-xai", from_node: "node-savage-keys-1", from_port: "key_out", to_node: "node-xai-1", to_port: "key_in", relation: "provides" },
        { id: "k-loc", from_node: "node-savage-keys-1", from_port: "key_out", to_node: "node-local-llm-1", to_port: "key_in", relation: "provides" },
      ],
    };
    state.selectedCanvasNodeId = "node-savage-keys-1";
    state.selectedCanvasNodeIds = new Set(["node-savage-keys-1"]);
    state.panX = 0;
    state.panY = 0;
    state.zoom = 1;
    renderCanvasStudio();
    saveCanvasGraph();
    runCanvasDiscover("node-savage-keys-1");
  });

  el("btnCanvasLayout").addEventListener("click", () => {
    const colX = { vault: -440, platform: -170, ai: -170, edge: 100, mesh: 360, origin: 620 };
    const rowCount = {};
    for (const n of state.canvasGraph.nodes || []) {
      const g = n.group || "platform";
      const r = rowCount[g] || 0;
      rowCount[g] = r + 1;
      n.x = colX[g] ?? -170;
      n.y = 170 - r * 150;
    }
    renderCanvasStudio();
    saveCanvasGraph();
  });

  el("btnCanvasBuild").addEventListener("click", async () => {
    try {
      const res = await api("/api/canvas/build", {
        method: "POST",
        body: JSON.stringify({ graph: state.canvasGraph, sync_registry: true }),
      });
      if (res.kind === "inbound-mx-proxy" && res.plan) {
        state.mxLastPlan = res.plan;
        renderMxArtifact();
        if (res.plan.domain_name) el("mxDomain").value = res.plan.domain_name;
        setConsole(`Canvas Built & Synced · ${res.plan.mx_fqdn}`, res, true);
        switchTab("workflows");
      } else if (res.kind === "cloudrun-cloudflare-cd" && res.pipeline) {
        setConsole(`Web CD Pipeline Compiled · ${res.pipeline.cloud_run.service}`, res, true);
      } else {
        setConsole("Canvas Build Summary", res, true);
      }
      await refresh();
    } catch (err) {
      setConsole("Canvas Build Error", { error: err.message }, true);
    }
  });

  el("btnCanvasClear").addEventListener("click", () => {
    state.canvasGraph = { ...state.canvasGraph, schema_version: "1.0", nodes: [], edges: [] };
    state.selectedCanvasNodeId = null;
    state.selectedCanvasNodeIds.clear();
    el("smartConnectPopover").hidden = true;
    renderCanvasStudio();
    saveCanvasGraph();
  });

  el("nodeForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    const payload = {
      id: fd.get("id"),
      name: fd.get("name"),
      group: fd.get("group"),
      role: fd.get("role"),
      owner: fd.get("owner"),
      provider: fd.get("provider"),
      region: fd.get("region"),
      status: fd.get("status"),
      public_ipv4: fd.get("public_ipv4"),
      vpn_provider: fd.get("vpn_provider"),
      overlay_ip: fd.get("overlay_ip"),
      upstream_node_id: fd.get("upstream_node_id"),
      domain: fd.get("domain"),
      mx_subdomain: fd.get("mx_subdomain"),
      mta_type: fd.get("mta_type"),
      listen_ports: fd.get("listen_ports"),
      description: fd.get("description"),
      proxy_protocol: fd.get("proxy_protocol") === "on",
      overwrite: fd.get("overwrite") === "on",
    };
    try {
      const saved = await api("/api/nodes", { method: "POST", body: JSON.stringify(payload) });
      el("nodeDialog").close();
      setConsole(`Saved Node · ${saved.id}`, saved, true);
      await refresh();
    } catch (err) {
      setConsole("Node Save Error", { error: err.message }, true);
    }
  });

  el("mxEdgeNodeSelect").addEventListener("change", () => {
    const id = el("mxEdgeNodeSelect").value;
    if (!id || !state.data) return;
    const node = (state.data.nodes || []).find((n) => n.id === id);
    if (node) loadEdgeNodeIntoMxForm(node);
  });

  document.querySelectorAll("[data-mx-artifact]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("[data-mx-artifact]").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.mxArtifactKey = btn.dataset.mxArtifact;
      renderMxArtifact();
    });
  });

  el("btnCopyMxArtifact").addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(el("mxArtifactCode").textContent || "");
      el("btnCopyMxArtifact").textContent = "Copied!";
      setTimeout(() => (el("btnCopyMxArtifact").textContent = "Copy Snippet"), 1200);
    } catch (_) {}
  });

  el("mxWorkflowForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const plan = await api("/api/workflows/inbound-mx-proxy/plan", {
        method: "POST",
        body: JSON.stringify(getMxFormPayload()),
      });
      state.mxLastPlan = plan;
      renderMxArtifact();
      setConsole(`MX Proxy Plan · ${plan.mx_fqdn}`, plan, true);
      await refresh();
    } catch (err) {
      setConsole("MX Workflow Plan Error", { error: err.message }, true);
    }
  });

  el("btnMxSaveNodes").addEventListener("click", async () => {
    try {
      const res = await api("/api/workflows/inbound-mx-proxy/save-nodes", {
        method: "POST",
        body: JSON.stringify(getMxFormPayload()),
      });
      setConsole(`Saved Edge + Origin Nodes`, res, true);
      await refresh();
    } catch (err) {
      setConsole("Save Nodes Error", { error: err.message }, true);
    }
  });

  el("btnMxApplyDns").addEventListener("click", async () => {
    const payload = getMxFormPayload();
    if (!confirm(`Upsert unproxied (Grey-Cloud) A and MX records for ${payload.domain_name} in Cloudflare?`)) return;
    try {
      const res = await api("/api/workflows/inbound-mx-proxy/apply-dns", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      setConsole(`Cloudflare MX DNS Synced · ${res.mx_fqdn}`, res, true);
      await refresh();
    } catch (err) {
      setConsole("Cloudflare MX DNS Error", { error: err.message }, true);
    }
  });

  el("btnMxVerify").addEventListener("click", async () => {
    try {
      const res = await api("/api/workflows/inbound-mx-proxy/verify", {
        method: "POST",
        body: JSON.stringify(getMxFormPayload()),
      });
      setConsole(`MX & Port 25 Verification · ${res.mx_fqdn}`, res, true);
      await refresh();
    } catch (err) {
      setConsole("MX Verify Error", { error: err.message }, true);
    }
  });

  el("quickSearch").addEventListener("input", (e) => {
    state.searchQuery = e.target.value || "";
    updateView();
  });

  el("btnRefresh").addEventListener("click", () => refresh().then(runConnectivityCheck));
  el("btnProbeNow").addEventListener("click", runConnectivityCheck);
  el("btnClearConsole").addEventListener("click", () => setConsole("Operation Output", "Cleared."));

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
