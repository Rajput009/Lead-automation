#!/usr/bin/env node
/**
 * Tiny dependency-free static server for the EstateIQ prototype.
 * Optional: proxy same-origin /api/* requests to the Flask API by setting
 * ESTATEIQ_API_TARGET to the backend origin (server-side only).
 */
import http from 'node:http';
import https from 'node:https';
import path from 'node:path';
import fs from 'node:fs';
import zlib from 'node:zlib';
import { pipeline } from 'node:stream';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const REAL_ROOT = fs.realpathSync(ROOT);
const PUBLIC_ROOTS = ['assets', 'pages'].map((name) => fs.realpathSync(path.join(REAL_ROOT, name)));
const PUBLIC_ROOT_FILES = new Set(['index.html', 'login.html', 'register.html', 'forgot.html', 'public-inquiry.html'].map((name) => path.join(REAL_ROOT, name)));
const PORT = Number(process.env.PORT || 8000);
const HOST = process.env.HOST || '0.0.0.0';
const API_TARGET = (process.env.ESTATEIQ_API_TARGET || '').replace(/\/$/, '');
const MIME = {
  '.html': 'text/html; charset=utf-8', '.css': 'text/css; charset=utf-8', '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8', '.json': 'application/json; charset=utf-8', '.svg': 'image/svg+xml',
  '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.webp': 'image/webp', '.gif': 'image/gif',
  '.woff2': 'font/woff2', '.woff': 'font/woff', '.ttf': 'font/ttf', '.csv': 'text/csv; charset=utf-8',
  '.md': 'text/markdown; charset=utf-8', '.pdf': 'application/pdf'
};
const HOP_BY_HOP = new Set(['connection', 'keep-alive', 'proxy-authenticate', 'proxy-authorization', 'te', 'trailer', 'transfer-encoding', 'upgrade', 'host']);

// Defence in depth for the browser surface. The UI ships no inline scripts and
// no third-party origins, so a strict policy is affordable; 'unsafe-inline' is
// allowed for styles only because Bootstrap components set inline style rules.
const CONTENT_SECURITY_POLICY = [
  "default-src 'self'",
  "script-src 'self'",
  "style-src 'self' 'unsafe-inline'",
  "img-src 'self' data: https:",
  "font-src 'self' data:",
  "connect-src 'self'",
  "object-src 'none'",
  "base-uri 'self'",
  "form-action 'self'",
  "frame-ancestors 'self'"
].join('; ');

const SECURITY_HEADERS = {
  'X-Content-Type-Options': 'nosniff',
  'X-Frame-Options': 'SAMEORIGIN',
  'Referrer-Policy': 'strict-origin-when-cross-origin',
  'Permissions-Policy': 'geolocation=(), microphone=(), camera=()',
  'Cross-Origin-Opener-Policy': 'same-origin',
  'Content-Security-Policy': CONTENT_SECURITY_POLICY
};

// Compressible payloads. JSON API responses at CRM scale are ~90% redundant,
// and clients are usually on the far side of a network, so this is the single
// largest user-visible latency win.
const COMPRESSIBLE_TYPES = /^(?:application\/json|text\/|image\/svg\+xml|application\/javascript)/i;
const SQUASH_DEFAULT_MIN_BYTES = 1024;
const COMPRESSIBLE_EXTENSIONS = /\.(?:js|mjs|css|json|svg|html|csv|txt|md)$/i;

function prefersGzip(req) {
  return /\bgzip\b/i.test(req.headers['accept-encoding'] || '');
}

/** Stream-compress a buffer or upstream response when the client accepts gzip. */
function squash(req, res, headers, statusCode, source, minBytes) {
  const threshold = minBytes === undefined ? SQUASH_DEFAULT_MIN_BYTES : minBytes;
  const type = headers['content-type'] || headers['Content-Type'] || '';
  if (!prefersGzip(req) || !COMPRESSIBLE_TYPES.test(type)) return false;
  if (source === null && Number(headers['content-length'] || 0) < threshold) return false;
  const output = { ...headers, 'Content-Encoding': 'gzip', Vary: 'Accept-Encoding' };
  delete output['content-length'];
  delete output['Content-Length'];
  res.writeHead(statusCode, output);
  const gzip = zlib.createGzip({ level: zlib.constants.Z_BEST_SPEED });
  if (source === null) {
    res.end();
    return true;
  }
  pipeline(source, gzip, res, () => {});
  return true;
}

function send(res, status, type, body) {
  res.writeHead(status, { ...SECURITY_HEADERS, 'Content-Type': type, 'Cache-Control': 'no-store' });
  res.end(body);
}

function isApiPath(urlPath) {
  return urlPath === '/api' || urlPath.startsWith('/api/');
}

