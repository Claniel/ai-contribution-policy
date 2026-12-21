// AI contribution policy index: lookup, filters and table. No dependencies.
(function () {
  "use strict";

  var ORDER = ["forbids", "disclosure", "allowed", "agents", "unclear", "none"];
  var LABEL = {
    forbids: "forbids", disclosure: "disclosure", allowed: "allowed",
    agents: "agent rules", unclear: "unclear", none: "none found"
  };
  var MEANING = {
    forbids: "This project does not accept contributions made with AI tools.",
    disclosure: "AI help is allowed, but you must say that you used it.",
    allowed: "AI help is allowed, with rules about review and responsibility.",
    agents: "No written AI rule, but there are instructions for coding agents.",
    unclear: "AI is mentioned, but no clear rule was found. Read the lines.",
    none: "No AI rule was found in the contribution files."
  };
  var PAGE = 100;

  var state = { data: null, repos: [], query: "", verdicts: new Set(ORDER), lang: "", sort: "stars", shown: PAGE };
  var $ = function (id) { return document.getElementById(id); };

  function esc(text) {
    return String(text == null ? "" : text).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function safeUrl(url) {
    return typeof url === "string" && /^https:\/\//i.test(url) ? url : null;
  }
  function stars(n) {
    n = Number(n) || 0;
    if (n >= 1000) return (n >= 100000 ? Math.round(n / 1000) : (n / 1000).toFixed(1).replace(/\.0$/, "")) + "k";
    return String(n);
  }
  function normalise(q) {
    q = (q || "").trim().toLowerCase();
    q = q.replace(/^(?:https?:\/\/)?(?:www\.)?github\.com\//, "").replace(/\.git$/, "").replace(/[?#].*$/, "");
    var parts = q.split("/").filter(Boolean);
    return parts.length >= 2 && /^[\w.-]+$/.test(parts[0]) ? parts[0] + "/" + parts[1] : q;
  }

  function pill(verdict) {
    return '<span class="pill v-' + esc(verdict) + '">' + esc(LABEL[verdict] || verdict) + "</span>";
  }
  function quote(e, verdict) {
    var url = safeUrl(e.url);
    var where = e.line ? "L" + e.line : (e.curated ? "policy" : "page");
    var ln = url
      ? '<a class="ln" href="' + esc(url) + '" title="Open this line">' + esc(where) + "</a>"
      : '<span class="ln">' + esc(where) + "</span>";
    var src = e.file ? '<span class="src">' + esc(e.file.replace(/^https?:\/\//, "")) + "</span>" : "";
    return '<blockquote class="quote v-' + esc(e.signal || verdict) + '">' + ln + "<q>" + esc(e.text) + "</q>" + src + "</blockquote>";
  }

  function matches(r, q) {
    if (!q) return true;
    var hay = (r.repo + " " + (r.description || "") + " " + (r.language || "")).toLowerCase();
    return q.split(/\s+/).every(function (w) { return hay.indexOf(w) !== -1; });
  }

  function filtered() {
    var q = normalise(state.query);
    var list = state.repos.filter(function (r) {
      return state.verdicts.has(r.verdict) && (!state.lang || r.language === state.lang) && matches(r, q);
    });
    var rank = {};
    ORDER.forEach(function (v, i) { rank[v] = i; });
    if (state.sort === "name") list.sort(function (a, b) { return a.repo.toLowerCase() < b.repo.toLowerCase() ? -1 : 1; });
    else if (state.sort === "strict") list.sort(function (a, b) { return rank[a.verdict] - rank[b.verdict] || b.stars - a.stars; });
    else list.sort(function (a, b) { return b.stars - a.stars; });
    if (q.indexOf("/") > 0) {
      // an exact owner/repo goes first
      list.sort(function (a, b) { return (b.repo.toLowerCase() === q) - (a.repo.toLowerCase() === q); });
    }
    return list;
  }

  function row(r) {
    var parts = r.repo.split("/");
    var ev = r.evidence || [];
    var evidence;
    if (ev.length) {
      evidence = quote(ev[0], r.verdict);
      if (ev.length > 1) {
        evidence += "<details><summary>" + (ev.length - 1) + " more line" + (ev.length > 2 ? "s" : "") + "</summary>" +
          ev.slice(1).map(function (e) { return quote(e, r.verdict); }).join("") + "</details>";
      }
    } else {
      var n = (r.files_checked || []).length;
      evidence = '<span class="nothing">Nothing about AI in ' + n + " file" + (n === 1 ? "" : "s") + " checked.</span>";
    }
    var extra = "";
    if (r.mixed) extra += '<span class="limits">with limits</span>';
    if (r.agent_prs) extra += '<span class="closed" title="' + esc(r.agent_prs.text) + '">no AI agent PRs</span>';
    if (r.closed) extra += '<span class="closed">takes no outside pull requests</span>';
    if (r.archived) extra += '<span class="closed">archived</span>';
    return "<tr>" +
      '<td class="repo"><a href="https://github.com/' + esc(r.repo) + '"><span class="owner">' + esc(parts[0]) + "/</span>" + esc(parts[1]) + "</a>" +
      (r.language ? '<span class="lang">' + esc(r.language) + "</span>" : "") +
      (r.description ? '<span class="desc">' + esc(r.description) + "</span>" : "") + "</td>" +
      '<td class="verdict">' + pill(r.verdict) + extra + "</td>" +
      '<td class="evidence">' + evidence + "</td>" +
      '<td class="stars">' + stars(r.stars) + "</td>" +
      '<td class="checked"><time datetime="' + esc(r.checked) + '">' + esc(r.checked) + "</time></td>" +
      "</tr>";
  }

  function renderTable() {
    var list = filtered();
    var shown = list.slice(0, state.shown);
    $("rows").innerHTML = shown.length
      ? shown.map(row).join("")
      : '<tr><td class="empty" colspan="5">No repository matches. Clear the search or turn on more verdicts, or check it from your terminal with <code>ai-contribution-policy check ' + esc(normalise(state.query) || "owner/repo") + "</code>.</td></tr>";
    $("count").textContent = list.length === state.repos.length
      ? "Showing " + Math.min(state.shown, list.length) + " of " + list.length + " repositories."
      : list.length + " of " + state.repos.length + " repositories match. Showing " + Math.min(state.shown, list.length) + ".";
    var more = $("more");
    more.hidden = list.length <= state.shown;
    more.textContent = "Show " + Math.min(PAGE, list.length - state.shown) + " more";
  }

  function renderAnswer() {
    var box = $("answer");
    var q = normalise(state.query);
    if (!state.data) return;
    if (!q) {
      var example = state.repos.filter(function (r) { return r.verdict === "forbids" && r.evidence && r.evidence.length; })[0] ||
        state.repos.filter(function (r) { return r.evidence && r.evidence.length; })[0];
      box.innerHTML = example ? card(example, true) : "";
      return;
    }
    var exact = state.repos.filter(function (r) { return r.repo.toLowerCase() === q; })[0];
    if (exact) { box.innerHTML = card(exact, false); return; }
    if (q.indexOf("/") > 0) {
      box.innerHTML = '<div class="card v-none"><div class="card-head"><span class="card-repo">' + esc(q) + "</span></div>" +
        '<p class="card-meaning">This repository is not in the index yet. Check it now from your terminal:</p>' +
        '<div class="cmd"><code id="cmd-one">pipx run --spec git+https://github.com/Claniel/ai-contribution-policy ai-contribution-policy check ' +
        esc(q) + '</code><button type="button" class="copy" data-copy="cmd-one">Copy</button></div></div>';
      return;
    }
    box.innerHTML = "";
  }

  function card(r, example) {
    var ev = (r.evidence || []).slice(0, 2);
    var agent = r.agent_prs;
    if (agent && !ev.some(function (e) { return e.line === agent.line && e.text === agent.text; })) {
      ev.push({ url: agent.url, line: agent.line, file: agent.file, text: agent.text, signal: "agents" });
    }
    return '<article class="card v-' + esc(r.verdict) + '" aria-label="' + esc(r.repo) + '">' +
      '<div class="card-head"><a class="card-repo" href="https://github.com/' + esc(r.repo) + '">' + esc(r.repo) + "</a>" +
      pill(r.verdict) + (r.mixed ? '<span class="limits">with limits</span>' : "") + "</div>" +
      '<p class="card-meaning">' + (example ? "For example: " : "") + esc(MEANING[r.verdict] || "") +
      (agent ? " AI agents may not open the pull request or post for you here: a person has to do it." : "") + "</p>" +
      ev.map(function (e) { return quote(e, r.verdict); }).join("") +
      '<p class="extra small">Checked ' + esc(r.checked) + ". Open the line to read it in context.</p></article>";
  }

  function renderChips() {
    var counts = state.data.counts || {};
    $("verdict-filters").innerHTML = ORDER.map(function (v) {
      return '<button type="button" class="chip v-' + v + '" data-verdict="' + v + '" aria-pressed="' + state.verdicts.has(v) + '">' +
        '<span class="dot" aria-hidden="true"></span>' + esc(LABEL[v]) + ' <span class="n">' + (counts[v] || 0) + "</span></button>";
    }).join("");
  }

  function renderSummary() {
    var d = state.data, c = d.counts || {};
    var policies = (c.forbids || 0) + (c.disclosure || 0) + (c.allowed || 0);
    $("summary").textContent = d.total + " popular repositories, checked " + (d.generated || "").slice(0, 10) + ". " +
      policies + " have a written AI rule: " + (c.forbids || 0) + " forbid AI contributions, " + (c.disclosure || 0) +
      " require disclosure and " + (c.allowed || 0) + " allow AI with rules. " + (c.agents || 0) +
      " more have instructions for coding agents only.";
  }

  function fillLanguages() {
    var seen = {};
    state.repos.forEach(function (r) { if (r.language) seen[r.language] = (seen[r.language] || 0) + 1; });
    var langs = Object.keys(seen).sort(function (a, b) { return seen[b] - seen[a] || (a < b ? -1 : 1); });
    $("lang").insertAdjacentHTML("beforeend", langs.map(function (l) {
      return '<option value="' + esc(l) + '">' + esc(l) + " (" + seen[l] + ")</option>";
    }).join(""));
  }

  function update() {
    state.shown = PAGE;
    renderAnswer();
    renderTable();
  }

  function readHash() {
    var m = /(?:^#|&)repo=([^&]+)/.exec(location.hash);
    if (m) {
      state.query = decodeURIComponent(m[1]);
      $("q").value = state.query;
    }
  }

  // events
  var timer;
  $("q").addEventListener("input", function (e) {
    clearTimeout(timer);
    timer = setTimeout(function () {
      state.query = e.target.value;
      var q = normalise(state.query);
      if (history.replaceState) history.replaceState(null, "", q.indexOf("/") > 0 ? "#repo=" + encodeURIComponent(q) : location.pathname);
      update();
    }, 120);
  });
  $("verdict-filters").addEventListener("click", function (e) {
    var b = e.target.closest("[data-verdict]");
    if (!b) return;
    var v = b.getAttribute("data-verdict");
    if (state.verdicts.has(v)) state.verdicts.delete(v); else state.verdicts.add(v);
    b.setAttribute("aria-pressed", state.verdicts.has(v));
    state.shown = PAGE;
    renderTable();
  });
  $("lang").addEventListener("change", function (e) { state.lang = e.target.value; state.shown = PAGE; renderTable(); });
  $("sort").addEventListener("change", function (e) { state.sort = e.target.value; renderTable(); });
  $("more").addEventListener("click", function () { state.shown += PAGE; renderTable(); });
  document.addEventListener("click", function (e) {
    var b = e.target.closest(".copy");
    if (!b) return;
    var el = $(b.getAttribute("data-copy"));
    if (!el || !navigator.clipboard) return;
    navigator.clipboard.writeText(el.textContent).then(function () {
      b.textContent = "Copied";
      b.setAttribute("data-done", "");
      setTimeout(function () { b.textContent = "Copy"; b.removeAttribute("data-done"); }, 1600);
    });
  });

  // templates for maintainers
  Array.prototype.forEach.call(document.querySelectorAll("code[data-src]"), function (el) {
    fetch(el.getAttribute("data-src")).then(function (r) { return r.ok ? r.text() : Promise.reject(r.status); })
      .then(function (t) { el.textContent = t; })
      .catch(function () { el.textContent = "Could not load the template. Find it in the templates folder of the repository."; });
  });

  readHash();
  fetch("data/index.json")
    .then(function (r) { return r.ok ? r.json() : Promise.reject(new Error("HTTP " + r.status)); })
    .then(function (data) {
      state.data = data;
      state.repos = (data.repos || []).filter(function (r) { return r && typeof r.repo === "string" && r.repo.indexOf("/") > 0; });
      renderSummary();
      renderChips();
      fillLanguages();
      update();
    })
    .catch(function (err) {
      $("summary").textContent = "The index could not be loaded (" + err.message + "). Download it from data/index.json or use the command line tool.";
    });
})();
