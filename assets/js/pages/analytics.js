/* EstateIQ analytics, conversion reporting and CSV export */
(function () {
  'use strict';
  var EQ = window.EQ, U = EQ.utils, host = EQ.app.content(), user = EQ.app.user();
  var allLeads = [], model = null, chartInstances = [], range = 180;
  var rangeLabels = { 30: 'Last 30 days', 90: 'Last 90 days', 180: 'Last 6 months', 365: 'Last 12 months', 0: 'All time' };

  function inRange(lead) {
    if (!range) return true;
    return (Date.now() - new Date(lead.createdAt).getTime()) / 86400000 <= range;
  }
  function monthSeries(leads) {
    var bins = [], now = new Date();
    if (range === 30) {
      for (var d = 29; d >= 0; d--) {
        var day = new Date(now.getFullYear(), now.getMonth(), now.getDate() - d);
        var key = U.toISODate(day);
        bins.push({ key: key, label: day.toLocaleDateString('en-GB', { day: 'numeric', month: 'short' }) });
      }
      return {
        labels: bins.map(function (b) { return b.label; }),
        data: bins.map(function (b) { return leads.filter(function (l) { return U.toISODate(l.createdAt) === b.key; }).length; }),
        title: 'New leads · last 30 days'
      };
    }

    var firstDate;
    if (range > 0) firstDate = new Date(now.getFullYear(), now.getMonth(), now.getDate() - range);
    else if (leads.length) firstDate = leads.reduce(function (earliest, lead) {
      var date = U.parseDate(lead.createdAt);
      return date && date < earliest ? date : earliest;
    }, U.parseDate(leads[0].createdAt) || now);
    else firstDate = new Date(now.getFullYear(), now.getMonth() - 5, 1);

    var firstMonth = new Date(firstDate.getFullYear(), firstDate.getMonth(), 1);
    var monthCount = (now.getFullYear() - firstMonth.getFullYear()) * 12 + now.getMonth() - firstMonth.getMonth() + 1;
    monthCount = Math.max(1, Math.min(monthCount, 60));
    for (var i = 0; i < monthCount; i++) {
      var month = new Date(firstMonth.getFullYear(), firstMonth.getMonth() + i, 1);
      bins.push({
        key: month.getFullYear() + '-' + String(month.getMonth() + 1).padStart(2, '0'),
        label: month.toLocaleDateString('en-GB', { month: 'short', year: monthCount > 12 ? '2-digit' : undefined })
      });
    }
    return {
      labels: bins.map(function (b) { return b.label; }),
      data: bins.map(function (b) { return leads.filter(function (l) { return U.localMonthKey(l.createdAt) === b.key; }).length; }),
      title: range ? 'New leads · monthly' : 'New leads · all time'
    };
  }
  function lostReasonTable(leads) {
    var counts = {};
    leads.filter(function (l) { return l.status === 'Closed Lost'; }).forEach(function (l) {
      var reason = l.lostReason || 'Not recorded';
      counts[reason] = (counts[reason] || 0) + 1;
    });
    var reasons = Object.keys(counts).sort(function (a, b) { return counts[b] - counts[a]; });
    var total = reasons.reduce(function (sum, k) { return sum + counts[k]; }, 0);
    if (!total) return U.emptyState({ icon: 'info-circle-fill', title: 'No lost leads yet', text: 'When a lead moves to Closed Lost with a reason, it shows up here.' });
    return '<div class="table-responsive"><table class="table"><thead><tr><th>Reason</th><th>Leads</th><th>Share</th></tr></thead><tbody>' +
      reasons.map(function (k) { return '<tr><td><strong>' + U.esc(k) + '</strong></td><td>' + counts[k] + '</td><td>' + Math.round(counts[k] / total * 100) + '%</td></tr>'; }).join('') +
      '</tbody></table></div>' + (counts['Not recorded'] ? '<p class="field-help mb-0">' + counts['Not recorded'] + ' lost lead(s) have no reason recorded — add one from the lead page.</p>' : '');
  }
  function render() {
    var leads = allLeads.filter(function (l) { return (user.role === 'admin' || l.agentId === user.id) && inRange(l); });
    var won = leads.filter(function (l) { return l.status === 'Closed Won'; });
    var closed = leads.filter(function (l) { return l.status === 'Closed Won' || l.status === 'Closed Lost'; });
    var conversion = closed.length ? won.length / closed.length * 100 : 0;
    var scoredLeads = leads.filter(function (lead) { return lead.score != null; });
    var average = scoredLeads.length ? scoredLeads.reduce(function (sum, lead) { return sum + Number(lead.score); }, 0) / scoredLeads.length : null;
    var wonValue = won.reduce(function (s, l) { return s + Number(l.budgetMax || 0); }, 0);
    var hot = leads.filter(function (l) { return l.temperature === 'Hot'; }).length;
    var sourceList = EQ.CONFIG.options.sources.map(function (source) {
      var rows = leads.filter(function (l) { return l.source === source; }), wins = rows.filter(function (l) { return l.status === 'Closed Won'; }).length;
      return { source: source, count: rows.length, wins: wins, conversion: rows.length ? Math.round(wins / rows.length * 100) : 0, value: rows.reduce(function (s, l) { return s + (l.status === 'Closed Won' ? Number(l.budgetMax || 0) : 0); }, 0) };
    }).sort(function (a, b) { return b.count - a.count; });
    var temperatures = ['Hot', 'Warm', 'Cold'].map(function (t) { return leads.filter(function (l) { return l.temperature === t; }).length; });
    var stages = ['New', 'Contacted', 'Qualified', 'Site Visit', 'Negotiation', 'Booking', 'Closed Won', 'Closed Lost'];
    var funnel = stages.map(function (s) { return { label: s, count: leads.filter(function (l) { return l.status === s; }).length }; });
    var maxFunnel = Math.max(1, Math.max.apply(null, funnel.map(function (x) { return x.count; })));
    var series = monthSeries(leads);
    var modelMetrics = model || {};
    var modelRows = (modelMetrics.featureImportance || []).slice().sort(function (a, b) { return b.importance - a.importance; });
    var isDemoMetrics = EQ.api.mode() === 'mock';
    var hasEvaluatedModel = !isDemoMetrics && modelMetrics.evaluated === true;
    var generatedAt = new Date().toLocaleString(EQ.CONFIG.dateLocale, { day: '2-digit', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' });

    EQ.app.setHeading('Analytics & reports', 'Conversion by source, stage and agent.', 'Analytics');
    EQ.app.setActions('<select class="form-select analytics-range" id="analyticsRange" aria-label="Reporting period">' + Object.keys(rangeLabels).map(function (key) { return '<option value="' + key + '"' + (Number(key) === range ? ' selected' : '') + '>' + rangeLabels[key] + '</option>'; }).join('') + '</select><button class="btn btn-primary" id="exportReport" type="button">' + EQ.icon('download') + 'Export report</button>');

    host.innerHTML = '<div class="analytics-report-meta"><span>' + EQ.icon('calendar3') + ' Showing <strong>' + U.esc(rangeLabels[range] || 'Selected period') + '</strong></span><span>Generated ' + U.esc(generatedAt) + '</span></div>' +
      '<div class="metric-grid analytics-metrics">' +
      '<article class="metric-card"><div class="metric-card-top"><span class="metric-label">Leads in period</span><span class="metric-icon blue">' + EQ.icon('people-fill') + '</span></div><div class="metric-value">' + leads.length + '</div><div class="metric-foot"><span>' + (user.role === 'admin' ? 'Across the full sales team' : 'Assigned to your workspace') + '</span></div></article>' +
      '<article class="metric-card"><div class="metric-card-top"><span class="metric-label">Closed-deal conversion</span><span class="metric-icon teal">' + EQ.icon('graph-up-arrow') + '</span></div><div class="metric-value">' + U.formatPercent(conversion, 1) + '</div><div class="metric-foot"><span>' + won.length + ' won out of ' + closed.length + ' closed outcomes</span></div></article>' +
      '<article class="metric-card"><div class="metric-card-top"><span class="metric-label">Average AI lead score</span><span class="metric-icon purple">' + EQ.icon('stars') + '</span></div><div class="metric-value">' + Math.round(average) + '<small>/100</small></div><div class="metric-foot"><span>' + hot + ' leads currently in the Hot band</span></div></article>' +
      '<article class="metric-card"><div class="metric-card-top"><span class="metric-label">Won opportunity value</span><span class="metric-icon orange">' + EQ.icon('cash-coin') + '</span></div><div class="metric-value">' + U.formatCurrency(wonValue, true) + '</div><div class="metric-foot"><span>Based on prospect budget ceiling</span></div></article>' +
      '</div><div class="alert-banner analytics-insight mb-16"><span class="alert-icon">' + EQ.icon('stars') + '</span><div><strong>What the pipeline is telling you</strong><p>' + (sourceList[0] && sourceList[0].count ? U.esc(sourceList[0].source) + ' is your most frequent lead source (' + sourceList[0].count + ' leads). ' + (sourceList[0].conversion > 0 ? 'It has converted ' + sourceList[0].conversion + '% of captured prospects in this window.' : 'There are no closed wins from this source in the selected window yet.') : 'Capture a few leads to uncover trends in your source performance.') + ' Keep comparing lead volume with closed outcomes before shifting your acquisition budget.</p></div></div>' +
      '<div class="content-grid grid-2 mb-16"><section class="card-panel"><div class="section-heading"><div><h2 class="section-title">Lead acquisition trend</h2><p class="section-subtitle">New prospects created over the selected period</p></div><span class="pill pill-blue">' + leads.length + ' leads</span></div><div class="chart-wrap chart-lg"><canvas id="analyticsTrend" aria-label="Lead acquisition trend"></canvas></div></section>' +
      '<section class="card-panel"><div class="section-heading"><div><h2 class="section-title">Temperature mix</h2><p class="section-subtitle">Distribution across the current score bands</p></div></div><div class="chart-donut-layout analytics-donut"><div class="chart-wrap"><canvas id="analyticsTemperature" aria-label="Lead score distribution"></canvas></div><div class="chart-legend">' + ['Hot', 'Warm', 'Cold'].map(function (t, i) { var c = temperatures[i], color = ['#ec6266', '#eea53f', '#4a9ee5'][i]; return '<div class="chart-legend-row"><span><i class="legend-dot" style="background:' + color + '"></i>' + t + '</span><strong>' + c + ' <small>' + (leads.length ? U.formatPercent(c / leads.length * 100) : '0%') + '</small></strong></div>'; }).join('') + '<div class="temperature-note">Hot ≥ ' + EQ.CONFIG.thresholds.hot + ' · Warm ≥ ' + EQ.CONFIG.thresholds.warm + ' · Cold below</div></div></div></section></div>' +
      '<div class="content-grid grid-2 mb-16"><section class="card-panel"><div class="section-heading"><div><h2 class="section-title">Source performance</h2><p class="section-subtitle">Volume and closed wins by acquisition channel</p></div></div><div class="table-responsive analytics-table-wrap"><table class="table data-table"><thead><tr><th>Source</th><th>Leads</th><th>Won</th><th>Conversion</th><th>Won value</th></tr></thead><tbody>' + sourceList.map(function (s) { return '<tr><td><strong class="source-label">' + U.esc(s.source) + '</strong></td><td>' + s.count + '</td><td>' + s.wins + '</td><td><div class="source-conv"><div class="progress"><div class="progress-bar" style="width:' + Math.min(s.conversion, 100) + '%;background:#377ce4"></div></div><strong>' + s.conversion + '%</strong></div></td><td>' + U.formatCurrency(s.value, true) + '</td></tr>'; }).join('') + '</tbody></table></div></section>' +
      '<section class="card-panel"><div class="section-heading"><div><h2 class="section-title">Pipeline funnel</h2><p class="section-subtitle">Distribution of leads across CRM stages</p></div></div><div class="pipeline-funnel-list">' + funnel.map(function (s, i) { var colors = ['#4789e4', '#35a3ca', '#7664d8', '#d975a6', '#e69c3d', '#4386e8', '#25a57a', '#a0aab5']; return '<div class="funnel-row"><span class="funnel-row-label">' + U.esc(s.label) + '</span><span class="funnel-track"><i style="width:' + Math.round(s.count / maxFunnel * 100) + '%;background:' + colors[i] + '"></i></span><strong>' + s.count + '</strong></div>'; }).join('') + '</div><div class="funnel-footnote">Stage counts reflect each lead’s current status, not cumulative historical movement.</div></section></div>' +
      '<section class="card-panel mb-16"><div class="section-heading"><div><h2 class="section-title">Why leads are lost</h2><p class="section-subtitle">Closed Lost leads by recorded reason — the first step in fixing leakage</p></div></div>' + lostReasonTable(leads) + '</section>' +
      '<div class="content-grid grid-2"><section class="card-panel model-performance-card"><div class="section-heading"><div><h2 class="section-title">Model performance snapshot</h2><p class="section-subtitle">' + U.esc(modelMetrics.algorithm || 'Lead-scoring model') + ' · ' + U.esc(modelMetrics.version || 'metrics not reported') + '</p></div><span class="pill ' + (hasEvaluatedModel ? 'pill-green' : 'pill-orange') + '">' + EQ.icon(hasEvaluatedModel ? 'check-circle-fill' : 'info-circle-fill') + (isDemoMetrics ? 'Sample metrics' : hasEvaluatedModel ? 'Evaluated model' : modelMetrics.version === 'model-unavailable' ? 'Model unavailable' : 'Not evaluated') + '</span></div><div class="model-metric-grid">' + [['Accuracy', modelMetrics.accuracy], ['Precision', modelMetrics.precision], ['Recall', modelMetrics.recall], ['F1 score', modelMetrics.f1], ['ROC-AUC', modelMetrics.rocAuc]].map(function (x) { return '<div class="model-metric"><span>' + U.esc(x[0]) + '</span><strong>' + (x[1] != null && Number.isFinite(Number(x[1])) ? U.formatPercent(Number(x[1]) * 100, 1) : '—') + '</strong></div>'; }).join('') + '</div><div class="model-disclaimer">' + (isDemoMetrics ? 'These are placeholder values stored with the seeded demo data, not a benchmark of a trained model. Replace them with approved held-out test results before presenting production claims.' : hasEvaluatedModel ? 'Confirm that these metrics are from a held-out test set and record the training data window before making model-performance claims.' : (modelMetrics.note || 'The trained model is unavailable. Configure a valid model artifact to enable scoring and evaluation metrics.')) + '</div><div class="model-meta-row"><span>Training rows <strong>' + (modelMetrics.trainingRows || '—') + '</strong></span><span>Test rows <strong>' + (modelMetrics.testRows || '—') + '</strong></span><span>Trained <strong>' + (modelMetrics.trainedAt ? U.formatDate(modelMetrics.trainedAt) : '—') + '</strong></span></div></section>' +
      '<section class="card-panel"><div class="section-heading"><div><h2 class="section-title">Most influential features</h2><p class="section-subtitle">Signals the current model reports as useful</p></div></div><div class="chart-wrap feature-chart"><canvas id="featureChart" aria-label="Feature importance"></canvas></div><div class="feature-importance-list">' + (modelRows.slice(0, 5).map(function (f) { return '<div class="feature-row"><span>' + U.esc(f.feature.replace(/_/g, ' ')) + '</span><span class="feature-track"><i style="width:' + Math.round(Number(f.importance) * 100) + '%"></i></span><strong>' + U.formatPercent(Number(f.importance) * 100, 0) + '</strong></div>'; }).join('') || '<div class="field-help">Feature importance will appear when reported by the model endpoint.</div>') + '</div></section></div>';

    chartInstances.forEach(function (chart) { try { chart.destroy(); } catch (e) {} });
    chartInstances = [];
    if (window.Chart) {
      chartInstances.push(new Chart(document.getElementById('analyticsTrend'), { type: 'bar', data: { labels: series.labels, datasets: [{ label: 'New leads', data: series.data, backgroundColor: '#4386e8', hoverBackgroundColor: '#2d6fd2', borderRadius: 6, maxBarThickness: 32 }] }, options: { plugins: { legend: { display: false }, tooltip: { callbacks: { label: function (c) { return ' ' + c.parsed.y + ' leads'; } } } }, scales: { x: { grid: { display: false }, border: { display: false }, ticks: { autoSkip: true, maxTicksLimit: 10, maxRotation: 0 } }, y: { beginAtZero: true, grid: { color: '#edf1f5' }, border: { display: false }, ticks: { precision: 0 } } } } }));
      chartInstances.push(new Chart(document.getElementById('analyticsTemperature'), { type: 'doughnut', data: { labels: ['Hot', 'Warm', 'Cold'], datasets: [{ data: temperatures, backgroundColor: ['#ec6266', '#eea53f', '#4a9ee5'], borderWidth: 0, hoverOffset: 4 }] }, options: { cutout: '72%', plugins: { legend: { display: false } } } }));
      if (modelRows.length) chartInstances.push(new Chart(document.getElementById('featureChart'), { type: 'bar', data: { labels: modelRows.slice(0, 5).map(function (f) { return f.feature.replace(/_/g, ' '); }), datasets: [{ data: modelRows.slice(0, 5).map(function (f) { return Number(f.importance) * 100; }), backgroundColor: ['#377ce4', '#34a68b', '#8069d7', '#e49c3c', '#59a2c9'], borderRadius: 5, maxBarThickness: 14 }] }, options: { indexAxis: 'y', plugins: { legend: { display: false }, tooltip: { callbacks: { label: function (c) { return ' ' + c.parsed.x.toFixed(0) + '% importance'; } } } }, scales: { x: { beginAtZero: true, suggestedMax: 60, grid: { color: '#edf1f5' }, border: { display: false }, ticks: { callback: function (v) { return v + '%'; } } }, y: { grid: { display: false }, border: { display: false } } } } }));
    }
    var rangeSelect = document.getElementById('analyticsRange');
    rangeSelect.addEventListener('change', function () { range = Number(this.value); render(); });
    document.getElementById('exportReport').addEventListener('click', exportReport.bind(null, leads));
  }
  function exportReport(leads) {
    var exported = U.exportCSV('estateiq-analytics-report.csv', [
      { label: 'Lead ID', value: function (l) { return l.id; } }, { label: 'Name', value: function (l) { return l.name; } },
      { label: 'Property type', value: function (l) { return l.propertyType; } }, { label: 'Source', value: function (l) { return l.source; } },
      { label: 'Score', value: function (l) { return l.score; } }, { label: 'Temperature', value: function (l) { return l.temperature; } },
      { label: 'Stage', value: function (l) { return l.status; } }, { label: 'Budget max (PKR)', value: function (l) { return l.budgetMax; } },
      { label: 'Created', value: function (l) { return U.formatDate(l.createdAt); } }
    ], leads);
    if (exported.truncated) U.toast('Export limited to the first ' + U.formatNumber(exported.exportedRows) + ' of ' + U.formatNumber(exported.totalRows) + ' leads. Select a shorter date range to export fewer rows.', 'warning');
    else U.toast('Analytics lead export downloaded (' + U.formatNumber(exported.exportedRows) + ' rows).', 'success');
  }
  Promise.all([EQ.api.getAllLeads({}, { summary: true }), EQ.api.getModelMetrics()]).then(function (result) { allLeads = result[0]; model = result[1]; render(); }).catch(function (err) { host.innerHTML = '<div class="card-panel">' + U.emptyState({ title: 'Analytics could not load', text: err.message }) + '</div>'; });
})();