function proxyApi(req, res, requestUrl) {
  if (!API_TARGET) {
    send(res, 503, MIME['.json'], JSON.stringify({ message: 'API proxy is not configured. Set ESTATEIQ_API_TARGET or keep EstateIQ in mock mode.' }));
    return;
  }
  let target;
  try {
    target = new URL(requestUrl.pathname + requestUrl.search, API_TARGET + '/');
  } catch (error) {
    send(res, 502, MIME['.json'], JSON.stringify({ message: 'The configured API target is invalid.' }));
    return;
  }
  const transport = target.protocol === 'https:' ? https : http;
  if (target.protocol !== 'http:' && target.protocol !== 'https:') {
    send(res, 502, MIME['.json'], JSON.stringify({ message: 'API target must use HTTP or HTTPS.' }));
    return;
  }
  const headers = {};
  Object.keys(req.headers).forEach((name) => {
    const lowerName = name.toLowerCase();
    if (!HOP_BY_HOP.has(lowerName) && lowerName !== 'x-forwarded-for' && lowerName !== 'x-real-ip') headers[name] = req.headers[name];
  });

  // This proxy is the trusted hop for the local API. Replace any client-supplied
  // forwarded address instead of trusting or concatenating it.
  const remoteAddress = req.socket.remoteAddress || '';
  if (remoteAddress) headers['X-Forwarded-For'] = remoteAddress;
  const hasAuthorization = Boolean(headers.authorization || headers.Authorization);
  const hasSessionCookie = String(headers.cookie || '').includes('estateiq_session=');
  console.log(
    `[proxy] ${req.method} ${requestUrl.pathname} auth=${hasAuthorization ? 'present' : 'NONE'} cookie=${hasSessionCookie ? 'session' : 'NONE'}`
  );

  headers.host = target.host;
  const upstream = transport.request(target, { method: req.method, headers }, (apiRes) => {
    const responseHeaders = {};
    Object.keys(apiRes.headers).forEach((name) => {
      if (!HOP_BY_HOP.has(name.toLowerCase())) responseHeaders[name] = apiRes.headers[name];
    });
    Object.entries(SECURITY_HEADERS).forEach(([name, value]) => { responseHeaders[name] = value; });
    if (squash(req, res, responseHeaders, apiRes.statusCode || 502, apiRes)) return;
    res.writeHead(apiRes.statusCode || 502, responseHeaders);
    apiRes.pipe(res);
  });
  upstream.on('error', (error) => {
    if (!res.headersSent) send(res, 502, MIME['.json'], JSON.stringify({ message: 'Could not reach the configured EstateIQ API.', detail: error.message }));
    else res.destroy(error);
  });
  req.pipe(upstream);
}

function isWithin(root, candidate) {
  const relative = path.relative(root, candidate);
  return relative === '' || (relative !== '..' && !relative.startsWith('..' + path.sep) && !path.isAbsolute(relative));
}

function isPublicFile(filePath) {
  return PUBLIC_ROOT_FILES.has(filePath) || PUBLIC_ROOTS.some((root) => isWithin(root, filePath));
}

function serveStatic(req, res, requestUrl) {
  if (req.method !== 'GET' && req.method !== 'HEAD') {
    send(res, 405, 'text/plain; charset=utf-8', 'Method Not Allowed');
    return;
  }
  let decoded;
  try { decoded = decodeURIComponent(requestUrl.pathname); }
  catch (error) { send(res, 400, 'text/plain; charset=utf-8', 'Bad Request'); return; }
  const relative = decoded.replace(/^\/+/, '') || 'index.html';
  if (relative.split(/[\\/]+/).some((part) => part.startsWith('.'))) {
    send(res, 404, 'text/plain; charset=utf-8', 'Not Found');
    return;
  }
  let filePath = path.resolve(REAL_ROOT, relative);
  if (!isPublicFile(filePath)) {
    send(res, 404, 'text/plain; charset=utf-8', 'Not Found');
    return;
  }
  try {
    const stat = fs.statSync(filePath);
    if (stat.isDirectory()) filePath = path.join(filePath, 'index.html');
    filePath = fs.realpathSync(filePath);
    if (!isPublicFile(filePath)) throw new Error('File is outside the public asset allowlist');
    const finalStat = fs.statSync(filePath);
    if (!finalStat.isFile()) throw new Error('Not a file');
    const type = MIME[path.extname(filePath).toLowerCase()] || 'application/octet-stream';
    const headers = {
      ...SECURITY_HEADERS,
      'Content-Type': type,
      'Cache-Control': /\.(?:html|js|mjs|css)$/.test(filePath) ? 'no-cache' : 'public, max-age=3600'
    };
    if (req.method === 'HEAD') {
      headers['Content-Length'] = finalStat.size;
      res.writeHead(200, headers);
      res.end();
      return;
    }
    // Compress text assets in flight; binary assets stream unchanged.
    if (COMPRESSIBLE_EXTENSIONS.test(filePath) && prefersGzip(req) && finalStat.size >= SQUASH_DEFAULT_MIN_BYTES) {
      squash(req, res, headers, 200, fs.createReadStream(filePath), 0);
      return;
    }
    headers['Content-Length'] = finalStat.size;
    res.writeHead(200, headers);
    fs.createReadStream(filePath).pipe(res);
  } catch (error) {
    send(res, 404, 'text/plain; charset=utf-8', 'Not Found');
  }
}
const server = http.createServer((req, res) => {
  let requestUrl;
  try { requestUrl = new URL(req.url || '/', `http://${req.headers.host || 'localhost'}`); }
  catch (error) { send(res, 400, 'text/plain; charset=utf-8', 'Bad Request'); return; }
  if (isApiPath(requestUrl.pathname)) proxyApi(req, res, requestUrl);
  else serveStatic(req, res, requestUrl);
});

server.listen(PORT, HOST, () => {
  console.log(`EstateIQ frontend: http://${HOST}:${PORT}`);
  console.log(API_TARGET ? `API proxy: /api/* → ${API_TARGET}/api/*` : 'API proxy: off (mock mode is ready)');
});

server.on('error', (error) => {
  console.error(`EstateIQ dev server failed: ${error.message}`);
  process.exitCode = 1;
});
