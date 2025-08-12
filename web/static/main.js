async function fetchJSON(url) {
  const r = await fetch(url);
  if (!r.ok) throw new Error(await r.text());
  return r.json();
}

function el(tag, attrs = {}, ...children) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (k === 'class') n.className = v;
    else if (k === 'style') Object.assign(n.style, v);
    else if (k.startsWith('on') && typeof v === 'function') n.addEventListener(k.slice(2), v);
    else n.setAttribute(k, v);
  }
  for (const c of children) {
    if (c == null) continue;
    if (typeof c === 'string') n.appendChild(document.createTextNode(c));
    else n.appendChild(c);
  }
  return n;
}

// --- State ---
let selectedProductId = '';
let vectorsCache = [];
let currentChartRows = [];

// --- Products (Left card deck) ---
async function searchCubes() {
  const q = document.getElementById('q').value.trim();
  try {
    const list = await fetchJSON('/api/cubes?q=' + encodeURIComponent(q));
    renderProductCards(list);
  } catch (e) {
    alert('Failed to fetch products: ' + e.message);
  }
}

function renderProductCards(list) {
  const wrap = document.getElementById('productCards');
  wrap.innerHTML = '';
  if (!list.length) {
    wrap.appendChild(el('div', { class: 'text-slate-400 text-sm' }, 'No products'));
    return;
  }
  for (const p of list) {
    const card = el('div', { class: 'p-3 rounded-xl bg-slate-800/60 border border-slate-700 hover:border-indigo-500 hover:bg-slate-800/80 transition cursor-pointer shadow-md' },
      el('div', { class: 'text-sm font-medium line-clamp-2' }, p.title || ''),
      el('div', { class: 'mt-1 text-xs text-slate-400 flex justify-between' },
        el('span', { class: 'font-mono' }, p.product_id || ''),
        el('span', {}, p.last_issue || '')
      ),
    );
    card.addEventListener('click', () => selectProduct(p.product_id));
    wrap.appendChild(card);
  }
}

async function selectProduct(pid) {
  if (!pid) return;
  selectedProductId = String(pid);
  document.getElementById('currentPid').textContent = selectedProductId;
  vectorsCache = [];
  document.getElementById('vectorChips').innerHTML = '<div class="text-slate-400 text-sm">Load vectors…</div>';
}

// --- Vectors (Right dock as chips) ---
async function loadVectors() {
  if (!selectedProductId) return alert('Pick a product card first.');
  try {
    const ex = document.getElementById('exhaustive').checked;
    const maxc = document.getElementById('maxCombos').value;
    const q = `product_id=${encodeURIComponent(selectedProductId)}&exhaustive=${ex ? 'true' : 'false'}&max_combos=${encodeURIComponent(maxc || '0')}`;
    const data = await fetchJSON(`/api/vectors?${q}`);
    vectorsCache = data || [];
    renderVectorChips(vectorsCache);
  } catch (e) {
    alert('Failed to load vectors: ' + e.message);
  }
}

function renderVectorChips(list) {
  const dock = document.getElementById('vectorChips');
  dock.innerHTML = '';
  if (!list.length) {
    dock.appendChild(el('div', { class: 'text-slate-400 text-sm' }, 'No vectors'));
    return;
  }
  for (const r of list) {
    const chip = el('div', { class: 'px-2 py-1 mb-2 rounded-lg bg-slate-800/80 border border-slate-700 hover:border-indigo-500 cursor-grab active:cursor-grabbing select-none text-xs flex items-center gap-2', draggable: 'true' });
    chip.textContent = `${r.vector_id} · ${r.vector_name || ''}`;
    chip.dataset.vid = r.vector_id;
    chip.dataset.vname = r.vector_name || '';
    chip.addEventListener('dragstart', (ev) => {
      ev.dataTransfer.setData('application/json', JSON.stringify({ vector_id: r.vector_id, vector_name: r.vector_name || '' }));
      ev.dataTransfer.effectAllowed = 'copy';
    });
    chip.addEventListener('click', async () => {
      await plotVectors(selectedProductId, [{ vector_id: r.vector_id, vector_name: r.vector_name || '' }]);
    });
    dock.appendChild(chip);
  }
}

// Filter and sort
function applyVectorFilterAndSort() {
  const term = (document.getElementById('vectorFilter').value || '').toLowerCase();
  const sorted = [...vectorsCache];
  // simple toggle: sort by name then id
  const byName = document.getElementById('sortVectors').dataset.mode !== 'id';
  sorted.sort((a,b) => (byName ? (a.vector_name||'').localeCompare(b.vector_name||'') : (a.vector_id||'').localeCompare(b.vector_id||'')));
  const filtered = term ? sorted.filter(v => (v.vector_id||'').toLowerCase().includes(term) || (v.vector_name||'').toLowerCase().includes(term)) : sorted;
  renderVectorChips(filtered);
}

