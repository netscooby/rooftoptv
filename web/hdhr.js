'use strict';
const $ = s => document.querySelector(s);
const scanPage = document.body.dataset.tool === 'scan';
const cards = new Map();
const tableFields = ['name', 'status', 'phase', 'attempts', 'signal_strength_pct', 'signal_quality_pct',
  'symbol_quality_pct', 'frequency', 'modulation', 'streaming_rate', 'tuner', 'error'];
let token = '', running = false, starting = false, stopRequested = false, closing = false, scanEpoch = 0;
let scanResults = [];
const csvFields = ['timestamp', 'channel', 'name', 'tuner', 'frequency', 'program', 'modulation',
  'signal_strength_pct', 'signal_quality_pct', 'symbol_quality_pct', 'signal_strength_min',
  'signal_quality_min', 'symbol_quality_min', 'streaming_rate', 'samples', 'status', 'attempts',
  'phase', 'signal_status', 'transport_status', 'device_error', 'error', 'first_error',
  'bytes_received', 'duration_s'];
function csvCell(value) {
  let text = value == null ? '' : String(value);
  // Keep device-supplied text from being evaluated as a spreadsheet formula.
  if (typeof value === 'string' && /^\s*[=+\-@]/.test(text)) text = "'" + text;
  return '"' + text.replace(/"/g, '""') + '"';
}
function exportCsv() {
  if (!scanResults.length) return;
  const csv = '\ufeff' + [csvFields, ...scanResults.map(row => csvFields.map(field => row[field]))]
    .map(row => row.map(csvCell).join(',')).join('\r\n') + '\r\n';
  const url = URL.createObjectURL(new Blob([csv], {type:'text/csv;charset=utf-8'}));
  const link = node('a'); link.href = url; link.download = 'rooftoptv-signal-scan.csv';
  document.body.append(link); link.click(); link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
const node = (tag, text) => {const e = document.createElement(tag); if (text != null) e.textContent = text; return e;};
async function api(path, body) {
  const response = await fetch('/api/hdhr/' + path, {cache:'no-store', headers:body === undefined ? (path === 'scan' ? {'X-RooftopTV-Scan-Token':token} : {}) : {'Content-Type':'application/json'}, ...(body === undefined ? {} : {method:'POST', body:JSON.stringify(body)})});
  const result = await response.json();
  if (!response.ok) throw Error(result.error || 'Request failed');
  return result;
}
function card(key, title, selectable = false, station = '') {
  if (cards.has(key)) return cards.get(key);
  const article = node('article'), heading = node('h2');
  if (selectable) {
    const label = node('label'), input = node('input'); input.type = 'checkbox'; input.value = key;
    input.setAttribute('aria-label', title);
    input.onchange = controls; label.append(input, node('span', title)); heading.append(label);
  } else heading.textContent = title;
  const state = node('p'), values = node('dl'); state.className = 'state';
  article.append(heading, state, values); $('#grid').append(article);
  const result = {article, state, values}; cards.set(key, result);
  if (selectable) {
    result.input = heading.querySelector('input'); result.cardLabel = heading.querySelector('label');
    const row = node('tr'), channel = node('th'), label = node('label'); channel.scope = 'row';
    label.append(node('span', key)); channel.append(label); row.append(channel);
    result.tableLabel = label; result.tableCells = {};
    for (const field of tableFields) {
      const cell = node('td'); cell.className = field === 'name' ? 'station' : field;
      result.tableCells[field] = cell; row.append(cell);
    }
    $('#scan-rows').append(row);
    updateTableRow(result, {name: station, status: 'Not scanned'});
    if ($('#view').value === 'table') label.prepend(result.input);
  }
  return result;
}
function updateTableRow(c, row) {
  for (const field of tableFields) {
    const value = row[field];
    c.tableCells[field].textContent = value === '' || value == null ? (field === 'error' ? 'None' : '—') : String(value);
  }
}
function changeView() {
  const table = $('#view').value === 'table';
  // Move the same checkbox between views so selection and disabled state stay shared.
  cards.forEach(c => (table ? c.tableLabel : c.cardLabel).prepend(c.input));
  $('#grid').hidden = table; $('#table-view').hidden = !table;
}
function metrics(c, values) {
  c.values.replaceChildren(...values.flatMap(([label, value]) => [node('dt', label), node('dd', value === '' || value == null ? 'Unavailable' : String(value))]));
}
function controls() {
  if (!scanPage) return;
  $('#start').disabled = running || starting || !document.querySelector('input:checked');
  $('#stop').disabled = !running;
  $('#export').disabled = !scanResults.length;
  for (const e of document.querySelectorAll('input, #all, #none, #workers')) e.disabled = running;
}
function showScan(result) {
  token = result.token; running = result.running;
  scanResults = result.rows.map(row => ({...row}));
  let complete = 0;
  for (const row of result.rows) {
    const c = card(row.channel, row.channel + ' · ' + row.name, true, row.name);
    c.state.textContent = row.status + (row.phase === 'pending' ? '' : ' · ' + row.phase + ' · attempts ' + row.attempts);
    if (row.phase !== 'pending') complete++;
    metrics(c, [['Strength', row.signal_strength_pct], ['Quality', row.signal_quality_pct], ['Symbol', row.symbol_quality_pct],
      ['Frequency', row.frequency], ['Modulation', row.modulation], ['Rate', row.streaming_rate], ['Tuner', row.tuner], ['Error', row.error || 'None']]);
    updateTableRow(c, row);
  }
  $('#message').textContent = result.error || (result.cleanup_failed ? 'Stream cleanup could not be confirmed. Check the tuner before scanning again.' :
    (running ? (result.cancelled ? 'Stopping' : 'Scanning') : result.cancelled ? 'Stopped' : 'Finished') + ' · ' + complete + '/' + result.rows.length + ' stations processed');
  controls();
}
async function pollScan() {
  if (closing) return;
  if (!running) return;
  const epoch = scanEpoch;
  try {
    const result = await api('scan');
    if (epoch !== scanEpoch) return;
    showScan(result);
  } catch (e) {
    if (epoch !== scanEpoch) return;
    if (e.message.startsWith('Scan expired')) {running = false; controls(); $('#message').textContent = e.message;}
    else $('#message').textContent = e.message + '. Reconnecting…';
  }
  if (running && epoch === scanEpoch) setTimeout(() => {if (epoch === scanEpoch) pollScan();}, 1500);
}
if (scanPage) {
  $('#view').onchange = changeView;
  $('#export').onclick = exportCsv;
  changeView();
  for (const [id, checked] of [['all', true], ['none', false]]) $('#' + id).onclick = () => {
    document.querySelectorAll('input').forEach(e => {e.checked = checked;}); controls();
  };
  $('#start').onclick = async () => {
    scanEpoch++;
    token = Array.from(crypto.getRandomValues(new Uint8Array(16)), value => value.toString(16).padStart(2, '0')).join('');
    const owner = token; starting = true; stopRequested = false;
    scanResults = [];
    running = true; controls(); $('#message').textContent = 'Starting scan…';
    // Clear prior results so unselected stations never retain old measurements.
    cards.forEach(c => {
      c.state.textContent = ''; c.values.replaceChildren();
      updateTableRow(c, {name:c.tableCells.name.textContent, status:c.input.checked ? 'Pending' : 'Not scanned'});
    });
    let accepted = false;
    try {
      const result = await api('scan', {token:owner, channels:Array.from(document.querySelectorAll('input:checked'), e => e.value), workers:Number($('#workers').value)});
      if (owner !== token) return;
      accepted = Boolean(result.running); starting = false;
      if (stopRequested || closing) {
        const stopped = await api('stop', {token:owner});
        if (!closing) {showScan(stopped); if (running) pollScan();}
      } else {showScan(result); if (running) pollScan();}
    } catch (e) {if (owner === token && !closing) {
      running = accepted;
      if (!accepted) navigator.sendBeacon('/api/hdhr/stop', new Blob([JSON.stringify({token:owner})], {type:'application/json'}));
      $('#message').textContent = e.message;
    }}
    finally {if (owner === token) {starting = false; controls();}}
  };
  $('#stop').onclick = async () => {
    stopRequested = true; controls(); $('#message').textContent = 'Stopping scan…';
    try {
      const result = await api('stop', {token});
      if (!starting && !closing) showScan(result);
    } catch (e) {if (!closing) $('#message').textContent = e.message;}
  };
  function leaveScan() {
    if (closing) return;
    closing = true; stopRequested = true; scanEpoch++;
    if (token && (running || starting)) navigator.sendBeacon('/api/hdhr/stop', new Blob([JSON.stringify({token})], {type:'application/json'}));
  }
  window.addEventListener('pagehide', leaveScan);
  window.addEventListener('beforeunload', leaveScan);
  window.addEventListener('pageshow', event => {if (event.persisted) location.reload();});
  async function load() {
    try {
      const rows = await api('lineup');
      rows.forEach(c => card(c.guide, c.guide + ' · ' + c.name, true, c.name));
      $('#message').textContent = rows.length ? 'Choose stations to scan.' : 'No stations available.'; controls();
    } catch (e) {$('#message').textContent = e.message + '. Retrying…'; setTimeout(load, 5000);}
  }
  load();
} else {
  async function poll() {
    try {
      const result = await api('monitor');
      for (const row of result.tuners) {
        const c = card(String(row.tuner), 'Tuner ' + row.tuner);
        c.state.textContent = /^updated\b/i.test(row.state || '') ? '' : row.state;
        c.state.hidden = !c.state.textContent;
        metrics(c, Object.entries(row.values));
      }
      $('#message').textContent = result.error || 'Updated ' + new Date().toLocaleTimeString() + ' · refreshes every 3 seconds';
    } catch (e) {$('#message').textContent = 'Readings are stale: ' + e.message + '. Retrying…';}
    setTimeout(poll, 3000);
  }
  poll();
}
