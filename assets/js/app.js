/* ==========================================================================
   EstateIQ shared authenticated application shell
   ========================================================================== */
(function () {
  'use strict';
  var EQ = (window.EQ = window.EQ || {});
  var U = EQ.utils;
  var activeLinks = [
    { id: 'dashboard', label: 'Dashboard', icon: 'grid-fill', hrefAdmin: 'dashboard.html', hrefAgent: 'agent-dashboard.html', section: 'Workspace' },
    { id: 'team', label: 'Team', icon: 'people-fill', href: 'team.html', section: 'Workspace', adminOnly: true },
    { id: 'leads', label: 'Lead management', icon: 'people', href: 'leads.html', section: 'CRM' },
    { id: 'properties', label: 'Properties', icon: 'house-door-fill', href: 'properties.html', section: 'CRM' },
    { id: 'followups', label: 'Follow-ups', icon: 'calendar-check-fill', href: 'followups.html', section: 'CRM', badge: true },
    { id: 'tasks', label: 'Tasks', icon: 'list-check', href: 'tasks.html', section: 'CRM', taskBadge: true },
    { id: 'campaigns', label: 'Campaigns', icon: 'send-fill', href: 'campaigns.html', section: 'CRM' },
    { id: 'pipeline', label: 'Pipeline settings', icon: 'kanban-fill', href: 'pipeline.html', section: 'CRM', adminOnly: true },
    { id: 'payments', label: 'Payments', icon: 'wallet2', href: 'payments.html', section: 'Operations' },
    { id: 'notifications', label: 'Notifications', icon: 'bell-fill', href: 'notifications.html', section: 'Operations' },
    { id: 'analytics', label: 'Analytics & reports', icon: 'bar-chart-fill', href: 'analytics.html', section: 'Insights' }
  ];

  // Resolves once /api/bootstrap has applied (or failed) — pages that render
  // admin-configurable stage lists should wait for this before their first paint.
  var readyResolve;
  var readyPromise = new Promise(function (resolve) { readyResolve = resolve; });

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
      if (item.taskBadge) badge = '<span class="nav-badge" id="sidebarTaskCount"></span>';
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
          '<span class="brand-copy"><strong>Estate<span>IQ</span></strong></span>' +
        '</a>' +
        '<nav class="sidebar-nav">' + sectionLinks(user, active) + '</nav>' +
        '<div class="sidebar-bottom">' +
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
          '<form class="topbar-search" id="globalSearchForm" role="search"><span>' + EQ.icon('search') + '</span><input id="globalSearchInput" type="search" placeholder="Search leads, contacts..." aria-label="Search leads"><kbd>Enter</kbd></form>' +
          '<div class="topbar-actions"><span class="topbar-date" id="topbarDate"></span>' +
            '<a class="icon-button notification-button" href="notifications.html" aria-label="View notifications" title="Notifications">' + EQ.icon('bell-fill') + '<span class="notification-dot" id="notificationDot" hidden></span></a>' +
            '<a class="btn btn-primary btn-sm topbar-add" href="lead-form.html">' + EQ.icon('plus-lg') + '<span>New lead</span></a>' +
            '<div class="dropdown topbar-profile"><button class="profile-trigger" type="button" data-bs-toggle="dropdown" aria-expanded="false">' + U.avatar(user.name, user.id) + '<span class="profile-trigger-copy"><strong>' + U.esc(user.name.split(' ')[0]) + '</strong><small>' + U.esc(roleLabel) + '</small></span>' + EQ.icon('chevron-down') + '</button><ul class="dropdown-menu dropdown-menu-end"><li><span class="dropdown-item-text"><b>' + U.esc(user.email) + '</b></span></li><li><hr class="dropdown-divider"></li><li><a class="dropdown-item" href="../login.html" data-logout>' + EQ.icon('box-arrow-right') + ' Sign out</a></li></ul></div>' +
          '</div>' +
        '</header>' +
        '<main class="page-content" id="pageContent">' +
          '<div class="page-heading"><div class="page-heading-copy"><div class="eyebrow" id="pageEyebrow">' + U.esc(eyebrow || 'Workspace') + '</div><h1 id="pageTitle">' + U.esc(title) + '</h1><p id="pageSubtitle">' + U.esc(subtitle || '') + '</p></div><div class="page-heading-actions" id="pageActions"></div></div>' +
          '<div id="pageView"><div class="page-loading"><span class="spinner-border" role="status" aria-label="Loading"></span><span>Loading your workspace…</span></div></div>' +
        '</main>' +
      '</div>' +
    '</div>';
  }

  function init() {
    var root = document.getElementById('appRoot');
    if (!root || !EQ.auth) return;
    var user = EQ.auth.requireAuth();
    if (!user) return;
    var originalRole = user.role;
    var originalName = user.name;
    var originalEmail = user.email;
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
    var menuButton = document.getElementById('mobileMenuButton');
    var closeSidebar = function (returnFocus) {
      var wasOpen = shell.classList.contains('sidebar-open');
      shell.classList.remove('sidebar-open');
      if (returnFocus && wasOpen && menuButton) menuButton.focus();
    };
    menuButton.addEventListener('click', function () { shell.classList.toggle('sidebar-open'); });
    document.getElementById('sidebarBackdrop').addEventListener('click', function () { closeSidebar(true); });
    document.addEventListener('keydown', function (event) {
      if (event.key === 'Escape' && shell.classList.contains('sidebar-open')) closeSidebar(true);
    });
    U.qsa('[data-logout]').forEach(function (el) { el.addEventListener('click', function (e) { e.preventDefault(); EQ.auth.logout(); }); });

    var searchForm = document.getElementById('globalSearchForm');
    searchForm.addEventListener('submit', function (e) {
      e.preventDefault();
      var q = document.getElementById('globalSearchInput').value.trim();
      window.location.href = 'leads.html' + (q ? '?q=' + encodeURIComponent(q) : '');
    });

    function applyCrmConfig(crm) {
      if (!crm) return;
      EQ.crm = crm;
      // Keep the shared statuses array in place so every page that already
      // rendered EQ.CONFIG.options.statuses picks up admin-configured stages.
      var stageNames = (crm.stageNames || []).filter(Boolean);
      if (stageNames.length) {
        var statuses = EQ.CONFIG.options.statuses;
        statuses.splice.apply(statuses, [0, statuses.length].concat(stageNames));
      }
    }

    EQ.api.getBootstrap().then(function (result) {
      applyCrmConfig(result.crm);
      var counts = result.followupCounts || {};
      var followupCount = Number(counts.today || 0) + Number(counts.overdue || 0);
      var badge = document.getElementById('sidebarFollowupCount');
      if (badge && followupCount) { badge.textContent = followupCount > 99 ? '99+' : followupCount; badge.hidden = false; }
      if (badge && !followupCount) badge.hidden = true;
      var taskCounts = result.taskCounts || {};
      var taskCount = Number(taskCounts.today || 0) + Number(taskCounts.overdue || 0);
      var taskBadge = document.getElementById('sidebarTaskCount');
      if (taskBadge && taskCount) { taskBadge.textContent = taskCount > 99 ? '99+' : taskCount; taskBadge.hidden = false; }
      if (taskBadge && !taskCount) taskBadge.hidden = true;
      var dot = document.getElementById('notificationDot');
      if (dot) dot.hidden = !Number(result.unreadCount || 0);
      readyResolve(result);
      return result.user;
    }, function () {
      readyResolve(null);
      return undefined;
    }).then(function (prefetched) {
      return EQ.auth.refresh(prefetched);
    }).then(function (refreshed) {
      if (!refreshed) return;
      if (refreshed.role !== originalRole || refreshed.name !== originalName || refreshed.email !== originalEmail) {
        if (window.location.reload) window.location.reload();
      }
    }).catch(function () { /* rendered cache remains; backend still enforces current permissions */ });

    if (window.matchMedia && window.matchMedia('(max-width: 980px)').matches) closeSidebar();
  }

  EQ.app = {
    init: init,
    ready: readyPromise,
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
