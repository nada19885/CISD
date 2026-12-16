/* CISD Assessment Workbench - Dataiku Standard Webapp: "JS" tab.
 * Vanilla JS, no external libraries (nothing is loaded from the internet).
 * Every value coming from documents or the model is inserted as TEXT (never innerHTML) to avoid script injection.
 */
(function () {
  "use strict";

  // Resolve the backend URL helper lazily (at call time): depending on the DSS version it is the global
  // getWebAppBackendUrl or dataiku.getWebAppBackendUrl, and it may be defined after this script is evaluated.
  // Without it (local development) paths are used as they are.
  function backendFn() {
    try { if (typeof getWebAppBackendUrl === "function") return getWebAppBackendUrl; } catch (e) { /* not defined */ }
    try { if (window.dataiku && typeof window.dataiku.getWebAppBackendUrl === "function") return window.dataiku.getWebAppBackendUrl.bind(window.dataiku); } catch (e) { /* ignore */ }
    try { if (window.parent !== window && typeof window.parent.getWebAppBackendUrl === "function") return window.parent.getWebAppBackendUrl; } catch (e) { /* cross-origin */ }
    return null;
  }
  var PREFIX = null;          // discovered backend prefix (e.g. "/web-apps-backends/PROJECT/ID"), "" locally
  var PROBES = [];            // what was tried, shown if no backend answers
  function validPrefix(x) { return typeof x === "string" && !/\$\{|%7B|%24|[{}]/i.test(x); }
  function backend(path) {
    if (PREFIX !== null) return PREFIX + path;
    var f = backendFn();
    if (f) { try { var u = f(path); if (validPrefix(u)) return u; } catch (e) { /* use plain path */ } }
    return path;
  }
  function candidatePrefixes() {
    var c = [], seen = {};
    function add(x) { if (typeof x !== "string" || !validPrefix(x)) return; x = x.replace(/\/+$/, ""); if (!seen[x]) { seen[x] = 1; c.push(x); } }
    var f = backendFn();
    if (f) { try { add(String(f("/__probe__")).replace(/\/__probe__.*$/, "")); } catch (e) { /* ignore */ } }
    var m = location.pathname.match(/^(.*?)\/(?:public-)?webapps\/([^\/]+)\/([^\/]+)/);
    if (m) add(m[1] + "/web-apps-backends/" + m[2] + "/" + m[3]);
    var m2 = location.pathname.match(/^(.*?\/web-apps-backends\/[^\/]+\/[^\/]+)/);
    if (m2) add(m2[1]);
    add(location.pathname.replace(/\/[^\/]*$/, ""));
    add("");
    return c;
  }
  // Probe each candidate with GET /api/me and keep the first that answers with JSON containing the user.
  function discoverBackend() {
    var list = candidatePrefixes(), i = 0;
    function next() {
      if (i >= list.length) {
        var tried = PROBES.map(function (x) { return x.url + " -> " + x.result; }).join(" | ");
        throw new Error("No backend answered. Page: " + location.href + ". Tried: " + tried);
      }
      var pre = list[i++], url = pre + "/api/me";
      return fetch(url, { credentials: "same-origin" }).then(function (r) {
        var ct = r.headers.get("Content-Type") || "";
        if (r.ok && ct.indexOf("json") >= 0) return r.json().then(function (j) {
          if (j && j.user !== undefined) { PREFIX = pre; return j; }
          PROBES.push({ url: url, result: "JSON without user" }); return next();
        });
        PROBES.push({ url: url, result: "HTTP " + r.status + " " + (ct.split(";")[0] || "no content-type") }); return next();
      }, function (e) { PROBES.push({ url: url, result: "network error " + e.message }); return next(); });
    }
    return Promise.resolve().then(next);
  }

  // ---------------------------------------------------------------------------
  // tiny DOM helpers
  // ---------------------------------------------------------------------------
  function h(tag, attrs) {
    var el = document.createElement(tag);
    if (attrs) {
      Object.keys(attrs).forEach(function (k) {
        var v = attrs[k];
        if (v === null || v === undefined || v === false) return;
        if (k === "class") el.className = v;
        else if (k === "text") el.textContent = v;
        else if (k.slice(0, 2) === "on") el.addEventListener(k.slice(2), v);
        else if (k === "value") el.value = v;
        else if (k === "checked") el.checked = !!v;
        else el.setAttribute(k, v === true ? "" : v);
      });
    }
    for (var i = 2; i < arguments.length; i++) add(el, arguments[i]);
    return el;
  }
  function add(el, c) {
    if (c === null || c === undefined || c === false) return;
    if (Array.isArray(c)) { c.forEach(function (x) { add(el, x); }); return; }
    el.appendChild(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  function $(id) { return document.getElementById(id); }
  function clear(el) { while (el.firstChild) el.removeChild(el.firstChild); return el; }
  // Plain-language display of an answer value: no "value:" labels, no JSON.
  var FIELD_LABELS = { regular_days: "Regular users", admin_days: "Admins", days: "Threshold", enforced: "Enforced",
    applicable_data_present: "Data present", "protected": "Protected", method: "Method", algorithm: "Algorithm",
    key_length: "Key length", evidence_from_production: "Evidence from production", internal: "Internal", external: "External", total: "Total" };
  function unwrapVal(v) {
    if (typeof v === "string" && /^\s*\{[\s\S]*\}\s*$/.test(v)) { try { var p = JSON.parse(v); if (p && typeof p === "object") return unwrapVal(p); } catch (e) { /* plain text */ } }
    if (v && typeof v === "object" && !Array.isArray(v) && "value" in v) {
      var inner = unwrapVal(v.value);
      if (inner && typeof inner === "object" && !Array.isArray(inner)) {
        var out = {}; Object.keys(inner).forEach(function (k) { out[k] = inner[k]; });
        Object.keys(v).forEach(function (k) { if (k !== "value" && (out[k] === undefined || out[k] === null || out[k] === "")) out[k] = v[k]; });
        return out;
      }
      if (inner !== v.value) { var c = {}; Object.keys(v).forEach(function (k) { c[k] = v[k]; }); c.value = inner; return c; }
    }
    return v;
  }
  function fmt(v) {
    v = unwrapVal(v);
    if (v === null || v === undefined || v === "") return "—";
    if (Array.isArray(v)) return v.map(fmtItem).join("; ");
    if (typeof v === "object" && ("start" in v || "end" in v) && Object.keys(v).length <= 2) return (v.start || "?") + " → " + (v.end || "?");
    if (typeof v === "object") {
      var has = function (k) { return v[k] !== null && v[k] !== undefined && v[k] !== ""; };
      var parts = [];
      if (has("value")) parts.push(fmtItem(v.value) + (has("days") ? " (" + v.days + " days)" : ""));
      if (has("enforced") && /^no$/i.test(String(v.enforced))) parts.push("Not enforced");
      else if (has("enforced") && !("regular_days" in v && has("regular_days"))) parts.push("Enforced: " + v.enforced);
      var order = ["regular_days", "admin_days"];
      Object.keys(v).sort(function (x, y) { return (order.indexOf(x) + 1 || 99) - (order.indexOf(y) + 1 || 99); }).forEach(function (k) {
        if (!has(k) || k === "value" || k === "detail" || k === "enforced" || (k === "days" && has("value"))) return;
        var lab = FIELD_LABELS[k] || (k.charAt(0).toUpperCase() + k.slice(1).replace(/_/g, " "));
        parts.push(lab + ": " + fmtItem(v[k]) + (/_days$|^days$/.test(k) ? " days" : ""));
      });
      var main = parts.join("; ");
      if (has("detail") && main.indexOf(v.detail) < 0) main = main ? main + " — " + v.detail : String(v.detail);
      return main || "—";
    }
    return String(v);
  }
  // structured answers: list of records -> small table, record -> key/value list
  function renderValue(v) {
    if (v === null || v === undefined || v === "") return h("span", { class: "muted", text: "—" });
    if (Array.isArray(v) && v.length && v.every(function (x) { return x && typeof x === "object" && !Array.isArray(x); })) {
      var cols = [];
      v.forEach(function (r) { Object.keys(r).forEach(function (k) { if (cols.indexOf(k) < 0 && r[k] !== null && r[k] !== "" && r[k] !== undefined) cols.push(k); }); });
      if (!cols.length) return h("span", { class: "muted", text: "—" });
      var t = h("table", { class: "mini" }, h("tr", null, cols.map(function (k) { return h("th", { text: k.replace(/_/g, " ") }); })));
      v.forEach(function (r) { t.appendChild(h("tr", null, cols.map(function (k) { return h("td", { text: r[k] === null || r[k] === undefined ? "" : (typeof r[k] === "object" ? fmt(r[k]) : String(r[k])) }); }))); });
      return t;
    }
    if (v && typeof v === "object" && !Array.isArray(v)) {
      var keys = Object.keys(v).filter(function (k) { return v[k] !== null && v[k] !== "" && v[k] !== undefined; });
      if (keys.length > 1) return h("table", { class: "mini" }, keys.map(function (k) { return h("tr", null, h("th", { text: k.replace(/_/g, " ") }), h("td", { text: typeof v[k] === "object" ? fmt(v[k]) : String(v[k]) })); }));
    }
    return h("span", { text: fmt(v) });
  }
  function fmtItem(x) { return (x !== null && typeof x === "object") ? (x.name || x.title || x.statement || x.data_element || JSON.stringify(x)) : String(x); }
  function when(iso) { if (!iso) return ""; try { return new Date(iso).toLocaleString(); } catch (e) { return iso; } }
  function sevBadge(s, suffix) { return s ? h("span", { class: "badge sev-" + String(s).replace(/\s+/g, ""), text: s + (suffix || "") }) : h("span", { class: "badge warn", text: "Pending" }); }
  function badge(text, cls) { return h("span", { class: "badge " + (cls || ""), text: text }); }

  function toast(msg, err) {
    var t = $("toast"); t.textContent = msg; t.className = "toast show" + (err ? " err" : "");
    clearTimeout(toast._t); toast._t = setTimeout(function () { t.className = "toast"; }, err ? 6000 : 2500);
  }

  // ---------------------------------------------------------------------------
  // API
  // ---------------------------------------------------------------------------
  function api(method, path, body) {
    var opt = { method: method, headers: {}, credentials: "same-origin" };
    if (body instanceof FormData) opt.body = body;
    else if (body !== undefined) { opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(body); }
    return fetch(backend(path), opt).then(function (r) {
      var ct = r.headers.get("Content-Type") || "";
      var p = ct.indexOf("json") >= 0 ? r.json() : r.text().then(function (t) {
        if (/^\s*<(!doctype|html|head)/i.test(t)) {
          return { error: "Received an HTML page instead of JSON from " + r.url + " (HTTP " + r.status + "). The request did not reach the webapp backend: " +
            (backendFn() ? "start/restart the backend and check its Logs tab." : "getWebAppBackendUrl is not available in this page, so the relative URL went to the server root.") };
        }
        return { error: t.slice(0, 300) };
      });
      return p.then(function (j) { if (!r.ok) throw new Error(j.error || ("HTTP " + r.status)); return j; });
    });
  }
  function download(path) { window.open(backend(path), "_blank"); }

  // ---------------------------------------------------------------------------
  // modal (no reason box anywhere; the audit trail records who, what and when)
  // ---------------------------------------------------------------------------
  var modalState = null;
  function openModal(title, content, onSave, saveLabel) {
    $("modal-title").textContent = title;
    clear($("modal-body")); add($("modal-body"), content);
    $("modal-error").textContent = "";
    $("modal-ok").textContent = saveLabel || "Save";
    $("modal-ok").disabled = false;
    $("modal").className = "modal open"; $("modal").setAttribute("aria-hidden", "false");
    modalState = onSave;
  }
  function closeModal() { $("modal").className = "modal"; $("modal").setAttribute("aria-hidden", "true"); modalState = null; }
  function modalSubmit() {
    if (!modalState) return;
    $("modal-ok").disabled = true; $("modal-error").textContent = "";
    Promise.resolve().then(modalState).then(function () { closeModal(); }).catch(function (e) {
      $("modal-error").textContent = e.message; $("modal-ok").disabled = false;
    });
  }
  function field(label, input, hint) { return h("div", null, h("label", { class: "f", text: label }), input, hint ? h("div", { class: "hint", text: hint }) : null); }
  function select(id, options, val, blank) {
    var s = h("select", { id: id });
    if (blank !== undefined) s.appendChild(h("option", { value: "", text: blank }));
    options.forEach(function (o) {
      var v = (typeof o === "object") ? o.value : o, t = (typeof o === "object") ? o.text : o;
      var op = h("option", { value: v, text: t }); if (String(v) === String(val === null || val === undefined ? "" : val)) op.selected = true; s.appendChild(op);
    });
    return s;
  }
  // A plain "are you sure" dialog (no reason is asked for: the audit trail records who, what and when).
  function confirmAction(title, text, action, label) {
    openModal(title, [h("p", { text: text })], function () { return action(); }, label || "Confirm");
  }

  // ---------------------------------------------------------------------------
  // app state
  // ---------------------------------------------------------------------------
  var S = { me: null, meta: null, view: "assessments", st: null, tab: null, job: null, poll: null };

  function setView(v) {
    S.view = v; S.st = null;
    Array.prototype.forEach.call($("mainnav").querySelectorAll("button"), function (b) { b.className = b.getAttribute("data-view") === v ? "active" : ""; });
    render();
  }

  function render() {
    var v = clear($("view"));
    if (S.view === "assessments") return S.st ? renderAssessment(v) : renderList(v);
    if (S.view === "cr") return renderCR(v);
    if (S.view === "gap") return renderGap(v);
    if (S.view === "admin") return renderAdmin(v);
  }

  // ---------------------------------------------------------------------------
  // evidence side panel
  // ---------------------------------------------------------------------------
  function evBtn(factIds, blockIds, title) {
    factIds = (factIds || []).filter(Boolean); blockIds = (blockIds || []).filter(Boolean);
    if (!factIds.length && !blockIds.length) return h("span", { class: "muted small", title: "No linked evidence", text: " (no evidence)" });
    return h("button", { class: "ev", title: "Show evidence", text: "i", onclick: function (e) { e.stopPropagation(); showEvidence(title, factIds, blockIds); } });
  }
  function openPanel(title) { $("evidence-title").textContent = title || "Evidence"; $("evidence-panel").className = "side-panel open"; return clear($("evidence-body")); }
  function closePanel() { $("evidence-panel").className = "side-panel"; }
  function ocrBadge() { return h("span", { class: "badge warn", title: "Text read from an image by the vision model - check it against the image", text: "read by OCR" }); }
  function showEvidence(title, factIds, blockIds) {
    var b = openPanel(title);
    b.appendChild(h("p", { class: "muted", text: "Loading…" }));
    api("POST", "/api/assessments/" + S.st.assessment_id + "/evidence", { fact_ids: factIds, block_ids: blockIds }).then(function (r) {
      clear(b);
      if (r.facts.length) {
        b.appendChild(h("h3", { text: "Extracted facts" }));
        r.facts.forEach(function (f) {
          b.appendChild(h("div", { class: "fact" },
            h("div", null, h("strong", { text: f.fact_id + " " }), h("span", { class: "mono", text: f.attribute || f.fact_type || "" }), " ",
              f.status ? badge(f.status) : null, f.assertion_type ? badge(f.assertion_type, "info") : null, f.from_ocr ? ocrBadge() : null),
            h("div", { text: fmt(f.value) + (f.entity ? "  (" + f.entity + ")" : "") }),
            (f.evidence || []).filter(function (e) { return e.excerpt; }).map(function (e) {
              return h("div", { class: "small muted", text: "“" + e.excerpt + "”" + (e.manual ? "  — entered by " + (e.author || "tester") : "") });
            })));
        });
      }
      b.appendChild(h("h3", { text: "Source passages (" + r.blocks.length + ")" }));
      if (!r.blocks.length) b.appendChild(h("p", { class: "muted", text: "No document passage is linked (manual entry or unresolved citation)." }));
      r.blocks.forEach(function (x) {
        b.appendChild(h("div", { class: "evblock" },
          h("div", { class: "loc" }, x.block_id + " · " + (x.filename || "") + " · " + (x.role || "") + " · " + fmt(x.locator) + "  ",
            x.kind === "ocr_text" ? ocrBadge() : null, " ",
            (x.locator || {}).asset_id ? h("a", { href: "#", text: "open image", onclick: function (e) { e.preventDefault(); download("/api/assessments/" + S.st.assessment_id + "/assets/" + x.locator.asset_id); } }) : null, " ",
            h("a", { href: "#", text: "open original", onclick: function (e) { e.preventDefault(); download("/api/assessments/" + S.st.assessment_id + "/documents/" + x.document_id + "/original"); } })),
          h("pre", { text: x.text })));
      });
    }).catch(function (e) { clear(b).appendChild(h("p", { class: "error", text: e.message })); });
  }

  // ---------------------------------------------------------------------------
  // assessment list
  // ---------------------------------------------------------------------------
  function renderList(v) {
    v.appendChild(h("h1", { text: "Assessments" }));
    var name = h("input", { type: "text", placeholder: "Assessment / application name" });
    var type = select("new-type", [{ value: "isra", text: "Information Security Risk Assessment (ISRA)" }, { value: "pt", text: "Grey Box Penetration Testing (PT)" }], "isra");
    v.appendChild(h("div", { class: "card" }, h("h2", { text: "New assessment" }),
      h("div", { class: "grid2" }, field("Type", type), field("Name", name)),
      h("div", { class: "row", style: "margin-top:10px" }, h("button", { class: "btn primary", text: "Create", onclick: function () {
        api("POST", "/api/assessments", { type: type.value, name: name.value, members: [] })
          .then(function (r) { openAssessment(r.state.assessment_id); }).catch(function (e) { toast(e.message, true); });
      } }))));
    var box = h("div", { class: "card" }, h("p", { class: "muted", text: "Loading…" }));
    v.appendChild(box);
    api("GET", "/api/assessments").then(function (list) {
      clear(box);
      if (!list.length) { box.appendChild(h("p", { class: "muted", text: "No assessments yet." })); return; }
      var t = h("table", { class: "data" }, h("tr", null, ["Name", "Type", "Status", "Owner", "Revision", "Updated"].map(function (x) { return h("th", { text: x }); })));
      list.forEach(function (a) {
        t.appendChild(h("tr", { style: "cursor:pointer", onclick: function () { openAssessment(a.assessment_id); } },
          h("td", null, h("strong", { text: a.name })), h("td", null, badge(a.type === "isra" ? "ISRA" : "PT", "info")),
          h("td", { text: a.status || "" }), h("td", { text: a.owner }), h("td", { text: a.revision }), h("td", { text: when(a.updated_at) })));
      });
      box.appendChild(t);
    }).catch(function (e) { clear(box).appendChild(h("p", { class: "error", text: e.message })); });
  }

  function openAssessment(aid, tab) {
    return api("GET", "/api/assessments/" + aid).then(function (r) {
      S.st = r.state; S.job = r.job; if (tab) S.tab = tab; else if (!S.tab || S.tabType !== r.state.type) S.tab = "documents";
      S.tabType = r.state.type;
      render(); if (S.job) pollJob(S.job.job_id);
    }).catch(function (e) { toast(e.message, true); });
  }
  function refresh() { return openAssessment(S.st.assessment_id, S.tab); }
  function applyState(r) { if (r && r.state) { S.st = r.state; render(); } return r; }
  function A(path) { return "/api/assessments/" + S.st.assessment_id + path; }
  function post(path, body, msg) {
    return api("POST", A(path), body).then(function (r) { applyState(r); if (msg) toast(msg); return r; });
  }

  // ---------------------------------------------------------------------------
  // assessment view
  // ---------------------------------------------------------------------------
  var ISRA_TABS = [["documents", "Documents"], ["pipeline", "Processing"], ["application", "Application & Valuation"],
    ["answers", "Questions"], ["controls", "Controls"], ["findings", "Findings"], ["residual", "Residual risks"],
    ["details", "Report details"], ["export", "Export"], ["audit", "Audit trail"]];
  var PT_TABS = [["documents", "Documents"], ["pipeline", "Processing"], ["candidates", "Finding candidates"],
    ["scope", "Scope & tools"], ["ptfindings", "Confirmed findings"], ["images", "Screenshots"],
    ["details", "Report details"], ["export", "Export"], ["audit", "Audit trail"]];

  function renderAssessment(v) {
    var st = S.st;
    var head = h("div", { class: "row" },
      h("button", { class: "btn small", text: "← All assessments", onclick: function () { S.st = null; render(); } }),
      h("h1", { style: "margin:0 0 0 8px", text: st.name }), badge(st.type === "isra" ? "ISRA" : "Grey Box PT", "info"),
      h("span", { class: "muted small", text: "rev " + st.revision + " · created by " + st.access.owner }),
      h("span", { class: "spacer" }),
      S.me.open_access ? null : h("button", { class: "btn small", text: "Access", onclick: editAccess }),
      h("button", { class: "btn small", text: "Reload", onclick: refresh }));
    v.appendChild(head);
    if (S.job && S.job.status === "running") {
      v.appendChild(h("div", { class: "jobbar" }, h("div", { class: "spinner" }),
        h("span", { text: "Running: " + stageName(S.job.stage) + " " + (S.job.progress || "") + " — edits are locked until it finishes." })));
    }
    Object.keys(st.stale || {}).forEach(function (k) { if (st.stale[k]) v.appendChild(h("div", { class: "stale", text: "⚠ " + st.stale[k] })); });
    var tabs = h("div", { class: "tabs" });
    var list = st.type === "isra" ? ISRA_TABS : PT_TABS;
    S.skipped = S.skipped || {};
    var skipKey = function (t) { return st.assessment_id + ":" + t; };
    list.forEach(function (t) {
      var cnt = tabCount(t[0]);
      var cls = S.tab === t[0] ? "active" : (S.skipped[skipKey(t[0])] ? "skipped" : "");
      tabs.appendChild(h("button", { class: cls, title: cls === "skipped" ? "Skipped" : "", onclick: function () { goTab(t[0]); } }, t[1], cnt !== null ? h("span", { class: "count", text: cnt }) : null));
    });
    v.appendChild(tabs);
    var c = h("div"); v.appendChild(c);
    var fn = { documents: tabDocuments, pipeline: tabPipeline, application: tabApplication, answers: tabAnswers, controls: tabControls,
      findings: tabFindings, residual: tabResidual, details: tabDetails, export: tabExport, audit: tabAudit,
      candidates: tabCandidates, scope: tabScope, ptfindings: tabPtFindings, images: tabImages }[S.tab];
    (fn || tabDocuments)(c, st);
    // every section can be skipped (it only moves on; the Export tab still lists anything that is missing)
    var idx = 0;
    list.forEach(function (t, i) { if (t[0] === S.tab) idx = i; });
    v.appendChild(h("div", { class: "skipbar" },
      idx > 0 ? h("button", { class: "btn", text: "← Back", onclick: function () { goTab(list[idx - 1][0]); } }) : null,
      h("span", { class: "spacer" }),
      idx < list.length - 1 ? [
        h("button", { class: "btn", text: "Skip this section", onclick: function () { S.skipped[skipKey(S.tab)] = true; goTab(list[idx + 1][0]); } }),
        h("button", { class: "btn primary", text: "Next →", onclick: function () { delete S.skipped[skipKey(S.tab)]; goTab(list[idx + 1][0]); } })] : null));
  }
  function goTab(t) { S.tab = t; render(); window.scrollTo(0, 0); }
  function tabCount(t) {
    var st = S.st;
    if (t === "documents") return (st.documents || []).filter(function (d) { return !d.removed; }).length;
    if (t === "findings") return (st.findings || []).filter(function (f) { return f.review_status !== "rejected"; }).length;
    if (t === "candidates") return ((st.pt || {}).candidates || []).filter(function (c) { return c.decision === "pending"; }).length;
    if (t === "ptfindings") return ((st.pt || {}).findings || []).filter(function (f) { return !f.removed; }).length;
    return null;
  }
  function editAccess() {
    var m = h("input", { type: "text", value: (S.st.access.members || []).join(", ") });
    openModal("Assessment access", [h("p", { class: "muted", text: "Owner: " + S.st.access.owner + ". Only the owner can change members." }), field("Members (Dataiku logins)", m)], function () {
      return post("/access", { members: m.value.split(",").map(function (x) { return x.trim(); }).filter(Boolean) }, "Access updated");
    });
  }

  // ---------------------------------------------------------------------------
  // documents
  // ---------------------------------------------------------------------------
  function roleLabel(r) { return r.replace(/_/g, " "); }
  function tabDocuments(c, st) {
    var roles = st.type === "isra" ? S.meta.isra.doc_roles : S.meta.pt.doc_roles;
    var help = st.type === "isra"
      ? "Upload all evidence: business and technical questionnaires, BRD, kick-off minutes, diagrams, VA/PT reports, historical findings. Several files can be uploaded at once; assign each a role."
      : "Upload the tester's results and notes (the ONLY sources of findings), plus scope documents, previous reports and screenshots. Questionnaires are context only and never create findings.";
    var picked = [];
    var list = h("div");
    var input = h("input", { type: "file", multiple: true, style: "display:none", onchange: function () { addPicked(input.files); input.value = ""; } });
    var drop = h("div", { class: "drop" }, h("div", { text: "Drop files here or " }, h("a", { href: "#", text: "browse", onclick: function (e) { e.preventDefault(); input.click(); } })),
      h("div", { class: "hint", text: "xlsx, xlsm, csv, pdf, docx, png, jpg · max " + S.meta.max_upload_mb + " MB each" +
        (S.meta.ocr_enabled ? " · images and scanned pages are read by OCR in the Processing step" : " · images are stored, not read (OCR is off)") }), input);
    drop.addEventListener("dragover", function (e) { e.preventDefault(); drop.className = "drop over"; });
    drop.addEventListener("dragleave", function () { drop.className = "drop"; });
    drop.addEventListener("drop", function (e) { e.preventDefault(); drop.className = "drop"; addPicked(e.dataTransfer.files); });
    function guess(name) {
      var n = name.toLowerCase();
      if (st.type === "isra") {
        if (/business/.test(n) && /quest|isra|risk/.test(n)) return "business_questionnaire";
        if (/tech/.test(n) && /quest|isra|risk/.test(n)) return "technical_questionnaire";
        if (/brd|requirement/.test(n)) return "brd";
        if (/mom|minute/.test(n)) return "meeting_minutes";
        if (/network/.test(n)) return "network_diagram";
        if (/diagram|architecture/.test(n)) return "application_diagram";
        if (/\bva\b|vulnerab|scan/.test(n)) return "va_report";
        if (/pentest|penetration|\bpt\b/.test(n)) return "pt_report";
      } else {
        if (/result|finding/.test(n)) return "testing_results";
        if (/note/.test(n)) return "tester_notes";
        if (/scope/.test(n)) return "scope";
        if (/previous|old|20\d\d/.test(n) && /report/.test(n)) return "previous_report";
        if (/\.(png|jpe?g|gif|bmp)$/.test(n)) return "screenshot";
      }
      return "other";
    }
    function addPicked(files) { Array.prototype.forEach.call(files, function (f) { picked.push({ file: f, role: guess(f.name) }); }); drawPicked(); }
    function drawPicked() {
      clear(list);
      if (!picked.length) return;
      var t = h("table", { class: "data" }, h("tr", null, h("th", { text: "File" }), h("th", { text: "Size" }), h("th", { text: "Role" }), h("th")));
      picked.forEach(function (p, i) {
        var s = select("r" + i, roles.map(function (r) { return { value: r, text: roleLabel(r) }; }), p.role);
        s.onchange = function () { p.role = s.value; };
        t.appendChild(h("tr", null, h("td", { text: p.file.name }), h("td", { text: Math.round(p.file.size / 1024) + " KB" }), h("td", null, s),
          h("td", null, h("button", { class: "btn small", text: "Remove", onclick: function () { picked.splice(i, 1); drawPicked(); } }))));
      });
      list.appendChild(t);
      list.appendChild(h("div", { class: "row", style: "margin-top:8px" }, h("button", { class: "btn primary", text: "Upload " + picked.length + " file(s)", onclick: function (e) {
        var fd = new FormData(); picked.forEach(function (p) { fd.append("files", p.file, p.file.name); fd.append("roles", p.role); });
        e.target.disabled = true; e.target.textContent = "Uploading & parsing…";
        api("POST", A("/documents"), fd).then(function (r) {
          var bad = r.results.filter(function (x) { return !x.ok; });
          toast(bad.length ? bad.map(function (x) { return x.filename + ": " + x.error; }).join(" | ") : "Uploaded", !!bad.length);
          picked = []; applyState(r);
        }).catch(function (err) { toast(err.message, true); e.target.disabled = false; });
      } })));
    }
    c.appendChild(h("div", { class: "card" }, h("h2", { text: "Upload documents" }), h("p", { class: "muted", text: help }), drop, list));

    var docs = (st.documents || []).filter(function (d) { return !d.removed; });
    var t = h("table", { class: "data" }, h("tr", null, ["ID", "File", "Role", "Parse status", "Blocks", "Images", "Issues", "Uploaded", ""].map(function (x) { return h("th", { text: x }); })));
    docs.forEach(function (d) {
      var s = select("role-" + d.document_id, roles.map(function (r) { return { value: r, text: roleLabel(r) }; }), d.role);
      s.onchange = function () { post("/documents/" + d.document_id + "/role", { role: s.value }, "Role updated - re-run extraction").catch(function (e) { toast(e.message, true); }); };
      var stCls = { readable: "ok", partially_readable: "warn", image_review_pending: "warn", no_text_found: "warn", unreadable: "bad" }[d.parse_status] || "";
      var o = d.ocr || {}, ocrNote = [];
      if (o.pages_read) ocrNote.push(o.pages_read + " page(s)");
      if (o.images_read) ocrNote.push(o.images_read + " image(s)");
      t.appendChild(h("tr", null, h("td", { class: "mono", text: d.document_id }), h("td", null, h("a", { href: "#", text: d.filename, onclick: function (e) { e.preventDefault(); download(A("/documents/" + d.document_id + "/original")); } })),
        h("td", null, s), h("td", null, badge(d.parse_status === "image_review_pending" ? "image not read yet" : d.parse_status.replace(/_/g, " "), stCls),
          ocrNote.length ? h("div", { class: "small muted", text: "OCR read " + ocrNote.join(", ") }) : null,
          o.failed ? h("div", { class: "small error", text: o.failed + " could not be read" }) : null), h("td", { text: d.block_count }), h("td", { text: (d.asset_ids || []).length }),
        h("td", { class: "small", text: (d.issues || []).slice(0, 3).join(" | ") + ((d.issues || []).length > 3 ? " …" : "") }),
        h("td", { class: "small", text: when(d.uploaded_at) + " · " + d.uploaded_by }),
        h("td", null, h("button", { class: "btn small", text: "Content", onclick: function () { showBlocks(d); } }), " ",
          h("button", { class: "btn small danger", text: "Remove", onclick: function () {
            confirmAction("Remove " + d.filename, "The document and its passages are removed from the evidence set; facts must be re-extracted.", function (r) { return post("/documents/" + d.document_id + "/remove", {}, "Removed"); }, "Remove");
          } }))));
    });
    c.appendChild(h("div", { class: "card" }, h("h2", { text: "Evidence set (" + docs.length + ")" }), docs.length ? t : h("p", { class: "muted", text: "No documents uploaded yet." })));
  }
  function showBlocks(d) {
    var b = openPanel(d.filename);
    api("GET", A("/documents/" + d.document_id + "/blocks")).then(function (blocks) {
      clear(b).appendChild(h("p", { class: "muted", text: blocks.length + " extracted passages (what the model can read)." }));
      blocks.slice(0, 400).forEach(function (x) { b.appendChild(h("div", { class: "evblock" }, h("div", { class: "loc" }, x.block_id + " · " + x.kind + " · " + fmt(x.locator) + " ", x.kind === "ocr_text" ? ocrBadge() : null), h("pre", { text: x.text }))); });
      if (blocks.length > 400) b.appendChild(h("p", { class: "muted", text: "… " + (blocks.length - 400) + " more" }));
    }).catch(function (e) { clear(b).appendChild(h("p", { class: "error", text: e.message })); });
  }

  // ---------------------------------------------------------------------------
  // processing
  // ---------------------------------------------------------------------------
  var ISRA_STAGES = [
    ["full", "Run all", "OCR → extraction → question answering → rules → risk assessment."],
    ["ocr", "1 · Read images (OCR)", "The vision model transcribes uploaded images, scanned PDF pages and images inside documents."],
    ["extract", "2 · Extract facts", "LLM 1 reads every uploaded document and records atomic, cited facts."],
    ["answer", "3 · Answer questions", "LLM 2 answers every template question from facts only (unknown when unsupported)."],
    ["rules", "4 · Rules & valuation", "Deterministic Appendix 2 valuation, criticality and control applicability/validation."],
    ["assess", "5 · Risk assessment", "LLM 3 drafts findings for Non-Compliant / routed controls with Impact & Likelihood."],
    ["reassess", "Reassess stale", "Re-run LLM 3 only for stale findings and uncovered Non-Compliant controls."]];
  var PT_STAGES = [
    ["ocr", "Read images (OCR)", "Transcribes screenshots, scanned PDF pages and images inside documents (step 1 also does this)."],
    ["prepare", "1 · Extract & build candidates", "Reads images (OCR), then tester results/notes, and lists finding CANDIDATES for confirmation (never from questionnaires)."],
    ["candidates", "Rebuild candidates", "Regroup extracted testing facts into candidates (confirmed decisions are kept)."],
    ["scope", "2 · Scope & tools", "Fills the nine scope fields and lists tools actually stated in the evidence."],
    ["draft_all", "3 · Draft confirmed findings", "Drafts description, impact, OWASP and recommendation for each confirmed finding; tester ratings preserved."]];
  var STAGE_LABEL = { full: "Run all steps", ocr: "Read images (OCR)", extract: "Extract facts", answer: "Answer questions", rules: "Rules & valuation", assess: "Risk assessment",
    reassess: "Reassess stale findings", prepare: "Extract & build candidates", candidates: "Rebuild candidates", scope: "Scope & tools", draft_all: "Draft findings", draft: "Draft findings" };
  function stageName(x) { return STAGE_LABEL[x] || x; }
  var STAGE_KEY = { prepare: "extract", draft_all: "draft", full: "assess" };
  function stageSummary(key, rec, st) {
    var m = rec.meta || {};
    if (key === "ocr") {
      var parts = [];
      if (m.pages_read) parts.push(m.pages_read + " scanned page(s)");
      if (m.images_read) parts.push(m.images_read + " image(s)");
      var line = parts.length ? "Read " + parts.join(" and ") : "Nothing new to read";
      if (m.no_text) line += " · " + m.no_text + " without text";
      if (m.failed) line += " · " + m.failed + " could not be read";
      if (m.pending) line += " · " + m.pending + " still waiting";
      return line;
    }
    if (key === "extract") return (m.facts !== undefined ? m.facts + " facts read from the documents" : "") + (m.conflicts ? " · " + m.conflicts + " conflict(s) to resolve" : "");
    if (key === "answer") {
      var an = st.answers || {}, ids = Object.keys(an), n = ids.length;
      var unk = ids.filter(function (q) { return an[q].status === "unknown"; }).length, cf = ids.filter(function (q) { return an[q].status === "conflict"; }).length;
      return n + " questions · " + (n - unk - cf) + " answered, " + unk + " unknown" + (cf ? ", " + cf + " conflicting" : "");
    }
    if (key === "rules") return m.criticality ? "Criticality: " + m.criticality : "";
    if (key === "assess") return (m.decisions !== undefined ? m.decisions + " controls assessed" : "") + (m.new_candidates !== undefined ? " · " + m.new_candidates + " findings drafted" : "");
    if (key === "candidates") return m.candidates !== undefined ? m.candidates + " finding candidates" : "";
    if (key === "scope") return "Scope and tools filled in";
    if (key === "draft") return m.findings !== undefined ? m.findings + " findings drafted" : "";
    return "";
  }
  function tabPipeline(c, st) {
    var isra = st.type === "isra";
    var running = S.job && S.job.status === "running";
    var stages = (isra ? ISRA_STAGES : PT_STAGES).filter(function (s) { return s[0] !== "full"; });
    var head = h("div", { class: "card" });
    if (isra) {
      var fullRec = (st.stages || {}).assess;
      head.appendChild(h("div", { class: "row" }, h("button", { class: "btn primary big", text: "Run all steps", disabled: running, onclick: function () { startJob("full"); } }),
        h("span", { class: "muted", text: "Reads the images (OCR) and the documents, answers the questions, applies the rules and drafts the findings. It takes a few minutes." })));
    } else {
      head.appendChild(h("p", { class: "muted", text: "Run the steps in order. Between step 1 and step 3, confirm the finding candidates on the “Finding candidates” tab - the report only contains what the tester confirms." }));
    }
    var t = h("table", { class: "data steps" });
    stages.forEach(function (s) {
      var key = STAGE_KEY[s[0]] || s[0];
      var rec = (st.stages || {})[key];
      var status = rec ? badge(rec.status === "done" ? "done" : rec.status, rec.status === "done" ? "ok" : rec.status === "failed" ? "bad" : "warn") : badge("not run", "");
      var summary = rec && rec.status === "done" ? stageSummary(key, rec, st) : "";
      var tech = rec && rec.meta ? h("details", { class: "tech" }, h("summary", { text: "technical details" }), h("pre", { class: "mono small", text: JSON.stringify(rec.meta, null, 1) })) : null;
      t.appendChild(h("tr", null,
        h("td", null, h("strong", { text: s[1] }), h("div", { class: "small muted", text: s[2] })),
        h("td", null, status, rec ? h("div", { class: "small muted", text: when(rec.at) }) : null),
        h("td", null, summary ? h("div", { text: summary }) : null, rec && rec.error ? h("div", { class: "error small", text: rec.error }) : null, tech),
        h("td", null, h("button", { class: "btn small", text: rec ? "Re-run" : "Run", disabled: running, onclick: function () { startJob(s[0]); } }))));
    });
    head.appendChild(t);
    c.appendChild(head);
    if (S.lastJobError) c.appendChild(h("div", { class: "card" }, h("h3", { text: "Last job failed" }), h("pre", { class: "mono small error", text: S.lastJobError })));
    var facts = st.facts || [];
    c.appendChild(h("div", { class: "card" },
      conflictNotice(st),
      h("details", null, h("summary", { class: "sum-h", text: "Extracted facts (" + facts.length + ") - what the model read from the documents" }),
        factTable(facts.slice(0, 300)), facts.length > 300 ? h("p", { class: "muted", text: "Showing the first 300." }) : null)));
  }
  // Fact-level disagreements are input to the answers, not tasks: only a question left in "conflict" needs the analyst.
  function conflictNotice(st) {
    var open = Object.keys(st.answers || {}).filter(function (q) { return st.answers[q].status === "conflict" && !st.answers[q].overridden; });
    var groups = (st.conflicts || []).length;
    if (open.length) return h("div", { class: "stale", text: open.length + " question(s) have conflicting evidence and need your decision on the Questions tab: " + open.join(", ") + "." });
    if (groups) return h("p", { class: "muted small", text: "The documents disagree on " + groups + " point(s) (marked \"differs\" in the facts below). The answers already took them into account; nothing needs resolving unless a question shows \"conflict\"." });
    return null;
  }
  function factTable(facts) {
    var t = h("table", { class: "data" }, h("tr", null, ["Fact", "Attribute", "Value", "Assertion", "Status", ""].map(function (x) { return h("th", { text: x }); })));
    facts.forEach(function (f) {
      t.appendChild(h("tr", null, h("td", { class: "mono", text: f.fact_id }), h("td", { class: "mono small", text: f.attribute || f.fact_type || "" }),
        h("td", { text: fmt(f.value) }), h("td", { class: "small", text: f.assertion_type || "" }), h("td", { class: "small" }, f.status || "", f.conflict_id ? h("div", null, badge("differs " + f.conflict_id, "warn")) : null, f.from_ocr ? h("div", null, ocrBadge()) : null),
        h("td", null, evBtn([f.fact_id], [], f.fact_id))));
    });
    return t;
  }
  function startJob(stage, params) {
    api("POST", A("/jobs"), { stage: stage, params: params || {} }).then(function (j) { S.job = j; S.lastJobError = null; render(); pollJob(j.job_id); })
      .catch(function (e) { toast(e.message, true); });
  }
  function pollJob(jid) {
    clearTimeout(S.poll);
    S.poll = setTimeout(function () {
      api("GET", "/api/jobs/" + jid).then(function (j) {
        S.job = j;
        if (j.status === "running") { var jb = document.querySelector(".jobbar span"); if (jb) jb.textContent = "Running: " + stageName(j.stage) + " " + (j.progress || "") + " — edits are locked until it finishes."; pollJob(jid); return; }
        if (j.status === "failed") { S.lastJobError = j.error; toast("Processing failed: " + j.error, true); } else toast(stageName(j.stage) + " finished");
        S.job = null; if (S.st) refresh();
      }).catch(function () { pollJob(jid); });
    }, 2000);
  }

  // ---------------------------------------------------------------------------
  // ISRA: application & valuation
  // ---------------------------------------------------------------------------
  function ans(qid) { return (S.st.answers || {})[qid]; }
  function ansStatus(a) {
    if (!a) return badge("not answered", "warn");
    if (a.overridden) return badge("analyst", "info");
    return badge(a.status, a.status === "answered" ? "ok" : a.status === "conflict" ? "bad" : "warn");
  }
  function tabApplication(c, st) {
    var v = st.valuation || {};
    var crit = v.criticality;
    var vc = h("div", { class: "card" }, h("div", { class: "card-head" }, h("span", { class: "t", text: "Application criticality" }),
      crit ? h("span", { class: "badge crit " + (crit === "Crown Jewel" ? "bad" : "info"), text: crit }) : badge("pending", "warn"),
      v.criticality_status ? badge(v.criticality_status, v.criticality_status === "final" ? "ok" : "warn") : null,
      v.asset_value !== undefined ? h("span", { class: "muted", text: "Asset value " + (v.asset_range && v.asset_range[0] !== v.asset_range[1] ? v.asset_range.join("–") : v.asset_value) + " · numeric class " + (v.numeric_class || "pending") }) : null),
      h("p", { text: v.explanation || "Run “Rules & valuation” to compute the Appendix 2 valuation." }));
    if (v.params) {
      var t = h("table", { class: "data" }, h("tr", null, ["Parameter", "Value", "Rating", "Basis", "Source", ""].map(function (x) { return h("th", { text: x }); })));
      v.params.forEach(function (p) {
        var a = ans(p.source_question);
        t.appendChild(h("tr", null, h("td", { text: p.label }), h("td", { text: fmt(p.value) }),
          h("td", null, p.status === "known" ? String(p.rating) : badge("range " + (p.range || []).join("–"), "warn")),
          h("td", null, badge(p.basis === "D" ? "documented" : "provisional", p.basis === "D" ? "ok" : "warn")),
          h("td", { class: "mono small", text: p.source_question || "" }), h("td", null, a ? evBtn(a.fact_ids, a.evidence_block_ids, p.label) : null, p.note ? h("div", { class: "small muted", text: p.note }) : null)));
      });
      vc.appendChild(t);
      vc.appendChild(h("h3", { text: "Crown Jewel overrides" }));
      (v.overrides || []).forEach(function (o) {
        vc.appendChild(h("div", null, badge(o.triggered === true ? "triggered" : o.triggered === false ? "no" : "unknown", o.triggered === true ? "bad" : o.triggered === false ? "ok" : "warn"), " " + o.label + " ", h("span", { class: "muted small", text: o.rule })));
      });
    }
    c.appendChild(vc);
    var ap = h("table", { class: "data" }, h("tr", null, ["#", "Application information", "Answer", "Status", ""].map(function (x) { return h("th", { text: x }); })));
    S.meta.isra.app_fields.forEach(function (f) { ap.appendChild(answerRow(f.id, f.row || "", f.label)); });
    c.appendChild(h("div", { class: "card" }, h("h2", { text: "Section 2.2 Application information" }), ap));
  }
  function answerRow(qid, num, label) {
    var a = ans(qid);
    return h("tr", null, h("td", { class: "small", text: num }), h("td", null, h("div", { text: label }), h("div", { class: "mono small muted", text: qid })),
      h("td", null, h("div", null, a && a.value !== undefined ? renderValue(a.value) : "—"),
        a && a.explanation ? h("div", { class: "small muted", text: a.explanation }) : null,
        a && a.status === "conflict" && a.alternatives ? h("div", { class: "small error", text: "Conflicting: " + a.alternatives.map(function (x) { return fmt(x.answer); }).join(" vs ") }) : null),
      h("td", null, ansStatus(a)),
      h("td", { style: "white-space:nowrap" }, a ? evBtn(a.fact_ids, a.evidence_block_ids, label) : null, " ",
        h("button", { class: "btn small", text: "Edit", onclick: function () { editAnswer(qid, label); } }),
        a && a.overridden ? h("button", { class: "btn small", text: "Revert", onclick: function () { post("/isra/answers/" + qid + "/revert", {}, "Reverted").catch(function (e) { toast(e.message, true); }); } }) : null));
  }
  function editAnswer(qid, label) {
    var a = ans(qid) || {};
    var complex = a.value !== null && typeof a.value === "object";
    var input = complex ? h("textarea", { class: "json", value: JSON.stringify(a.value, null, 2) }) : h("input", { type: "text", value: a.value === null || a.value === undefined ? "" : a.value });
    var status = select("m-status", ["answered", "unknown"], a.status === "unknown" ? "unknown" : "answered");
    var evn = h("textarea", { placeholder: "Which document / meeting / person supports this value?" });
    openModal("Edit " + qid, [h("p", { text: label }), field(complex ? "Value (JSON)" : "Value", input, complex ? "Structured answer - keep the JSON shape." : null),
      field("Status", status), field("Evidence note", evn)], function () {
      var val = input.value;
      if (complex) { try { val = JSON.parse(val); } catch (e) { throw new Error("Invalid JSON: " + e.message); } }
      if (status.value === "unknown") val = null;
      return post("/isra/answers/" + qid, { value: val, status: status.value, evidence_note: evn.value }, "Saved - rules recomputed");
    });
  }

  // ---------------------------------------------------------------------------
  // ISRA: questions (all answers incl. structured)
  // ---------------------------------------------------------------------------
  function tabAnswers(c, st) {
    var conflicts = Object.keys(st.answers || {}).filter(function (q) { return st.answers[q].status === "conflict" && !st.answers[q].overridden; });
    if (conflicts.length) c.appendChild(h("div", { class: "stale", text: "Unresolved conflicts: " + conflicts.join(", ") + " - edit the answer to record the correct value." }));
    var t = h("table", { class: "data" }, h("tr", null, ["Section", "Question", "Answer", "Status", ""].map(function (x) { return h("th", { text: x }); })));
    S.meta.isra.structured.forEach(function (f) { t.appendChild(answerRow(f.id, f.section, f.label + " — " + f.q)); });
    c.appendChild(h("div", { class: "card" }, h("h2", { text: "Narrative & structured sections" }), t));
    var t2 = h("table", { class: "data" }, h("tr", null, ["Section", "Question", "Answer", "Status", ""].map(function (x) { return h("th", { text: x }); })));
    S.meta.isra.controls.forEach(function (q) { t2.appendChild(answerRow(q.id, q.section, q.q)); });
    c.appendChild(h("div", { class: "card" }, h("h2", { text: "Control questions (sections 2.9 – 2.14)" }), t2));
  }

  // ---------------------------------------------------------------------------
  // ISRA: controls
  // ---------------------------------------------------------------------------
  function tabControls(c, st) {
    var ctrls = st.controls || {};
    if (!Object.keys(ctrls).length) { c.appendChild(h("div", { class: "card muted", text: "Run “Rules & valuation” first." })); return; }
    var sections = {};
    S.meta.isra.controls.forEach(function (q) { (sections[q.section] = sections[q.section] || []).push(q); });
    Object.keys(sections).forEach(function (sec) {
      var t = h("table", { class: "data" }, h("tr", null, ["ID", "Question", "Answer", "Applicability", "CISD validation", ""].map(function (x) { return h("th", { text: x }); })));
      sections[sec].forEach(function (q) {
        var r = ctrls[q.id] || {}; var a = ans(q.id);
        var vcls = { "Compliant": "ok", "Non-Compliant": "bad", "NA": "", "pending": "warn" }[r.validation] || "warn";
        t.appendChild(h("tr", null, h("td", { class: "mono", text: q.id }), h("td", { class: "small", text: q.q }),
          h("td", null, h("div", { text: a ? fmt(a.value) : "—" }), a ? evBtn(a.fact_ids, a.evidence_block_ids, q.id) : null),
          h("td", null, badge(r.applicability || "?", r.applicability === "applicable" ? "info" : r.applicability === "pending" ? "warn" : ""), h("div", { class: "small muted", text: r.applicability_reason || "" })),
          h("td", null, badge(r.validation || "?", vcls), " ", r.source && r.source !== "rule" ? badge(r.source.replace(/_/g, " "), r.source === "llm3_proposal" ? "warn" : "info") : null,
            r.route ? badge("needs " + r.route, "warn") : null, h("div", { class: "small muted", text: r.validation_reason || "" })),
          h("td", { style: "white-space:nowrap" }, h("button", { class: "btn small", text: "Decide", onclick: function () { decideControl(q, r); } }))));
      });
      c.appendChild(h("div", { class: "card" }, h("h2", { text: sec + " " + (sectionTitle(sec)) }), t));
    });
  }
  function sectionTitle(sec) { return ((S.meta.isra.control_sections || {})[sec] || {}).title || ""; }
  function decideControl(q, r) {
    var sel = select("m-val", ["Compliant", "Non-Compliant", "NA"], r.source === "llm3_proposal" || r.source === "analyst" ? r.validation : "", "— clear analyst decision (use rules) —");
    openModal("CISD validation " + q.id, [h("p", { text: q.q }), h("p", { class: "small muted", text: "Rule result: " + (r.validation || "") + " — " + (r.validation_reason || "") }), field("Validation", sel)], function () {
      return post("/isra/controls/" + q.id, { validation: sel.value || null }, "Control decision recorded");
    });
  }

  // ---------------------------------------------------------------------------
  // ISRA: findings
  // ---------------------------------------------------------------------------
  function tabFindings(c, st) {
    var crit = (st.valuation || {}).criticality;
    c.appendChild(h("div", { class: "row" },
      h("span", null, "Application criticality: ", crit ? h("strong", { text: crit }) : badge("pending", "warn")),
      h("span", { class: "spacer" }),
      h("button", { class: "btn", text: "Reassess stale / uncovered", onclick: function () { startJob("reassess"); } }),
      h("button", { class: "btn primary", text: "+ Analyst finding", onclick: function () { editFinding(null); } })));
    if ((st.uncovered_controls || []).length) c.appendChild(h("div", { class: "stale", text: "Non-Compliant controls without a finding: " + st.uncovered_controls.join(", ") }));
    var fs = st.findings || [];
    if (!fs.length) c.appendChild(h("div", { class: "card muted", text: "No findings yet. Run the risk assessment stage." }));
    var order = { "Very High": 0, "High": 1, "Medium": 2, "Low": 3, "Very Low": 4 };
    fs.slice().sort(function (a, b) { return (order[a.severity] === undefined ? 9 : order[a.severity]) - (order[b.severity] === undefined ? 9 : order[b.severity]); }).forEach(function (f) {
      var rs = { approved: "ok", rejected: "", pending_review: "warn" }[f.review_status];
      var card = h("div", { class: "card finding" },
        h("div", { class: "card-head" }, h("span", { class: "mono", text: f.finding_id }), h("span", { class: "t", text: f.title || "(untitled)" }),
          sevBadge(f.severity), badge(f.review_status.replace(/_/g, " "), rs), badge(f.origin.replace(/_/g, " "), f.origin === "stub_pending_drafting" ? "warn" : "info"),
          f.stale ? badge("stale", "bad") : null, h("span", { class: "spacer" }), evBtn(f.fact_ids, [], f.title)),
        f.stale ? h("div", { class: "flag", text: "⚠ " + (f.stale_reason || "") }) : null,
        h("div", { class: "body" },
          h("div", { class: "k", text: "Related controls" }), h("div", { class: "mono", text: (f.related_questions || []).join(", ") }),
          h("div", { class: "k", text: "Risk area" }), h("div", { text: f.risk_area || ("pending" + (f.risk_area_proposed ? " (proposed: " + f.risk_area_proposed + ")" : "")) }),
          h("div", { class: "k", text: "Impact" }), h("div", null, f.impact ? (f.impact_label + " (" + f.impact + ")") : "pending", f.impact_reason ? h("div", { class: "small muted", text: f.impact_reason }) : null),
          h("div", { class: "k", text: "Likelihood" }), h("div", null, f.likelihood ? (f.likelihood_label + " (" + f.likelihood + ")") : "pending", f.likelihood_reason ? h("div", { class: "small muted", text: f.likelihood_reason }) : null),
          h("div", { class: "k", text: "Description" }), h("div", { text: f.description || "—" }),
          h("div", { class: "k", text: "Impact statement" }), h("div", { text: f.impact_statement || "—" }),
          h("div", { class: "k", text: "Recommendation" }), h("div", { text: f.recommendation || "—" }),
          h("div", { class: "k", text: "New / Existing" }), h("div", null, f.new_existing ? (f.new_existing + (f.existing_ref ? " (" + f.existing_ref + ")" : "")) : "pending",
            f.new_existing_proposal ? h("div", { class: "small flag", text: "Proposal: " + f.new_existing_proposal.value + " " + (f.new_existing_proposal.ref || "") + " (similarity " + f.new_existing_proposal.similarity + ") - confirm" }) : null)),
        h("div", { class: "row", style: "margin-top:8px" },
          h("button", { class: "btn small", text: "Edit", onclick: function () { editFinding(f); } }),
          f.review_status !== "approved" ? h("button", { class: "btn small primary", text: "Approve", onclick: function () { reviewFinding(f, "approved"); } }) : null,
          f.review_status !== "rejected" ? h("button", { class: "btn small danger", text: "Reject", onclick: function () { reviewFinding(f, "rejected"); } }) : null,
          f.review_status !== "pending_review" ? h("button", { class: "btn small", text: "Back to review", onclick: function () { reviewFinding(f, "pending_review"); } }) : null));
      c.appendChild(card);
    });
  }
  function reviewFinding(f, decision) {
    if (decision !== "rejected") return post("/isra/findings/" + f.finding_id + "/review", { decision: decision }, decision === "approved" ? "Approved" : "Returned to review").catch(function (e) { toast(e.message, true); });
    confirmAction({ approved: "Approve", rejected: "Reject", pending_review: "Return to review" }[decision] + " " + f.finding_id, f.title,
      function (r) { return post("/isra/findings/" + f.finding_id + "/review", { decision: decision }, "Review recorded"); });
  }
  function editFinding(f) {
    var isNew = !f; f = f || {};
    var I = S.meta.isra;
    var title = h("input", { type: "text", value: f.title || "" });
    var area = select("m-area", I.risk_areas, f.risk_area || "", "— select —");
    var lv = function (labels) { return Object.keys(labels).sort().reverse().map(function (k) { return { value: k, text: k + " – " + labels[k] }; }); };
    var imp = select("m-imp", lv(I.impact_labels), f.impact || "", "— pending —");
    var lik = select("m-lik", lv(I.likelihood_labels), f.likelihood || "", "— pending —");
    var ir = h("textarea", { value: f.impact_reason || "" }), lr = h("textarea", { value: f.likelihood_reason || "" });
    var desc = h("textarea", { value: f.description || "" }), ist = h("textarea", { value: f.impact_statement || "" }), rec = h("textarea", { value: f.recommendation || "" });
    var rel = h("input", { type: "text", value: (f.related_questions || []).join(", "), placeholder: "e.g. AC02, CR01" });
    var ne = select("m-ne", ["New", "Existing"], f.new_existing || "", "— pending —");
    var neref = h("input", { type: "text", value: f.existing_ref || "", placeholder: "Previous risk id (for Existing)" });
    var evn = h("textarea", { placeholder: "Evidence supporting this analyst finding" });
    var content = [field("Title", title), h("div", { class: "grid2" }, field("Risk area", area), field("Related controls / items", rel)),
      h("div", { class: "grid2" }, field("Impact (Appendix 3)", imp), field("Likelihood (Appendix 3)", lik)),
      h("div", { class: "grid2" }, field("Impact rationale", ir), field("Likelihood rationale", lr)),
      h("p", { class: "hint", text: "Severity is calculated from the Appendix 3 matrix - it cannot be typed." }),
      field("Risk description", desc), field("Impact statement", ist), field("Recommendation", rec),
      h("div", { class: "grid2" }, field("New / Existing", ne), field("Existing reference", neref))];
    if (isNew) content.push(field("Evidence note (required)", evn));
        openModal(isNew ? "New analyst finding" : "Edit " + f.finding_id, content, function () {
      var data = { title: title.value, risk_area: area.value || null, impact: imp.value || null, likelihood: lik.value || null,
        impact_reason: ir.value, likelihood_reason: lr.value, description: desc.value, impact_statement: ist.value, recommendation: rec.value,
        related_questions: rel.value.split(",").map(function (x) { return x.trim(); }).filter(Boolean), new_existing: ne.value || null, existing_ref: neref.value || null };
      if (isNew) {
        data.evidence_note = evn.value;
        data.impact = data.impact ? parseInt(data.impact, 10) : null; data.likelihood = data.likelihood ? parseInt(data.likelihood, 10) : null;
        return post("/isra/findings", { data: data }, "Finding added");
      }
      var changes = {};
      Object.keys(data).forEach(function (k) { if (JSON.stringify(data[k]) !== JSON.stringify(f[k] === undefined ? null : f[k]) && !(data[k] === "" && !f[k])) changes[k] = data[k]; });
      if (!Object.keys(changes).length) throw new Error("Nothing changed.");
      return post("/isra/findings/" + f.finding_id, { changes: changes }, "Finding updated - review again");
    });
  }

  // ---------------------------------------------------------------------------
  // ISRA: residual risks
  // ---------------------------------------------------------------------------
  function tabResidual(c, st) {
    c.appendChild(h("div", { class: "row" }, h("p", { class: "muted", text: "A residual risk can only be recorded against an original finding, with an implemented mitigation and verification evidence." }),
      h("span", { class: "spacer" }), h("button", { class: "btn primary", text: "+ Residual risk", onclick: function () { editResidual(null); } })));
    var rr = st.residual_risks || [];
    if (!rr.length) c.appendChild(h("div", { class: "card muted", text: "No residual risks recorded." }));
    rr.forEach(function (r) {
      c.appendChild(h("div", { class: "card finding" }, h("div", { class: "card-head" }, h("span", { class: "mono", text: r.residual_id }), h("span", { class: "t", text: r.title }), sevBadge(r.severity),
        h("span", { class: "muted", text: "for " + r.finding_id }), h("span", { class: "spacer" }),
        h("button", { class: "btn small", text: "Edit", onclick: function () { editResidual(r); } }),
        h("button", { class: "btn small danger", text: "Delete", onclick: function () { confirmAction("Delete " + r.residual_id, r.title, function (x) { return post("/isra/residuals/" + r.residual_id + "/delete", {}, "Deleted"); }); } })),
        h("div", { class: "body" }, h("div", { class: "k", text: "Mitigation" }), h("div", { text: r.mitigation }), h("div", { class: "k", text: "Verification evidence" }), h("div", { text: r.verification_evidence }),
          h("div", { class: "k", text: "Description" }), h("div", { text: r.description || "—" }), h("div", { class: "k", text: "Comment" }), h("div", { text: r.comment || "—" }))));
    });
  }
  function editResidual(r) {
    r = r || {};
    var I = S.meta.isra;
    var fsel = select("m-f", (S.st.findings || []).filter(function (f) { return f.review_status !== "rejected"; }).map(function (f) { return { value: f.finding_id, text: f.finding_id + " – " + f.title }; }), r.finding_id || "", "— original finding —");
    var lv = function (labels) { return Object.keys(labels).sort().reverse().map(function (k) { return { value: k, text: k + " – " + labels[k] }; }); };
    var t = h("input", { type: "text", value: r.title || "" }), area = select("m-a", I.risk_areas, r.risk_area || "", "— select —");
    var imp = select("m-i", lv(I.impact_labels), r.impact || "", "— pending —"), lik = select("m-l", lv(I.likelihood_labels), r.likelihood || "", "— pending —");
    var d = h("textarea", { value: r.description || "" }), is = h("textarea", { value: r.impact_statement || "" }), rec = h("textarea", { value: r.recommendation || "" });
    var mit = h("textarea", { value: r.mitigation || "" }), ver = h("textarea", { value: r.verification_evidence || "" }), com = h("input", { type: "text", value: r.comment || "" });
    openModal(r.residual_id ? "Edit " + r.residual_id : "New residual risk", [field("Original finding", fsel), field("Residual risk title", t),
      h("div", { class: "grid2" }, field("Risk area", area), field("Comment", com)), h("div", { class: "grid2" }, field("Impact", imp), field("Likelihood", lik)),
      field("Implemented mitigation (required)", mit), field("Verification evidence (required)", ver), field("Description", d), field("Impact statement", is), field("Recommendation", rec)], function () {
      return post("/isra/residuals", { data: { residual_id: r.residual_id, finding_id: fsel.value, title: t.value, risk_area: area.value, impact: imp.value, likelihood: lik.value,
        description: d.value, impact_statement: is.value, recommendation: rec.value, mitigation: mit.value, verification_evidence: ver.value, comment: com.value } }, "Residual risk saved");
    });
  }

  // ---------------------------------------------------------------------------
  // PT: candidates
  // ---------------------------------------------------------------------------
  function tabCandidates(c, st) {
    var P = S.meta.pt;
    c.appendChild(h("div", { class: "card" }, h("p", null, h("strong", { text: "Only the tester decides what is a finding. " }),
      "Candidates come only from documents marked as testing results / tester notes, or from manual tester entry. Questionnaires and catalogue entries are never findings. Confirm or reject each candidate (a note is optional).")));
    var name = h("input", { type: "text", placeholder: "Vulnerability name as reported by the tester" });
    var obs = h("textarea", { placeholder: "What was actually observed during testing (target, conditions, measured values)" });
    var sev = select("mc-s", P.severities, "", "— not provided —"), imp = select("mc-i", P.impacts, "", "— not provided —"), lik = select("mc-l", P.likelihoods, "", "— not provided —");
    c.appendChild(h("details", { class: "card" }, h("summary", null, h("strong", { text: "+ Enter a finding manually (tester)" })),
      field("Name", name), field("Observation", obs), h("div", { class: "grid2" }, field("Severity (tester)", sev), field("Impact (tester)", imp)), field("Likelihood (tester)", lik),
      h("div", { class: "row", style: "margin-top:8px" }, h("button", { class: "btn primary", text: "Add candidate", onclick: function () {
        post("/pt/candidates", { name: name.value, observation: obs.value, ratings: { severity: sev.value, impact: imp.value, likelihood: lik.value } }, "Candidate added").catch(function (e) { toast(e.message, true); });
      } }))));
    var cands = (st.pt || {}).candidates || [];
    if (!cands.length) { c.appendChild(h("div", { class: "card muted", text: "No candidates. Upload testing results / tester notes and run “Extract & build candidates”, or enter a finding manually." })); return; }
    var t = h("table", { class: "data" }, h("tr", null, ["ID", "Name", "Source", "Kind", "Tester ratings", "Flags", "Decision", ""].map(function (x) { return h("th", { text: x }); })));
    cands.forEach(function (k) {
      var r = k.original_ratings || {};
      var rt = ["severity", "impact", "likelihood", "dread"].filter(function (x) { return r[x]; }).map(function (x) { return x + ": " + r[x].value; }).join(" · ");
      var dcls = { confirmed: "ok", rejected: "", pending: "warn" }[k.decision];
      t.appendChild(h("tr", null, h("td", { class: "mono", text: k.candidate_id }), h("td", null, h("strong", { text: k.name })),
        h("td", { class: "small", text: k.source }), h("td", null, badge(k.kind === "raw_alert" ? "raw tool alert" : "tester reported", k.kind === "raw_alert" ? "warn" : "info")),
        h("td", { class: "small", text: rt || "—" }),
        h("td", { class: "small" }, k.from_ocr ? h("div", { class: "flag", text: "Read from an image (OCR) - check the text against the screenshot" }) : null,
          (k.possible_duplicates || []).length ? h("div", { class: "flag", text: "Possible duplicate of " + k.possible_duplicates.join(", ") }) : null,
          (k.stated_verification || []).length ? h("div", { text: "stated: " + k.stated_verification.join(", ") }) : null),
        h("td", null, badge(k.decision, dcls), k.decision_note ? h("div", { class: "small muted", text: k.decision_note }) : null),
        h("td", { style: "white-space:nowrap" }, evBtn(k.fact_ids, [], k.name), " ",
          k.decision === "pending" ? h("button", { class: "btn small primary", text: "Confirm", onclick: function () { confirmCandidate(k); } }) : null,
          k.decision === "pending" ? h("button", { class: "btn small danger", text: "Reject", onclick: function () {
            confirmAction("Reject " + k.name, "Rejected candidates stay out of the report.", function (x) { return post("/pt/candidates/" + k.candidate_id + "/reject", {}, "Rejected"); }, "Reject");
          } }) : null)));
    });
    c.appendChild(h("div", { class: "card" }, t));
  }
  function confirmCandidate(k) {
    var note = h("textarea", { placeholder: "Optional - e.g. reproduced in UAT on 3 Dec; screenshot IMG004" });
    var scope = h("input", { type: "text", placeholder: "Affected target / module (optional)" });
    openModal("Confirm finding: " + k.name, [h("p", { class: "muted", text: k.kind === "raw_alert" ? "This is a raw tool alert: confirm only if you verified it manually." : "Tester-reported finding." }),
      field("Note (optional)", note), field("Affected target (optional)", scope)], function () {
      return post("/pt/candidates/" + k.candidate_id + "/confirm", { note: note.value, scope_note: scope.value }, "Confirmed - draft it on the Processing tab");
    }, "Confirm");
  }

  // ---------------------------------------------------------------------------
  // PT: scope & tools
  // ---------------------------------------------------------------------------
  function tabScope(c, st) {
    var pt = st.pt || {}; var sc = pt.scope || {};
    var t = h("table", { class: "data" }, h("tr", null, ["Field", "Value", "Status", "Reason / rule", ""].map(function (x) { return h("th", { text: x }); })));
    var fields = S.meta.pt.scope_fields.concat(S.meta.pt.context_fields.map(function (x) { return { id: x.id, label: x.id.replace(/_/g, " ") + " (context)", rule: x.rule }; }));
    fields.forEach(function (f) {
      var s = sc[f.id] || {};
      var stc = s.overridden ? "info" : { supported: "ok", conflict: "bad", unknown: "warn" }[s.status] || "warn";
      t.appendChild(h("tr", null, h("td", null, h("strong", { text: f.label })), h("td", { text: fmt(s.value) }),
        h("td", null, badge(s.overridden ? "tester" : (s.status || "not run"), stc)), h("td", { class: "small muted", text: s.reason || f.rule }),
        h("td", { style: "white-space:nowrap" }, evBtn(s.fact_ids, [], f.label), " ", h("button", { class: "btn small", text: "Edit", onclick: function () { editScope(f, s); } }))));
    });
    c.appendChild(h("div", { class: "card" }, h("h2", { text: "1.2 Scope (the test that actually occurred)" }), t));

    var tools = (pt.tools || []).map(function (x) { return Object.assign({}, x); });
    var box = h("div");
    function draw() {
      clear(box);
      var tt = h("table", { class: "data" }, h("tr", null, ["Tool", "Version", "Description", "Status", ""].map(function (x) { return h("th", { text: x }); })));
      tools.forEach(function (x, i) {
        tt.appendChild(h("tr", null,
          h("td", null, h("input", { type: "text", value: x.name || "", oninput: function (e) { x.name = e.target.value; } })),
          h("td", null, h("input", { type: "text", value: x.version || "", oninput: function (e) { x.version = e.target.value; } })),
          h("td", null, h("input", { type: "text", value: x.description || "", oninput: function (e) { x.description = e.target.value; } })),
          h("td", null, (function () { var s = select("ts" + i, ["confirmed", "proposed"], x.status || "confirmed"); s.onchange = function () { x.status = s.value; }; return s; })()),
          h("td", null, evBtn(x.fact_ids, [], x.name), " ", h("button", { class: "btn small", text: "Remove", onclick: function () { tools.splice(i, 1); draw(); } }))));
      });
      box.appendChild(tt);
    }
    draw();
    c.appendChild(h("div", { class: "card" }, h("h2", { text: "Appendix 2 · Tools used (confirmed by tester)" }),
      h("p", { class: "muted small", text: "Only tools actually used in this test. Proposed tools come from the evidence and must be confirmed." }), box,
      h("div", { class: "row", style: "margin-top:8px" }, h("button", { class: "btn", text: "+ Tool", onclick: function () { tools.push({ name: "", status: "confirmed" }); draw(); } }),
        h("button", { class: "btn primary", text: "Save tools", onclick: function () {
          post("/pt/tools", { tools: tools }, "Tools saved").catch(function (e) { toast(e.message, true); });
        } }))));
  }
  function editScope(f, s) {
    var input, getter;
    if (f.id === "duration") {
      var v = s.value || {}; var a = h("input", { type: "date", value: (v.start || "").slice(0, 10) }), b = h("input", { type: "date", value: (v.end || "").slice(0, 10) });
      input = h("div", { class: "grid2" }, field("From", a), field("To", b));
      getter = function () { if (a.value && b.value && b.value < a.value) throw new Error("End date is before start date."); return { start: a.value || null, end: b.value || null }; };
    } else if (f.id === "app_access") {
      var sel = select("m-acc", ["Internal Application", "Internet Facing Application"], s.value || "", "— select —");
      input = sel; getter = function () { return sel.value || null; };
    } else {
      var ta = h("textarea", { value: s.value === null || s.value === undefined ? "" : (typeof s.value === "object" ? JSON.stringify(s.value) : s.value) });
      input = ta; getter = function () { return ta.value.trim() || null; };
    }
    openModal("Scope · " + f.label, [h("p", { class: "small muted", text: f.rule }), field("Value", input)], function () {
      return post("/pt/scope/" + f.id, { value: getter() }, "Scope updated");
    });
  }

  // ---------------------------------------------------------------------------
  // PT: confirmed findings
  // ---------------------------------------------------------------------------
  function ratingCell(r) {
    if (!r || !r.value) return h("span", null, badge("pending", "warn"), r && r.reason ? h("div", { class: "small muted", text: r.reason }) : null);
    var src = { tester: ["tester", "ok"], analyst: ["analyst", "info"], llm2_proposal: ["proposed", "warn"] }[r.source] || [r.source || "", ""];
    return h("span", null, r.value + " ", badge(src[0], src[1]), r.reason && r.source !== "tester" ? h("div", { class: "small muted", text: r.reason }) : null);
  }
  function tabPtFindings(c, st) {
    var pt = st.pt || {}; var sum = pt.summary;
    if (sum) {
      var cnt = h("table", { class: "data", style: "max-width:640px" }, h("tr", null, S.meta.pt.severities.concat(["Total", "Pending rating"]).map(function (x) { return h("th", { text: x }); })),
        h("tr", null, S.meta.pt.severities.map(function (x) { return h("td", { text: sum.counts[x] }); }).concat([h("td", null, h("strong", { text: sum.total })), h("td", { text: sum.pending_rating })])));
      c.appendChild(h("div", { class: "card" }, h("h2", { text: "1.3 Summary (derived from the confirmed findings)" }), h("p", { text: sum.paragraph }), cnt,
        h("label", { class: "row small", style: "margin-top:8px" }, h("input", { type: "checkbox", checked: st.metadata.test_completed === true, onchange: function (e) {
          var val = e.target.checked;
          if (val) openModal("Test completion", [h("p", { text: "Mark the test as completed? With zero confirmed findings the report will state that no vulnerabilities were identified." })],
            function () { return post("/metadata", { changes: { test_completed: true } }, "Saved"); }, "Confirm");
          else post("/metadata", { changes: { test_completed: false } }, "Saved").catch(function (e) { toast(e.message, true); });
          e.target.checked = !val;
        } }), " Testing completed (required to report zero findings)")));
    }
    var fs = (pt.findings || []).slice().sort(function (a, b) { return (a.order || 0) - (b.order || 0); });
    if (!fs.length) { c.appendChild(h("div", { class: "card muted", text: "No confirmed findings. Confirm candidates first." })); return; }
    var live = fs.filter(function (f) { return !f.removed; });
    c.appendChild(h("div", { class: "row" }, h("span", { class: "spacer" }), h("button", { class: "btn", text: "Draft all confirmed findings", onclick: function () { startJob("draft_all"); } })));
    fs.forEach(function (f) {
      var F = f.fields || {}; var idx = live.indexOf(f);
      var owasp = F.owasp && F.owasp.value ? F.owasp.value + " " + (S.meta.pt.owasp[F.owasp.value] || "") : null;
      var card = h("div", { class: "card finding", style: f.removed ? "opacity:.55" : "" },
        h("div", { class: "card-head" }, h("span", { class: "mono", text: f.finding_id }), f.number && !f.removed ? h("strong", { text: f.number + "." }) : null, h("span", { class: "t", text: f.name }),
          sevBadge(f.ratings.severity.value), badge(f.review_status, f.review_status === "approved" ? "ok" : "warn"), f.removed ? badge("removed", "bad") : null,
          f.stale ? badge("stale", "bad") : null, h("span", { class: "spacer" }), evBtn(f.fact_ids, [], f.name)),
        h("div", { class: "small muted", text: "Confirmed by " + f.confirmation.actor + " · " + when(f.confirmation.at) + " · “" + f.confirmation.note + "”" + (f.confirmation.scope ? " · scope: " + f.confirmation.scope : "") }),
        (f.rating_flags || []).map(function (x) { return h("div", { class: "flag", text: "⚠ " + x }); }),
        f.stale ? h("div", { class: "flag", text: "⚠ " + (f.stale_reason || "") }) : null,
        h("div", { class: "body", style: "margin-top:6px" },
          h("div", { class: "k", text: "Severity" }), ratingCell(f.ratings.severity),
          h("div", { class: "k", text: "Impact" }), ratingCell(f.ratings.impact),
          h("div", { class: "k", text: "Likelihood" }), ratingCell(f.ratings.likelihood),
          f.ratings.dread ? h("div", { class: "k", text: "DREAD (tester, not computed)" }) : null, f.ratings.dread ? h("div", { text: fmt(f.ratings.dread.value) }) : null,
          h("div", { class: "k", text: "OWASP (2021)" }), h("div", null, owasp || "pending", F.owasp && F.owasp.status === "proposed" ? badge("proposed", "warn") : null),
          h("div", { class: "k", text: "Risk area" }), h("div", { text: (f.risk_area && f.risk_area.value) || "pending" }),
          h("div", { class: "k", text: "New / Existing" }), h("div", null, (f.new_existing && f.new_existing.value) || "pending",
            f.new_existing && f.new_existing.proposal ? h("div", { class: "small flag", text: "Possible match in previous report (" + f.new_existing.proposal.fact_id + ", similarity " + f.new_existing.proposal.similarity + ") - confirm" }) : null),
          h("div", { class: "k", text: "Catalogue" }), h("div", { class: "small", text: (f.catalogue_match || {}).status + ((f.catalogue_match || {}).id ? " · " + f.catalogue_match.id : "") }),
          h("div", { class: "k", text: "Description" }), h("div", { text: (F.description || {}).value || "—" }),
          h("div", { class: "k", text: "Impact statement" }), h("div", { text: (F.impact_statement || {}).value || "—" }),
          h("div", { class: "k", text: "Recommendation" }), h("div", { text: (F.recommendation || {}).value || "—" })),
        h("div", { class: "row", style: "margin-top:8px" },
          f.removed ? h("button", { class: "btn small", text: "Restore", onclick: function () { post("/pt/findings/" + f.finding_id + "/remove", { restore: true }, "Restored").catch(function (e) { toast(e.message, true); }); } }) : [
            h("button", { class: "btn small", text: "Edit", onclick: function () { editPtFinding(f); } }),
            h("button", { class: "btn small", text: "Redraft", onclick: function () { startJob("draft", { finding_ids: [f.finding_id] }); } }),
            f.review_status !== "approved" ? h("button", { class: "btn small primary", text: "Approve", onclick: function () { post("/pt/findings/" + f.finding_id + "/review", { decision: "approved" }, "Approved").catch(function (e) { toast(e.message, true); }); } })
              : h("button", { class: "btn small", text: "Back to draft", onclick: function () { post("/pt/findings/" + f.finding_id + "/review", { decision: "draft" }, "Back to draft").catch(function (e) { toast(e.message, true); }); } }),
            idx > 0 ? h("button", { class: "btn small", text: "↑", title: "Move up", onclick: function () { move(live, idx, -1); } }) : null,
            idx >= 0 && idx < live.length - 1 ? h("button", { class: "btn small", text: "↓", title: "Move down", onclick: function () { move(live, idx, 1); } }) : null,
            
            h("button", { class: "btn small danger", text: "Remove", onclick: function () { confirmAction("Remove " + f.name, "Removed findings are excluded from counts and the report.", function (r) { return post("/pt/findings/" + f.finding_id + "/remove", {}, "Removed"); }); } })]));
      c.appendChild(card);
    });
  }
  function move(live, i, d) {
    var ids = live.map(function (f) { return f.finding_id; }); var t = ids[i]; ids[i] = ids[i + d]; ids[i + d] = t;
    post("/pt/order", { order: ids }, "Order updated").catch(function (e) { toast(e.message, true); });
  }
  function editPtFinding(f) {
    var P = S.meta.pt; var F = f.fields || {};
    var name = h("input", { type: "text", value: f.name });
    var desc = h("textarea", { value: (F.description || {}).value || "" }), ist = h("textarea", { value: (F.impact_statement || {}).value || "" }), rec = h("textarea", { value: (F.recommendation || {}).value || "" });
    var ow = select("m-ow", Object.keys(P.owasp).map(function (k) { return { value: k, text: k + " " + P.owasp[k] }; }), (F.owasp || {}).value || "", "— pending —");
    var sev = select("m-sev", P.severities, f.ratings.severity.value || "", "— pending —"), imp = select("m-imp", P.impacts, f.ratings.impact.value || "", "— pending —"), lik = select("m-lik", P.likelihoods, f.ratings.likelihood.value || "", "— pending —");
    var area = h("input", { type: "text", value: (f.risk_area || {}).value || "Application Security" });
    var ne = select("m-ne", ["New", "Existing"], (f.new_existing || {}).value || "", "— pending —"), ref = h("input", { type: "text", value: (f.new_existing || {}).ref || "" });
    openModal("Edit " + f.finding_id, [field("Vulnerability name", name),
      h("div", { class: "grid2" }, field("Severity", sev, f.ratings.severity.source === "tester" ? "Tester-provided: change only with the tester's agreement." : null), field("OWASP category", ow)),
      h("div", { class: "grid2" }, field("Impact", imp), field("Likelihood", lik)),
      h("p", { class: "hint", text: "Severity is a separate tester judgement (not Impact × Likelihood)." }),
      h("div", { class: "grid2" }, field("Risk area", area), field("New / Existing", ne)), field("Existing reference (previous report finding)", ref),
      field("Description (observed facts only)", desc), field("Impact statement", ist), field("Recommendation", rec)], function () {
      var cur = { name: f.name, description: (F.description || {}).value || "", impact_statement: (F.impact_statement || {}).value || "", recommendation: (F.recommendation || {}).value || "",
        owasp: (F.owasp || {}).value || "", severity: f.ratings.severity.value || "", impact: f.ratings.impact.value || "", likelihood: f.ratings.likelihood.value || "",
        risk_area: (f.risk_area || {}).value || "", new_existing: (f.new_existing || {}).value || "", existing_ref: (f.new_existing || {}).ref || "" };
      var nv = { name: name.value.trim(), description: desc.value, impact_statement: ist.value, recommendation: rec.value, owasp: ow.value, severity: sev.value, impact: imp.value,
        likelihood: lik.value, risk_area: area.value, new_existing: ne.value, existing_ref: ref.value };
      var changes = {};
      Object.keys(nv).forEach(function (k) { if (nv[k] !== cur[k]) changes[k] = nv[k] || null; });
      if (changes.existing_ref !== undefined && changes.new_existing === undefined) changes.new_existing = nv.new_existing || null;
      if (!Object.keys(changes).length) throw new Error("Nothing changed.");
      return post("/pt/findings/" + f.finding_id, { changes: changes }, "Finding updated");
    });
  }

  // ---------------------------------------------------------------------------
  // PT: screenshots (manual association, no OCR)
  // ---------------------------------------------------------------------------
  function ocrLine(a) {
    var o = a.ocr;
    if (!o) return h("div", { class: "small muted", text: "OCR: not read yet (run the Processing step)" });
    var label = { done: "OCR: text read", no_text: "OCR: no text in this image", duplicate: "OCR: " + (o.detail || "duplicate"), skipped: "OCR: not read - " + (o.detail || ""), failed: "OCR failed - " + (o.detail || "") }[o.status] || o.status;
    var line = h("div", { class: "small " + (o.status === "failed" ? "error" : "muted") }, label);
    if (o.status === "done") {
      line.appendChild(document.createTextNode(" · "));
      line.appendChild(h("a", { href: "#", text: "show text", onclick: function (e) {
        e.preventDefault();
        var b = openPanel("Text read from " + a.asset_id);
        api("GET", A("/documents/" + a.document_id + "/blocks")).then(function (blocks) {
          clear(b).appendChild(h("p", { class: "muted", text: "Transcribed by the vision model - check it against the image." }));
          blocks.filter(function (x) { return (x.locator || {}).asset_id === a.asset_id; }).forEach(function (x) { b.appendChild(h("div", { class: "evblock" }, h("div", { class: "loc", text: x.block_id }), h("pre", { text: x.text }))); });
        }).catch(function (err) { clear(b).appendChild(h("p", { class: "error", text: err.message })); });
      } }));
    }
    return line;
  }
  function tabImages(c, st) {
    var fs = ((st.pt || {}).findings || []).filter(function (f) { return !f.removed; });
    c.appendChild(h("div", { class: "card" }, h("p", { class: "muted", text: "Images from uploaded documents and screenshot files. Their text is read by OCR in the Processing step and used as evidence; linking a screenshot to its finding and writing the caption stays with the tester. Only linked screenshots with purpose “finding evidence” are printed under their finding." })));
    var assets = st.assets || [];
    if (!assets.length) { c.appendChild(h("div", { class: "card muted", text: "No images uploaded." })); return; }
    var docs = {}; (st.documents || []).forEach(function (d) { docs[d.document_id] = d; });
    assets.forEach(function (a) {
      var purpose = select("p-" + a.asset_id, [{ value: "finding_evidence", text: "finding evidence" }, { value: "other", text: "not for the report" }], a.purpose || "", "— unassigned —");
      var fsel = select("f-" + a.asset_id, fs.map(function (f) { return { value: f.finding_id, text: (f.number ? f.number + ". " : "") + f.name }; }), a.finding_id || "", "— no finding —");
      var cap = h("input", { type: "text", value: a.caption || "", placeholder: "Caption written by the tester" });
      c.appendChild(h("div", { class: "card compact row" }, h("img", { class: "thumb", alt: a.asset_id, src: backend(A("/assets/" + a.asset_id)) }),
        h("div", { style: "flex:1;min-width:300px" }, h("div", { class: "small muted", text: a.asset_id + " · from " + ((docs[a.document_id] || {}).filename || a.document_id) + " · " + fmt(a.anchor) }),
          ocrLine(a),
          h("div", { class: "grid2" }, field("Purpose", purpose), field("Finding", fsel)), field("Caption", cap),
          h("div", { class: "row", style: "margin-top:6px" }, h("button", { class: "btn small primary", text: "Save", onclick: function () {
            post("/assets/" + a.asset_id, { purpose: purpose.value, finding_id: fsel.value, caption: cap.value }, "Saved").catch(function (e) { toast(e.message, true); });
          } }), h("a", { href: "#", class: "small", text: "open full size", onclick: function (e) { e.preventDefault(); download(A("/assets/" + a.asset_id)); } })))));
    });
  }

  // ---------------------------------------------------------------------------
  // report details (metadata, history, signoffs, QA)
  // ---------------------------------------------------------------------------
  function tabDetails(c, st) {
    var md = st.metadata || {};
    var isra = st.type === "isra";
    var date = h("input", { type: "date", value: (md.report_date || "").slice(0, 10) });
    var ref = h("input", { type: "text", value: md.doc_reference || "", placeholder: isra ? "BSF/ISMS/IRA/…" : "BSF/ISMS/PT/…" });
    var shortn = h("input", { type: "text", value: md.report_title_short || "", placeholder: "Approved short name for the cover (optional)" });
    c.appendChild(h("div", { class: "card" }, h("h2", { text: "Document control" }),
      h("div", { class: "grid2" }, field("Report issue date", date, "Issue date of the report - not the testing dates."), field("BSF document reference", ref, "Actual reference only; the template example is never reused.")),
      isra ? null : field("Cover short name", shortn),
      h("div", { class: "row", style: "margin-top:8px" }, h("button", { class: "btn primary", text: "Save", onclick: function () {
        var ch = { report_date: date.value || null, doc_reference: ref.value.trim() || null }; if (!isra) ch.report_title_short = shortn.value.trim() || null;
        post("/metadata", { changes: ch }, "Saved").catch(function (e) { toast(e.message, true); });
      } }))));

    var histCols = isra ? [["date", "Date", "date"], ["version", "Version"], ["description", "Description"], ["author", "Author"], ["reviewer", "Reviewer"]]
      : [["date", "Date", "date"], ["version", "Version"], ["name", "Name"], ["action", "Action", ["Author", "Reviewer"]]];
    c.appendChild(rowsEditor("Document history", "doc_history", histCols, md.doc_history || [], "Real authoring/review events only. An assigned reviewer is not a completed review."));
    if (isra) c.appendChild(rowsEditor("Review history", "review_history", [["date", "Date", "date"], ["version", "Version"], ["reviewer", "Reviewer"], ["remarks", "Remarks"]], md.review_history || []));

    var roles = isra ? [["business_owner", "Application Business Owner"], ["technical_owner", "Application Technical Owner"], ["cisd_rep", "CISD Team"]]
      : [["technical_owner", "Application Technical Owner"], ["business_owner", "Business Technical Owner"], ["cisd_rep", "CISD Team"]];
    var so = JSON.parse(JSON.stringify(md.signoffs || {}));
    var t = h("table", { class: "data" }, h("tr", null, ["Stakeholder", "Name", "Signoff (only when actually given)", "Comments", "Recorded"].map(function (x) { return h("th", { text: x }); })));
    roles.forEach(function (r) {
      var rec = so[r[0]] = so[r[0]] || {};
      t.appendChild(h("tr", null, h("td", { text: r[1] }),
        h("td", null, h("input", { type: "text", value: rec.name || "", oninput: function (e) { rec.name = e.target.value; } })),
        h("td", null, h("input", { type: "text", value: rec.signoff || "", placeholder: "e.g. Approved by email 12-Dec", oninput: function (e) { rec.signoff = e.target.value; } })),
        h("td", null, h("input", { type: "text", value: rec.comments || "", oninput: function (e) { rec.comments = e.target.value; } })),
        h("td", { class: "small muted", text: rec.recorded_by ? rec.recorded_by + " · " + when(rec.recorded_at) : "" })));
    });
    c.appendChild(h("div", { class: "card" }, h("h2", { text: "Stakeholder signoffs" }), t, h("div", { class: "row", style: "margin-top:8px" }, h("button", { class: "btn primary", text: "Save signoffs", onclick: function () {
      post("/metadata", { changes: { signoffs: so } }, "Saved").catch(function (e) { toast(e.message, true); });
    } }))));

    if (isra) {
      var qa = JSON.parse(JSON.stringify(md.qa || {}));
      var qt = h("table", { class: "data" }, h("tr", null, ["QA item", "Reviewed", "Note", "Reviewer"].map(function (x) { return h("th", { text: x }); })));
      S.meta.isra.qa_items.forEach(function (it) {
        var q = qa[it] = qa[it] || {};
        qt.appendChild(h("tr", null, h("td", { text: it }), h("td", null, h("input", { type: "checkbox", checked: q.status === "Reviewed", onchange: function (e) { q.status = e.target.checked ? "Reviewed" : null; } })),
          h("td", null, h("input", { type: "text", value: q.note || "", oninput: function (e) { q.note = e.target.value; } })), h("td", { class: "small muted", text: q.reviewer ? q.reviewer + " · " + when(q.at) : "" })));
      });
      c.appendChild(h("div", { class: "card" }, h("h2", { text: "ISRA report QA checklist" }), qt, h("div", { class: "row", style: "margin-top:8px" }, h("button", { class: "btn primary", text: "Save QA", onclick: function () {
        post("/metadata", { changes: { qa: qa } }, "Saved").catch(function (e) { toast(e.message, true); });
      } }))));
    }
  }
  function rowsEditor(title, key, cols, rows, hint) {
    rows = JSON.parse(JSON.stringify(rows));
    var box = h("div");
    function draw() {
      clear(box);
      var t = h("table", { class: "data" }, h("tr", null, cols.map(function (c) { return h("th", { text: c[1] }); }).concat([h("th")])));
      rows.forEach(function (r, i) {
        t.appendChild(h("tr", null, cols.map(function (c) {
          var inp;
          if (Array.isArray(c[2])) { inp = select(key + i + c[0], c[2], r[c[0]] || "", "—"); inp.onchange = function () { r[c[0]] = inp.value; }; }
          else inp = h("input", { type: c[2] === "date" ? "date" : "text", value: (r[c[0]] || "").slice(0, c[2] === "date" ? 10 : 500), oninput: function (e) { r[c[0]] = e.target.value; } });
          return h("td", null, inp);
        }).concat([h("td", null, h("button", { class: "btn small", text: "Remove", onclick: function () { rows.splice(i, 1); draw(); } }))])));
      });
      box.appendChild(t);
    }
    draw();
    return h("div", { class: "card" }, h("h2", { text: title }), hint ? h("p", { class: "muted small", text: hint }) : null, box,
      h("div", { class: "row", style: "margin-top:8px" }, h("button", { class: "btn", text: "+ Row", onclick: function () { rows.push({}); draw(); } }),
        h("button", { class: "btn primary", text: "Save " + title.toLowerCase(), onclick: function () {
          var ch = {}; ch[key] = rows; post("/metadata", { changes: ch }, "Saved").catch(function (e) { toast(e.message, true); });
        } })));
  }

  // ---------------------------------------------------------------------------
  // export
  // ---------------------------------------------------------------------------
  function tabExport(c, st) {
    var gbox = h("div", null, h("p", { class: "muted", text: "Checking…" }));
    var draftBtn = h("button", { class: "btn", text: "Export DRAFT (.docx)", onclick: function () { doExport("draft"); } });
    var revBtn = h("button", { class: "btn primary", text: "Export REVIEWED (.docx)", disabled: true, onclick: function () { doExport("reviewed"); } });
    c.appendChild(h("div", { class: "card" }, h("h2", { text: "Export to the approved Word template" }),
      h("p", { class: "muted", text: "Draft: everything is printed, unresolved items show “Pending review” with a DRAFT banner. Reviewed: blocked until every gate below is cleared; only approved findings are printed. Both are generated from a frozen snapshot of the current revision." }),
      h("div", { class: "row" }, draftBtn, revBtn), h("h3", { text: "Readiness gates" }), gbox));
    api("GET", A("/gates")).then(function (gs) {
      clear(gbox);
      var blocks = gs.filter(function (g) { return g.level === "block"; });
      revBtn.disabled = blocks.length > 0;
      if (!gs.length) gbox.appendChild(h("p", { class: "muted", text: "No open issues." }));
      gbox.appendChild(h("p", null, badge(blocks.length + " blocking", blocks.length ? "bad" : "ok"), " ", badge((gs.length - blocks.length) + " warnings", "warn")));
      gs.forEach(function (g) { gbox.appendChild(h("div", { class: "gate " + g.level, text: g.message })); });
    }).catch(function (e) { clear(gbox).appendChild(h("p", { class: "error", text: e.message })); });
    var reps = (st.reports || []).slice().reverse();
    var t = h("table", { class: "data" }, h("tr", null, ["Report", "Mode", "Revision", "Created", "SHA-256", ""].map(function (x) { return h("th", { text: x }); })));
    reps.forEach(function (r) {
      t.appendChild(h("tr", null, h("td", { class: "mono", text: r.report_id }), h("td", null, badge(r.mode, r.mode === "reviewed" ? "ok" : "warn")), h("td", { text: r.revision }),
        h("td", { class: "small", text: when(r.created_at) + " · " + r.created_by }), h("td", { class: "mono small", text: r.sha256.slice(0, 16) + "…" }),
        h("td", null, h("button", { class: "btn small", text: "Download", onclick: function () { download(A("/reports/" + r.report_id)); } }))));
    });
    c.appendChild(h("div", { class: "card" }, h("h2", { text: "Generated reports" }), reps.length ? t : h("p", { class: "muted", text: "None yet." })));
  }
  function doExport(mode) {
    toast("Generating " + mode + " report…");
    api("POST", A("/export"), { mode: mode }).then(function (r) {
      if (!r.ok) { toast("Blocked: resolve the gates first", true); return refresh(); }
      download(A("/reports/" + r.report.report_id)); return refresh();
    }).catch(function (e) { toast(e.message, true); });
  }

  // ---------------------------------------------------------------------------
  // audit
  // ---------------------------------------------------------------------------
  function tabAudit(c) {
    var box = h("div", { class: "card" }, h("p", { class: "muted", text: "Loading…" })); c.appendChild(box);
    api("GET", A("/audit")).then(function (ev) {
      clear(box);
      var t = h("table", { class: "data" }, h("tr", null, ["When", "Who", "Action", "Target", "Change", "Reason"].map(function (x) { return h("th", { text: x }); })));
      ev.slice().reverse().forEach(function (e) {
        var ch = (e.old !== null && e.old !== undefined ? "from " + JSON.stringify(e.old).slice(0, 120) + " " : "") + (e.new !== null && e.new !== undefined ? "to " + JSON.stringify(e.new).slice(0, 160) : "");
        t.appendChild(h("tr", null, h("td", { class: "small", text: when(e.at) }), h("td", { text: e.actor }), h("td", { class: "mono small", text: e.action }), h("td", { class: "mono small", text: e.target || "" }),
          h("td", { class: "small", text: ch }), h("td", { class: "small", text: e.reason || "" })));
      });
      box.appendChild(h("h2", { text: ev.length + " recorded events" })); box.appendChild(t);
    }).catch(function (e) { clear(box).appendChild(h("p", { class: "error", text: e.message })); });
  }

  // ---------------------------------------------------------------------------
  // CR summarizer & BRD gap detector (same logic as the previous portal)
  // ---------------------------------------------------------------------------
  function runTool(path, fd, out, btn, meta) {
    btn.disabled = true; clear(out).appendChild(h("div", { class: "jobbar" }, h("div", { class: "spinner" }), h("span", { text: "Extracting content and querying the Dataiku LLM Mesh…" })));
    api("POST", path, fd).then(function (r) {
      (function poll() {
        setTimeout(function () {
          api("GET", "/api/tools/jobs/" + r.job_id).then(function (j) {
            if (j.status === "running") return poll();
            btn.disabled = false; clear(out);
            if (j.status === "error") { out.appendChild(h("p", { class: "error", text: j.error })); return; }
            out.appendChild(toolReport(j.result, meta, j.saved));
            if (meta.onDone) meta.onDone(j);
          }).catch(function (e) { btn.disabled = false; clear(out).appendChild(h("p", { class: "error", text: e.message })); });
        }, 2000);
      })();
    }).catch(function (e) { btn.disabled = false; clear(out).appendChild(h("p", { class: "error", text: e.message })); });
  }
  // The model's Markdown laid out as a report: title block, one panel per section, toolbar (copy / print).
  function toolReport(md, meta, saved) {
    var body = markdown(md);
    var kids = Array.prototype.slice.call(body.childNodes);
    var levels = kids.filter(function (n) { return /^H[1-6]$/.test(n.tagName); }).map(function (n) { return +n.tagName[1]; });
    var top = levels.length ? Math.min.apply(null, levels) : 0;
    function isSection(n) { return (top && n.tagName === "H" + top) || (n.getAttribute && n.getAttribute("data-section")); }
    var sections = h("div", { class: "rsections md" }), cur = null, intro = h("div", { class: "rsec rintro" });
    kids.forEach(function (n, k) {
      if (n.tagName === "HR" && (k + 1 >= kids.length || isSection(kids[k + 1]))) return;  // separators before a section
      if (isSection(n)) {
        cur = h("section", { class: "rsec" }, h("div", { class: "rsec-h" }, Array.prototype.slice.call(n.childNodes)));
        sections.appendChild(cur);
      } else (cur || intro).appendChild(n);
    });
    if (intro.childNodes.length) sections.insertBefore(intro, sections.firstChild);
    var stamp = meta.generated ? when(meta.generated) : new Date().toLocaleString();
    var doc = h("article", { class: "report" },
      h("header", { class: "report-head" },
        h("div", null, h("div", { class: "report-kicker", text: "Banque Saudi Fransi · Cybersecurity" }),
          h("div", { class: "report-title", text: meta.title })),
        h("dl", { class: "report-meta" },
          h("dt", { text: meta.sourceLabel }), h("dd", { text: meta.source }),
          h("dt", { text: "Generated" }), h("dd", { text: stamp }))),
      h("div", { class: "report-note", text: "AI-generated analysis of the uploaded document. Verify it against the source before relying on it." }),
      sections);
    var status = meta.generated ? badge("Saved" + (meta.by ? " · " + meta.by : ""), "ok")
      : saved && saved.id ? badge("Analysis complete · saved", "ok")
      : saved && saved.error ? h("span", null, badge("Analysis complete", "ok"), " ", h("span", { class: "error small", text: saved.error }))
      : badge("Analysis complete", "ok");
    var bar = h("div", { class: "row report-bar" }, status, h("span", { class: "spacer" }),
      h("button", { class: "btn small", text: "Copy text", onclick: function () { navigator.clipboard && navigator.clipboard.writeText(md); toast("Copied"); } }),
      h("button", { class: "btn small", text: "Print / Save as PDF", onclick: function () {
        printReport(doc, meta.title + (meta.source ? " - " + meta.source : ""));
      } }));
    return h("div", null, bar, doc);
  }
  function renderCR(v) {
    v.appendChild(h("h1", { text: "Smart Change Request Analyzer" }));
    var f = h("input", { type: "file", accept: ".pdf,.docx" }); var out = h("div", { class: "md" });
    var savedBox = h("div");
    var btn = h("button", { class: "btn primary", text: "⚡ Generate CR Summary Analysis", onclick: function () {
      if (!f.files[0]) return toast("Please upload a Change Request document.", true);
      var fd = new FormData(); fd.append("cr", f.files[0]);
      runTool("/api/tools/cr", fd, out, btn, { title: "Change Request Summary", sourceLabel: "Change Request", source: f.files[0].name,
        onDone: function () { loadSaved("cr", savedBox, out); } });
    } });
    v.appendChild(h("div", { class: "card" }, h("h2", { text: "Summarize Change Requests" }), h("p", { class: "muted", text: "Analyze functional changes, extract operational dependencies, and highlight security scopes." }),
      field("Upload Change Request Document (PDF/DOCX)", f), h("div", { class: "row", style: "margin-top:10px" }, btn)));
    v.appendChild(h("div", { class: "card" }, h("h2", { text: "Summary" }), out));
    v.appendChild(h("div", { class: "card" }, h("h2", { text: "Saved summaries" }),
      h("p", { class: "muted small", text: "Every summary is saved automatically (the summary only, not the uploaded document)." }), savedBox));
    loadSaved("cr", savedBox, out);
  }
  var SAVED_TOOLS = {
    cr: { title: "Change Request Summary", sourceLabel: "Change Request", empty: "No saved summaries yet.",
      cols: ["Change Request document"], cells: function (r) { return [r.file_name]; }, source: function (r) { return r.file_name; } },
    gap: { title: "BRD vs ISRA Questionnaire - Gap Analysis", sourceLabel: "Documents", empty: "No saved gap analyses yet.",
      cols: ["Business Requirements Document", "ISRA questionnaire"], cells: function (r) { return [r.file_name, r.questionnaire_name || "—"]; },
      source: function (r) { return r.file_name + " · " + (r.questionnaire_name || ""); } }
  };
  // Saved results of a tool: newest first, open into the result card, delete, filter.
  function loadSaved(kind, box, out) {
    var cfg = SAVED_TOOLS[kind], base = "/api/tools/" + kind + "/saved";
    clear(box).appendChild(h("p", { class: "muted", text: "Loading…" }));
    api("GET", base).then(function (list) {
      clear(box);
      if (!list.length) { box.appendChild(h("p", { class: "muted", text: cfg.empty })); return; }
      var filter = h("input", { type: "text", placeholder: "Filter by document name or user" });
      var t = h("table", { class: "data" });
      function draw() {
        clear(t).appendChild(h("tr", null, cfg.cols.concat(["Saved", "By", ""]).map(function (x) { return h("th", { text: x }); })));
        var q = filter.value.trim().toLowerCase();
        list.filter(function (r) { return !q || (cfg.cells(r).join(" ") + " " + r.created_by).toLowerCase().indexOf(q) >= 0; }).forEach(function (r) {
          t.appendChild(h("tr", null, cfg.cells(r).map(function (c) { return h("td", { text: c }); }),
            h("td", { text: when(r.created_at) }), h("td", { text: r.created_by }),
            h("td", { class: "nowrap" },
              h("button", { class: "btn small", text: "Open", onclick: function () {
                api("GET", base + "/" + r.id).then(function (rec) {
                  clear(out).appendChild(toolReport(rec.result, { title: cfg.title, sourceLabel: cfg.sourceLabel,
                    source: cfg.source(rec), generated: rec.created_at, by: rec.created_by }));
                  out.scrollIntoView({ behavior: "smooth", block: "start" });
                }).catch(function (e) { toast(e.message, true); });
              } }), " ",
              h("button", { class: "btn small", text: "Delete", onclick: function () {
                confirmAction("Delete saved result", "Delete the saved result for " + cfg.cells(r).join(" + ") + "? This cannot be undone.", function () {
                  return api("DELETE", base + "/" + r.id).then(function () { toast("Deleted"); loadSaved(kind, box, out); });
                }, "Delete");
              } }))));
        });
      }
      filter.oninput = draw; draw();
      if (list.length > 8) box.appendChild(filter);
      box.appendChild(t);
    }).catch(function (e) { clear(box).appendChild(h("p", { class: "error", text: e.message })); });
  }
  function renderGap(v) {
    v.appendChild(h("h1", { text: "Inconsistency & Gap Detector" }));
    var brd = h("input", { type: "file", accept: ".pdf,.docx" }), q = h("input", { type: "file", accept: ".xlsx,.csv" }); var out = h("div", { class: "md" });
    var savedBox = h("div");
    var btn = h("button", { class: "btn primary", text: "🔍 Execute Gap Detection Engine", onclick: function () {
      if (!brd.files[0] || !q.files[0]) return toast("Upload both the BRD and the completed ISRA questionnaire.", true);
      var fd = new FormData(); fd.append("brd", brd.files[0]); fd.append("questionnaire", q.files[0]);
      runTool("/api/tools/gap", fd, out, btn, { title: "BRD vs ISRA Questionnaire - Gap Analysis", sourceLabel: "Documents", source: brd.files[0].name + " · " + q.files[0].name,
        onDone: function () { loadSaved("gap", savedBox, out); } });
    } });
    v.appendChild(h("div", { class: "card" }, h("h2", { text: "Cross-Reference Business Requirements against Commitments" }),
      h("p", { class: "muted", text: "Cross-examine draft functional specifications (BRDs) against submitted ISRA Questionnaire answers to expose hidden operational contradictions." }),
      h("div", { class: "grid2" }, field("1. Business Requirements Document (PDF/DOCX)", brd), field("2. Completed ISRA Questionnaire (Excel)", q)),
      h("div", { class: "row", style: "margin-top:10px" }, btn)));
    v.appendChild(h("div", { class: "card" }, h("h2", { text: "Gaps and inconsistencies" }), out));
    v.appendChild(h("div", { class: "card" }, h("h2", { text: "Saved gap analyses" }),
      h("p", { class: "muted small", text: "Every gap analysis is saved automatically (the result only, not the uploaded documents)." }), savedBox));
    loadSaved("gap", savedBox, out);
  }

  // Printing: the report is printed from its own blank page that carries only the styles below, so the host page's
  // print rules (Dataiku loads Bootstrap, whose print CSS removes every background and colour) cannot make it dull.
  var REPORT_PRINT_CSS = [
    "@page { size: A4; margin: 12mm 12mm 14mm; }",
    "* { box-sizing: border-box; -webkit-print-color-adjust: exact !important; print-color-adjust: exact !important; }",
    "html, body { margin: 0; background: #fff; color: #1d2730; font: 10.5pt/1.5 'Segoe UI', Calibri, Arial, sans-serif; }",
    ".report { border: 1px solid #d9dfe4; border-radius: 6px; overflow: hidden; }",
    ".report-head { display: flex; justify-content: space-between; gap: 24px; align-items: flex-end; padding: 16px 20px; background: #00303f !important; color: #fff !important; }",
    ".report-kicker { font-size: 8pt; letter-spacing: .08em; text-transform: uppercase; color: #b7d6de !important; }",
    ".report-title { font-size: 17pt; font-weight: 600; margin-top: 2px; color: #fff !important; }",
    ".report-meta { display: grid; grid-template-columns: auto auto; gap: 2px 12px; margin: 0; font-size: 8.5pt; }",
    ".report-meta dt { color: #b7d6de !important; } .report-meta dd { margin: 0; font-weight: 600; color: #fff !important; word-break: break-word; }",
    ".report-note { padding: 7px 20px; font-size: 8.5pt; color: #5f6b76 !important; background: #f1f5f7 !important; border-bottom: 1px solid #d9dfe4; }",
    ".rsections { padding: 4px 20px 14px; }",
    ".rsec { padding: 12px 0; border-bottom: 1px solid #edf1f4; }",
    ".rsec:last-child { border-bottom: 0; }",
    ".rsec-h { font-size: 12pt; font-weight: 700; color: #005365 !important; margin-bottom: 8px; padding-left: 10px; border-left: 4px solid #00849c; break-after: avoid; page-break-after: avoid; }",
    "h2, h3, h4, h5 { color: #00303f !important; margin: 12px 0 4px; font-size: 11pt; break-after: avoid; page-break-after: avoid; }",
    "p { margin: 6px 0; } ul, ol { margin: 4px 0 8px; padding-left: 22px; } li { margin: 3px 0; }",
    "hr { border: 0; border-top: 1px solid #d9dfe4; margin: 12px 0; }",
    "blockquote { margin: 8px 0; padding: 6px 12px; border-left: 3px solid #d9dfe4; color: #5f6b76 !important; }",
    "code, pre { font-family: Consolas, 'Courier New', monospace; font-size: 9pt; background: #f1f5f7 !important; border-radius: 3px; }",
    "code { padding: 0 4px; } pre { padding: 8px; white-space: pre-wrap; }",
    "table { border-collapse: collapse; margin: 8px 0; width: 100%; font-size: 9.5pt; }",
    "th, td { border: 1px solid #d9dfe4; padding: 5px 8px; text-align: left; vertical-align: top; }",
    "th { background: #005365 !important; color: #fff !important; font-weight: 600; }",
    "tr { break-inside: avoid; page-break-inside: avoid; }",
    "tr:nth-child(even) td { background: #f8fafb !important; }",
    ".sev { display: inline-block; padding: 1px 8px; border-radius: 10px; font-size: 8.5pt; font-weight: 600; }",
    ".sev-critical { background: #000 !important; color: #fff !important; } .sev-high { background: #e00000 !important; color: #fff !important; }",
    ".sev-medium { background: #f2b200 !important; color: #000 !important; } .sev-low { background: #ffe600 !important; color: #000 !important; }"
  ].join("\n");
  function printReport(doc, title) {
    var f = document.createElement("iframe");
    f.setAttribute("aria-hidden", "true");
    f.style.cssText = "position:fixed;right:0;bottom:0;width:0;height:0;border:0;visibility:hidden";
    document.body.appendChild(f);
    var w = f.contentWindow, d = w.document;
    d.open(); d.write("<!DOCTYPE html><html><head><meta charset=\"utf-8\"><title></title><style>" + REPORT_PRINT_CSS + "</style></head><body></body></html>"); d.close();
    d.title = title || "Report";          // also the suggested PDF file name
    d.body.appendChild(d.importNode(doc, true));   // DOM copy of text nodes only: no HTML from the model is parsed
    setTimeout(function () {
      try { w.focus(); w.print(); } finally { setTimeout(function () { if (f.parentNode) f.parentNode.removeChild(f); }, 1500); }
    }, 60);
  }

  // Safe Markdown renderer (text nodes only, never innerHTML). Tolerant of what LLMs produce: a whole answer wrapped in
  // ```markdown fences, headings without a space or indented, "**Title**" lines used as headings, nested lists,
  // tables without leading pipes, rules and quotes.
  function inline(text) {
    var frag = document.createDocumentFragment(); var re = /(\*\*[^*]+\*\*|__[^_]+__|\*[^*\s][^*]*\*|`[^`]+`)/g; var last = 0; var m;
    text = String(text).replace(/<br\s*\/?>/gi, " ");
    while ((m = re.exec(text))) {
      if (m.index > last) frag.appendChild(document.createTextNode(text.slice(last, m.index)));
      var s = m[0];
      if (s.slice(0, 2) === "**" || s.slice(0, 2) === "__") frag.appendChild(h("strong", null, inline(s.slice(2, -2))));
      else if (s[0] === "`") frag.appendChild(h("code", { text: s.slice(1, -1) }));
      else frag.appendChild(h("em", { text: s.slice(1, -1) }));
      last = m.index + s.length;
    }
    if (last < text.length) frag.appendChild(document.createTextNode(text.slice(last)));
    return frag;
  }
  function mdNormalize(src) {
    var t = String(src || "").replace(/\r/g, "").trim();
    // unwrap ```markdown … ``` (whole answer or a block): it is the report, not code
    t = t.replace(/^```[ \t]*(markdown|md)?[ \t]*\n([\s\S]*?)\n```[ \t]*$/gim, function (_, lang, body) { return body; });
    var f = /^```[^\n]*\n([\s\S]*)\n```$/.exec(t);
    if (f && /(^|\n)\s*(#|\||[-*]\s|\d+\.\s)/.test(f[1])) t = f[1];
    return t;
  }
  var RE_HEAD = /^\s{0,3}(#{1,6})\s*(.*?)\s*#*\s*$/;
  var RE_BOLDHEAD = /^\s*(?:(\d+)[.)]\s*)?\*\*([^*]{2,120})\*\*\s*:?\s*$/;
  var RE_ITEM = /^(\s*)([-*+•]|\d+[.)])\s+(.*)$/;
  var RE_RULE = /^\s*([-*_])(\s*\1){2,}\s*$/;
  function isTableRow(l) { return /\|/.test(l) && l.trim().length > 1; }
  function isTableSep(l) { return /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/.test(l); }
  function markdown(src) {
    var root = h("div", { class: "md" }); var lines = mdNormalize(src).split("\n"); var i = 0;
    function cells(l) { return l.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map(function (x) { return x.trim(); }); }
    function startsBlock(l) { return RE_HEAD.test(l) && /^\s{0,3}#/.test(l) || RE_ITEM.test(l) || RE_RULE.test(l) || /^\s*>/.test(l) || /^\s*```/.test(l) || RE_BOLDHEAD.test(l); }
    while (i < lines.length) {
      var l = lines[i];
      if (/^\s*$/.test(l)) { i++; continue; }
      var hm = /^\s{0,3}#/.test(l) ? RE_HEAD.exec(l) : null;
      if (hm && hm[2]) { root.appendChild(h("h" + Math.min(5, hm[1].length + 1), null, inline(hm[2]))); i++; continue; }
      if (hm) { i++; continue; }
      if (RE_RULE.test(l)) { root.appendChild(h("hr")); i++; continue; }
      var bh = RE_BOLDHEAD.exec(l);
      if (bh) { var bhe = h("h4", null, inline((bh[1] ? bh[1] + ". " : "") + bh[2].replace(/:$/, ""))); if (bh[1] || /^\d+[.)]\s/.test(bh[2])) bhe.setAttribute("data-section", "1"); root.appendChild(bhe); i++; continue; }
      if (/^\s*```/.test(l)) { var code = []; i++; while (i < lines.length && !/^\s*```/.test(lines[i])) code.push(lines[i++]); i++; root.appendChild(h("pre", { class: "mono", text: code.join("\n") })); continue; }
      if (isTableRow(l) && i + 1 < lines.length && isTableSep(lines[i + 1])) {
        var head = cells(l), wrap = h("div", { class: "tablewrap" }), t = h("table");
        t.appendChild(h("tr", null, head.map(function (c) { return h("th", null, inline(c)); }))); i += 2;
        while (i < lines.length && isTableRow(lines[i]) && !/^\s*$/.test(lines[i])) {
          var row = cells(lines[i]);
          t.appendChild(h("tr", null, row.map(function (c) {
            var sev = /^(critical|high|medium|low)$/i.exec(c.replace(/\*/g, "").trim());
            return h("td", null, sev ? h("span", { class: "sev sev-" + sev[1].toLowerCase(), text: sev[1] }) : inline(c));
          }))); i++;
        }
        wrap.appendChild(t); root.appendChild(wrap); continue;
      }
      if (/^\s*>/.test(l)) {
        var q = []; while (i < lines.length && /^\s*>/.test(lines[i])) q.push(lines[i++].replace(/^\s*>\s?/, ""));
        root.appendChild(h("blockquote", null, inline(q.join(" ")))); continue;
      }
      if (RE_ITEM.test(l)) {
        var stack = [];
        while (i < lines.length) {
          var im = RE_ITEM.exec(lines[i]);
          if (!im) {
            if (/^\s{2,}\S/.test(lines[i]) && stack.length && !startsBlock(lines[i])) { var li0 = stack[stack.length - 1].list.lastChild; li0 && li0.appendChild(document.createTextNode(" " + lines[i].trim())); i++; continue; }
            if (/^\s*$/.test(lines[i]) && i + 1 < lines.length && RE_ITEM.test(lines[i + 1])) { i++; continue; }
            break;
          }
          var ind = im[1].replace(/\t/g, "    ").length, ordered = /\d/.test(im[2]);
          while (stack.length && ind < stack[stack.length - 1].ind) stack.pop();
          if (!stack.length || ind > stack[stack.length - 1].ind) {
            var nl = h(ordered ? "ol" : "ul");
            if (stack.length) { var parentLi = stack[stack.length - 1].list.lastChild; (parentLi || stack[stack.length - 1].list).appendChild(nl); }
            else root.appendChild(nl);
            stack.push({ ind: ind, list: nl });
          }
          stack[stack.length - 1].list.appendChild(h("li", null, inline(im[3])));
          i++;
        }
        continue;
      }
      var para = [l.trim()]; i++;
      while (i < lines.length && !/^\s*$/.test(lines[i]) && !startsBlock(lines[i]) && !(isTableRow(lines[i]) && i + 1 < lines.length && isTableSep(lines[i + 1]))) para.push(lines[i++].trim());
      root.appendChild(h("p", null, inline(para.join(" "))));
    }
    return root;
  }

  // ---------------------------------------------------------------------------
  // administration
  // ---------------------------------------------------------------------------
  function renderAdmin(v) {
    v.appendChild(h("h1", { text: "Diagnostics" }));
    var tbox = h("div", { class: "card" }, h("h2", { text: "Approved Word templates" }), h("p", { class: "muted", text: "Loading…" }));
    v.appendChild(tbox);
    var lbox = h("div", { class: "card" }, h("h2", { text: "LLM connection" }), h("p", { class: "muted", text: "Sends one tiny test prompt (no documents) to each registered model and lists the LLM ids this project can use." }));
    var lout = h("div");
    lbox.appendChild(h("button", { class: "btn", text: "Test LLM connection", onclick: function (e) {
      var btn = e.target; btn.disabled = true; clear(lout).appendChild(h("p", { class: "muted", text: "Testing…" }));
      api("GET", "/api/llm/test").then(function (r) {
        clear(lout);
        (r.models || []).forEach(function (m) {
          lout.appendChild(h("p", null, badge(m.ok ? "working" : "FAILED", m.ok ? "ok" : "bad"), " " + (m.kind === "multimodal" ? "vision model (registered, not used yet): " : "generation model: "), h("span", { class: "mono", text: m.llm_id })));
          if (m.detail) lout.appendChild(h("p", { class: m.ok ? "small muted" : "error", text: m.detail }));
        });
        if (r.user_note) lout.appendChild(h("div", { class: "stale", text: r.user_note }));
        if ((r.available || []).length) {
          var t = h("table", { class: "data" }, h("tr", null, h("th", { text: "Available LLM id" }), h("th", { text: "Name" })));
          r.available.forEach(function (x) { t.appendChild(h("tr", null, h("td", { class: "mono", text: x.id }), h("td", { text: x.name || "" }))); });
          lout.appendChild(t);
        }
      }).catch(function (err) { clear(lout).appendChild(h("p", { class: "error", text: err.message })); }).then(function () { btn.disabled = false; });
    } }));
    lbox.appendChild(lout);
    v.appendChild(lbox);
    var mbox = h("div", { class: "card" }, h("h2", { text: "Project library self-check" }));
    v.appendChild(mbox);
    api("GET", "/api/modules").then(function (r) {
      var bad = Object.keys(r).filter(function (k) { return r[k]; });
      mbox.appendChild(h("p", null, badge(bad.length ? bad.length + " module(s) failing" : "all " + Object.keys(r).length + " modules import", bad.length ? "bad" : "ok")));
      bad.forEach(function (k) { mbox.appendChild(h("div", { class: "error small mono", text: "cisd." + k + " → " + r[k] })); });
      if (bad.length) mbox.appendChild(h("p", { class: "muted", text: "Re-upload the files of the project library (Libraries → python/cisd) from the repository; a file is probably missing, outdated or truncated." }));
    }).catch(function (e) { mbox.appendChild(h("p", { class: "error", text: e.message })); });
    var ebox = h("div", { class: "card" }, h("h2", { text: "Code environment" }));
    v.appendChild(ebox);
    api("GET", "/api/environment").then(function (r) {
      var t = h("table", { class: "data" }, h("tr", null, h("th", { text: "Library" }), h("th", { text: "Version" }), h("th", { text: "Status" })));
      t.appendChild(h("tr", null, h("td", { text: "Python" }), h("td", { text: r.python }), h("td")));
      Object.keys(r).filter(function (k) { return k !== "python"; }).forEach(function (k) {
        t.appendChild(h("tr", null, h("td", { text: k }), h("td", { text: r[k].version || "—" }),
          h("td", null, badge(r[k].usable ? "usable" : "NOT usable", r[k].usable ? "ok" : "bad"))));
      });
      ebox.appendChild(t);
    }).catch(function (e) { ebox.appendChild(h("p", { class: "error", text: e.message })); });
    api("GET", "/api/templates").then(function (s) {
      clear(tbox).appendChild(h("h2", { text: "Approved Word templates" }));
      [["isra", "ISRA report template"], ["pt", "Grey Box PT report template"]].forEach(function (k) {
        var f = h("input", { type: "file", accept: ".docx" });
        tbox.appendChild(h("div", { class: "row", style: "margin:6px 0" }, h("strong", { text: k[1] }), badge(s[k[0]] ? "installed" : "missing", s[k[0]] ? "ok" : "bad"), h("span", { class: "muted small", text: s[k[0] + "_file"] || "" }),
          S.me.admin ? [f, h("button", { class: "btn small", text: "Replace", onclick: function () {
            if (!f.files[0]) return toast("Choose a .docx", true);
            var fd = new FormData(); fd.append("file", f.files[0]);
            api("POST", "/api/templates/" + k[0], fd).then(function () { toast("Template replaced"); setView("admin"); }).catch(function (e) { toast(e.message, true); });
          } })] : h("span", { class: "muted small", text: "(administrators only)" })));
      });
    }).catch(function (e) { toast(e.message, true); });
    var cbox = h("div", { class: "card" }, h("h2", { text: "PT vulnerability catalogue (guidance, never evidence)" }));
    v.appendChild(cbox);
    api("GET", "/api/catalogue").then(function (cat) {
      var t = h("table", { class: "data" }, h("tr", null, ["ID", "Name", "Aliases", "OWASP", "Status", "Version"].map(function (x) { return h("th", { text: x }); })));
      (cat.entries || []).forEach(function (e) {
        t.appendChild(h("tr", null, h("td", { class: "mono", text: e.id }), h("td", null, h("strong", { text: e.name }), h("div", { class: "small muted", text: e.recommendation_guidance || "" })),
          h("td", { class: "small", text: (e.aliases || []).join(", ") }), h("td", { text: e.owasp || "" }), h("td", null, badge(e.approval || "", e.approval === "approved" ? "ok" : "warn")), h("td", { text: e.version || "" })));
      });
      cbox.appendChild(t);
      var props = (cat.proposals || []).filter(function (p) { return p.state === "proposed"; });
      cbox.appendChild(h("h3", { text: "Pending proposals (" + props.length + ")" }));
      props.forEach(function (p) {
        cbox.appendChild(h("div", { class: "card compact" }, h("div", { class: "card-head" }, h("span", { class: "mono", text: p.proposal_id }), h("strong", { text: p.name }), h("span", { class: "muted small", text: "by " + p.proposed_by }),
          h("span", { class: "spacer" }), S.me.admin ? h("button", { class: "btn small primary", text: "Review & approve", onclick: function () { approveProposal(p); } }) : null),
          h("div", { class: "small", text: p.recommendation_guidance || "" }), h("div", { class: "small flag", text: p.note })));
      });
    }).catch(function (e) { toast(e.message, true); });
  }
  function approveProposal(p) {
    var entry = { name: p.name, aliases: [], owasp: p.owasp, risk_area: p.risk_area, description_guidance: "", impact_guidance: p.impact_guidance || "", recommendation_guidance: p.recommendation_guidance || "" };
    var ta = h("textarea", { class: "json", value: JSON.stringify(entry, null, 2) });
    openModal("Approve catalogue entry", [h("p", { class: "flag", text: "Remove application-specific facts, targets, credentials and ratings before approving." }), field("Entry (JSON)", ta)], function () {
      var e; try { e = JSON.parse(ta.value); } catch (x) { throw new Error("Invalid JSON"); }
      return api("POST", "/api/catalogue/proposals/" + p.proposal_id + "/approve", { entry: e }).then(function () { toast("Catalogue updated"); setView("admin"); });
    }, "Approve");
  }

  // ---------------------------------------------------------------------------
  // boot
  // ---------------------------------------------------------------------------
  // Inside Dataiku the URL helper must exist; give it up to 3 s to appear before the first call (not needed locally).
  function waitForBackendHelper() {
    var local = /^(localhost|127\.0\.0\.1)$/.test(location.hostname);
    return new Promise(function (resolve) {
      var t0 = Date.now();
      (function check() { if (local || backendFn() || Date.now() - t0 > 3000) resolve(); else setTimeout(check, 100); })();
    });
  }
  function boot() {
    $("mainnav").addEventListener("click", function (e) { var v = e.target.getAttribute && e.target.getAttribute("data-view"); if (v) setView(v); });
    $("evidence-close").onclick = closePanel;
    $("modal-close").onclick = closeModal; $("modal-cancel").onclick = closeModal; $("modal-ok").onclick = modalSubmit;
    document.addEventListener("keydown", function (e) { if (e.key === "Escape") { closeModal(); closePanel(); } });
    waitForBackendHelper().then(discoverBackend).then(function (me) {
      return api("GET", "/api/meta").then(function (meta) { return [me, meta]; });
    }).then(function (r) {
      S.me = r[0]; S.meta = r[1];
      $("user-badge").textContent = S.me.user;
      if (/admin/.test(location.search + location.hash)) { var ab = document.querySelector('[data-view="admin"]'); if (ab) ab.hidden = false; }
      render();
    }).catch(function (e) { clear($("view")).appendChild(h("div", { class: "card error", text: "Backend not reachable: " + e.message })); });
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot); else boot();
})();
