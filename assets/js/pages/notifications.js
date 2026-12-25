/* In-app notifications. */
(function () {
  'use strict';
  var EQ = window.EQ, U = EQ.utils, host = EQ.app.content(), notifications = [], filter = 'all';

  function render() {
    var unread = notifications.filter(function (n) { return !n.readAt; }).length;
    document.getElementById('notificationDot').hidden = !unread;
    var shown = notifications.filter(function (n) { return filter === 'all' || (filter === 'unread' ? !n.readAt : n.type === filter); });
    EQ.app.setHeading('Notifications', '');
    EQ.app.setActions('<button class="btn btn-light" type="button" id="markAllRead"' + (unread ? '' : ' disabled') + '>Mark all read</button>');
    host.innerHTML = '<section class="card-panel"><div class="segmented-tabs mb-3"><button class="seg-tab' + (filter === 'all' ? ' active' : '') + '" data-filter="all" type="button">All <span class="tab-count">' + notifications.length + '</span></button><button class="seg-tab' + (filter === 'unread' ? ' active' : '') + '" data-filter="unread" type="button">Unread <span class="tab-count">' + unread + '</span></button><button class="seg-tab' + (filter === 'sla' ? ' active' : '') + '" data-filter="sla" type="button">SLA alerts</button><button class="seg-tab' + (filter === 'inquiry' ? ' active' : '') + '" data-filter="inquiry" type="button">Inquiries</button><button class="seg-tab' + (filter === 'followup' ? ' active' : '') + '" data-filter="followup" type="button">Follow-ups</button><button class="seg-tab' + (filter === 'payment' ? ' active' : '') + '" data-filter="payment" type="button">Payments</button><button class="seg-tab' + (filter === 'deal' ? ' active' : '') + '" data-filter="deal" type="button">Deals</button></div><div class="activity-list">' + (shown.length ? shown.map(function (n) {
      var leadLink = n.leadId ? '<a class="section-link" href="lead-detail.html?id=' + encodeURIComponent(n.leadId) + '">Open lead</a>' : '';
      return '<article class="followup-item" style="' + (n.readAt ? 'opacity:.65' : '') + '"><span class="activity-icon' + (n.type === 'payment' ? ' payment' : n.type === 'deal' ? ' deal' : ' followup') + '">' + EQ.icon(n.type === 'payment' ? 'cash-coin' : n.type === 'deal' ? 'house-door-fill' : n.type === 'inquiry' ? 'person-plus-fill' : 'calendar-check-fill') + '</span><div class="followup-body"><div class="followup-title"><strong>' + U.esc(n.title || 'Notification') + '</strong>' + (n.readAt ? '' : ' <span class="pill pill-blue">New</span>') + '</div><div class="followup-sub">' + U.esc(n.body || '') + '</div><small>' + U.esc(U.relativeTime(n.createdAt)) + '</small></div><div class="followup-side">' + leadLink + (n.readAt ? '' : '<button class="btn btn-light btn-sm" type="button" data-read="' + U.esc(n.id) + '">Mark read</button>') + '</div></article>';
    }).join('') : U.emptyState({ icon: 'check-circle-fill', title: 'No notifications', text: 'Due reminders and updates will appear here.' })) + '</div></section>';
    var markAll = document.getElementById('markAllRead'); if (markAll) markAll.addEventListener('click', function () { EQ.api.markAllNotificationsRead().then(reload).catch(function (err) { U.toast(err.message, 'danger'); }); });
    U.qsa('[data-filter]', host).forEach(function (b) { b.addEventListener('click', function () { filter = b.dataset.filter; render(); }); });
    U.qsa('[data-read]', host).forEach(function (b) { b.addEventListener('click', function () { EQ.api.markNotificationRead(b.dataset.read).then(reload).catch(function (err) { U.toast(err.message, 'danger'); }); }); });
  }
  function reload() { return EQ.api.getNotifications().then(function (result) { notifications = result.items || result.notifications || result; render(); }); }
  reload().catch(function (err) { host.innerHTML = '<div class="card-panel">' + U.emptyState({ title: 'Notifications could not load', text: err.message }) + '</div>'; });
})();
