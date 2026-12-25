/* EstateIQ searchable, filterable lead pipeline */
(function () {
  'use strict';
  var EQ = window.EQ, U = EQ.utils, host = EQ.app.content(), user = EQ.app.user();
  var page = 1, pageSize = EQ.CONFIG.pageSize;
  var leadRequestSequence = 0, filtersOpen = false;
  var allLeads = [], users = [];
  var pageResult = { items: [], pagination: { page: 1, pageSize: pageSize, totalItems: 0, totalPages: 1 }, temperatureCounts: { All: 0, Hot: 0, Warm: 0, Cold: 0 } };
  var state = {
    temperature: U.param('temperature') || 'All',
    status: U.param('status') || '',
    q: U.param('q') || '',
    propertyType: U.param('propertyType') || '',
    source: U.param('source') || '',
    agentId: U.param('agentId') || '',
    sort: ['score', 'score-asc', 'budget'].includes(U.param('sort')) ? U.param('sort') : 'newest',
    // Phase 1 filters
    tagId: U.param('tagId') || '',
    campaignId: U.param('campaignId') || '',
    priority: U.param('priority') || '',
    doNotContact: U.param('dnc') || ''
  };
  if (['Hot', 'Warm', 'Cold'].indexOf(state.temperature) < 0) state.temperature = 'All';

  function userName(id) { var found = users.find(function (u) { return u.id === id; }); return found ? found.name : 'Unassigned'; }
  function slaBadge(lead) {
    if (lead.status !== 'New' || lead.lastContactAt) return '';
    var minutes = Math.floor((Date.now() - new Date(lead.createdAt).getTime()) / 60000);
    if (minutes < 15) return '';
    var label = minutes < 60 ? minutes + 'm'
      : minutes < 2880 ? Math.floor(minutes / 60) + 'h'
      : Math.floor(minutes / 1440) + 'd';
    return '<span class="pill pill-orange" title="New lead waiting without contact for ' + label + '">SLA ' + U.esc(label) + '</span>';
  }
  function row(lead) {
    var owner = userName(lead.agentId);
    var isOwner = !user || user.role === 'admin' || user.id === lead.agentId;
    return '<tr data-lead-row="' + U.esc(lead.id) + '">' +
      '<td><a class="lead-cell-link" title="' + U.esc(lead.email || lead.phone || '') + '" href="lead-detail.html?id=' + encodeURIComponent(lead.id) + '"><span class="lead-name">' + U.avatar(lead.name, lead.id) + '<span class="lead-name-copy"><strong>' + U.esc(lead.name) + '</strong><small>' + U.esc(lead.email || lead.phone || 'No contact details') + '</small></span></span></a></td>' +
      '<td><div class="property-cell"><img class="property-thumb" src="' + U.propertyImage(lead.propertyType) + '" alt="" loading="lazy"><span class="property-copy"><strong>' + U.esc(lead.propertyTitle || lead.propertyType) + '</strong><small>' + U.esc(lead.location) + ' · ' + U.esc(lead.purpose) + '</small></span></div></td>' +
      '<td><div class="rating">' + U.tempBadge(lead.temperature) + U.scoreBar(lead.score) + '</div>' +
      (lead.priority && lead.priority !== 'Normal' ? '<br><span class="pill ' + (lead.priority === 'Urgent' ? 'pill-red' : lead.priority === 'High' ? 'pill-orange' : 'pill-gray') + '">' + U.esc(lead.priority) + '</span>' : '') +
      (lead.doNotContact ? '<br><span class="pill pill-red" title="Outbound messages and drafts are blocked">' + EQ.icon('ban-fill') + 'DNC</span>' : '') +
      (slaBadge(lead) ? '<br>' + slaBadge(lead) : '') + '</td>' +
      '<td><select class="form-select lead-status-select" data-action="status" data-id="' + U.esc(lead.id) + '" aria-label="Change stage for ' + U.esc(lead.name) + '"' + (!isOwner ? ' disabled' : '') + '>' + EQ.CONFIG.options.statuses.map(function (status) { return '<option' + (lead.status === status ? ' selected' : '') + '>' + U.esc(status) + '</option>'; }).join('') + '</select></td>' +
      '<td><span class="owner-cell">' + U.avatar(owner, lead.agentId, 'sm') + '<span>' + U.esc(owner.split(' ')[0]) + '</span></span></td>' +
      '<td><strong class="table-money">' + U.formatBudget(lead.budgetMin, lead.budgetMax).replace(' – PKR ', '–') + '</strong><small class="d-block text-muted">Added ' + U.formatShortDate(lead.createdAt) + '</small></td>' +
      '<td><div class="dropdown"><button class="table-action" type="button" data-bs-toggle="dropdown" aria-expanded="false" aria-label="Lead actions">' + EQ.icon('three-dots-vertical') + '</button><ul class="dropdown-menu dropdown-menu-end"><li><a class="dropdown-item" href="lead-detail.html?id=' + encodeURIComponent(lead.id) + '">' + EQ.icon('person-lines-fill') + ' View profile</a></li><li><a class="dropdown-item" href="lead-form.html?id=' + encodeURIComponent(lead.id) + '">' + EQ.icon('pencil-square') + ' Edit lead</a></li><li><hr class="dropdown-divider"></li><li><button class="dropdown-item text-danger" type="button" data-action="delete" data-id="' + U.esc(lead.id) + '"' + (!isOwner ? ' disabled' : '') + '>' + EQ.icon('trash3-fill') + ' Delete lead</button></li></ul></div></td>' +
      '</tr>';
  }
  function filtersFor(pageNumber, size) {
    return {
      temperature: state.temperature === 'All' ? '' : state.temperature,
      status: state.status,
      q: state.q,
      propertyType: state.propertyType,
      source: state.source,
      agentId: state.agentId,
      tagId: state.tagId,
      campaignId: state.campaignId,
      priority: state.priority,
      doNotContact: state.doNotContact,
      sort: state.sort,
      page: pageNumber,
      pageSize: size
    };
  }
  function loadLeads() {
    var requestId = ++leadRequestSequence;
    return EQ.api.getLeadsPage(filtersFor(page, pageSize)).then(function (result) {
      if (requestId !== leadRequestSequence) return result;
      pageResult = result;
      page = result.pagination.page;
      allLeads = result.items;
      render();
      return result;
    }).catch(function (err) {
      if (requestId !== leadRequestSequence) return null;
      host.innerHTML = '<div class="card-panel">' + U.emptyState({ title: 'Leads could not load', text: err.message }) + '</div>';
      return null;
    });
  }
  function leadExportColumns() {
    return [
      { label: 'Lead ID', value: function (x) { return x.id; } }, { label: 'Name', value: function (x) { return x.name; } },
      { label: 'Email', value: function (x) { return x.email; } }, { label: 'Phone', value: function (x) { return x.phone; } },
      { label: 'Property type', value: function (x) { return x.propertyType; } }, { label: 'Property interest', value: function (x) { return x.propertyTitle; } },
      { label: 'Location', value: function (x) { return x.location; } }, { label: 'Budget min (PKR)', value: function (x) { return x.budgetMin; } },
      { label: 'Budget max (PKR)', value: function (x) { return x.budgetMax; } }, { label: 'Score', value: function (x) { return x.score; } },
      { label: 'Temperature', value: function (x) { return x.temperature; } }, { label: 'Stage', value: function (x) { return x.status; } },
      { label: 'Source', value: function (x) { return x.source; } }, { label: 'Owner', value: function (x) { return userName(x.agentId); } },
      { label: 'Created', value: function (x) { return U.formatDate(x.createdAt); } }
    ];
  }
  function render() {
    var keepSearchFocus = document.activeElement && document.activeElement.id === 'leadSearch';
    var searchCursor = keepSearchFocus ? document.activeElement.selectionStart : null;
    var counts = pageResult.temperatureCounts || { All: 0, Hot: 0, Warm: 0, Cold: 0 };
    var rows = allLeads;
    var shown = rows;
    var agentOptions = users.filter(function (x) { return x.role === 'agent'; });
    var leadTags = (EQ.crm && EQ.crm.tags) || [];
    var campaignOptions = (EQ.crm && EQ.crm.campaigns) || [];
    var extraCount = ['agentId','propertyType','source','tagId','campaignId','priority','doNotContact'].filter(key => state[key]).length;
    var filtered = extraCount || state.status || state.q || state.temperature !== 'All';
    host.innerHTML = '<section class="card-panel table-card lead-list">' +
      '<div class="table-head">' +
      '<div class="segmented-tabs" role="group" aria-label="Filter leads by temperature">' + ['All', 'Hot', 'Warm', 'Cold'].map(function (t) { var icons = { Hot: 'fire', Warm: 'thermometer-half', Cold: 'snow' }; return '<button type="button" class="seg-tab' + (state.temperature === t ? ' active' : '') + '" data-temp="' + t + '" aria-pressed="' + (state.temperature === t) + '">' + (t === 'All' ? 'All leads' : EQ.icon(icons[t]) + U.esc(t)) + '<span class="tab-count">' + (counts[t] || 0) + '</span></button>'; }).join('') + '</div></div>' +
      '<div class="filter-row"><div class="filter-search"><span>' + EQ.icon('search') + '</span><input class="form-control" aria-label="Search this list" id="leadSearch" type="search" placeholder="Search name, location, phone..." value="' + U.esc(state.q) + '"></div>' +
      '<select class="form-select" id="statusFilter" aria-label="Filter by stage"><option value="">All stages</option>' + EQ.CONFIG.options.statuses.map(function (x) { return '<option value="' + U.esc(x) + '"' + (state.status === x ? ' selected' : '') + '>' + U.esc(x) + '</option>'; }).join('') + '</select>' +
      '<select class="form-select sort-filter" id="sortFilter" aria-label="Sort leads"><option value="newest"' + (state.sort === 'newest' ? ' selected' : '') + '>Newest first</option><option value="score"' + (state.sort === 'score' ? ' selected' : '') + '>Highest score</option><option value="score-asc"' + (state.sort === 'score-asc' ? ' selected' : '') + '>Lowest score</option><option value="budget"' + (state.sort === 'budget' ? ' selected' : '') + '>Highest budget</option></select>' +
      '<button type="button" class="btn btn-outline-primary" id="moreFilters" aria-controls="extraFilters" aria-expanded="' + filtersOpen + '">Filters' + (extraCount ? ' (' + extraCount + ')' : '') + ' ' + EQ.icon('chevron-down') + '</button>' +
      (filtered ? '<a class="section-link" href="leads.html">Clear filters</a>' : '') +
      '</div><div id="extraFilters" class="filter-row"' + (filtersOpen ? '' : ' hidden') + '>' +
      '<select class="form-select" id="propertyFilter" aria-label="Filter by property type"><option value="">All property types</option>' + EQ.CONFIG.options.propertyTypes.map(function (x) { return '<option value="' + U.esc(x) + '"' + (state.propertyType === x ? ' selected' : '') + '>' + U.esc(x) + '</option>'; }).join('') + '</select>' +
      '<select class="form-select" id="sourceFilter" aria-label="Filter by source"><option value="">All sources</option>' + EQ.CONFIG.options.sources.map(function (x) { return '<option value="' + U.esc(x) + '"' + (state.source === x ? ' selected' : '') + '>' + U.esc(x) + '</option>'; }).join('') + '</select>' +
      (user.role === 'admin' ? '<select class="form-select" id="agentFilter" aria-label="Filter by owner"><option value="">All agents</option>' + agentOptions.map(function (x) { return '<option value="' + U.esc(x.id) + '"' + (state.agentId === x.id ? ' selected' : '') + '>' + U.esc(x.name) + '</option>'; }).join('') + '</select>' : '') +
      (leadTags.length ? '<select class="form-select" id="tagFilter" aria-label="Filter by tag"><option value="">All tags</option>' + leadTags.map(function (t) { return '<option value="' + U.esc(t.id) + '"' + (state.tagId === t.id ? ' selected' : '') + '>' + U.esc(t.name) + '</option>'; }).join('') + '</select>' : '') +
      (campaignOptions.length ? '<select class="form-select" id="campaignFilter" aria-label="Filter by campaign"><option value="">All campaigns</option>' + campaignOptions.map(function (c) { return '<option value="' + U.esc(c.id) + '"' + (state.campaignId === c.id ? ' selected' : '') + '>' + U.esc(c.name) + '</option>'; }).join('') + '</select>' : '') +
      '<select class="form-select" id="priorityFilter" aria-label="Filter by priority"><option value="">All priorities</option>' + ['Urgent', 'High', 'Normal', 'Low'].map(function (x) { return '<option value="' + x + '"' + (state.priority === x ? ' selected' : '') + '>' + x + '</option>'; }).join('') + '</select>' +
      '<select class="form-select" id="dncFilter" aria-label="Filter by do-not-contact"><option value="">All contact settings</option><option value="true"' + (state.doNotContact === 'true' ? ' selected' : '') + '>Do not contact</option><option value="false"' + (state.doNotContact === 'false' ? ' selected' : '') + '>DNC off</option></select>' +
      '</div>' +
      '<div class="table-responsive"><table class="table data-table align-middle"><thead><tr><th>Lead</th><th>Property interest</th><th>Rating</th><th>Stage</th><th>Owner</th><th>Budget / added</th><th><span class="visually-hidden">Actions</span></th></tr></thead><tbody>' + (shown.length ? shown.map(row).join('') : '<tr><td colspan="7"><div class="empty-state"><div class="empty-icon">' + EQ.icon('search') + '</div><h6>No leads match these filters</h6><p>Try clearing a filter or add a new prospect to your pipeline.</p><a class="btn btn-primary btn-sm mt-2" href="lead-form.html">' + EQ.icon('plus-lg') + 'Add a lead</a></div></td></tr>') + '</tbody></table></div>' +
      '<div class="table-footer"><div id="paginationNav" class="pagination-area"></div></div></section>';

    document.getElementById('moreFilters').addEventListener('click', function () {
      filtersOpen = !filtersOpen;
      this.setAttribute('aria-expanded', String(filtersOpen));
      document.getElementById('extraFilters').hidden = !filtersOpen;
    });
    U.renderPagination(document.getElementById('paginationNav'), { page: page, pageSize: pageSize, total: pageResult.pagination.totalItems }, function (next) { page = next; loadLeads(); });
    U.qsa('[data-temp]', host).forEach(function (button) { button.addEventListener('click', function () { state.temperature = button.dataset.temp; page = 1; U.setParams({ temperature: state.temperature === 'All' ? '' : state.temperature }); loadLeads(); }); });
    var search = document.getElementById('leadSearch');
    search.addEventListener('input', U.debounce(function () { state.q = search.value.trim(); page = 1; U.setParams({ q: state.q }); loadLeads(); }, 180));
    document.getElementById('statusFilter').addEventListener('change', function () { state.status = this.value; page = 1; U.setParams({ status: state.status }); loadLeads(); });
    document.getElementById('propertyFilter').addEventListener('change', function () { state.propertyType = this.value; U.setParams({ propertyType: state.propertyType }); page = 1; loadLeads(); });
    document.getElementById('sourceFilter').addEventListener('change', function () { state.source = this.value; page = 1; U.setParams({ source: state.source }); loadLeads(); });
    document.getElementById('sortFilter').addEventListener('change', function () { state.sort = this.value; U.setParams({ sort: state.sort }); page = 1; loadLeads(); });
    var agentFilter = document.getElementById('agentFilter');
    if (agentFilter) agentFilter.addEventListener('change', function () { state.agentId = this.value; U.setParams({ agentId: state.agentId }); page = 1; loadLeads(); });
    var tagFilter = document.getElementById('tagFilter');
    if (tagFilter) tagFilter.addEventListener('change', function () { state.tagId = this.value; page = 1; U.setParams({ tagId: state.tagId }); loadLeads(); });
    var campaignFilter = document.getElementById('campaignFilter');
    if (campaignFilter) campaignFilter.addEventListener('change', function () { state.campaignId = this.value; page = 1; U.setParams({ campaignId: state.campaignId }); loadLeads(); });
    document.getElementById('priorityFilter').addEventListener('change', function () { state.priority = this.value; page = 1; U.setParams({ priority: state.priority }); loadLeads(); });
    document.getElementById('dncFilter').addEventListener('change', function () { state.doNotContact = this.value; page = 1; U.setParams({ dnc: state.doNotContact }); loadLeads(); });
    document.getElementById('exportLeads').onclick = function () {
      var exportButton = this;
      U.setLoading(exportButton, true, 'Preparing CSV...');
      EQ.api.getLeadsPage(filtersFor(1, U.MAX_EXPORT_ROWS)).then(function (result) {
        U.setLoading(exportButton, false);
        var exported = U.exportCSV('estateiq-leads.csv', leadExportColumns(), result.items);
        var total = Number(result.pagination.totalItems || result.items.length);
        if (total > exported.exportedRows) {
          U.toast('Export limited to the first ' + U.formatNumber(exported.exportedRows) + ' of ' + U.formatNumber(total) + ' matching leads. Refine the filters to export fewer rows.', 'warning');
        } else {
          U.toast('Your filtered leads have been exported as CSV (' + U.formatNumber(exported.exportedRows) + ' rows).', 'success');
        }
      }).catch(function (err) {
        U.setLoading(exportButton, false);
        U.toast('Lead export failed: ' + err.message, 'danger');
      });
    };
    if (keepSearchFocus) {
      var nextSearch = document.getElementById('leadSearch');
      if (nextSearch) {
        nextSearch.focus();
        if (typeof searchCursor === 'number') nextSearch.setSelectionRange(searchCursor, searchCursor);
      }
    }
  }

  U.on(host, 'change', '[data-action="status"]', function (event, select) {
    var id = select.dataset.id, newStatus = select.value, lead = allLeads.find(function (x) { return x.id === id; });
    if (!lead) return;
    var old = lead.status;
    EQ.api.updateLead(id, { status: newStatus }).then(function () {
      U.toast('Stage updated to ' + newStatus + '.', 'success');
      loadLeads();
    }).catch(function (err) { select.value = old; U.toast(err.message, 'danger'); });
  });
  U.on(host, 'click', '[data-action="delete"]', function (event, button) {
    var lead = allLeads.find(function (x) { return x.id === button.dataset.id; });
    if (!lead) return;
    U.confirm({ title: 'Delete this lead?', message: 'This permanently removes ' + lead.name + ' and its follow-ups. Leads with an installment plan or payment history cannot be deleted so financial records stay intact.', variant: 'danger', confirmText: 'Delete lead' }).then(function (ok) {
      if (!ok) return;
      EQ.api.deleteLead(lead.id).then(function () { U.toast('Lead deleted.', 'success'); loadLeads(); }).catch(function (err) { U.toast(err.message, 'danger'); });
    });
  });

  EQ.app.setHeading('Leads', '');
  EQ.app.setActions('<button class="btn btn-outline-primary" type="button" id="importCsvButton">' + EQ.icon('arrow-up') + 'Import CSV</button><button class="btn btn-outline-primary" type="button" id="exportLeads">' + EQ.icon('download') + 'Export CSV</button><a class="btn btn-primary" href="lead-form.html">' + EQ.icon('plus-lg') + 'New lead</a>');
  var importButton = document.getElementById('importCsvButton');
  var importInput = document.createElement('input');
  importInput.type = 'file';
  importInput.accept = '.csv,text/csv';
  importInput.style.display = 'none';
  document.body.appendChild(importInput);
  if (importButton) importButton.addEventListener('click', function () { importInput.click(); });
  importInput.addEventListener('change', function () {
    var file = importInput.files && importInput.files[0];
    importInput.value = '';
    if (!file) return;
    var reader = new FileReader();
    reader.onload = function () {
      var table = U.parseCSV(String(reader.result || ''));
      if (table.length < 2) { U.toast('This CSV has no data rows.', 'warning'); return; }
      var header = table[0].map(function (h) { return String(h).toLowerCase().replace(/[^a-z0-9]/g, ''); });
      var mapped = table.slice(1).filter(function (r) { return r.some(function (c) { return String(c).trim(); }); }).map(function (r) {
        var cells = {};
        header.forEach(function (h, i) { if (h) cells[h] = r[i] == null ? '' : String(r[i]).trim(); });
        return {
          name: cells.name || cells.leadname || '',
          email: cells.email || '',
          phone: cells.phone || '',
          source: cells.source || 'Referral',
          propertyType: cells.propertytype || 'House',
          propertyTitle: cells.propertyinterest || cells.propertytitle || '',
          location: cells.location || '',
          budgetMin: Number(String(cells.budgetmin || cells.budgetminpkr || '0').replace(/[^\d.]/g, '')) || 0,
          budgetMax: Number(String(cells.budgetmax || cells.budgetmaxpkr || '0').replace(/[^\d.]/g, '')) || 0,
          purpose: cells.purpose || 'Buy',
          timeline: cells.timeline || '1-3 Months',
          status: cells.stage || cells.status || 'New',
          notes: cells.notes || ''
        };
      }).filter(function (row) { return row.name || row.phone || row.email; });
      if (!mapped.length) { U.toast('No usable rows found — the CSV needs a name, phone or email column.', 'warning'); return; }
      U.setLoading(importButton, true, 'Importing...');
      EQ.api.importLeads({ rows: mapped }).then(function (result) {
        U.setLoading(importButton, false);
        var skipped = (result.skipped || []).length;
        U.toast('Imported ' + result.imported + ' lead' + (result.imported === 1 ? '' : 's') + (skipped ? '; ' + skipped + ' skipped as duplicates or invalid.' : '.'), skipped ? 'warning' : 'success');
        loadLeads();
      }).catch(function (err) {
        U.setLoading(importButton, false);
        U.toast(err.message || 'Import failed.', 'danger');
      });
    };
    reader.readAsText(file);
  });
  EQ.app.ready.then(function () { return EQ.api.getUsers(); }).then(function (rows) { users = rows; return loadLeads(); }).catch(function (err) { host.innerHTML = '<div class="card-panel">' + U.emptyState({ title: 'Leads could not load', text: err.message }) + '</div>'; });
})();
