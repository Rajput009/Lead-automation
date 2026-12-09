/* ==========================================================================
   EstateIQ shared authenticated application shell
   ========================================================================== */
(function () {
  'use strict';
  var EQ = (window.EQ = window.EQ || {});
  var U = EQ.utils;
  var activeLinks = [
    { id: 'dashboard', label: 'Dashboard', icon: 'grid-fill', hrefAdmin: 'dashboard.html', hrefAgent: 'agent-dashboard.html', section: 'Workspace' },
    { id: 'leads', label: 'Lead management', icon: 'people', href: 'leads.html', section: 'CRM' },
    { id: 'properties', label: 'Properties', icon: 'house-door-fill', href: 'properties.html', section: 'CRM' },
    { id: 'followups', label: 'Follow-ups', icon: 'calendar-check-fill', href: 'followups.html', section: 'CRM', badge: true },
    { id: 'payments', label: 'Payments', icon: 'wallet2', href: 'payments.html', section: 'Operations' },
    { id: 'notifications', label: 'Notifications', icon: 'bell-fill', href: 'notifications.html', section: 'Operations' },
    { id: 'team', label: 'Team', icon: 'people-fill', href: 'team.html', section: 'Workspace', adminOnly: true },
    { id: 'analytics', label: 'Analytics & reports', icon: 'bar-chart-fill', href: 'analytics.html', section: 'Insights' }
  ];

  function sectionLinks(user, active) {
    var currentSection = '';
    var out = '';
    activeLinks.forEach(function (item) {
      if (item.adminOnly && user.role !== 'admin') return;
      if (item.section !== currentSection) {
        currentSection = item.section;
        out += '<div class="sidebar-section-label">' + U.esc(currentSection) + '</div>';
      }
      var href = item.href || (user.role === 'admin' ? item.hrefAdmin : item.hrefAgent);
      var badge = item.badge ? '<span class="nav-badge" id="sidebarFollowupCount"></span>' : '';
      out += '<a class="sidebar-link' + (active === item.id ? ' active' : '') + '" href="' + href + '"' + (active === item.id ? ' aria-current="page"' : '') + '>' +
        EQ.icon(item.icon) + '<span>' + U.esc(item.label) + '</span>' + badge + '</a>';
    });
    return out;
  }

  function shellMarkup(user, active, title, subtitle, eyebrow) {
    var dashHref = user.role === 'admin' ? 'dashboard.html' : 'agent-dashboard.html';
    var roleLabel = user.role === 'admin' ? 'Administrator' : 'Sales agent';
    var mode = EQ.api.mode();
    return '<div class="app-shell" id="appShell">' +
      '<div class="sidebar-backdrop" id="sidebarBackdrop"></div>' +
      '<aside class="sidebar" id="sidebar" aria-label="Primary navigation">' +
        '<a class="brand-lockup" href="' + dashHref + '">' +
          '<span class="brand-mark">' + EQ.icon('house-heart-fill') + '<span class="brand-mark-dot"></span></span>' +
          '<span class="brand-copy"><strong>Estate<span>IQ</span></strong><small>REAL ESTATE INTELLIGENCE</small></span>' +
        '</a>' +
        '<div class="workspace-switcher"><span class="workspace-avatar">E</span><span class="workspace-copy"><strong>EstateIQ Realty</strong><small>Chakwal · Pakistan</small></span>' + EQ.icon('chevron-down') + '</div>' +
        '<nav class="sidebar-nav">' + sectionLinks(user, active) +
          '<div class="sidebar-section-label sidebar-quick-label">Quick actions</div>' +
          '<a class="sidebar-link sidebar-link-create" href="lead-form.html">' + EQ.icon('person-plus-fill') + '<span>Add a new lead</span></a>' +
        '</nav>' +
        '<div class="sidebar-bottom">' +
          '<div class="sidebar-ai-card"><div class="ai-card-icon">' + EQ.icon('stars') + '</div><div><strong>AI lead scoring</strong><p>Prioritize the leads most likely to convert.</p><a href="analytics.html">Explore insights ' + EQ.icon('arrow-right') + '</a></div></div>' +
          '<div class="sidebar-user"><span class="sidebar-user-avatar">' + U.avatar(user.name, user.id) + '</span><span class="sidebar-user-copy"><strong>' + U.esc(user.name) + '</strong><small>' + U.esc(roleLabel) + '</small></span>' +
            '<div class="dropdown"><button class="icon-button sidebar-user-menu" type="button" data-bs-toggle="dropdown" aria-expanded="false" aria-label="Open account menu">' + EQ.icon('three-dots-vertical') + '</button>' +
              '<ul class="dropdown-menu dropdown-menu-end"><li><span class="dropdown-item-text"><b>' + U.esc(user.email) + '</b></span></li><li><hr class="dropdown-divider"></li><li><a class="dropdown-item" href="../login.html" data-logout>' + EQ.icon('box-arrow-right') + ' Sign out</a></li></ul></div>' +
          '</div>' +
          '<div class="sidebar-mode"><span class="mode-indicator"></span><span>' + (mode === 'mock' ? 'Demo data · saved in browser' : 'Connected to EstateIQ API') + '</span></div>' +
        '</div>' +
      '</aside>' +
      '<div class="app-main">' +
        '<header class="topbar">' +
          '<button class="icon-button mobile-menu-button" id="mobileMenuButton" type="button" aria-label="Open navigation">' + EQ.icon('list-ul') + '</button>' +
          '<div class="topbar-breadcrumb"><span>EstateIQ</span>' + EQ.icon('chevron-right') + '<strong>' + U.esc(title) + '</strong></div>' +
          '<form class="topbar-search" id="globalSearchForm" role="search"><span>' + EQ.icon('search') + '</span><input id="globalSearchInput" type="search" placeholder="Search leads, contacts..." aria-label="Search leads"><kbd>Enter</kbd></form>' +
          '<div class="topbar-actions"><span class="topbar-date" id="topbarDate"></span>' +
            '<a class="icon-button notification-button" href="notifications.html" aria-label="View notifications" title="Notifications">' + EQ.icon('bell-fill') + '<span class="notification-dot" id="notificationDot" hidden></span></a>' +
            '<a class="btn btn-primary btn-sm topbar-add" href="lead-form.html">' + EQ.icon('plus-lg') + '<span>New lead</span></a>' +
            '<div class="dropdown topbar-profile"><button class="profile-trigger" type="button" data-bs-toggle="dropdown" aria-expanded="false">' + U.avatar(user.name, user.id) + '<span class="profile-trigger-copy"><strong>' + U.esc(user.name.split(' ')[0]) + '</strong><small>' + U.esc(roleLabel) + '</small></span>' + EQ.icon('chevron-down') + '</button><ul class="dropdown-menu dropdown-menu-end"><li><span class="dropdown-item-text"><b>' + U.esc(user.email) + '</b></span></li><li><hr class="dropdown-divider"></li><li><a class="dropdown-item" href="../login.html" data-logout>' + EQ.icon('box-arrow-right') + ' Sign out</a></li></ul></div>' +
          '</div>' +
        '</header>' +
        '<main class="page-content" id="pageContent">' +
          '<div class="page-heading"><div class="page-heading-copy"><div class="eyebrow" id="pageEyebrow">' + U.esc(eyebrow || 'Workspace') + '</div><h1 id="pageTitle">' + U.esc(title) + '</h1><p id="pageSubtitle">' + U.esc(subtitle || '') + '</p></div><div class="page-heading-actions" id="pageActions"></div></div>' +
          '<div id="pageView"></div>' +
          '<footer class="page-footer"><span>EstateIQ <span class="footer-dot">·</span> AI-powered real estate CRM</span><span>Frontend + Flask prototype <span class="footer-dot">·</span> v' + U.esc(EQ.CONFIG.version) + '</span></footer>' +
        '</main>' +
      '</div>' +
    '</div>';
  }

  function init() {
    var root = document.getElementById('appRoot');
    if (!root || !EQ.auth) return;
    var user = EQ.auth.requireAuth();
    if (!user) return;
    if (EQ.api.mode() === 'mock') EQ.db.init();

    var body = document.body;
    var active = body.getAttribute('data-active') || 'dashboard';
    var title = body.getAttribute('data-title') || 'Dashboard';
    var subtitle = body.getAttribute('data-subtitle') || '';
    var eyebrow = body.getAttribute('data-eyebrow') || 'Workspace';
    root.innerHTML = shellMarkup(user, active, title, subtitle, eyebrow);
    if (window.Chart && U.chartTheme) U.chartTheme();

    var today = new Date();
    var dateEl = document.getElementById('topbarDate');
    if (dateEl) dateEl.textContent = today.toLocaleDateString(EQ.CONFIG.dateLocale, { weekday: 'short', day: 'numeric', month: 'short' });

    var shell = document.getElementById('appShell');
    var closeSidebar = function () { shell.classList.remove('sidebar-open'); };
    document.getElementById('mobileMenuButton').addEventListener('click', function () { shell.classList.toggle('sidebar-open'); });
    document.getElementById('sidebarBackdrop').addEventListener('click', closeSidebar);
    U.qsa('[data-logout]').forEach(function (el) { el.addEventListener('click', function (e) { e.preventDefault(); EQ.auth.logout(); }); });

    var searchForm = document.getElementById('globalSearchForm');
    searchForm.addEventListener('submit', function (e) {
      e.preventDefault();
      var q = document.getElementById('globalSearchInput').value.trim();
      window.location.href = 'leads.html' + (q ? '?q=' + encodeURIComponent(q) : '');
    });

    EQ.api.getFollowups({ bucket: 'today' }).then(function (rows) {
      var pending = rows.length;
      EQ.api.getFollowups({ bucket: 'overdue' }).then(function (late) {
        var count = pending + late.length;
        var badge = document.getElementById('sidebarFollowupCount');
        if (badge && count) { badge.textContent = count > 99 ? '99+' : count; badge.hidden = false; }
        if (badge && !count) badge.hidden = true;
      }).catch(function () {});
    }).catch(function () {});
    if (EQ.api.getNotifications) EQ.api.getNotifications().then(function (result) {
      var count = Number(result.unreadCount || (result.items || []).filter(function (n) { return !n.readAt; }).length || 0);
      var dot = document.getElementById('notificationDot'); if (dot) dot.hidden = !count;
    }).catch(function () {});

    if (window.matchMedia && window.matchMedia('(max-width: 980px)').matches) closeSidebar();
  }

  EQ.app = {
    init: init,
    setHeading: function (title, subtitle, eyebrow) {
      if (title) document.getElementById('pageTitle').textContent = title;
      if (subtitle != null) document.getElementById('pageSubtitle').textContent = subtitle;
      if (eyebrow) document.getElementById('pageEyebrow').textContent = eyebrow;
    },
    setActions: function (html) { document.getElementById('pageActions').innerHTML = html || ''; },
    content: function () { return document.getElementById('pageView'); },
    user: function () { return EQ.auth.current(); }
  };
  init();
})();
