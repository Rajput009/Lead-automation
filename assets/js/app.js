/* ==========================================================================
   EstateIQ shared authenticated application shell
   ========================================================================== */
(function () {
  'use strict';
  var EQ = (window.EQ = window.EQ || {});
  var U = EQ.utils;
  var activeLinks = [
    { id: 'dashboard', label: 'Overview', hrefAdmin: 'dashboard.html', hrefAgent: 'agent-dashboard.html', section: 'Workspace' },
    { id: 'leads', label: 'Leads', href: 'leads.html', section: 'Workspace' },
    { id: 'followups', label: 'Follow-ups', href: 'followups.html', section: 'Workspace', badge: true },
    { id: 'tasks', label: 'Tasks', href: 'tasks.html', section: 'Workspace', taskBadge: true },
    { id: 'properties', label: 'Properties', href: 'properties.html', section: 'Business' },
    { id: 'payments', label: 'Payments', href: 'payments.html', section: 'Business' },
    { id: 'campaigns', label: 'Campaigns', href: 'campaigns.html', section: 'Business' },
    { id: 'analytics', label: 'Analytics', href: 'analytics.html', section: 'Business' },
    { id: 'team', label: 'Team', href: 'team.html', section: 'Administration', adminOnly: true },
    { id: 'pipeline', label: 'Pipeline settings', href: 'pipeline.html', section: 'Administration', adminOnly: true }
  ];

  function navIcon(id) {
    var paths = {
      dashboard: 'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
      leads: 'M15 7a4 4 0 1 1-8 0 4 4 0 0 1 8 0ZM3 21v-1a7 6 0 0 1 12-4m4-3v8m-4-4h8',
      properties: 'M2 11 12 3l10 8m-18-1v11h6v-7h4v7h6V10',
      followups: 'M4 5h16q1 0 1 1v14q0 1-1 1H4q-1 0-1-1V6q0-1 1-1ZM7 3v4m10-4v4M3 10h18M9 15l2 2 4-4',
      tasks: 'M19 12v8H3V4h12m-7 7 4 4L22 4',
      payments: 'M21 8H5a2 2 0 0 1 0-4h13v4M3 6v12q0 2 2 2h16V8m0 4h-5a2 2 0 0 0 0 4h5',
      campaigns: 'M3 9h5l12-5v16L8 15H3zM8 9v6l2 6H6l-2-6',
      analytics: 'M3 3v18h18M8 16v-5m5 5V5m5 11V9',
      team: 'M13 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0ZM2 20a7 5 0 0 1 14 0m0-16a4 4 0 0 1 0 8m2 3q4 1 4 5',
      pipeline: 'M3 6h3m4 0h11M3 17h11m4 0h3M10 6a2 2 0 1 1-4 0 2 2 0 0 1 4 0Zm8 11a2 2 0 1 1-4 0 2 2 0 0 1 4 0Z',
      notifications: 'M3 18q2-2 2-6V9a7 7 0 0 1 14 0v3q0 4 2 6ZM10 21q2 2 4 0',
      menu: 'M3 5h18M3 12h18M3 19h18',
      close: 'M5 5l14 14M5 19 19 5'
    };
    return '<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round" stroke-linecap="round"><path d="' + paths[id] + '"/></svg>';
  }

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
        navIcon(item.id) + '<span>' + U.esc(item.label) + '</span>' + badge + '</a>';
    });
    return out;
  }

  function shellMarkup(user, active, title, subtitle) {
    var dashHref = user.role === 'admin' ? 'dashboard.html' : 'agent-dashboard.html';
    var roleLabel = user.role === 'admin' ? 'Administrator' : 'Sales agent';
    return '<div class="app-shell" id="appShell">' +
      '<div class="sidebar-backdrop" id="sidebarBackdrop"></div>' +
      '<aside class="sidebar" id="sidebar" aria-label="Primary navigation">' +
        '<div class="sidebar-head"><a class="brand-lockup" href="' + dashHref + '"><span class="brand-mark" aria-hidden="true"></span>EstateIQ</a>' +
          '<button class="icon-button mobile-menu-button" id="closeMenu" aria-label="Close navigation">' + navIcon('close') + '</button></div>' +
        '<nav class="sidebar-nav">' + sectionLinks(user, active) + '</nav>' +
        '<div class="sidebar-bottom">' +
          '<div class="sidebar-user"><span class="sidebar-user-avatar">' + U.avatar(user.name, user.id) + '</span><span class="sidebar-user-copy"><strong>' + U.esc(user.name) + '</strong><small>' + U.esc(roleLabel) + '</small></span>' +
            '<div class="dropdown"><button class="icon-button sidebar-user-menu" type="button" data-bs-toggle="dropdown" aria-expanded="false" aria-label="Open account menu">' + EQ.icon('three-dots-vertical') + '</button>' +
              '<ul class="dropdown-menu dropdown-menu-end"><li><span class="dropdown-item-text"><b>' + U.esc(user.email) + '</b></span></li><li><hr class="dropdown-divider"></li><li><a class="dropdown-item" href="../login.html" data-logout>' + EQ.icon('box-arrow-right') + ' Sign out</a></li></ul></div>' +
          '</div>' +
        '</div>' +
      '</aside>' +
      '<div class="app-main">' +
        '<header class="topbar">' +
          '<button class="icon-button mobile-menu-button" id="mobileMenuButton" type="button" aria-label="Open navigation" aria-controls="sidebar" aria-expanded="false">' + navIcon('menu') + '</button>' +
          '<form class="topbar-search" id="globalSearchForm" role="search"><span>' + EQ.icon('search') + '</span><input id="globalSearchInput" type="search" placeholder="Search leads…" aria-label="Search leads"><kbd>/</kbd></form>' +
          '<div class="topbar-actions"><span class="topbar-date" id="topbarDate"></span>' +
            '<a class="icon-button notification-button" href="notifications.html" aria-label="View notifications" title="Notifications">' + navIcon('notifications') + '<span class="notification-dot" id="notificationDot" hidden></span></a>' +
            (active === 'leads' || active === 'dashboard' ? '' : '<a class="btn btn-outline-primary topbar-add" aria-label="New lead" href="lead-form.html">' + EQ.icon('plus-lg') + '<span>New lead</span></a>') +
          '</div>' +
        '</header>' +
        '<main class="page-content" id="pageContent">' +
          '<div class="page-heading"><div class="page-heading-copy">' + (active === 'leads' && !location.pathname.endsWith('/leads.html') ? '<a class="section-link back-link" href="leads.html">' + EQ.icon('arrow-left') + ' Leads</a>' : '') + '<h1 id="pageTitle">' + U.esc(title) + '</h1><p id="pageSubtitle">' + U.esc(subtitle || '') + '</p></div><div class="page-heading-actions" id="pageActions"></div></div>' +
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
    var body = document.body;
    var active = body.getAttribute('data-active') || 'dashboard';
    var title = body.getAttribute('data-title') || 'Dashboard';
    var subtitle = body.getAttribute('data-subtitle') || '';
    root.innerHTML = shellMarkup(user, active, title, subtitle);
    if (window.Chart && U.chartTheme) U.chartTheme();

    var today = new Date();
    var dateEl = document.getElementById('topbarDate');
    if (dateEl) dateEl.textContent = today.toLocaleDateString(EQ.CONFIG.dateLocale, { weekday: 'short', day: 'numeric', month: 'short' });

    var shell = document.getElementById('appShell');
    var menuButton = document.getElementById('mobileMenuButton');
    var mobile = window.matchMedia('(max-width: 900px)');
    var sidebar = document.getElementById('sidebar');
    var main = shell.querySelector('.app-main');
    var closeMenu = document.getElementById('closeMenu');
    var closeSidebar = function (returnFocus) {
      var wasOpen = shell.classList.contains('sidebar-open');
      shell.classList.remove('sidebar-open');
      main.inert = false;
      sidebar.inert = mobile.matches;
      menuButton.setAttribute('aria-expanded', 'false');
      if (returnFocus && wasOpen && menuButton) menuButton.focus();
    };
    mobile.addEventListener('change', function () { closeSidebar(); });
    closeSidebar();
    menuButton.addEventListener('click', function () {
      shell.classList.add('sidebar-open');
      menuButton.setAttribute('aria-expanded', 'true');
      sidebar.inert = false;
      main.inert = true;
      closeMenu.focus();
    });
    closeMenu.addEventListener('click', function () { closeSidebar(true); });
    document.getElementById('sidebarBackdrop').addEventListener('click', function () { closeSidebar(true); });
    document.addEventListener('keydown', function (event) {
      if (event.key === '/' && !event.ctrlKey && !event.metaKey && !event.altKey &&
          !main.inert && !document.querySelector('.modal.show') &&
          !event.target.closest('input, select, textarea, [contenteditable]')) {
        event.preventDefault();
        document.getElementById('globalSearchInput').focus();
      }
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

  }

  EQ.app = {
    init: init,
    ready: readyPromise,
    setHeading: function (title, subtitle) {
      if (title) {
        document.title = title + ' · EstateIQ';
        document.getElementById('pageTitle').textContent = title;
      }
      if (subtitle != null) document.getElementById('pageSubtitle').textContent = subtitle;
    },
    setActions: function (html) { document.getElementById('pageActions').innerHTML = html || ''; },
    content: function () { return document.getElementById('pageView'); },
    user: function () { return EQ.auth.current(); }
  };
  init();
})();
