'use strict';
const $ = selector => document.querySelector(selector);
const element = (tag, text) => {const node = document.createElement(tag); if (text != null) node.textContent = text; return node;};
let token = '', selected = '', busy = false, closing = false, hls = null, source = '', previewRetry = 0, stopRequested = false;
const metrics = ['Signal Strength', 'Signal Quality', 'Symbol Quality'];
for (const name of metrics) {
  const node = element('div'), label = element('span', name), value = element('strong', '—'), meter = element('meter');
  node.className = 'level'; meter.min = 0; meter.max = 100; meter.value = 0; meter.setAttribute('aria-label', name);
  node.append(label, value, meter); $('#levels').append(node);
}
function controls() {
  $('#play').disabled = busy || !!token || !selected;
  $('#stop').disabled = !token;
  document.querySelectorAll('input[name="station"]').forEach(input => input.disabled = busy || !!token);
}
async function api(action, body, timeout = 6000) {
  const response = await fetch('/api/hdhr/' + action, {method:'POST', cache:'no-store',
    headers:{'Content-Type':'application/json'}, body:JSON.stringify(body), signal:AbortSignal.timeout(timeout)});
  const data = await response.json();
  if (!response.ok) throw Error(data.error || 'Request failed');
  return data;
}
function releaseBeacon(owner) {
  if (!owner) return;
  navigator.sendBeacon('/api/hdhr/alignment/stop', new Blob([JSON.stringify({token:owner})], {type:'application/json'}));
}
function clearPreview() {
  if (hls) hls.destroy(); hls = null; source = '';
  $('#preview').pause(); $('#preview').removeAttribute('src'); $('#preview').load();
}
function preview(url) {
  if (!url) {if (source) clearPreview(); return;}
  if (url === source && (!previewRetry || Date.now() < previewRetry)) return;
  clearPreview(); source = url; previewRetry = 0;
  const video = $('#preview');
  if (window.Hls?.isSupported()) {
    hls = new Hls({backBufferLength:0, maxBufferLength:8, liveSyncDurationCount:2});
    hls.on(Hls.Events.ERROR, (_, data) => {if (data.fatal) previewRetry = Date.now() + 3000;});
    hls.loadSource(url); hls.attachMedia(video);
  } else if (video.canPlayType('application/vnd.apple.mpegurl')) video.src = url;
  else {$('#preview-state').textContent = 'This browser cannot play the preview. Signal readings remain available.'; return;}
  video.play().catch(() => {$('#preview-state').textContent = 'Preview could not start automatically. Press Stop, then Play to retry. Signal readings remain available.';});
}
$('#preview').addEventListener('playing', () => {$('#preview-state').textContent = 'Live preview';});
$('#preview').addEventListener('waiting', () => {$('#preview-state').textContent = 'Waiting for video · alignment continues';});
$('#preview').addEventListener('error', () => {previewRetry = Date.now() + 3000;});
function readings(data) {
  $('#tuner').textContent = '· Tuner ' + data.tuner;
  $('#levels').classList.toggle('stale', data.stale);
  [...$('#levels').children].forEach((node, i) => {
    const raw = data.values[metrics[i]] || '', match = raw.match(/\d+(?:\.\d+)?/);
    const value = match && Number(match[0]) <= 100 ? Number(match[0]) : null;
    node.querySelector('strong').textContent = value == null ? '—' : value + '%';
    node.querySelector('meter').value = value ?? 0;
    node.querySelector('meter').hidden = value == null;
  });
  $('#details').replaceChildren();
  for (const label of ['Frequency', 'Modulation Lock', 'Streaming Rate'])
    $('#details').append(element('dt', label), element('dd', data.values[label] || '—'));
  $('#readings-state').textContent = data.stale ? 'Readings unavailable or stale · waiting for fresh tuner status' : 'Live tuner readings';
  $('#message').textContent = data.state + ' · Attempt ' + data.attempts + (data.error ? ' · ' + data.error : '');
  preview(data.playlist);
}
async function stop() {
  const owner = token; if (!owner || busy) {if (owner) {stopRequested = true; releaseBeacon(owner); $('#message').textContent = 'Stopping…';} return;}
  busy = true; controls(); clearPreview();
  try {
    const result = await api('alignment/stop', {token:owner}, 12000);
    if (result.cleanup_pending) {$('#message').textContent = 'Stopping · waiting for capture cleanup. Press Stop to check again.'; return;}
    token = ''; $('#message').textContent = 'Stopped · tuner released';
    $('#readings-state').textContent = 'Stopped · last readings'; $('#levels').classList.add('stale');
  } catch (_) {releaseBeacon(owner); $('#message').textContent = 'Release request sent. Waiting for confirmation; press Stop to retry.';}
  finally {busy = false; stopRequested = false; controls();}
}
$('#play').onclick = async () => {
  if (busy || token || !selected) return;
  token = [...crypto.getRandomValues(new Uint8Array(16))].map(n => n.toString(16).padStart(2, '0')).join('');
  const owner = token; busy = true; controls(); $('#message').textContent = 'Starting alignment…';
  try {
    const data = await api('alignment/start', {token:owner, channel:selected}, 45000);
    if (closing) {releaseBeacon(owner); return;}
    readings(data);
  } catch (error) {releaseBeacon(owner); token = ''; $('#message').textContent = error.message;}
  finally {busy = false; controls(); if (stopRequested && token) stop(); else stopRequested = false;}
};
$('#stop').onclick = stop;
async function poll() {
  if (closing) return;
  if (token && !busy) {
    const owner = token;
    try {
      const data = await api('alignment/ping', {token:owner});
      if (token === owner && !busy && !closing) {
        if (!data.running) {clearPreview(); $('#message').textContent = 'Stopping · waiting for tuner cleanup';}
        else readings(data);
      }
    } catch (error) {if (token === owner && !busy) {$('#message').textContent = error.message + ' · Press Stop, then Play to restart if needed.'; $('#levels').classList.add('stale');}}
  }
  setTimeout(poll, 2000);
}
function leave() {
  if (closing) return;
  closing = true; releaseBeacon(token); clearPreview();
}
window.addEventListener('pagehide', leave);
window.addEventListener('beforeunload', leave);
window.addEventListener('pageshow', event => {if (event.persisted) location.reload();});
(async () => {
  try {
    const response = await fetch('/api/hdhr/lineup', {cache:'no-store', signal:AbortSignal.timeout(15000)});
    const stations = await response.json(); if (!response.ok) throw Error(stations.error || 'Could not load stations');
    for (const station of stations) {
      const label = element('label'), input = element('input'); label.className = 'station';
      input.type = 'radio'; input.name = 'station'; input.value = station.guide;
      input.onchange = () => {selected = input.value; $('#selected').textContent = station.guide + ' · ' + station.name; controls();};
      label.append(input, element('span', station.guide + ' · ' + station.name)); $('#stations').append(label);
    }
    $('#message').textContent = stations.length ? 'Choose a station to align.' : 'No stations found in the tuner lineup.';
  } catch (error) {$('#message').textContent = error.message;}
  poll();
})();
