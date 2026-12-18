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
const COMPRESSIBLE = new Set(['.html', '.css', '.js', '.mjs', '.json', '.svg', '.md', '.csv', '.txt']);
const COMPRESSIBLE_TYPES = /^(?:application\/json|text\/|image\/svg\+xml|application\/javascript)/i;
const compressionCache = new Map();

function prefersGzip(req) {
  return /\bgzip\b/i.test(String(req.headers['accept-encoding'] || ''));
}

function appendVary(headers) {
  const current = headers.vary;
  if (!current) headers.vary = 'Accept-Encoding';
  else if (!/\bAccept-Encoding\b/i.test(String(current))) headers.vary = `${current}, Accept-Encoding`;
}

function fileEtag(stat) {
  return `"${stat.size.toString(16)}-${Math.floor(stat.mtimeMs).toString(16)}"`;
}

function isFresh(req, etag) {
  const values = String(req.headers['if-none-match'] || '').split(',');
  return values.some((value) => {
    const tag = value.trim();
    return tag === etag || tag === `W/${etag}` || tag === '*';
  });
}

function gzippedFile(filePath, etag) {
  const cached = compressionCache.get(filePath);
  if (cached && cached.etag === etag) return cached.body;
  const body = zlib.gzipSync(fs.readFileSync(filePath), { level: 6 });
  compressionCache.set(filePath, { etag, body });
  while (compressionCache.size > 32) compressionCache.delete(compressionCache.keys().next().value);
  return body;
}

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

  // Caddy is the trusted edge hop and replaces X-Forwarded-For with the client
  // address before forwarding here. Preserve that value so Flask (configured
  // with ESTATEIQ_TRUSTED_PROXY_COUNT=1) resolves the real client address.
  // Without an upstream value - local development - fall back to the socket
  // peer so the rate limiter still has a per-client key.
  const forwardedFor = String(req.headers['x-forwarded-for'] || '').trim();
  const remoteAddress = req.socket.remoteAddress || '';
  if (forwardedFor) headers['X-Forwarded-For'] = forwardedFor;
  else if (remoteAddress) headers['X-Forwarded-For'] = remoteAddress;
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
    const status = apiRes.statusCode || 502;
    const contentType = String(responseHeaders['content-type'] || '');
    const hasBody = req.method !== 'HEAD' && status !== 204 && status !== 304;
    const negotiable = hasBody && !responseHeaders['content-encoding'] && COMPRESSIBLE_TYPES.test(contentType);
    if (negotiable) appendVary(responseHeaders);
    if (negotiable && prefersGzip(req)) {
      delete responseHeaders['content-length'];
      responseHeaders['content-encoding'] = 'gzip';
      res.writeHead(status, responseHeaders);
      pipeline(apiRes, zlib.createGzip({ level: 6 }), res, () => {});
      return;
    }
    res.writeHead(status, responseHeaders);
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
    const extension = path.extname(filePath).toLowerCase();
    const type = MIME[extension] || 'application/octet-stream';
    const etag = fileEtag(finalStat);
    const compressible = COMPRESSIBLE.has(extension);
    const headers = {
      ...SECURITY_HEADERS,
      'Content-Type': type,
      'ETag': etag,
      'Cache-Control': /^(?:\.html|\.js|\.mjs|\.css)$/.test(extension) ? 'no-cache' : 'public, max-age=3600'
    };
    if (compressible) headers['Vary'] = 'Accept-Encoding';
    if (isFresh(req, etag)) {
      res.writeHead(304, headers);
      res.end();
      return;
    }
    if (compressible) {
      const acceptsGzip = prefersGzip(req);
      const body = acceptsGzip ? gzippedFile(filePath, etag) : fs.readFileSync(filePath);
      if (acceptsGzip) headers['Content-Encoding'] = 'gzip';
      headers['Content-Length'] = body.length;
      res.writeHead(200, headers);
      if (req.method === 'HEAD') res.end();
      else res.end(body);
      return;
    }
    headers['Content-Length'] = finalStat.size;
    res.writeHead(200, headers);
    if (req.method === 'HEAD') res.end();
    else fs.createReadStream(filePath).pipe(res);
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
