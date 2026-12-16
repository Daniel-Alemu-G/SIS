import { createHash } from 'node:crypto';
import { open, readdir } from 'node:fs/promises';
import { createServer } from 'node:http';
import { join } from 'node:path';
import { pipeline } from 'node:stream/promises';
import { pathToFileURL } from 'node:url';

const TYPES = {
  'roads.pmtiles': 'application/vnd.pmtiles',
  'eth_admin1_region.geojson': 'application/geo+json',
  'eth_admin3_woreda.geojson': 'application/geo+json',
};
const TILE_NAME = /^[a-z][a-z0-9_]{0,59}(\.[0-9a-f]{12})?\.pmtiles$/;

async function* bytes(file, start, end) {
  for (let position = start; position <= end;) {
    const buffer = Buffer.allocUnsafe(Math.min(64 * 1024, end - position + 1));
    const { bytesRead } = await file.read(buffer, 0, buffer.length, position);
    if (!bytesRead) throw new Error('Display asset was truncated mid-read');
    yield buffer.subarray(0, bytesRead);
    position += bytesRead;
  }
}

async function openAsset(path, opened, hashed = true) {
  const file = await open(path, 'r');
  opened.push(file);
  const { size, mtime, mtimeMs } = await file.stat();
  if (size <= 0) throw new Error(`Empty display asset: ${path}`);
  let etag = `"${size}-${Math.floor(mtimeMs)}"`;
  if (hashed) {
    const hash = createHash('sha256');
    for await (const chunk of bytes(file, 0, size - 1)) hash.update(chunk);
    etag = `"${hash.digest('hex')}"`;
  }
  return { file, size, mtime, etag };
}

export function byteRange(header, size) {
  const parts = /^bytes=(\d*)-(\d*)$/i.exec(header.trim());
  if (!parts || (!parts[1] && !parts[2])) return null;
  const length = BigInt(size);
  if (!parts[1]) {
    const suffix = BigInt(parts[2]);
    return suffix > 0n ? [suffix >= length ? 0 : Number(length - suffix), size - 1] : null;
  }
  const start = BigInt(parts[1]);
  const end = parts[2] ? BigInt(parts[2]) : length - 1n;
  if (start >= length || end < start) return null;
  return [Number(start), end >= length ? size - 1 : Number(end)];
}

function acceptsGzip(header = '') {
  const codings = new Map(header.toLowerCase().split(',').map(part => {
    const [encoding, ...options] = part.trim().split(';');
    const quality = options.map(s => s.trim()).find(s => s.startsWith('q='));
    return [encoding.trim(), quality === undefined ? 1 : Number(quality.slice(2))];
  }));
  return (codings.get('gzip') ?? codings.get('*') ?? 0) > 0;
}

function ifRangeMatches(value, asset) {
  if (!value || value === asset.etag) return true;
  if (value.startsWith('"') || value.startsWith('W/')) return false;
  return Math.floor(asset.mtime.getTime() / 1000) * 1000 === Date.parse(value);
}

