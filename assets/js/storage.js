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

    /** Read a session from tab storage first, then legacy persistent storage. */
    getSession: function (key, fallback) {
      try {
        var raw = ss ? ss.getItem(key) : null;
        if (raw != null) return parse(raw, fallback);
      } catch (err) { /* fall through to memory/local storage */ }
      if (Object.prototype.hasOwnProperty.call(memory, key)) return parse(memory[key], fallback);
      return EQ.storage.get(key, fallback);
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
    },

    /** Remove both persistent and tab-only session copies. */
    removeSession: function (key) {
      removeFrom(ls, key);
      removeFrom(ss, key);
      delete memory[key];
    }
  };
})();