// --- Dropzone (Center) ---
function setupDropZone() {
  const dz = document.getElementById('dropZone');
  dz.addEventListener('dragover', (e) => { e.preventDefault(); e.dataTransfer.dropEffect = 'copy'; dz.classList.add('ring-2','ring-indigo-500'); });
  dz.addEventListener('dragleave', () => dz.classList.remove('ring-2','ring-indigo-500'));
  dz.addEventListener('drop', async (e) => {
    e.preventDefault();
    dz.classList.remove('ring-2','ring-indigo-500');
    console.log('Drop event triggered');
    try {
      const data = e.dataTransfer.getData('application/json');
      console.log('Drag data:', data);
      if (!data) {
        console.warn('No drag data found');
        return;
      }
      const v = JSON.parse(data);
      console.log('Parsed vector:', v);
      if (!selectedProductId) {
        console.warn('No product selected');
        return;
      }
      console.log('Plotting vector:', v.vector_id, 'for product:', selectedProductId);
      dz.classList.add('animate-pulse');
      await plotVectors(selectedProductId, [{ vector_id: v.vector_id, vector_name: v.vector_name }]);
      setTimeout(() => dz.classList.remove('animate-pulse'), 300);
    } catch (err) {
      console.error('drop parse error', err);
    }
  });
}

// --- Charting ---
async function fetchVectorSeries(vid) {
  const lnEl = document.getElementById('latestN');
  let latestN = 24; // Default to 24 periods
  if (lnEl) {
    const v = parseInt(lnEl.value, 10);
    if (!isNaN(v) && v >= 0) latestN = v; // 0 means full series
  }
  const url = `/api/vector_series?vector_id=${encodeURIComponent(vid)}&latest_n=${latestN}`;
  console.log('Fetching vector series from:', url);
  const js = await fetchJSON(url);
  console.log('Vector series response:', js);
  return js; // { vector_id, series: [{date, value}], meta }
}

async function plotVectors(productId, vectors) {
  // Fetch all series then append to chart via Vega-Lite
  console.log('plotVectors called with:', productId, vectors);
  const seriesAll = [];
  for (const v of vectors) {
    try {
      console.log('Fetching series for vector:', v.vector_id);
      const js = await fetchVectorSeries(v.vector_id);
      console.log('Received series data:', js);
      const rows = (js.series || []).map(p => ({
        date: p.date,
        value: p.value,
        vector_id: v.vector_id,
        vector_name: v.vector_name,
        product_id: productId,
      }));
      console.log('Mapped rows:', rows.length, 'points');
      seriesAll.push(...rows);
    } catch (e) {
      console.error('Failed to load series', v.vector_id, e);
    }
  }
  console.log('Total series points:', seriesAll.length);
  // Merge with existing rows and dedupe by vector_id+date
  const merged = [...currentChartRows, ...seriesAll];
  const seen = new Set();
  currentChartRows = merged.filter(r => {
    const k = r.vector_id + '|' + r.date;
    if (seen.has(k)) return false;
    seen.add(k);
    return true;
  });
  console.log('Final chart rows:', currentChartRows.length);
  renderChart(currentChartRows);
}

function renderChart(rows) {
  const elChart = document.getElementById('chart');
  elChart.innerHTML = '';
  console.log('renderChart called with rows:', rows);
  if (!rows || !rows.length) {
    elChart.appendChild(el('div', { class: 'empty' }, 'No vectors on chart. Click "Explore vectors" to add.'));
    return;
  }
  
  // Debug: check data format
  console.log('Sample row:', rows[0]);
  console.log('Date field type:', typeof rows[0]?.date, 'Value:', rows[0]?.date);
  console.log('Value field type:', typeof rows[0]?.value, 'Value:', rows[0]?.value);
  
  // Ensure proper data formatting
  const formattedRows = rows.map(r => ({
    ...r,
    date: new Date(r.date).toISOString().split('T')[0], // Convert to YYYY-MM-DD format
    value: parseFloat(r.value) // Ensure numeric value
  }));
  
  console.log('Formatted sample row:', formattedRows[0]);
  
  const spec = {
    $schema: 'https://vega.github.io/schema/vega-lite/v5.json',
    description: 'StatCan Vectors',
    width: 'container', height: 420,
    data: { values: formattedRows },
    transform: [
      { calculate: "datum.product_id + ' / ' + datum.vector_id + ' — ' + datum.vector_name", as: 'seriesLabel' }
    ],
    mark: { type: 'line', point: true },
    encoding: {
      x: { field: 'date', type: 'temporal', title: 'Date' },
      y: { field: 'value', type: 'quantitative', title: 'Value' },
      color: { field: 'seriesLabel', type: 'nominal', title: 'Series' },
      tooltip: [
        { field: 'product_id', title: 'Product ID' },
        { field: 'vector_id', title: 'Vector ID' },
        { field: 'vector_name', title: 'Vector Name' },
        { field: 'date', title: 'Date', type: 'temporal' },
        { field: 'value', title: 'Value', type: 'quantitative' }
      ]
    }
  };
  console.log('Vega-Lite spec:', spec);
  vegaEmbed('#chart', spec, { actions: false }).catch(err => {
    console.error('Vega-Lite error:', err);
    elChart.innerHTML = '<div class="text-red-400">Chart error: ' + err.message + '</div>';
  });
}

// --- Init ---
window.addEventListener('DOMContentLoaded', () => {
  document.getElementById('search').addEventListener('click', searchCubes);
  document.getElementById('loadVectors').addEventListener('click', loadVectors);
  document.getElementById('vectorFilter').addEventListener('input', applyVectorFilterAndSort);
  document.getElementById('sortVectors').addEventListener('click', (e) => {
    const btn = e.currentTarget;
    btn.dataset.mode = btn.dataset.mode === 'id' ? 'name' : 'id';
    applyVectorFilterAndSort();
  });
  document.getElementById('clearChart').addEventListener('click', () => { currentChartRows = []; renderChart([]); });
  setupDropZone();
  // initial load
  searchCubes().catch(console.error);
});
