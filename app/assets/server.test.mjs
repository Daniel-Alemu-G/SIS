import assert from 'node:assert/strict';
import { once } from 'node:events';
import { mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises';
import { get } from 'node:http';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import { gzipSync, gunzipSync } from 'node:zlib';
import { createAssetServer } from './server.mjs';

function raw(url, headers) {
  return new Promise((resolve, reject) => {
    get(url, { headers }, response => {
      const chunks = [];
      response.on('data', chunk => chunks.push(chunk));
      response.on('end', () => resolve({ status: response.statusCode, headers: response.headers, body: Buffer.concat(chunks) }));
      response.on('error', reject);
    }).on('error', reject);
  });
}

test('serves only versioned assets with byte ranges, encoding negotiation and CORS', async t => {
  const directory = await mkdtemp(join(tmpdir(), 'soil-assets-'));
  const road = Buffer.from('PMTiles\x03fake archive for byte range tests');
  const geojson = Buffer.from('{"type":"FeatureCollection","features":[]}');
  await writeFile(join(directory, 'roads.pmtiles'), road);
  for (const name of ['eth_admin1_region.geojson', 'eth_admin3_woreda.geojson']) {
    await writeFile(join(directory, name), geojson);
    await writeFile(join(directory, `${name}.gz`), gzipSync(geojson));
  }
  const origin = 'http://localhost:8000';
  const server = await createAssetServer({ directory, version: 2, origins: [origin] });
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  t.after(async () => {
    await new Promise(resolve => server.close(resolve));
    await rm(directory, { recursive: true });
  });
  const base = `http://127.0.0.1:${server.address().port}/assets`;
  const url = `${base}/v2/frontend/roads.pmtiles`;
  const head = await fetch(url, { method: 'HEAD' });
  assert.equal(head.status, 200);
  assert.equal(head.headers.get('content-length'), String(road.length));
  assert.equal(head.headers.get('accept-ranges'), 'bytes');

  const responses = await Promise.all(['bytes=0-7', 'bytes=8-', 'bytes=-5', 'bytes=2-999999'].map(range =>
    raw(url, { range, 'accept-encoding': 'gzip', origin })));
  for (const result of responses) {
    assert.equal(result.status, 206);
    assert.equal(result.headers['access-control-allow-origin'], origin);
    assert.equal(result.headers['content-encoding'], undefined);
    assert.equal(result.headers.etag, head.headers.get('etag'));
    assert.equal(result.headers['cache-control'], 'public, max-age=31536000');
  }
  assert.equal(responses[0].headers['content-range'], `bytes 0-7/${road.length}`);
  assert.deepEqual(responses.map(result => result.body), [road.subarray(0, 8), road.subarray(8), road.subarray(-5), road.subarray(2)]);

  const invalid = await raw(url, { range: `bytes=${road.length}-`, origin: 'http://example.org' });
  assert.equal(invalid.status, 416);
  assert.equal(invalid.headers['content-range'], `bytes */${road.length}`);
  assert.equal(invalid.headers['access-control-allow-origin'], undefined);
  assert.equal((await raw(url, { range: 'bytes=0-1,4-7' })).status, 416);
  const changed = await raw(url, { range: 'bytes=0-7', 'if-range': '"old"' });
  assert.equal(changed.status, 200);
  assert.deepEqual(changed.body, road);
  assert.equal((await raw(url, { 'if-none-match': head.headers.get('etag') })).status, 304);

  const boundary = `${base}/v2/frontend/eth_admin3_woreda.geojson`;
  const zipped = await raw(boundary, { 'accept-encoding': 'br, gzip;q=0.8' });
  const plain = await raw(boundary, { 'accept-encoding': 'gzip;q=0, *;q=1' });
  assert.equal(zipped.headers['content-encoding'], 'gzip');
  assert.match(zipped.headers.vary, /Accept-Encoding/);
  assert.deepEqual(gunzipSync(zipped.body), geojson);
  assert.deepEqual(plain.body, geojson);
  assert.notEqual(zipped.headers.etag, plain.headers.etag);
  assert.equal((await fetch(`${base}/v1/frontend/roads.pmtiles`)).status, 404);
  assert.equal((await fetch(`${base}/v2/frontend/eth_admin3_woreda.geojson.gz`)).status, 404);
  assert.equal((await fetch(`${base}/v2/roads.pmtiles`)).status, 404);
  assert.equal((await fetch(url, { method: 'POST' })).status, 405);
});

test('serves versioned raster PMTiles from the frontend directory with byte ranges', async t => {
  const directory = await mkdtemp(join(tmpdir(), 'soil-assets-'));
  await writeFile(join(directory, 'roads.pmtiles'), Buffer.from('roads'));
  const geojson = Buffer.from('{}');
  for (const name of ['eth_admin1_region.geojson', 'eth_admin3_woreda.geojson']) {
    await writeFile(join(directory, name), geojson);
    await writeFile(join(directory, `${name}.gz`), gzipSync(geojson));
  }
  await mkdir(join(directory, 'frontend'));
  const archive = Buffer.from('PMTiles\x03raster archive');
  await writeFile(join(directory, 'frontend', 'soil_score_overall.0123456789ab.pmtiles'), archive);
  await writeFile(join(directory, 'frontend', 'ignored.txt'), 'x');
  const server = await createAssetServer({ directory, version: 2 });
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  t.after(async () => {
    await new Promise(resolve => server.close(resolve));
    await rm(directory, { recursive: true });
  });
  const base = `http://127.0.0.1:${server.address().port}/assets`;
  const url = `${base}/v2/frontend/soil_score_overall.0123456789ab.pmtiles`;
  const head = await fetch(url, { method: 'HEAD' });
  assert.equal(head.status, 200);
  assert.equal(head.headers.get('content-type'), 'application/vnd.pmtiles');
  assert.equal(head.headers.get('accept-ranges'), 'bytes');
  const ranged = await raw(url, { range: 'bytes=0-7' });
  assert.equal(ranged.status, 206);
  assert.deepEqual(ranged.body, archive.subarray(0, 8));
  assert.equal((await fetch(`${base}/v2/frontend/ignored.txt`)).status, 404);
});
