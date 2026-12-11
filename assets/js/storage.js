/* ==========================================================================
   EstateIQ - safe storage wrapper
   --------------------------------------------------------------------------
   Uses localStorage when the browser allows it, otherwise falls back to an
   in-memory store. Authentication sessions can instead use sessionStorage
   when the user does not choose to stay signed in.
   ========================================================================== */
(function () {
  'use strict';
  var EQ = (window.EQ = window.EQ || {});

  var memory = {};
  var ls = null;
  var ss = null;

  try {
    var testKey = '__estateiq_test__';
    window.localStorage.setItem(testKey, '1');
    window.localStorage.removeItem(testKey);
    ls = window.localStorage;
  } catch (err) {
    ls = null;
  }
  try {
    var sessionTestKey = '__estateiq_session_test__';
    window.sessionStorage.setItem(sessionTestKey, '1');
    window.sessionStorage.removeItem(sessionTestKey);
    ss = window.sessionStorage;
  } catch (err) {
    ss = null;
  }

  function parse(raw, fallback) {
    try { return raw == null ? fallback : JSON.parse(raw); }
    catch (err) { return fallback; }
  }
  function removeFrom(storage, key) {
    try { if (storage) storage.removeItem(key); }
    catch (err) { /* ignore blocked storage */ }
  }

  // window.name survives same-tab navigation even when localStorage and
  // sessionStorage are blocked (e.g. third-party preview iframes). Payload is
  // stored as "<prefix><json>[\n<previous name>]" so unrelated name content
  // set by an embedding host is preserved and restored on sign-out.
  var NAME_PREFIX = 'EstateIQSession!';
  function nameForeign() {
    try {
      var current = window.name;
      if (typeof current !== 'string' || !current) return '';
      if (current.indexOf(NAME_PREFIX) !== 0) return current;
      var body = current.slice(NAME_PREFIX.length);
      var cut = body.indexOf('\n');
      return cut >= 0 ? body.slice(cut + 1) : '';
    } catch (err) { return ''; }
  }
  function namePayload() {
    try {
      var current = window.name;
      if (typeof current !== 'string' || current.indexOf(NAME_PREFIX) !== 0) return null;
      var body = current.slice(NAME_PREFIX.length);
      var cut = body.indexOf('\n');
      return cut >= 0 ? body.slice(0, cut) : body;
    } catch (err) { return null; }
  }
  function writeNameSession(raw) {
    try {
      var foreign = nameForeign();
      window.name = NAME_PREFIX + raw + (foreign ? '\n' + foreign : '');
    } catch (err) { /* ignore blocked window.name */ }
  }
  function clearNameSession() {
    try { window.name = nameForeign(); } catch (err) { /* ignore */ }
  }

  EQ.storage = {
    /** true when regular app data survives a page reload */
    persistent: !!ls,

    get: function (key, fallback) {
      try {
        var raw = ls ? ls.getItem(key) : memory[key];
        return parse(raw, fallback);
      } catch (err) {
        return fallback;
      }
    },

    set: function (key, value) {
      var raw = JSON.stringify(value);
      try {
        if (ls) ls.setItem(key, raw);
        else memory[key] = raw;
      } catch (err) {
        memory[key] = raw; // quota exceeded or blocked: keep it for this page only
      }
    },

    remove: function (key) {
      removeFrom(ls, key);
      delete memory[key];
    },

    /** Read a session, preferring whichever stored copy carries an API token.
        sessionStorage is per-tab while localStorage is shared, so a stale
        tab-scoped copy must never shadow a fresher sign-in from another tab. */
    getSession: function (key, fallback) {
      var candidates = [];
      try {
        var tabRaw = ss ? ss.getItem(key) : null;
        if (tabRaw != null) candidates.push(parse(tabRaw, null));
      } catch (err) { /* fall through to memory/local storage */ }
      if (Object.prototype.hasOwnProperty.call(memory, key)) candidates.push(parse(memory[key], null));
      try {
        var persistentRaw = ls ? ls.getItem(key) : null;
        if (persistentRaw != null) candidates.push(parse(persistentRaw, null));
      } catch (err) { /* ignore blocked storage */ }
      var carried = namePayload();
      if (carried != null) candidates.push(parse(carried, null));
      candidates = candidates.filter(function (value) { return value && value.user; });
      if (!candidates.length) {
        if (Object.prototype.hasOwnProperty.call(memory, key)) return parse(memory[key], fallback);
        return EQ.storage.get(key, fallback);
      }
      var withToken = candidates.filter(function (value) { return !!value.token; });
      var pool = withToken.length ? withToken : candidates;
      pool.sort(function (a, b) {
        return (Date.parse(a.signedInAt || '') || 0) - (Date.parse(b.signedInAt || '') || 0);
      });
      return pool[pool.length - 1];
    },

    /** Keep a session in localStorage only when the user opts in. */
    setSession: function (key, value, remember) {
      var raw = JSON.stringify(value);
      removeFrom(ls, key);
      removeFrom(ss, key);
      delete memory[key];
      try {
        if (remember && ls) ls.setItem(key, raw);
        else if (ss) ss.setItem(key, raw);
        else memory[key] = raw;
      } catch (err) {
        memory[key] = raw;
      }
      // Always mirror into window.name so the session survives page loads even
      // when every Web Storage API is blocked by the hosting environment.
      writeNameSession(raw);
    },

    /** Remove both persistent and tab-only session copies. */
    removeSession: function (key) {
      removeFrom(ls, key);
      removeFrom(ss, key);
      delete memory[key];
      clearNameSession();
    },

    /** Which store currently holds the session copy (for diagnostics). */
    sessionChannel: function (key) {
      try { if (ls && ls.getItem(key)) return 'ls'; } catch (err) { /* ignore */ }
      try { if (ss && ss.getItem(key)) return 'ss'; } catch (err) { /* ignore */ }
      if (namePayload() != null) return 'name';
      if (Object.prototype.hasOwnProperty.call(memory, key)) return 'mem';
      return 'none';
    }
  };
})();