export async function createAssetServer({ directory, version, origins = [], cacheSeconds = 31536000 }) {
  if (!directory || !/^[1-9]\d{0,3}$/.test(String(version))) throw new Error('Set ASSET_DIR and ASSET_VERSION');
  if (!Number.isSafeInteger(cacheSeconds) || cacheSeconds < 0) throw new Error('Invalid ASSET_CACHE_SECONDS');
  const paths = new Map();
  const opened = [];
  try {
    for (const [name, type] of Object.entries(TYPES)) {
      const plain = await openAsset(join(directory, name), opened);
      const ranged = name === 'roads.pmtiles';
      const gzip = ranged ? null : await openAsset(join(directory, `${name}.gz`), opened);
      paths.set(`/assets/v${version}/frontend/${name}`, { type, ranged, plain, gzip });
    }
    const frontend = join(directory, 'frontend');
    const names = await readdir(frontend).catch(error => {
      if (error.code === 'ENOENT') return [];
      throw error;
    });
    for (const name of names.filter(name => TILE_NAME.test(name)).sort()) {
      const plain = await openAsset(join(frontend, name), opened, false);
      paths.set(`/assets/v${version}/frontend/${name}`,
        { type: 'application/vnd.pmtiles', ranged: true, plain, gzip: null });
    }
  } catch (error) {
    await Promise.allSettled(opened.map(file => file.close()));
    throw error;
  }

  const server = createServer(async (request, response) => {
    const entry = paths.get(request.url.split('?', 1)[0]);
    if (!entry) return response.writeHead(404).end();
    const { headers, method } = request;
    response.setHeader('Vary', entry.gzip ? 'Origin, Accept-Encoding' : 'Origin');
    if (origins.includes(headers.origin)) {
      response.setHeader('Access-Control-Allow-Origin', headers.origin);
      response.setHeader('Access-Control-Expose-Headers', 'Accept-Ranges, Content-Range, ETag');
    }
    if (method === 'OPTIONS') {
      return response.writeHead(204, {
        'Access-Control-Allow-Methods': 'GET, HEAD, OPTIONS',
        'Access-Control-Allow-Headers': 'Range, If-Range, If-None-Match',
      }).end();
    }
    if (method !== 'GET' && method !== 'HEAD') return response.writeHead(405, { Allow: 'GET, HEAD, OPTIONS' }).end();
    const compressed = entry.gzip && acceptsGzip(headers['accept-encoding']);
    const asset = compressed ? entry.gzip : entry.plain;
    response.setHeader('Content-Type', entry.type);
    response.setHeader('X-Content-Type-Options', 'nosniff');
    response.setHeader('Cache-Control', `public, max-age=${cacheSeconds}`);
    response.setHeader('ETag', asset.etag);
    response.setHeader('Last-Modified', asset.mtime.toUTCString());
    if (compressed) response.setHeader('Content-Encoding', 'gzip');
    if (entry.ranged) response.setHeader('Accept-Ranges', 'bytes');
    if (headers['if-none-match']?.split(',').some(value => ['*', asset.etag].includes(value.trim().replace(/^W\//, '')))) {
      return response.writeHead(304).end();
    }
    let status = 200;
    let start = 0;
    let end = asset.size - 1;
    if (method === 'GET' && entry.ranged && headers.range && ifRangeMatches(headers['if-range'], asset)) {
      const range = byteRange(headers.range, asset.size);
      if (!range) return response.writeHead(416, { 'Content-Range': `bytes */${asset.size}` }).end();
      [start, end] = range;
      status = 206;
      response.setHeader('Content-Range', `bytes ${start}-${end}/${asset.size}`);
    }
    response.writeHead(status, { 'Content-Length': end - start + 1 });
    if (method === 'HEAD') return response.end();
    try {
      await pipeline(bytes(asset.file, start, end), response);
    } catch (error) {
      if (!response.destroyed) response.destroy(error);
    }
  });
  server.once('close', () => void Promise.allSettled(opened.map(file => file.close())));
  return server;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const { ASSET_DIR, ASSET_VERSION, ASSET_HOST = '127.0.0.1', ASSET_PORT = '8081',
    ASSET_CORS_ORIGINS = '', ASSET_CACHE_SECONDS = '31536000' } = process.env;
  const server = await createAssetServer({ directory: ASSET_DIR, version: ASSET_VERSION,
    origins: ASSET_CORS_ORIGINS.split(',').map(origin => origin.trim()).filter(Boolean),
    cacheSeconds: Number(ASSET_CACHE_SECONDS) });
  server.listen(Number(ASSET_PORT), ASSET_HOST, () => {
    console.log(`Display assets at http://${ASSET_HOST}:${server.address().port}/assets/v${ASSET_VERSION}/`);
  });
}
