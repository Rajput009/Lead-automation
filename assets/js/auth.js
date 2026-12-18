/* ==========================================================================
   EstateIQ session / authentication helpers
   ========================================================================== */
(function () {
  'use strict';
  var EQ = (window.EQ = window.EQ || {});
  var KEY = EQ.CONFIG.storageKeys.session;
  var MAX_REMEMBERED_MS = 7 * 24 * 60 * 60 * 1000;
  var MAX_TAB_SESSION_MS = 12 * 60 * 60 * 1000;

  // In httpOnly mode the bearer token is intentionally dropped: it lives only in
  // the HttpOnly cookie, so an XSS payload cannot read it from storage.
  function httpOnly() { return !!EQ.CONFIG.httpOnlySessions; }

  function safeUser(user) {
    if (!user) return null;
    return {
      id: user.id, name: user.name, email: user.email, role: user.role,
      phone: user.phone || '', title: user.title || '',
      token: httpOnly() ? null : (user.token || null)
    };
  }

  function sessionRemembered() {
    return EQ.storage.sessionChannel(KEY) === 'ls';
  }

  function sessionExpiry(result, remember) {
    var maxDuration = remember ? MAX_REMEMBERED_MS : MAX_TAB_SESSION_MS;
    var cap = Date.now() + maxDuration;
    var serverExpiry = result && Date.parse(result.expiresAt);
    return new Date(Number.isFinite(serverExpiry) ? Math.min(serverExpiry, cap) : cap).toISOString();
  }

  function isExpired(session) {
    var expires = session && Date.parse(session.expiresAt);
    if (!Number.isFinite(expires)) {
      // Sessions from older app builds have signedInAt but no explicit expiry.
      var signedInAt = session && Date.parse(session.signedInAt);
      if (!Number.isFinite(signedInAt)) return true;
      expires = signedInAt + MAX_REMEMBERED_MS;
    }
    return Date.now() >= expires;
  }

  EQ.auth = {
    current: function () {
      var value = EQ.storage.getSession(KEY, null);
      if (!value || !value.user) return null;
      if (isExpired(value)) {
        EQ.storage.removeSession(KEY);
        return null;
      }
      // Discard mock-mode sessions that predate the API token. This lets an
      // existing browser profile reach sign-in after switching to Flask mode.
      if (EQ.api.mode() === 'api' && !value.token && !httpOnly()) {
        // Legacy sessions from before the API token existed; force a fresh sign-in.
        EQ.storage.removeSession(KEY);
        return null;
      }
      if (EQ.api.mode() !== 'api' && value.user && value.user.id) {
        var db = EQ.db.get();
        var account = db.users.find(function (x) { return x.id === value.user.id; });
        if (!account || account.active === false) { EQ.storage.removeSession(KEY); return null; }
        // Role and profile changes are read fresh, just like Live API requests re-read users.
        return Object.assign({}, value.user, {
          name: account.name, email: account.email, role: account.role, phone: account.phone || '', title: account.title || ''
        });
      }
      return value.user;
    },

    refresh: function (prefetched) {
      if (EQ.api.mode() !== 'api') return Promise.resolve(EQ.auth.current());
      var session = EQ.storage.getSession(KEY, null);
      if (!session || !session.user) return Promise.resolve(null);
      var userRequest = prefetched ? Promise.resolve(prefetched) : EQ.api.getCurrentUser();
      return userRequest.then(function (result) {
        var raw = result.user || result;
        var updated = safeUser(raw);
        if (!updated || !updated.id) return null;
        var current = EQ.storage.getSession(KEY, null) || session;
        updated.token = current.token || session.token || null;
        EQ.storage.setSession(KEY, Object.assign({}, current, { user: updated }), sessionRemembered());
        return updated;
      });
    },

    login: function (email, password, rememberMe) {
      var remember = rememberMe !== false;
      return EQ.api.login({ email: String(email || '').trim(), password: String(password || ''), rememberMe: remember }).then(function (result) {
        var user = safeUser(result.user || result);
        if (!user || !user.id) throw new Error('The server returned an invalid user session.');
        EQ.storage.setSession(KEY, {
          user: user,
          token: httpOnly() ? null : (result.token || null),
          signedInAt: new Date().toISOString(),
          expiresAt: sessionExpiry(result, remember)
        }, remember);
        return user;
      });
    },

    register: function (details) {
      return EQ.api.register(details).then(function (result) {
        var user = safeUser(result.user || result);
        if (!user || !user.id) throw new Error('The server returned an invalid user session.');
        EQ.storage.setSession(KEY, {
          user: user,
          token: httpOnly() ? null : (result.token || null),
          signedInAt: new Date().toISOString(),
          expiresAt: sessionExpiry(result, true)
        }, true);
        return user;
      });
    },

    logout: function () {
      if (EQ.api.mode() === 'api' && EQ.storage.getSession(KEY, null)) EQ.api.logout().catch(function () {});
      EQ.storage.removeSession(KEY);
      window.location.href = '../login.html';
    },

    requireAuth: function () {
      var user = this.current();
      if (!user) {
        window.location.replace('../login.html');
        return null;
      }
      return user;
    },

    isAdmin: function () { var u = this.current(); return !!u && u.role === 'admin'; },

    canManageTeam: function () { return this.isAdmin(); }
  };
})();
