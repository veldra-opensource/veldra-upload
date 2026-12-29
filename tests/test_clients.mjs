import assert from 'node:assert/strict';
import { connectClient } from '../preparation/clients.mjs';

const bytes = Buffer.from('Métadonnées fictives');
const folder = '/home/demo/Films';
let duplicate = false;
let checkState;
let qbitStarted = false;
let qbitComplete = false;
let transmissionStarted = false;
let ruAdded = false;
let ruStarted = false;
let ruRechecked = false;
let ruModern = false;
let ruBrokenRpc = false;
const ruHash = 'a'.repeat(40);
globalThis.fetch = async (url, request) => {
  assert.equal(request.redirect, 'manual');
  if (url.endsWith('/rutorrent/')) {
    assert.equal(request.method, 'GET');
    if (ruModern) return new Response('<script src="./js/jquery.flot.js?v=4210"></script><script src="./js/main.js?v=4210"></script>');
    return new Response('<title></title><script src="./js/webui.js"></script><script src="./js/rtorrent.js"></script>');
  }
  if (url.endsWith('/rutorrent/php/addtorrent.php')) {
    assert.equal(request.body.get('dir_edit'), folder);
    assert.equal(request.body.get('torrents_start_stopped'), '1');
    assert.equal(request.body.has('not_add_path'), false);
    assert.deepEqual(Buffer.from(await request.body.get('torrent_file').arrayBuffer()), bytes);
    ruAdded = !duplicate;
    return duplicate
      ? new Response(null, {status: 302, headers: {Location: 'addtorrent.php?result%5B%5D=Duplicate'}})
      : Response.json({results: [{status: 'Success'}]});
  }
  if (url.endsWith('/rutorrent/plugins/httprpc/action.php')) {
    const body = new URLSearchParams(request.body);
    if (body.get('mode') === 'list') {
      if (ruBrokenRpc) return Response.json({ cid: 1 });
      return Response.json({ t: ruAdded ? { [ruHash.toUpperCase()]: [0, 0, 1, Number(ruStarted), 0, 0, 27, 27] } : {} });
    }
    assert.equal(body.get('hash'), ruHash.toUpperCase());
    if (body.get('mode') === 'recheck') ruRechecked = true;
    else {
      assert.equal(body.get('mode'), 'start');
      assert.equal(ruRechecked, true);
      ruStarted = true;
    }
    return Response.json({});
  }
  if (url.endsWith('/rpc')) {
    assert.match(request.headers.Authorization, /^Basic /);
    if (!request.headers['X-Transmission-Session-Id']) {
      return new Response(null, { status: 409, headers: { 'X-Transmission-Session-Id': 'test' } });
    }
    const body = JSON.parse(request.body);
    if (body.method === 'session_get') return Response.json({ jsonrpc: '2.0', result: {} });
    if (body.method === 'torrent_verify') {
      assert.deepEqual(body.params.ids, [1]);
      return Response.json({ jsonrpc: '2.0', result: {} });
    }
    if (body.method === 'torrent_get') {
      return Response.json({ jsonrpc: '2.0', result: { torrents: [{
        status: transmissionStarted ? 6 : 0, left_until_done: 0, have_valid: 27, total_size: 27,
      }] } });
    }
    if (body.method === 'torrent_start') {
      transmissionStarted = true;
      return Response.json({ jsonrpc: '2.0', result: {} });
    }
    assert.equal(body.method, 'torrent_add');
    assert.deepEqual(body.params, { metainfo: bytes.toString('base64'), download_dir: folder, paused: true });
    return Response.json({ jsonrpc: '2.0', result: { torrent_added: { id: 1 } } });
  }
  if (url.endsWith('/auth/login')) {
    assert.equal(request.body.get('username'), 'demo');
    if (url.includes('/qbit52/')) {
      return new Response(null, { status: 204, headers: { 'Set-Cookie': 'SID=fake; HttpOnly' } });
    }
    const cookie = url.includes('/qbit/') ? 'QBT_SID_9091=fake' : 'SID=fake';
    return new Response('Ok.', { headers: { 'Set-Cookie': cookie + '; HttpOnly' } });
  }
  assert.equal(request.headers.Cookie, url.includes('/qbit/') ? 'QBT_SID_9091=fake' : 'SID=fake');
  if (url.endsWith('/torrents/info')) return Response.json(checkState ? [checkState] : duplicate ? [{ hash: 'fixture' }] : []);
  if (url.endsWith('/torrents/recheck')) {
    if (qbitComplete) checkState = { hash: 'fixture', state: 'stoppedUP', progress: 1, amount_left: 0 };
    return new Response('Ok.');
  }
  if (url.endsWith('/torrents/start')) {
    qbitStarted = true;
    checkState.state = 'stalledUP';
    return new Response('Ok.');
  }
  assert.ok(url.endsWith('/torrents/add'));
  assert.equal(request.body.get('savepath'), folder);
  assert.equal(request.body.get('stopped'), 'true');
  assert.equal(request.body.get('autoTMM'), 'false');
  assert.deepEqual(Buffer.from(await request.body.get('torrents').arrayBuffer()), bytes);
  if (!duplicate && request.body.get('torrents')) {
    checkState = { hash: 'fixture', state: 'stoppedDL', progress: 0, amount_left: 27 };
  }
  if (url.includes('/qbit52/')) return Response.json({ success_count: 1, failure_count: 0, pending_count: 0 });
  return new Response('Ok.');
};

