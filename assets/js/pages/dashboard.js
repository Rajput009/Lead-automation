/* EstateIQ dashboards (admin and sales agent) */
(function () {
  'use strict';
  var EQ = window.EQ, U = EQ.utils, host = EQ.app.content();
  var user = EQ.app.user();
  var isAdmin = user.role === 'admin';
  var money = U.formatCurrency;

  function metric(label, value, detail) {
    return '<div class="metric-card"><div class="metric-label">' + label + '</div><div class="metric-value">' + value + '</div><div class="metric-foot">' + detail + '</div></div>';
  }
  function heading(title, href, label) {
    return '<div class="section-heading"><h2 class="section-title">' + title + '</h2>' +
      (href ? '<a class="section-link" href="' + href + '">' + label + EQ.icon('arrow-right') + '</a>' : '') + '</div>';
  }
  function summary(items) {
    return '<dl class="summary-list">' + items.map(function (item) {
      return '<div><dt>' + item[0] + '</dt><dd>' + item[1] + '</dd></div>';
    }).join('') + '</dl>';
  }
  function leadRow(lead) {
    return '<a class="rank-row" href="lead-detail.html?id=' + encodeURIComponent(lead.id) + '">' +
      U.avatar(lead.name, lead.id) + '<span class="rank-name"><strong>' + U.esc(lead.name) + '</strong><small>' + U.esc(lead.propertyTitle || lead.propertyType + ' · ' + lead.location) + '</small></span>' +
      '<span class="rank-budget">' + money(lead.budgetMax, true) + '</span>' + U.tempBadge(lead.temperature) + U.scoreBar(lead.score) + '</a>';
  }
  function followupRow(f, leadMap) {
    var lead = leadMap[f.leadId];
    var overdue = U.followupStatus(f) === 'Overdue';
    return '<a class="followup-item" href="lead-detail.html?id=' + encodeURIComponent(lead.id) + '">' +
      '<span class="followup-type-icon">' + EQ.icon(U.followupIcon(f.type)) + '</span>' +
      '<div class="followup-body"><div class="followup-title">' + U.esc(lead.name) + '</div>' +
      '<div class="followup-sub">' + U.esc(f.type) + ' · ' + U.esc(f.notes || lead.propertyTitle) + '</div></div>' +
      '<time class="followup-time' + (overdue ? ' late' : '') + '" title="' + U.esc(U.formatDateTime(f.dueAt)) + '">' +
      (U.isToday(f.dueAt) ? U.formatTime(f.dueAt) : U.formatShortDate(f.dueAt)) + '</time></a>';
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
      months.push({ key: U.localMonthKey(date), label: date.toLocaleDateString('en-GB', { month: 'short' }) });
    }
    return months;
  }
  function matchingCountsFor(leads) {
    var visibleLeads = (isAdmin ? leads : leads.filter(function (l) { return l.agentId === user.id; })).slice(0, 50);
    var counts = { exact_match: 0, alternatives: 0, no_match: 0, error: 0 };
    if (!visibleLeads.length) return Promise.resolve(counts);
    return EQ.api.getMatchingSummary().catch(function () { counts.error = visibleLeads.length; return counts; });
  }

  function renderTeam(users, leads, pipeline) {
    var agents = users.filter(function (x) { return x.role === 'agent'; });
    var stats = agents.map(function (agent) {
      var rows = leads.filter(function (l) { return l.agentId === agent.id; });
      return { agent: agent, count: rows.length, won: rows.filter(pipeline.won).length, value: rows.filter(pipeline.open).reduce(function (s, l) { return s + l.budgetMax; }, 0) };
    }).sort(function (a, b) { return b.count - a.count; });
    var max = Math.max(1, Math.max.apply(null, stats.map(function (x) { return x.count; })));
    return stats.map(function (row) {
      var rate = row.count ? Math.round(row.won / row.count * 100) : 0;
      return '<div class="team-performance-row"><div class="team-person">' + U.avatar(row.agent.name, row.agent.id, 'sm') + '<div><strong>' + U.esc(row.agent.name) + '</strong><small>' + U.esc(row.agent.title || 'Sales agent') + '</small></div></div><div class="team-performance-bar"><div class="d-flex justify-content-between mb-1"><span>' + row.count + ' leads</span><span>' + rate + '% won</span></div><div class="progress"><div class="progress-bar" style="width:' + Math.round(row.count / max * 100) + '%;background:var(--teal)"></div></div></div><strong class="team-pipeline-value">' + money(row.value, true) + '</strong></div>';
    }).join('') || U.emptyState({ title: 'No team members', text: 'Agent performance will appear here.' });
  }

  function workQueue(items, metrics) {
    return '<section class="card-panel mb-16" id="workQueue"><details open><summary class="section-title">Work queue (' +
      items.length + ')</summary><div class="d-flex flex-wrap align-items-center gap-2 my-2">' +
      '<input type="search" class="form-control w-auto" id="queueSearch" aria-label="Search work queue" placeholder="Search leads">' +
      '<select class="form-select w-auto" id="queueFilter" aria-label="Filter work queue">' +
      '<option value="">All actions</option><option>Call</option><option>Site Visit</option><option>Escalation</option>' +
      '<option>General</option><option value="overdue">Overdue</option></select>' +
      '<span class="field-help">' + (metrics.approved || 0) + ' approved · ' + (metrics.dismissed || 0) +
      ' dismissed' + (metrics.acceptanceRate == null ? '' : ' · ' + metrics.acceptanceRate + '% accepted') + '</span></div><div id="queueResults"></div></details></section>';
  }

  function bindQueue(items) {
    const inbox = document.createElement('section');
    document.getElementById('workQueue').before(inbox);
    EQ.api.phoneReviews().then(rows => {
      if (!rows.length) return;
      inbox.className = 'card-panel mb-16';
      inbox.innerHTML = '<details open><summary class="section-title">Call reviews (' + rows.length +
        ')</summary>' + rows.map(r => '<div class="d-flex flex-wrap gap-2 justify-content-between mt-2">' +
          '<a href="lead-detail.html?id=' + encodeURIComponent(r.leadId) + '&section=calls&review=' +
          encodeURIComponent(r.id) + '">' + U.esc(r.name) + '</a><span class="field-help">' +
          (r.missed ? 'Recovery · ' : '') + U.esc(r.status) + ' · ' + U.esc(U.relativeTime(r.finishedAt)) +
          '</span></div>').join('') + '</details>';
    }).catch(() => { inbox.textContent = 'Call reviews unavailable. Open the lead to retry.'; });
    var search = document.getElementById('queueSearch');
    var filter = document.getElementById('queueFilter');
    var results = document.getElementById('queueResults');
    function refresh() {
      var visible = items.filter(function (item) {
        return (!filter.value || filter.value === item.taskType || filter.value === item.kind) &&
          item.name.toLowerCase().includes(search.value.trim().toLowerCase());
      });
      results.innerHTML = visible.map(function (item) {
        return '<a class="followup-item" href="lead-detail.html?id=' + encodeURIComponent(item.leadId) +
          '&amp;section=intelligence#review-' + encodeURIComponent(item.id) + '"><div class="followup-body">' +
          '<div class="followup-title">' + U.esc(item.name) + '</div><div class="followup-sub">' +
          U.esc(item.title) + ' · ' + U.esc(item.channel) + ' · ' + U.esc(item.priority) +
          '</div></div><span class="section-link">Review</span></a>';
      }).join('') || '<p class="field-help">No pending reviews match these filters.</p>';
    }
    search.oninput = refresh;
    filter.onchange = refresh;
    refresh();
  }

  function render(leads, followups, users, activities, extra) {
    extra = extra || {};
    var visible = isAdmin ? leads : leads.filter(function (l) { return l.agentId === user.id; });
    var total = visible.length;
    var pipeline = U.pipelineFor(visible);
    var stages = pipeline.names;
    var active = visible.filter(pipeline.open);
    var won = visible.filter(pipeline.won);
    var closed = visible.filter(pipeline.closed);
    var winRate = closed.length ? Math.round(won.length / closed.length * 100) : 0;
    var pipelineValue = active.reduce(function (s, l) { return s + Number(l.budgetMax || 0); }, 0);
    var scoredLeads = visible.filter(function (lead) { return lead.score != null; });
    var avgScore = scoredLeads.length ? Math.round(scoredLeads.reduce(function (sum, lead) { return sum + Number(lead.score); }, 0) / scoredLeads.length) : null;
    var leadMap = {};
    leads.forEach(function (l) { leadMap[l.id] = l; });
    var visibleFollowups = followups.filter(function (f) { return leadMap[f.leadId] && (!isAdmin ? f.agentId === user.id : true); });
    var schedule = visibleFollowups.filter(f => f.status === 'Pending').sort((a, b) => new Date(a.dueAt) - new Date(b.dueAt));
    var today = schedule.filter(f => U.isToday(f.dueAt));
    var late = schedule.filter(f => U.followupStatus(f) === 'Overdue');
    var upcoming = schedule.filter(f => !U.isToday(f.dueAt) && U.followupStatus(f) !== 'Overdue');
    var topLeads = active.filter(l => l.score != null).sort((a, b) => b.score - a.score).slice(0, 5);
    var temps = ['Hot', 'Warm', 'Cold'];
    var tempCounts = temps.map(t => scoredLeads.filter(l => l.temperature === t).length);
    var stageCounts = stages.map(function (s) { return visible.filter(function (l) { return l.status === s; }).length; });
    var maxStage = Math.max(1, Math.max.apply(null, stageCounts));
    var matchingCounts = extra.matchingCounts || { exact_match: 0, alternatives: 0, no_match: 0, error: 0 };
    var dataLoadErrors = extra.errors || [];
    var errorNotice = dataLoadErrors.length || matchingCounts.error
      ? '<div class="alert-banner mb-16" role="alert"><div><strong>Some dashboard data could not be loaded</strong><p>' + U.esc((dataLoadErrors.join(' · ') || (matchingCounts.error + ' matching checks failed'))) + ' Some totals may be incomplete.</p></div></div>'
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

    EQ.app.setHeading(isAdmin ? 'Team overview' : 'My overview', '');
    EQ.app.setActions('<a class="btn btn-outline-primary" href="followups.html">' + EQ.icon('calendar3') + 'Schedule</a><a class="btn btn-primary" href="lead-form.html">' + EQ.icon('plus-lg') + 'New lead</a>');

    var matchTotal = ['exact_match', 'alternatives', 'no_match'].reduce((n, key) => n + Number(matchingCounts[key] || 0), 0);
    var newCount = visible.filter(l => U.localMonthKey(l.createdAt) === U.localMonthKey(new Date())).length;
    var events = activities.filter(x => isAdmin || x.agentId === user.id).slice(0, 5);
    host.innerHTML = errorNotice + workQueue(extra.queue, extra.metrics) + '<div class="metric-grid overview-metrics">' +
      metric('Total leads', total, newCount + ' added this month') +
      metric('Open leads', active.length, active.filter(l => l.temperature === 'Hot').length + ' rated hot') +
      metric('Closed won', won.length, closed.length ? winRate + '% of closed leads' : 'No closed leads') +
      metric('Pipeline value', money(pipelineValue, true), 'Open lead budgets') +
    '</div><div class="overview-layout">' +
      '<section class="card-panel trend"><div class="section-heading"><h2 class="section-title">New leads</h2>' +
        '<select class="form-select" id="trendRange" aria-label="New leads period"><option value="6">Last 6 months</option><option value="12" selected>Last 12 months</option></select></div>' +
        '<div class="chart-wrap"><canvas id="leadTrendChart" role="img"></canvas></div></section>' +
      '<section class="card-panel agenda">' + heading('Follow-ups') +
        '<div class="segmented-tabs" role="group" aria-label="Follow-up period"></div><div id="agendaList"></div></section>' +
      '<section class="card-panel">' + heading('Top open leads', 'leads.html?sort=score', 'All leads') +
        (topLeads.map(leadRow).join('') || U.emptyState({ title: 'No scored open leads', text: 'Open leads with a score appear here.' })) + '</section>' +
      '<section class="card-panel">' + heading('Pipeline stages') + '<div class="pipeline-bars">' +
        stages.map(function (stage, i) {
          return '<a class="pipeline-row" href="leads.html?status=' + encodeURIComponent(stage) + '"><span class="pipeline-stage">' + U.esc(stage) + '</span>' +
            '<span class="pipeline-progress"><span style="width:' + (stageCounts[i] / maxStage * 100) + '%"></span></span><strong>' + stageCounts[i] + '</strong></a>';
        }).join('') + '</div></section></div>' +
      '<div class="content-grid grid-3 mb-16"><section class="card-panel">' + heading('Lead temperature', 'analytics.html', 'Analytics') +
        '<div class="temperature-scale">' + temps.map((t, i) => '<span style="flex:' + tempCounts[i] + '"></span>').join('') + '</div>' +
        summary(temps.map((t, i) => ['<a href="leads.html?temperature=' + t + '">' + t + '</a>', tempCounts[i]]).concat([['Average score', avgScore == null ? '—' : avgScore + '/100']])) + '</section>' +
      '<section class="card-panel">' + heading('Matching', 'properties.html', 'Inventory') +
        '<p class="field-help">' + matchTotal + ' leads checked</p>' + summary([['Exact match', matchingCounts.exact_match], ['Alternatives', matchingCounts.alternatives], ['No match', matchingCounts.no_match], ['Available properties', properties.filter(p => p.status === 'Available').length]]) + '</section>' +
      '<section class="card-panel">' + heading('Collections', 'payments.html', 'Payments') +
        summary([['Active deals', activeDeals.length], ['Completed deals', completedDeals.length], ['Received', money(received, true)], ['Pending', money(pending, true)], ['Overdue (' + overdue.length + ')', money(overdueAmount, true)]]) + '</section></div>' +
      '<div class="content-grid' + (isAdmin ? ' grid-2' : '') + '">' +
        (isAdmin ? '<section class="card-panel">' + heading('Team performance', 'team.html', 'Team') + '<div class="team-performance-list">' + renderTeam(users, leads, pipeline) + '</div></section>' : '') +
        '<section class="card-panel">' + heading('Recent activity') + (events.map(activityRow).join('') || '<p>No recent activity</p>') + '</section></div>';

    var groups = { Today: today, Overdue: late, Upcoming: upcoming };
    var tabs = host.querySelector('.agenda .segmented-tabs');
    function showSchedule(key) {
      var rows = groups[key];
      tabs.querySelectorAll('button').forEach(function (button) {
        button.classList.toggle('active', button.dataset.group === key);
        button.setAttribute('aria-pressed', String(button.dataset.group === key));
      });
      document.getElementById('agendaList').innerHTML = rows.slice(0, 3).map(f => followupRow(f, leadMap)).join('') +
        (rows.length ? '<a class="section-link agenda-more" href="followups.html?view=' + key.toLowerCase() + '">View ' + key.toLowerCase() + ' (' + rows.length + ') ' + EQ.icon('arrow-right') + '</a>' :
        '<p class="empty-state">No follow-ups in this view.</p>');
    }
    Object.keys(groups).forEach(function (key) {
      var button = document.createElement('button');
      button.className = 'seg-tab';
      button.dataset.group = key;
      button.innerHTML = key + '<span class="tab-count">' + groups[key].length + '</span>';
      button.onclick = () => showSchedule(key);
      tabs.appendChild(button);
    });
    showSchedule(today.length ? 'Today' : late.length ? 'Overdue' : 'Upcoming');

    var chart, range = document.getElementById('trendRange');
    function plot() {
      var ctx = document.getElementById('leadTrendChart');
      var months = getMonthKeys(Number(range.value));
      var counts = months.map(m => visible.filter(l => U.localMonthKey(l.createdAt) === m.key).length);
      ctx.setAttribute('aria-label', 'New leads. ' + months.map((m, i) => m.label + ' ' + counts[i]).join(', '));
      if (!window.Chart) return;
      if (chart) chart.destroy();
      var fill = ctx.getContext('2d').createLinearGradient(0, 0, 0, 250);
      fill.addColorStop(0, 'rgba(33,144,115,.26)');
      fill.addColorStop(1, 'rgba(33,144,115,0)');
      chart = new Chart(ctx, {
        type: 'line',
        data: { labels: months.map(m => m.label), datasets: [{
          label: 'New leads', data: counts, borderColor: '#167963', backgroundColor: fill,
          fill: true, cubicInterpolationMode: 'monotone', borderWidth: 2.5, pointRadius: 3,
          pointHoverRadius: 5, pointBackgroundColor: '#fff', pointBorderWidth: 2
        }] },
        options: {
          animation: false, interaction: { intersect: false, mode: 'index' },
          plugins: { legend: { display: false } },
          scales: {
            x: { grid: { display: false }, border: { display: false }, ticks: { maxRotation: 0 } },
            y: { beginAtZero: true, grid: { color: '#ebeeea', drawTicks: false }, border: { display: false }, ticks: { precision: 0, padding: 10, maxTicksLimit: 6 } }
          }
        }
      });
    }
    range.onchange = plot;
    plot();
  }

  var dataLoadErrors = [];
  function optionalResource(name, promise) {
    return promise.catch(function (err) { dataLoadErrors.push(name + ': ' + (err.message || 'could not be loaded')); return []; });
  }
  var leadsRequest = EQ.api.getLeads({});
  var matchingRequest = leadsRequest.then(function (leads) { return matchingCountsFor(leads); });
  Promise.all([
    leadsRequest, EQ.api.getFollowups({}), EQ.api.getUsers(), EQ.api.getActivities({ limit: 20 }),
    optionalResource('Properties', EQ.api.getProperties({})), optionalResource('Deals', EQ.api.getDeals()),
    optionalResource('Payments', EQ.api.getPayments()), optionalResource('Installments', EQ.api.getInstallments()),
    matchingRequest, EQ.app.ready, optionalResource('Work queue', EQ.api.getWorkQueue()), optionalResource('Review counts', EQ.api.queueMetrics())
  ]).then(function (results) {
    render(results[0], results[1], results[2], results[3], {
      queue: results[10] || [], metrics: results[11] || {}, matchingCounts: results[8], properties: results[4], deals: results[5], payments: results[6], installments: results[7], errors: dataLoadErrors
    });
    bindQueue(results[10] || []);
  }).catch(function (err) {
    host.innerHTML = '<div class="card-panel">' + U.emptyState({ icon: 'exclamation-triangle-fill', title: 'Dashboard could not load', text: err.message || 'Please refresh and try again.' }) + '</div>';
  });
})();
