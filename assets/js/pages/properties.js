/* Property inventory: add/edit, images, availability, filters and matching readiness. */
(function () {
  'use strict';
  var EQ = window.EQ, U = EQ.utils, host = EQ.app.content(), user = EQ.app.user();
  var gallery = true;
  var properties = [], filters = { q: '', status: '', propertyType: '' }, editing = null, isAdmin = user.role === 'admin';

  function options(items, selected, placeholder) {
    return (placeholder ? '<option value="">' + U.esc(placeholder) + '</option>' : '') + items.map(function (item) {
      return '<option value="' + U.esc(item) + '"' + (selected === item ? ' selected' : '') + '>' + U.esc(item) + '</option>';
    }).join('');
  }
  function val(id) { var el = document.getElementById(id); return el ? String(el.value || '').trim() : ''; }
  function numberVal(id) { var value = val(id); return value === '' ? null : Number(value); }
  function propTitle(p) { return p.propertyTitle || p.title || 'Untitled property'; }
  function propImage(p) { return p.imageUrl || U.propertyImage(p.propertyType); }
  function propFeatures(p) { return Array.isArray(p.features) ? p.features.join(', ') : String(p.features || ''); }

  function knowledgeButton(p) {
    return '<button type="button" class="btn btn-light btn-sm" data-excerpts="' + U.esc(p.id) + '">Sources</button>';
  }

  function showExcerpts(id) {
    var property = properties.find(function (p) { return p.id === id; });
    var panel = document.getElementById('sourcePanel');
    panel.hidden = false;
    panel.innerHTML = '<div class="section-heading"><h2 class="section-title">' + U.esc(propTitle(property)) +
      '</h2><button class="btn btn-light btn-sm" id="closeSources">Close</button></div>' +
      '<div id="sourceList"></div>' + (isAdmin ? '<form id="sourceForm"><label class="form-label d-block">Document and page' +
      '<input class="form-control" maxlength="250" required id="sourceName"></label>' +
      '<label class="form-label d-block">Approved excerpt<textarea class="form-control" rows="3" maxlength="2000" required id="sourceText"></textarea></label>' +
      '<button class="btn btn-primary btn-sm">Approve excerpt</button></form>' : '');
    panel.scrollIntoView({ block: 'start' });
    panel.querySelector('#closeSources').onclick = function () { panel.hidden = true; };
    function renderSources(rows) {
      panel.querySelector('#sourceList').innerHTML = rows.map(function (row) {
        return '<div class="border-top py-3"><strong>' + U.esc(row.source) + '</strong><p class="lead-notes-text">' +
          U.esc(row.text) + '</p><small>' + U.esc(row.approvedBy || '') + ' · ' + U.esc(U.formatDateTime(row.approvedAt)) +
          '</small>' + (isAdmin ? ' <button class="btn btn-light btn-sm" data-withdraw="' + U.esc(row.id) +
          '">Withdraw</button>' : '') + '</div>';
      }).join('') || '<p>No approved excerpts.</p>';
      U.qsa('[data-withdraw]', panel).forEach(function (button) {
        button.onclick = function () { EQ.api.excerpts(id, null, button.dataset.withdraw).then(renderSources).catch(fail); };
      });
    }
    function fail(err) { U.toast(err.message, 'danger'); }
    if (isAdmin) panel.querySelector('form').onsubmit = function (event) {
      event.preventDefault();
      var form = event.target;
      EQ.api.excerpts(id, { source: val('sourceName'), text: val('sourceText') }).then(function (rows) {
        form.reset();
        renderSources(rows);
      }).catch(fail);
    };
    EQ.api.excerpts(id).then(renderSources).catch(fail);
  }

  function listing(p) {
    var features = [p.propertyType, p.purpose, p.size ? p.size + ' ' + (p.sizeUnit || 'sqft') : '', p.bedrooms ? p.bedrooms + ' beds' : ''];
    return '<article class="listing"><img src="' + U.esc(propImage(p)) + '" loading="lazy" alt="">' +
      '<div class="listing-body"><div class="listing-price"><strong>' + U.formatCurrency(p.price || 0, true) + '</strong>' +
      '<span class="pill ' + (p.status === 'Available' ? 'pill-green' : p.status === 'Reserved' ? 'pill-orange' : 'pill-gray') + '">' + U.esc(p.status || 'Available') + '</span></div>' +
      '<h2 class="section-title">' + U.esc(propTitle(p)) + '</h2><p>' + U.esc(p.location) + '</p>' +
      '<small>' + U.esc(features.filter(Boolean).join(' · ')) + '</small>' +
      (propFeatures(p) ? '<p class="mt-2">' + U.esc(propFeatures(p)) + '</p>' : '') +
      '<footer>' + knowledgeButton(p) + (isAdmin ? '<button type="button" class="btn btn-light btn-sm" data-edit="' + U.esc(p.id) + '">Edit</button>' +
        '<button type="button" class="btn btn-light btn-sm text-danger" data-delete="' + U.esc(p.id) + '">Delete</button>' : '') + '</footer>' +
      '</div></article>';
  }

  function row(p) {
    return '<tr>' +
      '<td><div class="property-cell"><img class="property-thumb" src="' + U.esc(propImage(p)) + '" alt="" loading="lazy"><span class="property-copy"><strong>' + U.esc(propTitle(p)) + '</strong><small>' + U.esc(p.propertyType) + ' · ' + U.esc(p.purpose || 'Buy') + '</small></span></div></td>' +
      '<td>' + U.esc(p.location) + '</td><td class="nowrap"><strong>' + U.formatCurrency(p.price || 0, true) + '</strong></td>' +
      '<td>' + (p.size != null ? U.esc(p.size + ' ' + (p.sizeUnit || 'sqft')) : '—') + (p.bedrooms != null ? '<small class="d-block text-muted">' + U.esc(p.bedrooms) + ' beds</small>' : '') + '</td>' +
      '<td><span class="pill ' + (p.status === 'Available' ? 'pill-green' : p.status === 'Reserved' ? 'pill-orange' : 'pill-gray') + '">' + U.esc(p.status || 'Available') + '</span></td>' +
      '<td>' + knowledgeButton(p) + (isAdmin ? '<div class="d-flex gap-1"><button class="btn btn-light btn-sm" type="button" data-edit="' + U.esc(p.id) + '">Edit</button><button class="btn btn-light btn-sm text-danger" type="button" data-delete="' + U.esc(p.id) + '">Delete</button></div>' : '<span class="text-muted">View only</span>') + '</td></tr>';
  }

  function form(p) {
    p = p || {};
    return '<section class="card-panel mb-16" id="propertyFormPanel"><div class="section-heading"><div><h2 class="section-title">' + (p.id ? 'Edit property' : 'Add property') + '</h2><p class="section-subtitle">Enter the details used to match this property to leads.</p></div></div>' +
      '<form id="propertyForm"><input type="hidden" id="propertyId" value="' + U.esc(p.id || '') + '"><div class="row g-3">' +
      '<div class="col-md-6"><label class="form-label" for="propertyTitle">Property title *</label><input class="form-control" id="propertyTitle" required value="' + U.esc(p.propertyTitle || p.title || '') + '"></div>' +
      '<div class="col-md-6"><label class="form-label" for="propertyLocation">Location *</label><input class="form-control" id="propertyLocation" required value="' + U.esc(p.location || '') + '" placeholder="e.g. Chakwal City"></div>' +
      '<div class="col-md-4"><label class="form-label" for="propertyType">Property type *</label><select class="form-select" id="propertyType" required>' + options(EQ.CONFIG.options.propertyTypes, p.propertyType || 'Apartment') + '</select></div>' +
      '<div class="col-md-4"><label class="form-label" for="propertyPurpose">Purpose</label><select class="form-select" id="propertyPurpose">' + options(EQ.CONFIG.options.purposes, p.purpose || 'Buy') + '</select></div>' +
      '<div class="col-md-4"><label class="form-label" for="propertyPrice">Price (PKR) *</label><input class="form-control" id="propertyPrice" type="number" min="0" step="1" required value="' + U.esc(p.price || 0) + '"></div>' +
      '<div class="col-md-4"><label class="form-label" for="propertySize">Size</label><input class="form-control" id="propertySize" type="number" min="0" step="any" value="' + U.esc(p.size == null ? '' : p.size) + '"></div>' +
      '<div class="col-md-4"><label class="form-label" for="propertySizeUnit">Size unit</label><select class="form-select" id="propertySizeUnit">' + options(EQ.CONFIG.options.propertySizeUnits, p.sizeUnit || 'sqft') + '</select></div>' +
      '<div class="col-md-4"><label class="form-label" for="propertyBedrooms">Bedrooms</label><input class="form-control" id="propertyBedrooms" type="number" min="0" step="1" value="' + U.esc(p.bedrooms == null ? '' : p.bedrooms) + '"></div>' +
      '<div class="col-md-6"><label class="form-label" for="propertyStatus">Availability</label><select class="form-select" id="propertyStatus">' + options(EQ.CONFIG.options.propertyStatuses, p.status || 'Available') + '</select></div>' +
      '<div class="col-md-6"><label class="form-label" for="propertyImageUrl">Image URL or existing image path</label><input class="form-control" id="propertyImageUrl" type="text" value="' + U.esc(p.imageUrl || '') + '" placeholder="https://… or /assets/img/prop-house.jpg"></div>' +
      '<div class="col-12"><label class="form-label" for="propertyFeatures">Features (comma-separated)</label><input class="form-control" id="propertyFeatures" value="' + U.esc(propFeatures(p)) + '" placeholder="Parking, garden, covered kitchen"></div>' +
      '</div><div class="form-bottom-actions"><button class="btn btn-light" type="button" id="cancelProperty">Cancel</button><button class="btn btn-primary" type="submit">Save property</button></div></form></section>';
  }

  function payload() {
    return {
      propertyTitle: val('propertyTitle'), title: val('propertyTitle'), location: val('propertyLocation'),
      propertyType: val('propertyType'), purpose: val('propertyPurpose'), price: Number(val('propertyPrice')) || 0,
      size: numberVal('propertySize'), sizeUnit: val('propertySizeUnit'), bedrooms: numberVal('propertyBedrooms'),
      status: val('propertyStatus'), imageUrl: val('propertyImageUrl'), features: val('propertyFeatures').split(',').map(function (x) { return x.trim(); }).filter(Boolean)
    };
  }

  function render() {
    EQ.app.setHeading('Properties', '');
    EQ.app.setActions(isAdmin ? '<button class="btn btn-primary" type="button" id="addProperty">' + EQ.icon('plus-lg') + 'Add property</button>' : '');
    var filtered = properties.filter(function (p) {
      if (filters.status && p.status !== filters.status) return false;
      if (filters.propertyType && p.propertyType !== filters.propertyType) return false;
      var q = filters.q.toLowerCase();
      return !q || [propTitle(p), p.location, p.propertyType, propFeatures(p)].join(' ').toLowerCase().indexOf(q) !== -1;
    });
    var available = properties.filter(function (p) { return p.status === 'Available'; }).length;
    // Capture focus, caret, and any open form values before the re-render replaces the DOM.
    var active = document.activeElement;
    var focusedId = active && active.id ? active.id : null;
    var caret = null;
    if (focusedId && typeof active.selectionStart === 'number') {
      try { caret = active.selectionStart; } catch (err) { caret = null; }
    }
    var formValues = null;
    var openForm = document.getElementById('propertyForm');
    if (openForm && editing && val('propertyId') === (editing.id || '')) {
      formValues = {};
      Array.prototype.forEach.call(openForm.elements, function (field) {
        if (field.id && field.type !== 'submit' && field.type !== 'button') {
          formValues[field.id] = field.type === 'checkbox' ? field.checked : field.value;
        }
      });
    }
    host.innerHTML = '<section hidden class="card-panel mb-16" id="sourcePanel"></section>' + (editing ? form(editing === true ? {} : editing) : '') +
      '<div class="metric-grid mb-16"><article class="metric-card"><div class="metric-label">Total properties</div><div class="metric-value">' + properties.length + '</div></article><article class="metric-card"><div class="metric-label">Available</div><div class="metric-value">' + available + '</div></article><article class="metric-card"><div class="metric-label">Reserved</div><div class="metric-value">' + properties.filter(function (p) { return p.status === 'Reserved'; }).length + '</div></article><article class="metric-card"><div class="metric-label">Sold</div><div class="metric-value">' + properties.filter(function (p) { return p.status === 'Sold'; }).length + '</div></article></div>' +
      '<section class="card-panel table-card"><div class="filter-row"><div class="filter-search"><span>' + EQ.icon('search') + '</span><input class="form-control" id="propertySearch" aria-label="Search properties" type="search" placeholder="Search property, location, feature…" value="' + U.esc(filters.q) + '"></div><select class="form-select" id="propertyStatusFilter" aria-label="Filter availability">' + options(EQ.CONFIG.options.propertyStatuses, filters.status, 'All statuses') + '</select><select class="form-select" id="propertyTypeFilter" aria-label="Filter property type">' + options(EQ.CONFIG.options.propertyTypes, filters.propertyType, 'All types') + '</select>' +
      '<button class="btn btn-light" id="listingView" type="button">' + (gallery ? EQ.icon('list-ul') + 'List view' : EQ.icon('grid-fill') + 'Gallery view') + '</button></div>' +
      (!filtered.length ? '<div class="empty-state inventory-empty">' + EQ.icon('buildings-fill') +
        '<h2 class="section-title">' + (properties.length ? 'No matching properties' : 'No properties yet') + '</h2><p>' +
        (properties.length ? 'Change the filters or search for another location.' : isAdmin ? 'Add your first property to start matching it with leads.' : 'Properties added by your administrator will appear here.') + '</p></div>' :
        gallery ? '<div class="listings">' + filtered.map(listing).join('') + '</div>' :
      '<div class="table-responsive"><table class="table data-table"><thead><tr><th>Property</th><th>Location</th><th>Price</th><th>Size</th><th>Status</th><th><span class="visually-hidden">Actions</span></th></tr></thead><tbody>' + filtered.map(row).join('') + '</tbody></table></div>') + '</section>';

    U.labelTableRows(host);
    U.qsa('[data-excerpts]', host).forEach(function (button) {
      button.onclick = function () { showExcerpts(button.dataset.excerpts); };
    });
    document.getElementById('listingView').onclick = function () { gallery = !gallery; render(); };
    var add = document.getElementById('addProperty'); if (add) add.addEventListener('click', function () { editing = true; render(); });
    var cancel = document.getElementById('cancelProperty'); if (cancel) cancel.addEventListener('click', function () { editing = null; render(); });
    var formEl = document.getElementById('propertyForm');
    if (formEl) formEl.addEventListener('submit', function (event) { event.preventDefault(); save(); });
    document.getElementById('propertySearch').addEventListener('input', U.debounce(function () { filters.q = val('propertySearch'); render(); }, 150));
    document.getElementById('propertyStatusFilter').addEventListener('change', function () { filters.status = val('propertyStatusFilter'); render(); });
    document.getElementById('propertyTypeFilter').addEventListener('change', function () { filters.propertyType = val('propertyTypeFilter'); render(); });
    U.qsa('[data-edit]', host).forEach(function (button) { button.addEventListener('click', function () { editing = properties.find(function (x) { return x.id === button.dataset.edit; }) || true; render(); window.scrollTo({ top: 0, behavior: 'smooth' }); }); });
    U.qsa('[data-delete]', host).forEach(function (button) { button.addEventListener('click', function () { remove(button.dataset.delete); }); });
    // Restore what the re-render replaced: open form values first, then focus + caret.
    if (formValues) {
      Object.keys(formValues).forEach(function (id) {
        var field = document.getElementById(id);
        if (!field) return;
        if (field.type === 'checkbox') field.checked = formValues[id];
        else field.value = formValues[id];
      });
    }
    if (focusedId) {
      var focused = document.getElementById(focusedId);
      if (focused && typeof focused.focus === 'function') {
        focused.focus();
        if (caret != null && typeof focused.setSelectionRange === 'function') {
          try { focused.setSelectionRange(caret, caret); } catch (err) { /* input type without caret support */ }
        }
      }
    }
  }

  function save() {
    var id = val('propertyId'); var data = payload(); var operation = id ? EQ.api.updateProperty(id, data) : EQ.api.saveProperty(data);
    operation.then(function () { editing = null; U.toast('Property saved.', 'success'); return reload(); }).catch(function (err) { U.toast(err.message || 'Unable to save property.', 'danger'); });
  }

  function remove(id) {
    var p = properties.find(function (x) { return x.id === id; }); if (!p) return;
    U.confirm({ title: 'Delete property?', message: 'Remove ' + propTitle(p) + ' from inventory? Properties linked to deals or payments cannot be deleted.', variant: 'danger', confirmText: 'Delete' }).then(function (ok) {
      if (!ok) return; EQ.api.deleteProperty(id).then(function () { U.toast('Property deleted.', 'success'); return reload(); }).catch(function (err) { U.toast(err.message, 'danger'); });
    });
  }

  function reload() { return EQ.api.getProperties({}).then(function (rows) { properties = rows; render(); }); }

  reload().catch(function (err) { host.innerHTML = '<div class="card-panel">' + U.emptyState({ title: 'Properties could not load', text: err.message }) + '</div>'; });
})();