const credentials = { username: 'demo', password: 'fictif' };
const transmission = await connectClient({ ...credentials, type: 'transmission', address: 'https://test.invalid/transmission/rpc' });
assert.deepEqual(await transmission(bytes, folder), { duplicate: false });
const qbittorrent = await connectClient({ ...credentials, type: 'qbittorrent', address: 'https://test.invalid/qbit/' });
assert.deepEqual(await qbittorrent(bytes, folder, 'fixture'), { duplicate: false });
checkState = undefined;
assert.deepEqual(await qbittorrent(bytes, folder, 'fixture', true), { verification: 'incomplete' });
assert.equal(qbitStarted, false);
checkState = undefined;
qbitComplete = true;
assert.deepEqual(await qbittorrent(bytes, folder, 'fixture', true), { verification: 'started' });
assert.equal(qbitStarted, true);
checkState = undefined;
const qbittorrent52 = await connectClient({ ...credentials, type: 'qbittorrent', address: 'https://test.invalid/qbit52/' });
assert.deepEqual(await qbittorrent52(bytes, folder, 'fixture'), { duplicate: false });
checkState = undefined;
assert.deepEqual(await transmission(bytes, folder, 'fixture', true), { verification: 'started' });
assert.equal(transmissionStarted, true);
const rutorrent = await connectClient({ ...credentials, type: 'rutorrent', address: 'https://test.invalid/rutorrent/' });
assert.deepEqual(await rutorrent(bytes, folder), { verification: 'unavailable' });
ruAdded = false;
assert.deepEqual(await rutorrent(bytes, folder, ruHash, true), { verification: 'started' });
assert.equal(ruStarted, true);
assert.equal(typeof await connectClient({ ...credentials, type: 'qbittorrent', address: 'http://127.0.0.1:8080' }), 'function');
duplicate = true;
assert.deepEqual(await qbittorrent(bytes, folder, 'fixture'), { duplicate: true });
assert.deepEqual(await rutorrent(bytes, folder), { duplicate: true });
ruModern = true;
assert.equal(typeof await connectClient({ ...credentials, type: 'rutorrent', address: 'https://test.invalid/rutorrent/' }), 'function');
ruBrokenRpc = true;
await assert.rejects(connectClient({ ...credentials, type: 'rutorrent', address: 'https://test.invalid/rutorrent/' }), /ne correspond pas/);
await assert.rejects(connectClient({ ...credentials, type: 'qbittorrent', address: 'http://test.invalid' }), /HTTPS/);
console.log('OK · Transmission, qBittorrent et ruTorrent simulés');
