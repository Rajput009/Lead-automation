/* EstateIQ dashboards (admin and sales agent) */
(function () {
  'use strict';
  var EQ = window.EQ, U = EQ.utils, host = EQ.app.content();
  var user = EQ.app.user();
  var isAdmin = user.role === 'admin';
  var money = U.formatCurrency;
  var activeStatuses = ['New', 'Contacted', 'Qualified', 'Site Visit', 'Negotiation', 'Booking'];

  function metric(icon, tone, label, value, foot) {
    return '<article class="metric-card"><div class="metric-card-top"><span class="metric-label">' + label + '</span><span class="metric-icon ' + tone + '">' + EQ.icon(icon) + '</span></div><div class="metric-value">' + value + '</div><div class="metric-foot">' + foot + '</div><span class="metric-decoration"></span></article>';
  }
  function leadRow(lead) {
    return '<tr><td><a class="lead-cell-link" href="lead-detail.html?id=' + encodeURIComponent(lead.id) + '"><span class="lead-name">' + U.avatar(lead.name, lead.id) + '<span class="lead-name-copy"><strong>' + U.esc(lead.name) + '</strong><small>' + U.esc(lead.email || lead.phone) + '</small></span></span></a></td>' +
      '<td><span class="property-copy"><strong>' + U.esc(lead.propertyTitle) + '</strong><small>' + U.esc(lead.location) + '</small></span></td>' +
      '<td>' + U.tempBadge(lead.temperature) + '</td><td>' + U.scoreBar(lead.score) + '</td><td class="nowrap">' + money(lead.budgetMax, true) + '</td>' +
      '</tr>';
  }
  function followupRow(f, leadMap) {
    var lead = leadMap[f.leadId];
    if (!lead) return '';
    var iconClass = f.type === 'WhatsApp' ? 'whatsapp' : f.type === 'Site Visit' ? 'site' : f.type === 'Meeting' ? 'meeting' : '';
    return '<div class="followup-item"><span class="followup-type-icon ' + iconClass + '">' + EQ.icon(U.followupIcon(f.type)) + '</span><div class="followup-body"><div class="followup-title"><a href="lead-detail.html?id=' + encodeURIComponent(lead.id) + '" class="text-reset">' + U.esc(lead.name) + '</a><span class="text-muted fw-normal"> · ' + U.esc(f.type) + '</span></div><div class="followup-sub">' + U.esc(f.notes || lead.propertyTitle) + '</div></div><div class="followup-side"><span class="followup-time">' + U.esc(U.relativeTime(f.dueAt)) + '</span>' + U.followupBadge(f) + '</div></div>';
  }
  function activityRow(item) {
    var tone = item.type === 'payment_received' ? 'payment' : item.type.indexOf('followup') === 0 ? 'followup' : item.type === 'deal_won' ? 'deal' : '';
    var icon = item.type === 'payment_received' ? 'cash-coin' : item.type.indexOf('followup') === 0 ? 'calendar-check-fill' : item.type === 'deal_won' ? 'trophy-fill' : 'person-plus-fill';
    return '<div class="followup-item"><span class="activity-icon ' + tone + '">' + EQ.icon(icon) + '</span><div class="followup-body"><div class="followup-title">' + U.esc(item.text) + '</div><div class="followup-sub">' + U.esc(U.relativeTime(item.at)) + '</div></div></div>';
  }
  function getMonthKeys(count) {
    var months = [], now = new Date();
    for (var i = count - 1; i >= 0; i--) {
      var date = new Date(now.getFullYear(), now.getMonth() - i, 1);
      months.push({ key: date.getFullYear() + '-' + String(date.getMonth() + 1).padStart(2, '0'), label: date.toLocaleDateString('en-GB', { month: 'short' }) });
    }
    return months;
  }
  function matchingCountsFor(leads) {
    var visibleLeads = (isAdmin ? leads : leads.filter(function (l) { return l.agentId === user.id; })).slice(0, 50);
    return Promise.all(visibleLeads.map(function (lead) {
      return EQ.api.getMatches(lead.id, 1).catch(function () { return { status: 'error' }; });
    })).then(function (results) {
      var counts = { exact_match: 0, alternatives: 0, no_match: 0, error: 0 };
      results.forEach(function (result) { var key = result.status || 'error'; counts[key] = (counts[key] || 0) + 1; });
      return counts;
    });
  }

  function renderTeam(users, leads) {
    var agents = users.filter(function (x) { return x.role === 'agent'; });
    var stats = agents.map(function (agent) {
      var rows = leads.filter(function (l) { return l.agentId === agent.id; });
      return { agent: agent, count: rows.length, won: rows.filter(function (l) { return l.status === 'Closed Won'; }).length, value: rows.filter(function (l) { return activeStatuses.indexOf(l.status) >= 0; }).reduce(function (s, l) { return s + l.budgetMax; }, 0) };
    }).sort(function (a, b) { return b.count - a.count; });
    var max = Math.max(1, Math.max.apply(null, stats.map(function (x) { return x.count; })));
    return stats.map(function (row) {
      var rate = row.count ? Math.round(row.won / row.count * 100) : 0;
      return '<div class="team-performance-row"><div class="team-person">' + U.avatar(row.agent.name, row.agent.id, 'sm') + '<div><strong>' + U.esc(row.agent.name) + '</strong><small>' + U.esc(row.agent.title || 'Sales agent') + '</small></div></div><div class="team-performance-bar"><div class="d-flex justify-content-between mb-1"><span>' + row.count + ' leads</span><span>' + rate + '% won</span></div><div class="progress"><div class="progress-bar" style="width:' + Math.round(row.count / max * 100) + '%;background:#4282e5"></div></div></div><strong class="team-pipeline-value">' + money(row.value, true) + '</strong></div>';
    }).join('') || U.emptyState({ title: 'No team members', text: 'Agent performance will appear here.' });
  }

  function render(leads, followups, users, activities, extra) {
    extra = extra || {};
    var visible = isAdmin ? leads : leads.filter(function (l) { return l.agentId === user.id; });
    var total = visible.length;
    var active = visible.filter(function (l) { return activeStatuses.indexOf(l.status) >= 0; });
    var won = visible.filter(function (l) { return l.status === 'Closed Won'; });
    var closed = visible.filter(function (l) { return l.status === 'Closed Won' || l.status === 'Closed Lost'; });
    var winRate = closed.length ? Math.round(won.length / closed.length * 100) : 0;
    var pipelineValue = active.reduce(function (s, l) { return s + Number(l.budgetMax || 0); }, 0);
    var scoredLeads = visible.filter(function (lead) { return lead.score != null; });
    var avgScore = scoredLeads.length ? Math.round(scoredLeads.reduce(function (sum, lead) { return sum + Number(lead.score); }, 0) / scoredLeads.length) : null;
    var leadMap = {};
    leads.forEach(function (l) { leadMap[l.id] = l; });
    var visibleFollowups = followups.filter(function (f) { return leadMap[f.leadId] && (!isAdmin ? f.agentId === user.id : true); });
    var due = visibleFollowups.filter(function (f) { return f.status === 'Pending' && (U.followupStatus(f) === 'Overdue' || U.isToday(f.dueAt)); });
    var nextItems = visibleFollowups.filter(function (f) { return f.status === 'Pending'; }).sort(function (a, b) { return new Date(a.dueAt) - new Date(b.dueAt); }).slice(0, 4);
    var topLeads = scoredLeads.slice().sort(function (a, b) { return b.score - a.score; }).slice(0, 5);
    var tempCounts = ['Hot', 'Warm', 'Cold'].map(function (t) { return visible.filter(function (l) { return l.temperature === t; }).length; });
    var stages = ['New', 'Contacted', 'Qualified', 'Site Visit', 'Negotiation', 'Booking', 'Closed Won', 'Closed Lost'];
    var stageCounts = stages.map(function (s) { return visible.filter(function (l) { return l.status === s; }).length; });
    var maxStage = Math.max(1, Math.max.apply(null, stageCounts));
    var months = getMonthKeys(6);
    var trendData = months.map(function (m) { return visible.filter(function (l) { return String(l.createdAt).slice(0, 7) === m.key; }).length; });
    var todayLabel = new Date().toLocaleDateString(EQ.CONFIG.dateLocale, { weekday: 'long', day: 'numeric', month: 'long' });
    var matchingCounts = extra.matchingCounts || { exact_match: 0, alternatives: 0, no_match: 0, error: 0 };
    var dataLoadErrors = extra.errors || [];
    var errorNotice = dataLoadErrors.length || matchingCounts.error
      ? '<div class="alert-banner mb-16" role="alert"><div><strong>Some dashboard data could not be loaded</strong><p>' + U.esc((dataLoadErrors.join(' · ') || (matchingCounts.error + ' matching checks failed'))) + ' Values shown may be incomplete; this is not a genuine zero or no-match result.</p></div></div>'
      : '';
    var properties = extra.properties || [];
    var deals = extra.deals || [];
    var payments = extra.payments || [];
    var installments = extra.installments || [];
    var activeDeals = deals.filter(function (x) { return ['Negotiation', 'Booking'].indexOf(x.stage || 'Booking') !== -1; });
    var completedDeals = deals.filter(function (x) { return x.stage === 'Closed Won'; });
    var received = payments.reduce(function (sum, p) { return sum + Number(p.amount || 0); }, 0);
    var pending = installments.filter(function (x) { return x.status !== 'Paid'; }).reduce(function (sum, x) { return sum + Math.max(0, Number(x.amount || 0) - Number(x.paidAmount || 0)); }, 0);
    var overdue = installments.filter(function (x) { return x.status !== 'Paid' && U.daysBetween(x.dueDate, new Date()) > 0; });
    var overdueAmount = overdue.reduce(function (sum, x) { return sum + Math.max(0, Number(x.amount || 0) - Number(x.paidAmount || 0)); }, 0);

    EQ.app.setHeading(isAdmin ? 'Team overview' : 'My dashboard', isAdmin ? 'Team pipeline, follow-ups due today and recent activity.' : 'Your leads, due follow-ups and recent activity.', 'Dashboard · ' + todayLabel);
    EQ.app.setActions('<a class="btn btn-outline-primary" href="leads.html">' + EQ.icon('people') + 'All leads</a><a class="btn btn-primary" href="lead-form.html">' + EQ.icon('plus-lg') + 'Add lead</a>');

    host.innerHTML = errorNotice + '<div class="metric-grid">' +
      metric('people-fill', 'blue', isAdmin ? 'Total leads' : 'My leads', total, '<span>All captured prospects in the pipeline</span>') +
      metric('lightning-charge-fill', 'orange', 'Active opportunities', active.length, '<span>Currently being worked by the team</span>') +
      metric('graph-up-arrow', 'teal', 'Closed won', won.length, '<span>Win rate <b>' + winRate + '%</b> of closed deals</span>') +
      metric('bar-chart-line-fill', 'purple', 'Pipeline value', money(pipelineValue, true), '<span>Average model score <b>' + (avgScore == null ? '—' : avgScore + '/100') + '</b></span>') +
    '</div>' +
    '<div class="content-grid grid-2 mb-16">' +
      '<section class="card-panel"><div class="section-heading"><div><h2 class="section-title">Property matching</h2><p class="section-subtitle">Ranked available-property results for visible leads</p></div><a class="section-link" href="properties.html">Manage inventory ' + EQ.icon('arrow-right') + '</a></div><div class="metric-grid"><article class="metric-card"><div class="metric-label">Exact match</div><div class="metric-value">' + Number(matchingCounts.exact_match || 0) + '</div></article><article class="metric-card"><div class="metric-label">Alternatives</div><div class="metric-value">' + Number(matchingCounts.alternatives || 0) + '</div></article><article class="metric-card"><div class="metric-label">No match</div><div class="metric-value">' + Number(matchingCounts.no_match || 0) + '</div></article><article class="metric-card"><div class="metric-label">Available properties</div><div class="metric-value">' + properties.filter(function (p) { return p.status === 'Available'; }).length + '</div></article></div></section>' +
      '<section class="card-panel"><div class="section-heading"><div><h2 class="section-title">Deals &amp; payments</h2><p class="section-subtitle">Booking and collection status</p></div><a class="section-link" href="payments.html">View payments ' + EQ.icon('arrow-right') + '</a></div><div class="metric-grid metric-grid-5"><article class="metric-card"><div class="metric-label">Active deals</div><div class="metric-value">' + activeDeals.length + '</div></article><article class="metric-card"><div class="metric-label">Completed deals</div><div class="metric-value">' + completedDeals.length + '</div></article><article class="metric-card"><div class="metric-label">Received</div><div class="metric-value">' + money(received, true) + '</div></article><article class="metric-card"><div class="metric-label">Pending</div><div class="metric-value">' + money(pending, true) + '</div></article><article class="metric-card"><div class="metric-label">Overdue</div><div class="metric-value">' + overdue.length + '</div><div class="metric-foot">' + money(overdueAmount, true) + '</div></article></div></section>' +
    '</div>' +
    '<div class="content-grid grid-2 mb-16">' +
      '<section class="card-panel"><div class="section-heading"><div><h2 class="section-title">Lead acquisition</h2><p class="section-subtitle">New prospects added in the last six months</p></div><span class="pill pill-blue">' + EQ.icon('graph-up-arrow') + ' Monthly</span></div><div class="chart-wrap"><canvas id="leadTrendChart" aria-label="Leads created by month"></canvas></div></section>' +
      '<section class="card-panel"><div class="section-heading"><div><h2 class="section-title">Lead temperature</h2><p class="section-subtitle">Hot, warm and cold across open leads</p></div><a class="section-link" href="leads.html">View all ' + EQ.icon('arrow-right') + '</a></div><div class="chart-donut-layout"><div class="chart-wrap"><canvas id="temperatureChart" aria-label="Lead temperature breakdown"></canvas></div><div class="chart-legend">' + ['Hot', 'Warm', 'Cold'].map(function (t, i) { var c = tempCounts[i]; var color = ['#ec6266', '#eea53f', '#4a9ee5'][i]; return '<div class="chart-legend-row"><span><i class="legend-dot" style="background:' + color + '"></i>' + t + '</span><strong>' + c + ' <small>(' + (scoredLeads.length ? Math.round(c / scoredLeads.length * 100) : 0) + '%)</small></strong></div>'; }).join('') + '<div class="chart-legend-note">' + (scoredLeads.length ? 'Scores come from the backend model.' : 'No model scores are available yet.') + '</div></div></div></section>' +
    '</div>' +
    '<div class="content-grid grid-2 mb-16">' +
      '<section class="card-panel table-card"><div class="table-head section-heading"><div><h2 class="section-title">Highest-priority leads</h2><p class="section-subtitle">Ranked by score, highest first</p></div><a class="btn btn-light btn-sm" href="leads.html?temperature=Hot">View leads ' + EQ.icon('arrow-right') + '</a></div><div class="table-responsive"><table class="table data-table"><thead><tr><th>Lead</th><th>Property interest</th><th>Temperature</th><th>Score</th><th>Budget</th></tr></thead><tbody>' + (topLeads.length ? topLeads.map(leadRow).join('') : '<tr><td colspan="5">' + U.emptyState({ title: 'No leads yet', text: 'Add your first prospect to start building your pipeline.', icon: 'people' }) + '</td></tr>') + '</tbody></table></div></section>' +
      '<div class="stack-16"><section class="card-panel"><div class="section-heading"><div><h2 class="section-title">Next follow-ups</h2><p class="section-subtitle">' + due.length + ' due today or overdue</p></div><a class="section-link" href="followups.html">See schedule ' + EQ.icon('arrow-right') + '</a></div>' + (nextItems.length ? nextItems.map(function (f) { return followupRow(f, leadMap); }).join('') : U.emptyState({ icon: 'calendar-check-fill', title: 'Your schedule is clear', text: 'New reminders will show up here.' })) + '</section>' +
      '<div class="alert-banner"><span class="alert-icon">' + EQ.icon(due.length ? 'exclamation-lg' : 'stars') + '</span><div><strong>' + (due.length ? due.length + ' conversations need attention' : 'Priority lead') + '</strong><p>' + (topLeads[0] ? U.esc(topLeads[0].name) + ' has your strongest lead signal at ' + topLeads[0].score + '/100. ' + (topLeads[0].timeline === 'Immediate' ? 'Their timeline is immediate — prioritize a personal follow-up.' : 'A timely, helpful follow-up can keep this opportunity moving.') : 'Model scores will appear when the backend model is connected.') + '</p><a class="section-link mt-2" href="' + (due.length ? 'followups.html' : 'leads.html?temperature=Hot') + '">' + (due.length ? 'Review follow-ups' : 'Review priority leads') + ' ' + EQ.icon('arrow-right') + '</a></div></div></div>' +
    '</div>' +
    '<div class="content-grid grid-2">' +
      '<section class="card-panel"><div class="section-heading"><div><h2 class="section-title">Pipeline stages</h2><p class="section-subtitle">A quick read on where prospects are in the journey</p></div><a class="section-link" href="leads.html">Manage leads ' + EQ.icon('arrow-right') + '</a></div><div class="pipeline-bars">' + stages.map(function (s, i) { var count = stageCounts[i]; var colors = ['#4d8de8', '#36a4cc', '#8168df', '#dd79a8', '#eaa149', '#4386e8', '#27a77d', '#a0aab5']; return '<a class="pipeline-row" href="leads.html?status=' + encodeURIComponent(s) + '"><span class="pipeline-stage"><i class="legend-dot" style="background:' + colors[i] + '"></i>' + U.esc(s) + '</span><span class="pipeline-progress"><span style="width:' + Math.round(count / maxStage * 100) + '%;background:' + colors[i] + '"></span></span><strong>' + count + '</strong></a>'; }).join('') + '</div></section>' +
      (isAdmin ? '<section class="card-panel"><div class="section-heading"><div><h2 class="section-title">Team performance</h2><p class="section-subtitle">Lead ownership and active pipeline value</p></div><span class="pill pill-purple">' + users.filter(function (x) { return x.role === 'agent'; }).length + ' agents</span></div><div class="team-performance-list">' + renderTeam(users, leads) + '</div></section>' : '<section class="card-panel"><div class="section-heading"><div><h2 class="section-title">Recent activity</h2><p class="section-subtitle">Latest updates from your workspace</p></div><a class="section-link" href="leads.html">View pipeline ' + EQ.icon('arrow-right') + '</a></div><div class="activity-list">' + (activities.filter(function (x) { return x.agentId === user.id; }).slice(0, 4).map(activityRow).join('') || U.emptyState({ title: 'No activity yet', text: 'Your updates will appear here.' })) + '</div></section>') +
    '</div>';

    if (window.Chart) {
      var ctx = document.getElementById('leadTrendChart');
      new Chart(ctx, { type: 'line', data: { labels: months.map(function (m) { return m.label; }), datasets: [{ label: 'New leads', data: trendData, borderColor: '#397fe3', backgroundColor: 'rgba(57,127,227,.10)', fill: true, tension: .38, borderWidth: 2.5, pointRadius: 3, pointHoverRadius: 5, pointBackgroundColor: '#fff', pointBorderWidth: 2 }] }, options: { plugins: { legend: { display: false }, tooltip: { callbacks: { label: function (c) { return ' ' + c.parsed.y + ' leads'; } } } }, scales: { x: { grid: { display: false }, border: { display: false }, ticks: { color: '#8d9baa' } }, y: { beginAtZero: true, suggestedMax: 6, grid: { color: '#edf1f5', drawTicks: false }, border: { display: false }, ticks: { precision: 0, padding: 8, color: '#9aa6b3' } } } } });
      new Chart(document.getElementById('temperatureChart'), { type: 'doughnut', data: { labels: ['Hot', 'Warm', 'Cold'], datasets: [{ data: tempCounts, backgroundColor: ['#ec6266', '#eea53f', '#4a9ee5'], borderWidth: 0, hoverOffset: 4 }] }, options: { cutout: '73%', plugins: { legend: { display: false }, tooltip: { callbacks: { label: function (c) { return ' ' + c.label + ': ' + c.parsed + ' leads'; } } } } } });
    }
  }

  var dataLoadErrors = [];
  function optionalResource(name, promise) {
    return promise.catch(function (err) { dataLoadErrors.push(name + ': ' + (err.message || 'could not be loaded')); return []; });
  }
  Promise.all([
    EQ.api.getLeads({}), EQ.api.getFollowups({}), EQ.api.getUsers(), EQ.api.getActivities({ limit: 20 }),
    optionalResource('Properties', EQ.api.getProperties({})), optionalResource('Deals', EQ.api.getDeals()),
    optionalResource('Payments', EQ.api.getPayments()), optionalResource('Installments', EQ.api.getInstallments())
  ]).then(function (results) {
    return matchingCountsFor(results[0]).then(function (matchingCounts) {
      render(results[0], results[1], results[2], results[3], {
        matchingCounts: matchingCounts, properties: results[4], deals: results[5], payments: results[6], installments: results[7], errors: dataLoadErrors
      });
    });
  }).catch(function (err) {
    host.innerHTML = '<div class="card-panel">' + U.emptyState({ icon: 'exclamation-triangle-fill', title: 'Dashboard could not load', text: err.message || 'Please refresh and try again.' }) + '</div>';
  });
})();
