/* LIGHTINGALE rescue console — vanilla JS, no build step, no external requests. */
(() => {
  'use strict';

  // -------------------------------------------------------------------------
  // Constants
  // -------------------------------------------------------------------------

  const ACTIVE_STATUSES = new Set(['new', 'acknowledged', 'dispatched']);
  const RESOLVED_STATUSES = new Set(['rescued', 'closed', 'false_alarm']);
  const PRIORITY_RANK = { critical: 0, high: 1, medium: 2 };
  const PRIORITY_LABELS = { critical: 'Critical', high: 'High', medium: 'Medium' };
  const STATUS_LABELS = {
    new: 'New',
    acknowledged: 'Acknowledged',
    dispatched: 'Dispatched',
    rescued: 'Rescued',
    closed: 'Closed',
    false_alarm: 'False alarm',
  };
  const ALLOWED_TRANSITIONS = {
    new: new Set(['acknowledged', 'dispatched', 'rescued', 'closed', 'false_alarm']),
    acknowledged: new Set(['new', 'dispatched', 'rescued', 'closed', 'false_alarm']),
    dispatched: new Set(['new', 'acknowledged', 'rescued', 'closed', 'false_alarm']),
    rescued: new Set(['dispatched', 'closed']),
    closed: new Set(),
    false_alarm: new Set(),
  };
  const NEXT_PRIMARY = { new: 'acknowledged', acknowledged: 'dispatched', dispatched: 'rescued', rescued: 'closed' };
  const WORKFLOW_ACTIONS = [
    { to: 'acknowledged', label: 'Acknowledge', icon: 'check' },
    { to: 'dispatched', label: 'Dispatch rescue', icon: 'send' },
    { to: 'rescued', label: 'Mark rescued', icon: 'shieldCheck' },
    { to: 'closed', label: 'Close alert', icon: 'archive' },
    { to: 'false_alarm', label: 'False alarm', icon: 'xCircle', danger: true },
  ];
  const ACTION_MESSAGES = {
    acknowledged: ['Alert acknowledged', 'The rescue desk has taken ownership of this SOS.'],
    dispatched: ['Rescue dispatched', 'Responders are now marked as dispatched to the caller.'],
    rescued: ['Marked as rescued', 'The incident is recorded as rescued in the timeline.'],
    closed: ['Alert closed', 'The incident is closed and stays in the audit trail.'],
    false_alarm: ['Marked as false alarm', 'Recorded as a false alarm or sender cancellation.'],
  };
  const NEED_ICON_NAMES = ['other', 'medical', 'water', 'food', 'vehicle', 'fire', 'stranded', 'safety'];
  const SIM_SCENARIO_NAMES = {
    medical: 'Medical emergency',
    water: 'Water shortage',
    vehicle: 'Vehicle breakdown',
    stranded: 'Stranded / lost',
  };
  const FALLBACK_SCENARIOS = [
    { key: 'medical', need: 1, need_label: 'Medical', text: 'Insulin finished', relay_name: 'Nagarparkar relay' },
    { key: 'water', need: 2, need_label: 'Water', text: 'No water 2 days', relay_name: 'Derawar relay' },
    { key: 'vehicle', need: 4, need_label: 'Vehicle breakdown', text: 'Truck broken down', relay_name: 'Dalbandin relay' },
    { key: 'stranded', need: 6, need_label: 'Stranded / lost', text: 'Lost, no water', relay_name: 'Nushki relay' },
  ];
  const EVENT_KINDS = new Set(['created', 'forwarded', 'status_changed', 'note', 'assigned', 'duplicate', 'cancelled']);
  const EVENT_ICONS = {
    created: 'plus',
    forwarded: 'send',
    status_changed: 'refresh',
    note: 'note',
    assigned: 'userPlus',
    duplicate: 'copy',
    cancelled: 'xCircle',
  };
  const EVENT_PREFIX = {
    created: 'SOS received · ',
    forwarded: 'Forwarded · ',
    status_changed: 'Status · ',
    note: 'Note · ',
    assigned: 'Assignment · ',
    duplicate: 'Duplicate · ',
    cancelled: 'Cancelled · ',
  };

  // Trusted, static SVG glyphs (24x24, stroke driven). Dynamic data is never interpolated here.
  const ICONS = {
    other: '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="3.5"/><path d="M5.6 5.6l3.9 3.9M14.5 14.5l3.9 3.9M18.4 5.6l-3.9 3.9M9.5 14.5l-3.9 3.9"/>',
    medical: '<path d="M9.5 3.5h5V9H20v5h-5.5v6h-5v-6H4V9h5.5z"/>',
    water: '<path d="M12 3.5c3.2 3.9 6 7.1 6 10.7a6 6 0 0 1-12 0c0-3.6 2.8-6.8 6-10.7z"/><path d="M9.2 14.6a2.9 2.9 0 0 0 2.8 2.6"/>',
    food: '<path d="M3.5 11.5h17a8.5 8.5 0 0 1-17 0z"/><path d="M8 8.5c0-1.5 1-2 1-3.5M12 8.5c0-1.5 1-2 1-3.5M16 8.5c0-1.5 1-2 1-3.5"/>',
    vehicle: '<path d="M2.8 6.5h11.4v10H2.8zM14.2 9.5h3.9l3.1 3.8v3.2h-7z"/><circle cx="6.8" cy="17.5" r="2"/><circle cx="17.4" cy="17.5" r="2"/>',
    fire: '<path d="M12 21c-4 0-6.6-2.6-6.6-6.1 0-2.5 1.4-4.3 2.8-5.9.2 1.5.9 2.4 2 2.9.1-3.3 1.5-6.1 4.1-8.2.4 2.4 1.8 4 3 5.8.9 1.4 1.3 2.9 1.3 4.6 0 4-2.8 6.9-6.6 6.9z"/><path d="M12 21c-1.8 0-3-1.3-3-3 0-1.4.8-2.4 1.8-3.3.2.9.7 1.4 1.4 2 .4-1 .9-1.9 1.8-2.6.6.9 1 1.9 1 3.1 0 2.1-1.3 3.8-3 3.8z"/>',
    stranded: '<circle cx="12" cy="12" r="9"/><path d="M15.8 8.2l-2.2 5.4-5.4 2.2 2.2-5.4z"/>',
    safety: '<path d="M12 3l7.5 2.8v5.1c0 4.8-3.2 8.2-7.5 10.1-4.3-1.9-7.5-5.3-7.5-10.1V5.8z"/><path d="M12 8v4.5M12 15.8h.01"/>',
    check: '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
    send: '<path d="M21.5 2.5L11 13M21.5 2.5l-6.8 19-3.7-8.5-8.5-3.7z"/>',
    shieldCheck: '<path d="M12 21s-7.5-3.6-7.5-10.2V5.8L12 3l7.5 2.8v5C19.5 17.4 12 21 12 21z"/><path d="M9 12l2.2 2.2L15.4 10"/>',
    archive: '<rect x="4" y="4" width="16" height="5" rx="1.5"/><path d="M5.5 9v9.5a1.5 1.5 0 0 0 1.5 1.5h10a1.5 1.5 0 0 0 1.5-1.5V9M10 13h4"/>',
    xCircle: '<circle cx="12" cy="12" r="9"/><path d="M9 9l6 6M15 9l-6 6"/>',
    plus: '<path d="M12 5v14M5 12h14"/>',
    sendArrow: '<path d="M4 12h15M13 6l6 6-6 6"/>',
    refresh: '<path d="M4.5 12a7.5 7.5 0 0 1 12.8-5.3L19.5 8.5M19.5 4v4.5H15"/><path d="M19.5 12a7.5 7.5 0 0 1-12.8 5.3L4.5 15.5M4.5 20v-4.5H9"/>',
    users: '<circle cx="9" cy="8" r="3.2"/><path d="M2.8 19.5c.6-3.3 3-5.1 6.2-5.1s5.6 1.8 6.2 5.1"/><path d="M16 5.2a3 3 0 0 1 0 5.8M17.5 14.7c2.1.5 3.4 2.1 3.8 4.6"/>',
    battery: '<rect x="2.5" y="7.5" width="16" height="9" rx="2"/><path d="M21.5 10.5v3"/><rect x="5" y="10" width="7" height="4" rx=".8" fill="currentColor" stroke="none"/>',
    radio: '<path d="M12 21V11M8.5 21l3.5-7 3.5 7"/><circle cx="12" cy="9.8" r="1.9"/><path d="M7.8 7.8a5.5 5.5 0 0 1 0-5.2M16.2 2.6a5.5 5.5 0 0 1 0 5.2"/>',
    mapPin: '<path d="M12 21s7-6.1 7-11a7 7 0 1 0-14 0c0 4.9 7 11 7 11z"/><circle cx="12" cy="10" r="2.5"/>',
    clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3.2 2"/>',
    copy: '<rect x="8" y="8" width="12" height="12" rx="2.2"/><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2"/>',
    note: '<path d="M6 3.5h9l4 4v13H6z"/><path d="M15 3.5v4h4M9 12h7M9 16h5"/>',
    userPlus: '<circle cx="9.5" cy="8" r="3.3"/><path d="M3 19.5c.6-3.3 3-5.1 6.5-5.1 1.4 0 2.6.3 3.7.9M18 9v6M15 12h6"/>',
    info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 7.6h.01"/>',
    alertTriangle: '<path d="M12 3.5L22 20H2z"/><path d="M12 9.5v5M12 17.5h.01"/>',
    wifi: '<path d="M3.5 9.5a13 13 0 0 1 17 0M6.8 13a8 8 0 0 1 10.4 0M10 16.2a3 3 0 0 1 4 0"/><circle cx="12" cy="19.2" r="1.2" fill="currentColor" stroke="none"/>',
    signal: '<path d="M5 19v-4M10 19V9M15 19V5M20 19V2"/>',
    queue: '<path d="M4 6h16M4 12h16M4 18h10"/>',
    sun: '<circle cx="12" cy="12" r="3.5"/><path d="M12 2.5v2.2M12 19.3v2.2M2.5 12h2.2M19.3 12h2.2M5.3 5.3l1.6 1.6M17.1 17.1l1.6 1.6M18.7 5.3l-1.6 1.6M6.9 17.1l-1.6 1.6"/>',
    x: '<path d="M5 5l14 14M19 5L5 19"/>',
  };

  // -------------------------------------------------------------------------
  // Tiny DOM / formatting helpers
  // -------------------------------------------------------------------------

  const ESC_MAP = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
  const enc = new TextEncoder();
  const $ = (id) => document.getElementById(id);

  function esc(value) {
    return String(value ?? '').replace(/[&<>"']/g, (c) => ESC_MAP[c]);
  }

  function icon(name) {
    return `<svg viewBox="0 0 24 24" aria-hidden="true">${ICONS[name] || ICONS.info}</svg>`;
  }

  function svgEl(tag, attrs = {}, text) {
    const node = document.createElementNS('http://www.w3.org/2000/svg', tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (v !== undefined && v !== null) node.setAttribute(k, String(v));
    }
    if (text !== undefined) node.textContent = String(text);
    return node;
  }

  function prioClass(p) {
    return p === 'critical' || p === 'high' || p === 'medium' ? p : 'unknown';
  }

  function statusClass(s) {
    return Object.prototype.hasOwnProperty.call(STATUS_LABELS, s) ? s : 'closed';
  }

  function needIconName(need) {
    return NEED_ICON_NAMES[Number(need)] || 'other';
  }

  function clipUtf8(text, maxBytes) {
    let out = '';
    let used = 0;
    for (const ch of String(text)) {
      const size = enc.encode(ch).length;
      if (used + size > maxBytes) break;
      out += ch;
      used += size;
    }
    return out;
  }

  function byteLength(text) {
    return enc.encode(String(text)).length;
  }

  function pad2(n) {
    return String(n).padStart(2, '0');
  }

  function asNumber(v) {
    return typeof v === 'number' && Number.isFinite(v) ? v : null;
  }

  function clamp(n, lo, hi) {
    return Math.min(hi, Math.max(lo, n));
  }

  function formatCoord(value, axis) {
    const n = asNumber(value);
    if (n === null) return '—';
    const dir = axis === 'lat' ? (n >= 0 ? 'N' : 'S') : (n >= 0 ? 'E' : 'W');
    return `${Math.abs(n).toFixed(5)}° ${dir}`;
  }

  function formatCoords(lat, lon) {
    return `${formatCoord(lat, 'lat')}, ${formatCoord(lon, 'lon')}`;
  }

  function formatSnr(value) {
    const n = asNumber(value);
    return n === null ? '— dB' : `${n.toFixed(1)} dB`;
  }

  function formatRssi(value) {
    const n = asNumber(value);
    return n === null ? '— dBm' : `${Math.round(n)} dBm`;
  }

  function formatAgeShort(seconds) {
    const s = Math.max(0, Math.floor(asNumber(seconds) ?? 0));
    if (s < 60) return `${s}s`;
    const m = Math.floor(s / 60);
    if (m < 60) return `${m}m`;
    const h = Math.floor(m / 60);
    if (h < 24) return m % 60 ? `${h}h ${m % 60}m` : `${h}h`;
    const d = Math.floor(h / 24);
    return `${d}d`;
  }

  function formatAgeLong(seconds) {
    const s = Math.max(0, Math.floor(asNumber(seconds) ?? 0));
    if (s < 60) return `${s} sec ago`;
    const m = Math.floor(s / 60);
    if (m < 60) return `${m} min ago`;
    const h = Math.floor(m / 60);
    if (h < 24) return m % 60 ? `${h} h ${m % 60} min ago` : `${h} h ago`;
    return `${Math.floor(h / 24)} d ago`;
  }

  function ageFromUnix(unix) {
    const n = asNumber(unix);
    return n === null ? 0 : Math.max(0, Date.now() / 1000 - n);
  }

  const fmtClockPkt = new Intl.DateTimeFormat('en-GB', {
    timeZone: 'Asia/Karachi', hour: '2-digit', minute: '2-digit', hour12: false,
  });
  const fmtDateTimePkt = new Intl.DateTimeFormat('en-GB', {
    timeZone: 'Asia/Karachi', day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false,
  });
  const fmtDatePkt = new Intl.DateTimeFormat('en-GB', {
    timeZone: 'Asia/Karachi', day: '2-digit', month: 'short',
  });

  function formatClock(unix) {
    const n = asNumber(unix);
    if (n === null) return '—';
    return fmtClockPkt.format(new Date(n * 1000));
  }

  function formatEventTime(iso) {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return '—';
    return `${fmtDateTimePkt.format(d).replace(',', '')} PKT`;
  }

  function lastSeenLabel(unix) {
    const n = asNumber(unix);
    if (n === null) return 'never';
    return formatAgeLong(ageFromUnix(n));
  }

  // -------------------------------------------------------------------------
  // State & API
  // -------------------------------------------------------------------------

  const state = {
    alerts: [],
    nodes: [],
    stats: {},
    scenarios: [],
    demoEnabled: true,
    filter: 'active',
    selectedAlertId: null,
    selectedRelayId: null,
    detailCache: new Map(),
    detailLoading: null,
    drafts: {},
    actionBusy: false,
    actionError: null,
    geoLoaded: false,
    geoError: false,
    refreshing: false,
    wsEnabled: false,
    ws: null,
    wsRetry: 0,
    wsRetryTimer: null,
    pollFailures: 0,
    booted: false,
    simBusy: false,
    seedBusy: false,
    booting: false,
    geo: null,
    suppressNewToastIds: new Set(),
  };

  const mapView = { k: 1, x: 0, y: 0 };

  async function api(path, options = {}) {
    const headers = { Accept: 'application/json', ...(options.headers || {}) };
    if (options.body) headers['Content-Type'] = 'application/json';
    let response;
    try {
      response = await fetch(path, { ...options, headers, cache: 'no-store' });
    } catch (err) {
      throw new Error('Bridge unreachable. Check the FastAPI server and network.');
    }
    if (!response.ok) {
      let detail = '';
      try {
        const data = await response.json();
        if (typeof data.detail === 'string') detail = data.detail;
        else if (Array.isArray(data.detail)) {
          detail = data.detail.map((d) => d.msg || JSON.stringify(d)).join('; ');
        } else if (data.detail) detail = JSON.stringify(data.detail);
      } catch (_err) {
        detail = '';
      }
      const err = new Error(detail || `Request failed (${response.status} ${response.statusText})`);
      err.status = response.status;
      throw err;
    }
    if (response.status === 204) return null;
    return response.json();
  }

  // -------------------------------------------------------------------------
  // Offline vector map (equirectangular, cosine-corrected at 30°N)
  // -------------------------------------------------------------------------

  const MAP_W = 1000;
  const MAP_H = 780;
  const MAP_LON0 = 70;
  const MAP_LAT0 = 30;
  const MAP_COS = Math.cos(Math.PI / 6);
  const MAP_SCALE = 46.2;
  const PRIO_COLORS = { critical: '#f0603c', high: '#ffb020', medium: '#62b6dc', unknown: '#cbb891' };

  function project(lon, lat) {
    return {
      x: 500 + (Number(lon) - MAP_LON0) * MAP_COS * MAP_SCALE,
      y: 390 - (Number(lat) - MAP_LAT0) * MAP_SCALE,
    };
  }

  function validCoords(lat, lon) {
    return typeof lat === 'number' && Number.isFinite(lat) && Math.abs(lat) <= 90 &&
      typeof lon === 'number' && Number.isFinite(lon) && Math.abs(lon) <= 180;
  }

  function hasCoords(item) {
    if (!validCoords(item.latitude, item.longitude)) return false;
    // An SOS sent without a GNSS fix encodes lat=0, lon=0, accuracy=0xFFFF (null).
    if (item.latitude === 0 && item.longitude === 0 && item.accuracy_m === null) return false;
    return true;
  }

  function ringPath(ring) {
    let d = '';
    for (let i = 0; i < ring.length; i += 1) {
      const p = project(ring[i][0], ring[i][1]);
      d += `${i === 0 ? 'M' : 'L'}${p.x.toFixed(2)},${p.y.toFixed(2)}`;
    }
    return d ? `${d}Z` : '';
  }

  function featurePath(geometry) {
    if (!geometry) return '';
    if (geometry.type === 'Polygon') return geometry.coordinates.map(ringPath).join(' ');
    if (geometry.type === 'MultiPolygon') {
      return geometry.coordinates.map((poly) => poly.map(ringPath).join(' ')).join(' ');
    }
    return '';
  }

  function latticeEast() {
    const fragment = document.createDocumentFragment();
    const lons = [60, 65, 70, 75, 80];
    const lats = [25, 30, 35];
    for (const lon of lons) {
      const top = project(lon, 22);
      const bottom = project(lon, 38);
      fragment.append(svgEl('line', {
        x1: top.x.toFixed(2), y1: bottom.y.toFixed(2), x2: top.x.toFixed(2), y2: top.y.toFixed(2),
        class: lon === 70 ? 'graticule-line major' : 'graticule-line',
      }));
    }
    for (const lat of lats) {
      const left = project(59, lat);
      const right = project(81, lat);
      fragment.append(svgEl('line', {
        x1: left.x.toFixed(2), y1: left.y.toFixed(2), x2: right.x.toFixed(2), y2: right.y.toFixed(2),
        class: lat === 30 ? 'graticule-line major' : 'graticule-line',
      }));
    }
    return fragment;
  }

  function drawEdgeLabels() {
    const layer = $('edgeLabels');
    layer.innerHTML = '';
    const fragment = document.createDocumentFragment();
    for (const lon of [60, 65, 70, 75, 80]) {
      const p = project(lon, 22);
      fragment.append(svgEl('text', { x: p.x.toFixed(1), y: MAP_H - 6, class: 'edge-label', 'text-anchor': 'middle' }, `${lon}°E`));
    }
    for (const lat of [25, 30, 35]) {
      const p = project(59, lat);
      fragment.append(svgEl('text', { x: 20, y: (p.y + 3).toFixed(1), class: 'edge-label' }, `${lat}°N`));
    }
    layer.append(fragment);
  }

  function drawCorridor() {
    // Planned pilot highway corridor from the proposal (not a live deployment).
    const waypoints = [
      [66.9750, 30.1800],
      [66.7800, 29.9800],
      [66.5900, 29.7400],
      [66.3000, 29.6400],
      [66.0220, 29.5520],
      [65.2500, 29.1800],
      [64.4020, 28.8900],
      [63.8500, 28.7200],
      [63.2500, 28.6800],
      [62.5000, 28.7100],
      [61.9000, 28.8200],
      [61.5844, 28.9480],
    ];
    const prog = waypoints.map(([lon, lat]) => project(lon, lat));
    const d = prog.map((p, i) => `${i === 0 ? 'M' : 'L'}${p.x.toFixed(2)},${p.y.toFixed(2)}`).join(' ');
    const layer = $('corridor');
    layer.innerHTML = '';
    const fragment = document.createDocumentFragment();
    fragment.append(svgEl('path', { d, class: 'corridor-line' }));
    for (const idx of [0, 4, 6, 11]) {
      fragment.append(svgEl('circle', { cx: prog[idx].x.toFixed(2), cy: prog[idx].y.toFixed(2), r: '3.2', class: 'corridor-stop' }));
    }
    const quetta = prog[0];
    const taftan = prog[11];
    fragment.append(svgEl('text', {
      x: (quetta.x + 9).toFixed(1), y: (quetta.y - 5).toFixed(1), class: 'map-place-label subtle',
    }, 'QUETTA'));
    fragment.append(svgEl('text', {
      x: (taftan.x - 5).toFixed(1), y: (taftan.y + 18).toFixed(1), class: 'map-place-label subtle', 'text-anchor': 'end',
    }, 'TAFTAN'));
    fragment.append(svgEl('text', {
      x: (quetta.x + 9).toFixed(1), y: (quetta.y + 6).toFixed(1), class: 'map-place-label', style: 'font-size:8.5px;opacity:.74',
    }, 'N-40'));
    layer.append(fragment);
  }

  async function drawCountries() {
    if (!state.geo || !Array.isArray(state.geo.features)) return;
    const layer = $('countries');
    layer.innerHTML = '';
    const fragment = document.createDocumentFragment();
    const features = [...state.geo.features].sort((a, b) => {
      const ap = a.properties?.iso_a3 === 'PAK' ? 1 : 0;
      const bp = b.properties?.iso_a3 === 'PAK' ? 1 : 0;
      return ap - bp;
    });
    for (const feature of features) {
      const d = featurePath(feature.geometry);
      if (!d) continue;
      const isPak = feature.properties?.iso_a3 === 'PAK';
      fragment.append(svgEl('path', {
        d,
        class: isPak ? 'country-pak' : 'country-neighbor',
        'fill-rule': 'evenodd',
        'clip-rule': 'evenodd',
        'data-country': feature.properties?.iso_a3 || '',
      }));
    }
    // Quiet regional labels for orientation.
    const regionLabels = [
      ['IRAN', 60.0, 32.2, 'middle'],
      ['AFGHANISTAN', 65.2, 34.25, 'middle'],
      ['INDIA', 75.3, 26.6, 'middle'],
      ['CHINA', 77.7, 36.35, 'middle'],
    ];
    for (const [label, lon, lat, anchor] of regionLabels) {
      const p = project(lon, lat);
      fragment.append(svgEl('text', {
        x: p.x.toFixed(1), y: p.y.toFixed(1), class: 'edge-label', 'text-anchor': anchor,
        style: 'font-size:9px;letter-spacing:.16em;opacity:.62',
      }, label));
    }
    layer.append(fragment);
  }

  async function initMapBase() {
    $('graticule').append(latticeEast());
    drawEdgeLabels();
    drawCorridor();
    applyMapView();
    updateMapStatus();
    try {
      const response = await fetch('./data/southasia.geo.json', { cache: 'force-cache' });
      if (!response.ok) throw new Error(`basemap HTTP ${response.status}`);
      state.geo = await response.json();
      state.geoLoaded = true;
      await drawCountries();
      updateMapStatus();
    } catch (_err) {
      state.geoError = true;
      updateMapStatus();
      scheduleMarkers();
    }
  }

  function updateMapStatus(plottedAlerts, plottedRelays) {
    const status = $('mapStatus');
    const label = $('mapStatusText');
    if (!status || !label) return;
    status.classList.remove('is-ready', 'is-error');
    if (state.geoError) {
      label.textContent = 'Offline basemap unavailable · GPS markers only';
      status.classList.add('is-error');
      return;
    }
    if (!state.geoLoaded) {
      label.textContent = 'Loading offline map…';
      return;
    }
    const pa = plottedAlerts ?? state.alerts.filter(hasCoords).length;
    const relays = state.nodes.filter((n) => n.kind === 'relay');
    const pr = plottedRelays ?? relays.filter(hasCoords).length;
    const hidden = relays.length - pr;
    status.classList.add('is-ready');
    label.textContent = `${pa} SOS · ${pr} relay${pr === 1 ? '' : 's'} plotted${hidden > 0 ? ` · ${hidden} without GPS` : ''} · offline vector`;
  }

  // ---- viewport pan / zoom -------------------------------------------------

  function applyMapView() {
    const viewport = $('mapViewport');
    if (!viewport) return;
    viewport.setAttribute('transform', `translate(${mapView.x.toFixed(2)} ${mapView.y.toFixed(2)}) scale(${mapView.k.toFixed(3)})`);
  }

  function clampMapView() {
    mapView.k = clamp(mapView.k, 1, 4);
    const minX = MAP_W * (1 - mapView.k);
    const minY = MAP_H * (1 - mapView.k);
    mapView.x = clamp(mapView.x, minX, 0);
    mapView.y = clamp(mapView.y, minY, 0);
  }

  function clientToSvg(clientX, clientY) {
    const svg = $('mapSvg');
    const rect = svg.getBoundingClientRect();
    const unit = Math.min(rect.width / MAP_W, rect.height / MAP_H) || 1;
    const offsetX = (rect.width - MAP_W * unit) / 2;
    const offsetY = (rect.height - MAP_H * unit) / 2;
    return { x: (clientX - rect.left - offsetX) / unit, y: (clientY - rect.top - offsetY) / unit };
  }

  function zoomAtSvg(sx, sy, factor) {
    const oldK = mapView.k;
    const newK = clamp(oldK * factor, 1, 4);
    if (newK === oldK) return;
    mapView.x = sx - (sx - mapView.x) * (newK / oldK);
    mapView.y = sy - (sy - mapView.y) * (newK / oldK);
    mapView.k = newK;
    clampMapView();
    applyMapView();
    scheduleMarkers();
  }

  function zoomBy(factor) {
    zoomAtSvg(MAP_W / 2, MAP_H / 2, factor);
  }

  function resetMapView() {
    mapView.k = 1;
    mapView.x = 0;
    mapView.y = 0;
    applyMapView();
    scheduleMarkers();
  }

  function centerOn(lat, lon, minimumK = 1.8) {
    if (!validCoords(lat, lon)) return;
    const p = project(lon, lat);
    mapView.k = Math.max(mapView.k, minimumK);
    mapView.x = MAP_W / 2 - p.x * mapView.k;
    mapView.y = MAP_H / 2 - p.y * mapView.k;
    clampMapView();
    applyMapView();
    scheduleMarkers();
  }

  function bindMapInteractions() {
    const svg = $('mapSvg');
    const stage = $('mapStage');
    let drag = null;

    svg.addEventListener('pointerdown', (event) => {
      if (event.button !== 0) return;
      if (event.target.closest && event.target.closest('.map-marker')) return;
      drag = { id: event.pointerId, sx: event.clientX, sy: event.clientY, ox: mapView.x, oy: mapView.y, moved: false };
      try { svg.setPointerCapture(event.pointerId); } catch (_err) { /* ignore */ }
    });

    svg.addEventListener('pointermove', (event) => {
      if (!drag || drag.id !== event.pointerId) return;
      const dx = event.clientX - drag.sx;
      const dy = event.clientY - drag.sy;
      if (!drag.moved && Math.hypot(dx, dy) > 3) {
        drag.moved = true;
        svg.classList.add('is-dragging');
      }
      if (!drag.moved) return;
      const rect = svg.getBoundingClientRect();
      const unit = Math.min(rect.width / MAP_W, rect.height / MAP_H) || 1;
      mapView.x = drag.ox + dx / unit;
      mapView.y = drag.oy + dy / unit;
      clampMapView();
      applyMapView();
    });

    const finishDrag = (event) => {
      if (!drag || (event.pointerId !== undefined && drag.id !== event.pointerId)) return;
      try { svg.releasePointerCapture(drag.id); } catch (_err) { /* ignore */ }
      svg.classList.remove('is-dragging');
      drag = null;
    };
    svg.addEventListener('pointerup', finishDrag);
    svg.addEventListener('pointercancel', finishDrag);

    stage.addEventListener('wheel', (event) => {
      event.preventDefault();
      const factor = Math.exp(-event.deltaY * 0.0014);
      const pt = clientToSvg(event.clientX, event.clientY);
      zoomAtSvg(pt.x, pt.y, clamp(factor, 0.6, 1.7));
    }, { passive: false });
  }

  // ---- markers -------------------------------------------------------------

  let markerRaf = 0;
  let markerGeometry = { relays: [], alerts: [] };

  function scheduleMarkers() {
    if (markerRaf) return;
    markerRaf = requestAnimationFrame(() => {
      markerRaf = 0;
      renderMarkers();
    });
  }

  function collisionPlacement(alertList, relayPoints, inv) {
    const occupied = relayPoints.map((r) => [r.x, r.y]);
    const offsets = [
      [20, -16], [-20, -16], [20, 17], [-20, 17], [0, -26], [0, 26],
      [28, -2], [-28, -2], [28, -25], [-28, -25], [28, 25], [-28, 25],
    ];
    return alertList.map((alert) => {
      const anchor = project(alert.longitude, alert.latitude);
      let dx = 0;
      let dy = 0;
      const crowded = (x, y) => occupied.some(([ox, oy]) => Math.hypot(ox - x, oy - y) < 19);
      if (crowded(anchor.x, anchor.y)) {
        for (const [ox, oy] of offsets) {
          const nx = anchor.x + ox * inv;
          const ny = anchor.y + oy * inv;
          if (nx < 32 || nx > MAP_W - 32 || ny < 24 || ny > MAP_H - 26) continue;
          if (!crowded(nx, ny)) {
            dx = ox * inv;
            dy = oy * inv;
            break;
          }
        }
      }
      const pos = { x: anchor.x + dx, y: anchor.y + dy };
      occupied.push([pos.x, pos.y]);
      return { alert, anchor, pos, shifted: Math.hypot(dx, dy) > 0.5 };
    });
  }

  function buildAlertMarker(placed, inv, selectedId) {
    const a = placed.alert;
    const pclass = prioClass(a.priority);
    const resolved = RESOLVED_STATUSES.has(a.status);
    const selected = a.id === selectedId;
    const classes = ['map-marker', `pri-${pclass}`];
    if (resolved) classes.push('is-resolved');
    if (selected) classes.push('is-selected');
    const g = svgEl('g', {
      class: classes.join(' '),
      transform: `translate(${placed.pos.x.toFixed(2)} ${placed.pos.y.toFixed(2)}) scale(${inv.toFixed(3)})`,
      tabindex: '0',
      role: 'button',
      'data-marker-alert': a.id,
      'aria-label': `${a.need_label} SOS, ${STATUS_LABELS[a.status] || a.status}, via ${a.relay_name || 'relay'}. Open alert detail.`,
    });
    g.append(svgEl('title', {}, `${a.need_label} · ${a.text || 'No text'} · ${STATUS_LABELS[a.status] || a.status}`));
    g.append(svgEl('circle', { cx: '0', cy: '0', r: '16', fill: 'transparent' }));
    if (!resolved) g.append(svgEl('circle', { cx: '0', cy: '0', r: '13', class: 'marker-pulse' }));
    g.append(svgEl('circle', { cx: '0', cy: '0', r: '13', class: 'marker-halo' }));
    g.append(svgEl('circle', { cx: '0', cy: '0', r: '5.6', class: 'marker-core' }));
    g.append(svgEl('circle', { cx: '0', cy: '0', r: '2.1', class: 'marker-inner' }));
    if (selected) {
      g.append(svgEl('circle', { cx: '0', cy: '0', r: '16.5', class: 'marker-selected-ring' }));
      const raw = `${a.source === 'simulation' ? 'SIM · ' : ''}${a.need_label}${a.text ? ` · ${a.text}` : ` · ${STATUS_LABELS[a.status] || a.status}`}`;
      const label = raw.length > 38 ? `${raw.slice(0, 36)}…` : raw;
      const width = Math.min(258, 20 + label.length * 6.1);
      const above = placed.pos.y > 88;
      const ly = above ? -24 : 28;
      g.append(svgEl('rect', { x: (-width / 2).toFixed(1), y: (ly - 13.5).toFixed(1), width: width.toFixed(1), height: '21', rx: '6.5', class: 'marker-label-bg' }));
      g.append(svgEl('text', { x: '0', y: (ly + 1.5).toFixed(1), class: 'marker-label-text' }, label));
    }
    g.addEventListener('pointerdown', (event) => event.stopPropagation());
    g.addEventListener('keydown', (event) => {
      if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault();
        selectAlert(a.id, { fromMap: true });
      }
    });
    return g;
  }

  function buildRelayMarker(node, selectedRelayId, inv) {
    const p = project(node.longitude, node.latitude);
    const offline = !node.online;
    const selected = node.id === selectedRelayId;
    const classes = ['map-marker', 'relay-marker'];
    if (offline) classes.push('is-offline');
    if (selected) classes.push('is-selected');
    const g = svgEl('g', {
      class: classes.join(' '),
      transform: `translate(${p.x.toFixed(2)} ${p.y.toFixed(2)}) scale(${inv.toFixed(3)})`,
      tabindex: '0',
      role: 'button',
      'data-marker-relay': node.id,
      'aria-label': `${node.name}, relay ${node.online ? 'online' : 'offline'}. Open relay detail.`,
    });
    g.append(svgEl('title', {}, `${node.name} · ${node.online ? 'online' : 'offline'} · ${formatRssi(node.rssi)}`));
    g.append(svgEl('circle', { cx: '0', cy: '0', r: '16', fill: 'transparent' }));
    g.append(svgEl('circle', { cx: '0', cy: '0', r: '18', class: 'relay-halo' }));
    if (selected) {
      g.append(svgEl('polygon', { points: '0,-15.5 15.5,0 0,15.5 -15.5,0', class: 'relay-selected-ring' }));
    }
    g.append(svgEl('polygon', { points: '0,-9.2 9.2,0 0,9.2 -9.2,0', class: 'relay-shape' }));
    g.append(svgEl('circle', { cx: '0', cy: '0', r: '2.5', class: 'relay-core' }));
    if (selected) {
      const raw = node.name || `Relay ${node.id}`;
      const label = raw.length > 32 ? `${raw.slice(0, 30)}…` : raw;
      const width = Math.min(226, 20 + label.length * 6.1);
      const above = p.y > 88;
      const ly = above ? -23 : 27;
      g.append(svgEl('rect', { x: (-width / 2).toFixed(1), y: (ly - 13.5).toFixed(1), width: width.toFixed(1), height: '21', rx: '6.5', class: 'marker-label-bg' }));
      g.append(svgEl('text', { x: '0', y: (ly + 1.5).toFixed(1), class: 'marker-label-text' }, label));
    }
    g.addEventListener('pointerdown', (event) => event.stopPropagation());
    g.addEventListener('keydown', (event) => {
      if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault();
        selectRelay(node.id, { focusMap: false });
      }
    });
    return g;
  }

  function renderMarkers() {
    const layer = $('markerLayer');
    if (!layer) return;
    const k = mapView.k;
    const inv = 1 / k;

    const relayNodes = state.nodes.filter((n) => n.kind === 'relay' && hasCoords(n));
    const alertList = state.alerts
      .filter((a) => hasCoords(a))
      .sort((a, b) => {
        const ar = RESOLVED_STATUSES.has(a.status) ? 0 : 1;
        const br = RESOLVED_STATUSES.has(b.status) ? 0 : 1;
        if (ar !== br) return ar - br;
        if ((a.id === state.selectedAlertId) !== (b.id === state.selectedAlertId)) {
          return a.id === state.selectedAlertId ? 1 : -1;
        }
        return a.id - b.id;
      });
    const relayPoints = relayNodes.map((n) => project(n.longitude, n.latitude));
    const placedAlerts = collisionPlacement(alertList, relayPoints, inv);

    const fragment = document.createDocumentFragment();

    for (const node of relayNodes) {
      fragment.append(buildRelayMarker(node, state.selectedRelayId, inv));
    }

    for (const placed of placedAlerts) {
      if (!placed.shifted) continue;
      const a = placed.alert;
      const color = PRIO_COLORS[prioClass(a.priority)];
      fragment.append(svgEl('line', {
        x1: placed.anchor.x.toFixed(2), y1: placed.anchor.y.toFixed(2),
        x2: placed.pos.x.toFixed(2), y2: placed.pos.y.toFixed(2),
        stroke: color, 'stroke-opacity': '0.42', 'stroke-width': '1', 'stroke-dasharray': '2 3',
        'vector-effect': 'non-scaling-stroke', 'pointer-events': 'none',
      }));
      fragment.append(svgEl('circle', {
        cx: placed.anchor.x.toFixed(2), cy: placed.anchor.y.toFixed(2), r: Math.max(1.4, 2.2 * inv).toFixed(2),
        fill: color, 'fill-opacity': '0.78', 'pointer-events': 'none',
      }));
    }

    for (const placed of placedAlerts) {
      fragment.append(buildAlertMarker(placed, inv, state.selectedAlertId));
    }

    layer.replaceChildren(fragment);
    markerGeometry = { relays: relayNodes, alerts: placedAlerts };
    updateMapStatus(placedAlerts.length, relayNodes.length);
  }

  // -------------------------------------------------------------------------
  // Queue, stats ribbon, network panel
  // -------------------------------------------------------------------------

  function matchesFilter(a) {
    if (state.filter === 'active') return ACTIVE_STATUSES.has(a.status);
    if (state.filter === 'resolved') return RESOLVED_STATUSES.has(a.status);
    return true;
  }

  function visibleAlerts() {
    const list = state.alerts.filter(matchesFilter);
    return list.sort((a, b) => {
      if (state.filter === 'active') {
        const pr = (PRIORITY_RANK[a.priority] ?? 9) - (PRIORITY_RANK[b.priority] ?? 9);
        if (pr !== 0) return pr;
      }
      return (b.received_at_unix || 0) - (a.received_at_unix || 0) || b.id - a.id;
    });
  }

  function priorityLabel(p) {
    return PRIORITY_LABELS[p] || 'Unknown';
  }

  function peopleLabel(n) {
    const count = Number(n);
    if (!Number.isFinite(count) || count <= 0) return '— people';
    if (count >= 7) return '7+ people';
    return `${count} ${count === 1 ? 'person' : 'people'}`;
  }

  function queueCardHtml(a) {
    const pclass = prioClass(a.priority);
    const selected = a.id === state.selectedAlertId;
    const resolved = RESOLVED_STATUSES.has(a.status);
    const classes = ['alert-card', `pri-${pclass}`];
    if (selected) classes.push('is-selected');
    if (resolved) classes.push('is-resolved');
    if (a.status === 'new') classes.push('is-new');
    const batt = a.battery === null || a.battery === undefined ? 'battery —' : `${a.battery}%`;
    const age = ageFromUnix(a.received_at_unix);
    return `
      <button type="button" class="${classes.join(' ')}" data-alert-id="${Number(a.id)}" aria-pressed="${selected}" title="${esc(a.text || a.need_label || 'SOS alert')}">
        <span class="alert-icon" aria-hidden="true">${icon(needIconName(a.need))}</span>
        <span class="alert-main">
          <span class="alert-top">
            <span class="prio-chip prio-${pclass}">${esc(priorityLabel(a.priority))}</span>
            <span class="alert-need">${esc(a.need_label || 'SOS')}</span>
            ${a.source === 'simulation' ? '<span class="sim-tag" title="Simulated demo traffic — not field evidence">SIM</span>' : ''}
            <span class="alert-time" title="Received ${esc(formatEventTime(new Date((a.received_at_unix || 0) * 1000).toISOString()))}">${esc(formatAgeShort(age))}</span>
          </span>
          <span class="alert-text${a.text ? '' : ' is-empty'}">${esc(a.text || 'No message — location only')}</span>
          <span class="alert-meta">
            ${icon('users')}<span>${esc(peopleLabel(a.people))}</span>
            <span class="meta-sep">·</span>
            ${icon('battery')}<span>${esc(batt)}</span>
            <span class="meta-sep">·</span>
            <span class="meta-tail">${esc(a.relay_name || a.relay_id || 'relay unknown')}</span>
            <span class="meta-sep">·</span>
            <span class="meta-status">${esc(STATUS_LABELS[a.status] || a.status)}</span>
          </span>
        </span>
      </button>`;
  }

  function emptyQueueHtml() {
    const total = state.alerts.length;
    const hasActive = state.alerts.some((a) => ACTIVE_STATUSES.has(a.status));
    if (!total) {
      return `
        <div class="empty-queue">
          <span class="empty-ico" aria-hidden="true">${icon('radio')}</span>
          <h3>No SOS in the log</h3>
          <p>Waiting for relay traffic. ${state.demoEnabled ? 'Load the simulated desert incident set or inject a simulated SOS.' : 'Incoming relay frames will appear here.'}</p>
          ${state.demoEnabled ? `<button class="btn btn-primary" type="button" data-action="seed">${icon('plus')}<span>Load demo incident set</span></button>` : ''}
        </div>`;
    }
    if (state.filter === 'active') {
      return `
        <div class="empty-queue">
          <span class="empty-ico" aria-hidden="true">${icon('shieldCheck')}</span>
          <h3>No active incidents</h3>
          <p>Every logged SOS is currently resolved. Review the audit trail or stand by for new relay traffic.</p>
          <button class="btn" type="button" data-action="show-all">${icon('queue')}<span>Show all alerts</span></button>
        </div>`;
    }
    if (state.filter === 'resolved') {
      return `
        <div class="empty-queue">
          <span class="empty-ico" aria-hidden="true">${icon('archive')}</span>
          <h3>Nothing resolved yet</h3>
          <p>Rescued, closed and false-alarm incidents collect here once the workflow is completed.</p>
          <button class="btn" type="button" data-action="${hasActive ? 'show-active' : 'show-all'}">${icon('queue')}<span>${hasActive ? 'View active alerts' : 'Show all alerts'}</span></button>
        </div>`;
    }
    return '';
  }

  function renderQueue() {
    const activeCount = state.alerts.filter((a) => ACTIVE_STATUSES.has(a.status)).length;
    const resolvedCount = state.alerts.filter((a) => RESOLVED_STATUSES.has(a.status)).length;
    const totalCount = state.alerts.length;
    const counts = { active: activeCount, all: totalCount, resolved: resolvedCount };
    document.querySelectorAll('.queue-tab').forEach((tab) => {
      const key = tab.getAttribute('data-filter');
      const active = key === state.filter;
      tab.classList.toggle('is-active', active);
      tab.setAttribute('aria-selected', active ? 'true' : 'false');
      tab.tabIndex = active ? 0 : -1;
      const badge = tab.querySelector('span');
      if (badge) badge.textContent = String(counts[key] ?? 0);
    });
    const list = visibleAlerts();
    const listEl = $('queueList');
    $('queueCount').textContent = String(list.length);
    if (!list.length) {
      listEl.innerHTML = emptyQueueHtml();
      return;
    }
    const scrollTop = listEl.scrollTop;
    listEl.innerHTML = list.map(queueCardHtml).join('');
    listEl.scrollTop = scrollTop;
  }

  function scrollCardIntoView(id) {
    const card = document.querySelector(`#queueList .alert-card[data-alert-id="${Number(id)}"]`);
    if (card) card.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  }

  function setText(id, value) {
    const node = $(id);
    if (node) node.textContent = String(value ?? '');
  }

  function renderStats() {
    const s = state.stats || {};
    const active = s.active ?? 0;
    const critical = s.critical_active ?? 0;
    const relaysOnline = s.relays_online ?? 0;
    const relaysTotal = s.relays_total ?? 0;
    const waiting = Number(active) > 0;
    setText('statActive', active);
    setText('statCritical', critical);
    setText('statResolved', s.resolved ?? 0);
    setText('statRelays', `${relaysOnline}/${relaysTotal}`);
    setText('statDuplicates', s.duplicates ?? 0);

    const activeSub = $('statActiveSub');
    if (activeSub) {
      activeSub.textContent = waiting
        ? `${s.by_status?.new || 0} new · ${s.by_status?.acknowledged || 0} ack · ${s.by_status?.dispatched || 0} dispatched`
        : 'No open incidents';
    }
    const criticalSub = $('statCritical')?.closest('.stat')?.querySelector('.stat-sub');
    if (criticalSub) criticalSub.textContent = critical > 0 ? 'Needs immediate triage' : 'None waiting now';
    const resolvedSub = $('statResolved')?.closest('.stat')?.querySelector('.stat-sub');
    if (resolvedSub) resolvedSub.textContent = 'Rescued, closed or cleared';
    const relaysSub = $('statRelaysSub');
    if (relaysSub) relaysSub.textContent = relaysTotal > 0 ? `${relaysTotal} bridge${relaysTotal === 1 ? '' : 's'} registered` : 'No relays registered';
    const dupSub = $('statDuplicatesSub');
    if (dupSub) dupSub.textContent = `${s.total_alerts ?? 0} alerts logged`;
    const criticalStat = $('statCritical')?.closest('.stat');
    if (criticalStat) criticalStat.classList.toggle('is-alert', critical > 0);
  }

  function nodeChipsHtml(n) {
    const chips = [];
    chips.push(`<span class="node-chip ${n.online ? 'ok' : ''}" title="${n.online ? 'Heartbeat within the online window' : 'No recent heartbeat'}">${n.online ? 'online' : 'offline'}</span>`);
    if (n.battery_pct !== null && n.battery_pct !== undefined) {
      const pct = clamp(Number(n.battery_pct) || 0, 0, 100);
      const level = pct <= 20 ? 'bad' : pct <= 40 ? 'warn' : 'ok';
      const mv = n.battery_mv !== null && n.battery_mv !== undefined ? ` · ${Number(n.battery_mv)} mV` : '';
      chips.push(`<span class="node-chip ${level}" title="Battery ${pct}%${esc(mv)}"><span class="batt-mini" style="--fill:${pct}%"></span>${pct}%</span>`);
    }
    if (n.solar_mv !== null && n.solar_mv !== undefined) {
      chips.push(`<span class="node-chip" title="Solar input">${icon('sun')}${(Number(n.solar_mv) / 1000).toFixed(2)}V</span>`);
    }
    if (n.queue_len !== null && n.queue_len !== undefined) {
      const q = Number(n.queue_len) || 0;
      chips.push(`<span class="node-chip ${q > 0 ? 'warn' : ''}" title="Frames buffered for backhaul">Q ${q}</span>`);
    }
    if (n.internet_up !== null && n.internet_up !== undefined) {
      chips.push(`<span class="node-chip ${n.internet_up ? 'ok' : 'warn'}" title="Internet backhaul state">NET ${n.internet_up ? 'up' : 'down'}</span>`);
    }
    if (n.rssi !== null && n.rssi !== undefined) {
      chips.push(`<span class="node-chip" title="Last LoRa RSSI">${icon('signal')}${Math.round(Number(n.rssi))} dBm</span>`);
    }
    return chips.join('');
  }

  function findRelayNode(id) {
    return state.nodes.find((n) => n.kind === 'relay' && n.id === id) || null;
  }

  function renderNetwork() {
    const nodes = state.nodes
      .filter((n) => n.kind === 'relay' || n.kind === 'dongle')
      .sort((a, b) => {
        if (a.kind !== b.kind) return a.kind === 'relay' ? -1 : 1;
        if (Boolean(a.online) !== Boolean(b.online)) return a.online ? -1 : 1;
        return String(a.name || '').localeCompare(String(b.name || ''));
      });
    setText('networkCount', nodes.length);
    const content = $('networkContent');
    if (!nodes.length) {
      content.innerHTML = '<div class="loading-row">No relay or dongle telemetry yet. HEARTBEAT frames appear here.</div>';
      return;
    }
    content.innerHTML = nodes.map((n) => {
      const selected = n.id === state.selectedRelayId;
      const classes = ['node-row'];
      if (!n.online) classes.push('is-offline');
      if (selected) classes.push('is-selected');
      const coords = hasCoords(n) ? formatCoords(n.latitude, n.longitude) : (n.kind === 'relay' ? 'No GPS site registered' : 'BLE → LoRa field bridge');
      const subtitle = `${esc(coords)} · ${esc(n.id)}`;
      const inner = `
        <span class="node-dot" aria-hidden="true"></span>
        <span class="node-main">
          <span class="node-top">
            <span class="node-name">${esc(n.name || n.id)}</span>
            <span class="node-kind">${esc(n.kind)}</span>
            ${n.meta && n.meta.demo ? '<span class="sim-tag" title="Demonstration node">SIM</span>' : ''}
          </span>
          <span class="node-sub">${subtitle}</span>
          <span class="node-chips">${nodeChipsHtml(n)}</span>
        </span>`;
      if (n.kind === 'relay') {
        return `<button type="button" class="${classes.join(' ')}" data-relay-id="${esc(n.id)}" aria-pressed="${selected}" title="Show ${esc(n.name || n.id)} on the map and open telemetry">${inner}</button>`;
      }
      return `<div class="${classes.join(' ')}">${inner}</div>`;
    }).join('');
  }

  // -------------------------------------------------------------------------
  // Detail pane
  // -------------------------------------------------------------------------

  function absorbUpdatedAlert(updated) {
    if (!updated) return;
    state.detailCache.set(updated.id, updated);
    const { events: _events, ...summary } = updated;
    upsertAlert(summary);
  }

  function renderDetailPane() {
    const idEl = $('detailId');
    if (state.selectedAlertId != null) {
      const base = state.alerts.find((a) => a.id === state.selectedAlertId);
      if (base) {
        idEl.textContent = `#LG-${String(base.id).padStart(4, '0')}`;
        const cached = state.detailCache.get(base.id);
        setText('detailTitle', 'Alert detail');
        if (state.detailLoading === base.id || !cached) {
          renderDetailLoading();
        } else {
          renderAlertDetail({ ...cached, ...base, events: cached.events || [] });
        }
        return;
      }
      state.selectedAlertId = null;
    }
    if (state.selectedRelayId) {
      const node = findRelayNode(state.selectedRelayId);
      if (node) {
        idEl.textContent = `NODE ${node.id}`;
        setText('detailTitle', 'Relay detail');
        renderRelayDetail(node);
        return;
      }
      state.selectedRelayId = null;
    }
    idEl.textContent = '';
    setText('detailTitle', 'Alert detail');
    renderDetailEmpty();
  }

  function renderDetailLoading() {
    $('detailContent').innerHTML = `
      <div class="empty-detail">
        <div class="empty-glyph" aria-hidden="true">${icon('radio')}</div>
        <h3>Loading incident…</h3>
        <p>Fetching the alert timeline, relay telemetry and workflow state.</p>
      </div>`;
  }

  function renderDetailEmpty() {
    const hasAlerts = state.alerts.length > 0;
    const demoButton = state.demoEnabled
      ? `<button class="btn btn-primary" type="button" data-action="seed">${icon('plus')}<span>Load demo incident set</span></button>`
      : '';
    $('detailContent').innerHTML = `
      <div class="empty-detail">
        <div class="empty-glyph" aria-hidden="true">${icon(hasAlerts ? 'queue' : 'mapPin')}</div>
        <h3>${hasAlerts ? 'Select an SOS' : 'No incidents to triage'}</h3>
        <p>${hasAlerts
          ? 'Choose a card in the alert queue or a marker on the map to inspect the incident, update its status and add dispatch notes.'
          : `Waiting for an SOS frame to reach this bridge.${state.demoEnabled ? ' Load the simulated incident set to explore the console.' : ''}`}</p>
        ${!hasAlerts ? demoButton : ''}
      </div>`;
  }

  function renderAlertDetail(a) {
    const pclass = prioClass(a.priority);
    const iconName = needIconName(a.need);
    const sclass = statusClass(a.status);
    const people = Number(a.people) || 0;
    const battery = a.battery === null || a.battery === undefined ? null : Number(a.battery);
    const accuracy = asNumber(a.accuracy_m);
    const nowSec = Date.now() / 1000;
    const elapsed = Math.max(0, nowSec - (asNumber(a.received_at_unix) ?? nowSec));
    const hops = Number(a.hops) || 1;
    const duplicates = Number(a.duplicates) || 0;
    const relayNode = findRelayNode(a.relay_id);
    const relayOnline = relayNode ? (relayNode.online ? 'online' : 'offline') : 'not registered';
    const sim = a.source === 'simulation';
    const sourceText = sim ? 'Simulated demo alert — not field evidence' : 'LoRa relay frame';
    const noFix = !hasCoords(a);
    const coordText = noFix ? 'No GPS fix reported' : formatCoords(a.latitude, a.longitude);
    const accText = noFix
      ? 'Sender had no GNSS fix — contact by voice'
      : accuracy === null ? 'GPS accuracy unknown' : `±${Math.round(accuracy)} m GNSS accuracy`;
    const deviceId = a.device_id || 'unknown';
    const deviceName = a.device_name || `SOS device ${deviceId}`;
    const deviceDetail = deviceName !== `SOS device ${deviceId}`
      ? `<span class="dot"></span><span>device ${esc(deviceId)}</span>`
      : '';

    let peopleVal = '—';
    let peopleNote = 'number not reported';
    if (people === 7) {
      peopleVal = '7+';
      peopleNote = 'seven or more people';
    } else if (people > 0) {
      peopleVal = String(people);
      peopleNote = `${people === 1 ? 'person' : 'people'} reported at the site`;
    }

    let battVal = '—';
    let battNote = 'battery level unknown';
    let battClass = '';
    let battBar = '';
    if (battery !== null && Number.isFinite(battery)) {
      battVal = `${battery}<small>%</small>`;
      battNote = battery <= 20 ? 'critical · phone battery' : battery <= 40 ? 'low · phone battery' : 'phone battery';
      battClass = battery <= 20 ? 'is-low' : battery <= 40 ? 'is-warn' : '';
      battBar = `<div class="battery-bar" aria-hidden="true"><i class="${battClass}" style="width:${clamp(battery, 0, 100)}%"></i></div>`;
    }

    const allowed = ALLOWED_TRANSITIONS[a.status] || new Set();
    const primary = NEXT_PRIMARY[a.status];
    const busy = state.actionBusy;
    const actionsHtml = WORKFLOW_ACTIONS.map((act) => {
      const can = !busy && allowed.has(act.to);
      const cls = ['btn-action'];
      if (act.danger) cls.push('is-danger');
      if (act.to === primary) cls.push('is-primary');
      const title = can
        ? `Set status to ${STATUS_LABELS[act.to]}`
        : allowed.has(act.to) ? 'Finishing the current update…' : `Not available from “${STATUS_LABELS[a.status] || a.status}”`;
      return `<button type="button" class="${cls.join(' ')}" data-workflow="${act.to}" ${can ? '' : 'disabled'} title="${esc(title)}">${icon(act.icon)}<span>${esc(act.label)}</span></button>`;
    }).join('');

    let actionHint = 'Changes push live to connected consoles and are written to the incident timeline.';
    if (busy) actionHint = 'Applying change to the rescue bridge…';
    else if (a.status === 'closed' || a.status === 'false_alarm') actionHint = 'Terminal state — status is locked, but notes and assignment remain editable.';

    const draft = state.drafts[a.id] || {};
    const noteValue = draft.note ?? '';
    const assignValue = draft.assigned_to ?? (a.assigned_to || '');
    const assignLabel = a.assigned_to ? `Assigned: ${a.assigned_to}` : 'Unassigned';
    const disabled = busy ? 'disabled' : '';

    const events = Array.isArray(a.events) ? [...a.events] : [];
    events.sort((x, y) => (new Date(y.at).getTime() || 0) - (new Date(x.at).getTime() || 0) || (Number(y.id) || 0) - (Number(x.id) || 0));
    let timelineHtml;
    if (a._timelineUnavailable) {
      timelineHtml = '<p class="action-hint">Timeline could not be loaded. The next refresh will retry.</p>';
    } else if (!events.length) {
      timelineHtml = '<p class="action-hint">No timeline events recorded yet.</p>';
    } else {
      timelineHtml = `<ol class="timeline">${events.map((e, index) => {
        const kind = EVENT_KINDS.has(e.kind) ? e.kind : 'note';
        return `
          <li class="tl-item tl-${kind}${index === 0 ? ' is-latest' : ''}">
            <span class="tl-dot" aria-hidden="true">${icon(EVENT_ICONS[kind] || 'note')}</span>
            <div class="tl-body">
              <p>${esc(EVENT_PREFIX[kind] || '')}${esc(e.detail || '')}</p>
              <time datetime="${esc(e.at || '')}">${esc(formatEventTime(e.at))}</time>
            </div>
          </li>`;
      }).join('')}</ol>`;
    }

    $('detailContent').innerHTML = `
      <div class="detail-hero pri-${pclass}">
        <div class="detail-tags">
          <span class="need-pill">${icon(iconName)}${esc(a.need_label || 'SOS')}</span>
          <span class="prio-chip prio-${pclass}">${esc(priorityLabel(a.priority))}</span>
          ${sim ? '<span class="sim-tag" title="Simulated demo traffic — not field evidence">SIM</span>' : ''}
          <span class="status-chip push-right" data-status="${sclass}">${esc(STATUS_LABELS[a.status] || a.status)}</span>
        </div>
        <p class="detail-text${a.text ? '' : ' is-empty'}">${esc(a.text || 'No message attached — location and need only.')}</p>
        <div class="detail-subline">
          <b>#LG-${String(a.id).padStart(4, '0')}</b><span class="dot"></span>
          <span>${esc(deviceName)}</span>${deviceDetail}<span class="dot"></span>
          <span>received ${esc(formatAgeLong(elapsed))}</span>
        </div>
        <div class="coord-box">
          ${icon('mapPin')}
          <div>
            <div class="coord-main">${esc(coordText)}</div>
            <div class="coord-sub">${esc(accText)} · ${esc(sourceText)}</div>
          </div>
        </div>
      </div>

      <div class="metric-grid">
        <div class="metric">
          <div class="metric-label">${icon('users')}People</div>
          <div class="metric-value">${esc(peopleVal)}</div>
          <div class="metric-note">${esc(peopleNote)}</div>
        </div>
        <div class="metric">
          <div class="metric-label">${icon('battery')}Phone battery</div>
          <div class="metric-value ${battClass}">${battVal}</div>
          ${battBar}
          <div class="metric-note">${esc(battNote)}</div>
        </div>
        <div class="metric">
          <div class="metric-label">${icon('signal')}RF hops</div>
          <div class="metric-value">${hops}<small> hop${hops === 1 ? '' : 's'}</small></div>
          <div class="metric-note">${duplicates} duplicate${duplicates === 1 ? '' : 's'} merged</div>
        </div>
        <div class="metric">
          <div class="metric-label">${icon('clock')}Elapsed</div>
          <div class="metric-value">${esc(formatAgeShort(elapsed))}</div>
          <div class="metric-note">received ${esc(formatClock(a.received_at_unix))} PKT</div>
        </div>
      </div>

      <div class="radio-strip">
        ${icon('radio')}
        <div class="radio-main">
          Relayed via <b>${esc(a.relay_name || a.relay_id || 'unknown relay')}</b> · ${esc(relayOnline)}
          <span class="radio-metrics">RSSI ${esc(formatRssi(a.rssi))} · SNR ${esc(formatSnr(a.snr))} · ${hops} hop${hops === 1 ? '' : 's'} · TTL ${Number(a.ttl_remaining) || 0}</span>
        </div>
      </div>

      <div class="section-label">Workflow <span>Current: ${esc(STATUS_LABELS[a.status] || a.status)}</span></div>
      <div class="action-grid">${actionsHtml}</div>
      <p class="action-hint">${esc(actionHint)}</p>

      <div class="section-label">Notes &amp; assignment <span title="${esc(assignLabel)}">${esc(assignLabel)}</span></div>
      <div class="quick-forms">
        <form class="inline-form" id="noteForm" autocomplete="off">
          <input class="text-input" id="noteInput" name="note" type="text" maxlength="280" placeholder="Add a dispatch note…" aria-label="Dispatch note" value="${esc(noteValue)}" ${disabled}>
          <button class="btn-inline" type="submit" title="Save note" aria-label="Save note" ${disabled}>${icon('plus')}</button>
        </form>
        <form class="inline-form" id="assignForm" autocomplete="off">
          <input class="text-input" id="assignInput" name="assigned_to" type="text" maxlength="60" placeholder="Assign rescue unit or volunteer…" aria-label="Assign to" value="${esc(assignValue)}" ${disabled}>
          <button class="btn-inline" type="submit" title="Save assignment" aria-label="Save assignment" ${disabled}>${icon('userPlus')}</button>
        </form>
      </div>

      <div class="section-label">Timeline <span>${events.length} event${events.length === 1 ? '' : 's'}</span></div>
      ${timelineHtml}`;
  }

  function renderRelayDetail(node) {
    const offline = !node.online;
    const battery = node.battery_pct === null || node.battery_pct === undefined ? null : Number(node.battery_pct);
    const solar = node.solar_mv === null || node.solar_mv === undefined ? null : Number(node.solar_mv);
    const queue = Number(node.queue_len) || 0;
    const internet = node.internet_up === true ? 'Up' : node.internet_up === false ? 'Down' : '—';
    const netClass = node.internet_up === false ? 'is-low' : '';
    const solarText = solar === null ? '—' : `${(solar / 1000).toFixed(2)}<small> V</small>`;
    const battText = battery === null ? '—' : `${battery}<small>%</small>`;
    const battClass = battery !== null && battery <= 20 ? 'is-low' : battery !== null && battery <= 40 ? 'is-warn' : '';
    const battBar = battery === null ? '' : `<div class="battery-bar" aria-hidden="true"><i class="${battClass}" style="width:${clamp(battery, 0, 100)}%"></i></div>`;
    const hasPos = hasCoords(node);
    const related = state.alerts
      .filter((a) => a.relay_id === node.id)
      .sort((a, b) => (b.received_at_unix || 0) - (a.received_at_unix || 0) || b.id - a.id);
    const relatedHtml = related.length
      ? `<div style="display:flex;flex-direction:column;gap:7px">${related.slice(0, 4).map(queueCardHtml).join('')}</div>`
      : '<p class="action-hint">No SOS frames attributed to this relay yet.</p>';

    $('detailContent').innerHTML = `
      <div class="detail-hero">
        <div class="detail-tags">
          <span class="need-pill">${icon('radio')}Relay</span>
          ${node.meta && node.meta.demo ? '<span class="sim-tag" title="Demonstration node">SIM</span>' : ''}
          <span class="status-chip push-right" data-status="${offline ? 'closed' : 'rescued'}">${offline ? 'Offline' : 'Online'}</span>
        </div>
        <p class="detail-text">${esc(node.name || node.id)}</p>
        <div class="detail-subline">
          <b>${esc(node.id)}</b><span class="dot"></span>
          <span>${esc(node.kind === 'relay' ? 'LoRa relay · Wi-Fi backhaul bridge' : node.kind)}</span><span class="dot"></span>
          <span>last seen ${esc(lastSeenLabel(node.last_seen_unix))}</span>
        </div>
        <div class="coord-box">
          ${icon('mapPin')}
          <div>
            <div class="coord-main">${hasPos ? esc(formatCoords(node.latitude, node.longitude)) : 'No map position registered'}</div>
            <div class="coord-sub">${hasPos ? 'Site registry position · map marker anchor' : 'Set LIGHTINGALE_RELAY_POSITIONS to plot this relay on the map.'}</div>
          </div>
        </div>
      </div>

      <div class="metric-grid">
        <div class="metric">
          <div class="metric-label">${icon('battery')}Battery</div>
          <div class="metric-value ${battClass}">${battText}</div>
          ${battBar}
          <div class="metric-note">${node.battery_mv !== null && node.battery_mv !== undefined ? `${esc(node.battery_mv)} mV pack` : 'pack voltage unknown'}</div>
        </div>
        <div class="metric">
          <div class="metric-label">${icon('sun')}Solar input</div>
          <div class="metric-value">${solarText}</div>
          <div class="metric-note">panel / charge rail</div>
        </div>
        <div class="metric">
          <div class="metric-label">${icon('wifi')}Internet</div>
          <div class="metric-value ${netClass}">${esc(internet)}</div>
          <div class="metric-note">Wi-Fi backhaul</div>
        </div>
        <div class="metric">
          <div class="metric-label">${icon('queue')}Queue</div>
          <div class="metric-value">${queue}<small> frame${queue === 1 ? '' : 's'}</small></div>
          <div class="metric-note">buffered for store-and-forward</div>
        </div>
      </div>

      <div class="radio-strip">
        ${icon('radio')}
        <div class="radio-main">
          ${offline ? 'Last known radio telemetry' : 'Live radio telemetry from HEARTBEAT'}
          <span class="radio-metrics">RSSI ${esc(formatRssi(node.rssi))} · SNR ${esc(formatSnr(node.snr))} · FW ${esc(node.fw_version || 'unknown')}</span>
        </div>
      </div>
      <p class="action-hint">Relay health refreshes from HEARTBEAT frames and relayed SOS ingest. Relay status is read-only in this console.</p>

      <div class="section-label">Relayed SOS <span>${related.length} total${related.length > 4 ? ' · latest 4' : ''}</span></div>
      ${relatedHtml}`;
  }

  // -------------------------------------------------------------------------
  // Selection, loading and workflow mutations
  // -------------------------------------------------------------------------

  function ensureSelection() {
    if (state.selectedAlertId != null && !state.alerts.some((a) => a.id === state.selectedAlertId)) {
      state.selectedAlertId = null;
      state.detailLoading = null;
    }
    if (state.selectedRelayId && !findRelayNode(state.selectedRelayId)) {
      state.selectedRelayId = null;
    }
    if (state.selectedAlertId == null && !state.selectedRelayId) {
      const first = visibleAlerts()[0];
      if (first) {
        state.selectedAlertId = first.id;
        state.detailLoading = first.id;
      }
    }
  }

  function renderAllDynamic() {
    renderStats();
    renderQueue();
    renderNetwork();
    renderMarkers();
    renderDetailPane();
  }

  async function loadAlertDetail(id, options = {}) {
    const quiet = Boolean(options.quiet);
    try {
      const detail = await api(`/api/v1/alerts/${Number(id)}`);
      absorbUpdatedAlert(detail);
      if (state.detailLoading === id) state.detailLoading = null;
      if (state.selectedAlertId === id) {
        renderQueue();
        renderMarkers();
        renderDetailPane();
      }
      return detail;
    } catch (err) {
      if (state.detailLoading === id) state.detailLoading = null;
      if (err.status === 404) {
        state.detailCache.delete(id);
        state.alerts = state.alerts.filter((a) => a.id !== id);
        if (state.selectedAlertId === id) state.selectedAlertId = null;
        ensureSelection();
        renderAllDynamic();
        if (!quiet) toast('error', 'Alert no longer exists', err.message);
        return null;
      }
      const fallback = state.alerts.find((a) => a.id === id);
      if (fallback && state.selectedAlertId === id) {
        state.detailCache.set(id, { ...fallback, events: [], _timelineUnavailable: true });
        renderDetailPane();
      }
      if (!quiet) toast('error', 'Could not load alert detail', err.message);
      return null;
    }
  }

  function resetDetailScroll() {
    const scroller = $('detailScroll');
    if (scroller) scroller.scrollTop = 0;
  }

  function selectAlert(id, options = {}) {
    const alertId = Number(id);
    if (!state.alerts.some((a) => a.id === alertId)) return;
    state.selectedAlertId = alertId;
    state.selectedRelayId = null;
    resetDetailScroll();
    const cached = state.detailCache.has(alertId);
    state.detailLoading = cached ? null : alertId;
    renderQueue();
    renderNetwork();
    renderMarkers();
    renderDetailPane();
    if (!cached) loadAlertDetail(alertId);
    if (options.fromMap) requestAnimationFrame(() => scrollCardIntoView(alertId));
  }

  function selectRelay(id, options = {}) {
    const node = findRelayNode(id);
    if (!node) return;
    state.selectedRelayId = node.id;
    state.selectedAlertId = null;
    state.detailLoading = null;
    resetDetailScroll();
    renderQueue();
    renderNetwork();
    renderMarkers();
    renderDetailPane();
    if (options.focusMap && hasCoords(node)) centerOn(node.latitude, node.longitude, 1.8);
  }

  function setFilter(next) {
    if (!['active', 'all', 'resolved'].includes(next) || next === state.filter) return;
    state.filter = next;
    const visible = visibleAlerts();
    if (state.selectedAlertId != null && !visible.some((a) => a.id === state.selectedAlertId)) {
      state.selectedAlertId = visible[0]?.id ?? null;
      state.selectedRelayId = null;
      state.detailLoading = state.selectedAlertId;
    }
    ensureSelection();
    renderQueue();
    renderNetwork();
    renderMarkers();
    renderDetailPane();
    if (state.selectedAlertId != null && !state.detailCache.has(state.selectedAlertId)) {
      loadAlertDetail(state.selectedAlertId);
    }
  }

  function upsertAlert(alert) {
    if (!alert || alert.id === undefined) return;
    const clean = { ...alert };
    delete clean.events;
    const index = state.alerts.findIndex((a) => a.id === clean.id);
    if (index >= 0) state.alerts[index] = { ...state.alerts[index], ...clean };
    else state.alerts.unshift(clean);
  }

  function upsertNode(node) {
    if (!node || !node.id) return;
    const index = state.nodes.findIndex((n) => n.id === node.id);
    if (index >= 0) state.nodes[index] = { ...state.nodes[index], ...node };
    else state.nodes.push(node);
  }

  async function applyWorkflow(target) {
    if (state.actionBusy || state.selectedAlertId == null) return;
    const id = state.selectedAlertId;
    state.actionBusy = true;
    renderDetailPane();
    try {
      const updated = await api(`/api/v1/alerts/${Number(id)}`, {
        method: 'PATCH',
        body: JSON.stringify({ status: target }),
      });
      absorbUpdatedAlert(updated);
      const message = ACTION_MESSAGES[target] || ['Alert updated', 'The status change was saved.'];
      toast('success', message[0], message[1]);
    } catch (err) {
      toast('error', 'Could not update alert', err.message);
    } finally {
      state.actionBusy = false;
      renderQueue();
      renderNetwork();
      renderMarkers();
      renderDetailPane();
      scheduleStatsRefresh();
    }
  }

  async function submitNote() {
    if (state.actionBusy || state.selectedAlertId == null) return;
    const id = state.selectedAlertId;
    const draft = state.drafts[id] || {};
    const value = String(draft.note ?? '').trim();
    if (!value) {
      toast('info', 'Nothing to add', 'Write a dispatch note before saving.');
      const input = $('noteInput');
      if (input) input.focus();
      return;
    }
    state.actionBusy = true;
    renderDetailPane();
    try {
      const updated = await api(`/api/v1/alerts/${Number(id)}`, {
        method: 'PATCH',
        body: JSON.stringify({ note: value }),
      });
      absorbUpdatedAlert(updated);
      if (state.drafts[id]) state.drafts[id].note = '';
      toast('success', 'Note added', 'Dispatch note saved to the incident timeline.');
    } catch (err) {
      toast('error', 'Could not save note', err.message);
    } finally {
      state.actionBusy = false;
      renderQueue();
      renderNetwork();
      renderMarkers();
      renderDetailPane();
      scheduleStatsRefresh();
    }
  }

  async function submitAssignment() {
    if (state.actionBusy || state.selectedAlertId == null) return;
    const id = state.selectedAlertId;
    const alert = state.alerts.find((a) => a.id === id);
    if (!alert) return;
    const draft = state.drafts[id] || {};
    const value = String(draft.assigned_to ?? (alert.assigned_to || '')).trim();
    if (!value && !alert.assigned_to) {
      toast('info', 'Nothing to assign', 'Enter a rescue unit or volunteer before saving.');
      const input = $('assignInput');
      if (input) input.focus();
      return;
    }
    state.actionBusy = true;
    renderDetailPane();
    try {
      const updated = await api(`/api/v1/alerts/${Number(id)}`, {
        method: 'PATCH',
        body: JSON.stringify({ assigned_to: value }),
      });
      absorbUpdatedAlert(updated);
      if (state.drafts[id]) delete state.drafts[id].assigned_to;
      toast('success', value ? 'Assignment saved' : 'Assignment cleared', value ? `Assigned to ${value}.` : 'This alert is now unassigned.');
    } catch (err) {
      toast('error', 'Could not save assignment', err.message);
    } finally {
      state.actionBusy = false;
      renderQueue();
      renderNetwork();
      renderMarkers();
      renderDetailPane();
      scheduleStatsRefresh();
    }
  }

  function bindDetailForms() {
    const content = $('detailContent');
    content.addEventListener('input', (event) => {
      const id = state.selectedAlertId;
      if (id == null) return;
      if (event.target.id === 'noteInput') {
        state.drafts[id] = { ...(state.drafts[id] || {}), note: event.target.value };
      } else if (event.target.id === 'assignInput') {
        state.drafts[id] = { ...(state.drafts[id] || {}), assigned_to: event.target.value };
      }
    });
    content.addEventListener('submit', (event) => {
      if (event.target.id === 'noteForm') {
        event.preventDefault();
        submitNote();
      } else if (event.target.id === 'assignForm') {
        event.preventDefault();
        submitAssignment();
      }
    });
  }

  // -------------------------------------------------------------------------
  // Toasts & live indicator
  // -------------------------------------------------------------------------

  function toast(kind, title, body) {
    const host = $('toasts');
    if (!host) return;
    const tone = kind === 'success' || kind === 'error' ? kind : 'info';
    const ico = tone === 'success' ? 'check' : tone === 'error' ? 'alertTriangle' : 'info';
    const node = document.createElement('div');
    node.className = `toast toast-${tone}`;
    node.setAttribute('role', tone === 'error' ? 'alert' : 'status');
    node.innerHTML = `
      <span class="toast-ico" aria-hidden="true">${icon(ico)}</span>
      <span class="toast-copy"><strong>${esc(title)}</strong>${body ? `<span>${esc(body)}</span>` : ''}</span>`;
    host.append(node);
    while (host.children.length > 4) host.firstElementChild.remove();
    const ttl = tone === 'error' ? 6800 : 4400;
    setTimeout(() => {
      node.classList.add('is-leaving');
      setTimeout(() => node.remove(), 220);
    }, ttl);
  }

  function setLive(kind, text) {
    const pill = $('livePill');
    if (!pill) return;
    pill.dataset.state = ['connecting', 'live', 'polling'].includes(kind) ? kind : 'polling';
    const label = $('liveText');
    if (label) label.textContent = text;
  }

  function showFatal(message) {
    const overlay = $('fatal');
    if (!overlay) return;
    const wasHidden = overlay.hidden;
    if (message) $('fatalText').textContent = message;
    overlay.hidden = false;
    if (wasHidden) {
      const retry = overlay.querySelector('[data-action="retry"]');
      if (retry) retry.focus({ preventScroll: true });
    }
  }

  function hideFatal() {
    const overlay = $('fatal');
    if (overlay) overlay.hidden = true;
  }

  // -------------------------------------------------------------------------
  // Demo / Simulate SOS panel
  // -------------------------------------------------------------------------

  const SIM_MAX_BYTES = 21;

  function applyDemoMode() {
    document.querySelectorAll('.demo-only').forEach((el) => {
      el.hidden = !state.demoEnabled;
    });
    if (!state.demoEnabled) closeSim({ restoreFocus: false });
  }

  function renderScenarioGrid() {
    const grid = $('scenarioGrid');
    if (!grid) return;
    const previous = grid.querySelector('input[name="scenario"]:checked')?.value;
    const list = state.scenarios.length ? state.scenarios : FALLBACK_SCENARIOS;
    const chosen = previous && list.some((s) => s.key === previous) ? previous : list[0]?.key;
    grid.innerHTML = list.map((s) => {
      const name = SIM_SCENARIO_NAMES[s.key] || s.need_label || s.key;
      const title = `${name} — “${s.text || 'SOS'}” via ${s.relay_name || 'relay'}`;
      return `
        <label class="scenario-option" title="${esc(title)}">
          <input type="radio" name="scenario" value="${esc(s.key)}" ${s.key === chosen ? 'checked' : ''}>
          <span class="scenario-body">
            <span class="sc-ico" aria-hidden="true">${icon(needIconName(s.need))}</span>
            <span class="sc-copy">
              <span class="sc-name">${esc(name)}</span>
              <span class="sc-relay">${esc(s.relay_name || 'relay assigned')}</span>
            </span>
          </span>
        </label>`;
    }).join('');
  }

  async function loadScenarios() {
    if (!state.demoEnabled) {
      state.scenarios = [];
      renderScenarioGrid();
      return;
    }
    try {
      const data = await api('/api/v1/demo/scenarios');
      state.scenarios = Array.isArray(data.scenarios) && data.scenarios.length
        ? data.scenarios
        : FALLBACK_SCENARIOS.slice();
    } catch (_err) {
      state.scenarios = FALLBACK_SCENARIOS.map((s) => ({ ...s }));
    }
    renderScenarioGrid();
  }

  function updateByteHint() {
    const input = $('simText');
    const hint = $('simByteHint');
    if (!input || !hint) return;
    const raw = input.value;
    const bytes = byteLength(raw);
    const over = bytes > SIM_MAX_BYTES;
    hint.classList.toggle('is-over', over);
    hint.textContent = over ? `${bytes} bytes · trimmed to ${SIM_MAX_BYTES} on send` : `${bytes} / ${SIM_MAX_BYTES} bytes`;
  }

  function openSim() {
    if (!state.demoEnabled) return;
    renderScenarioGrid();
    updateByteHint();
    $('simPopover').hidden = false;
    $('simToggle').setAttribute('aria-expanded', 'true');
    const checked = document.querySelector('#scenarioGrid input[name="scenario"]:checked');
    if (checked) checked.focus({ preventScroll: true });
  }

  function closeSim(options = {}) {
    const popover = $('simPopover');
    if (!popover || popover.hidden) return;
    popover.hidden = true;
    const toggle = $('simToggle');
    if (toggle) toggle.setAttribute('aria-expanded', 'false');
    if (options.restoreFocus !== false && toggle) toggle.focus({ preventScroll: true });
  }

  function toggleSim() {
    if ($('simPopover').hidden) openSim();
    else closeSim();
  }

  async function submitSim() {
    if (state.simBusy || state.seedBusy) return;
    const form = $('simForm');
    const checked = form.querySelector('input[name="scenario"]:checked');
    const scenario = checked?.value || 'medical';
    const raw = $('simText').value.trim();
    const payload = { scenario };
    if (raw) payload.text = clipUtf8(raw, SIM_MAX_BYTES);

    const button = $('simSubmit');
    const label = button.querySelector('span');
    const originalLabel = label.textContent;
    state.simBusy = true;
    button.disabled = true;
    label.textContent = 'Transmitting…';
    try {
      const response = await api('/api/v1/demo/sos', { method: 'POST', body: JSON.stringify(payload) });
      const alert = response.alert;
      if (!alert || alert.id == null) throw new Error('Bridge did not return the simulated alert.');
      state.suppressNewToastIds.add(alert.id);
      setTimeout(() => state.suppressNewToastIds.delete(alert.id), 5000);

      upsertAlert(alert);
      state.filter = 'active';
      state.selectedAlertId = alert.id;
      state.selectedRelayId = null;
      state.detailLoading = alert.id;
      renderQueue();
      renderNetwork();
      renderMarkers();
      renderDetailPane();
      $('simText').value = '';
      updateByteHint();
      closeSim({ restoreFocus: false });
      await loadAlertDetail(alert.id, { quiet: true });
      scheduleStatsRefresh();
      toast('success', 'Simulated SOS transmitted', `${alert.need_label} via ${alert.relay_name || 'relay'}. Frame decoded, ACK returned and alert tagged SIM.`);
    } catch (err) {
      toast('error', 'Simulation failed', err.message);
    } finally {
      state.simBusy = false;
      button.disabled = false;
      label.textContent = originalLabel;
    }
  }

  async function loadDemo() {
    if (state.seedBusy || !state.demoEnabled) return;
    if (state.simBusy) {
      toast('info', 'Simulation in progress', 'Wait for the simulated SOS to finish transmitting.');
      return;
    }
    state.seedBusy = true;
    const button = $('seedBtn');
    const label = $('seedBtnLabel');
    const originalLabel = label ? label.textContent : 'Load demo';
    if (button) button.disabled = true;
    if (label) label.textContent = 'Loading demo…';
    try {
      const res = await api('/api/v1/demo/seed', { method: 'POST' });
      const ok = await refreshCore({ silent: true, force: true });
      if (!ok) throw new Error('Demo data loaded, but the console could not refresh.');
      toast('success', 'Demo incident set loaded', `${res.seeded_alerts} simulated SOS alerts, 5 relays and 3 dongles loaded. Real relay alerts are preserved.`);
    } catch (err) {
      toast('error', 'Could not load demo', err.message);
    } finally {
      state.seedBusy = false;
      if (button) button.disabled = false;
      if (label) label.textContent = originalLabel;
    }
  }

  // -------------------------------------------------------------------------
  // Core data refresh
  // -------------------------------------------------------------------------

  let refreshSeq = 0;
  let statsTimer = null;
  let coreReloadTimer = null;
  let dataGeneration = 0;

  function scheduleStatsRefresh() {
    clearTimeout(statsTimer);
    statsTimer = setTimeout(async () => {
      try {
        state.stats = await api('/api/v1/stats');
        renderStats();
      } catch (_err) {
        /* transient; polling or the next event catches up */
      }
    }, 250);
  }

  function scheduleCoreReload(delay = 120) {
    clearTimeout(coreReloadTimer);
    coreReloadTimer = setTimeout(() => {
      refreshCore({ silent: true, force: true });
    }, delay);
  }

  async function refreshCore(options = {}) {
    const silent = Boolean(options.silent);
    const force = Boolean(options.force);
    if (state.refreshing && !force) return true;
    const seq = ++refreshSeq;
    const generation = ++dataGeneration;
    state.refreshing = true;
    try {
      const [alertsData, nodesData, statsData] = await Promise.all([
        api('/api/v1/alerts?limit=500'),
        api('/api/v1/nodes'),
        api('/api/v1/stats'),
      ]);
      if (seq !== refreshSeq) return true;
      state.alerts = Array.isArray(alertsData.alerts) ? alertsData.alerts : [];
      state.nodes = Array.isArray(nodesData.nodes) ? nodesData.nodes : [];
      state.stats = statsData || {};
      state.pollFailures = 0;
      hideFatal();
      ensureSelection();

      const selectedId = state.selectedAlertId;
      if (selectedId != null) {
        if (!state.detailCache.has(selectedId)) state.detailLoading = selectedId;
        try {
          const detail = await api(`/api/v1/alerts/${Number(selectedId)}`);
          if (seq !== refreshSeq) return true;
          if (state.selectedAlertId === selectedId) {
            absorbUpdatedAlert(detail);
            state.detailLoading = null;
          }
        } catch (err) {
          if (seq !== refreshSeq) return true;
          if (state.detailLoading === selectedId) state.detailLoading = null;
          if (err.status === 404) {
            state.alerts = state.alerts.filter((a) => a.id !== selectedId);
            if (state.selectedAlertId === selectedId) state.selectedAlertId = null;
          } else if (state.selectedAlertId === selectedId && !state.detailCache.has(selectedId)) {
            const base = state.alerts.find((a) => a.id === selectedId);
            if (base) state.detailCache.set(selectedId, { ...base, events: [], _timelineUnavailable: true });
          }
        }
      }
      if (seq !== refreshSeq) return true;
      ensureSelection();
      // Drop stale detail-cache entries that no longer belong to a known alert.
      if (state.detailCache.size > 80) {
        const known = new Set(state.alerts.map((a) => a.id));
        for (const key of state.detailCache.keys()) if (!known.has(key)) state.detailCache.delete(key);
      }
      renderAllDynamic();
      return true;
    } catch (err) {
      if (silent) {
        if (seq === refreshSeq) {
          state.pollFailures += 1;
          setLive('polling', state.pollFailures >= 2 ? 'Bridge unreachable' : 'Polling · retrying');
          if (state.pollFailures >= 2) {
            showFatal('The console lost contact with the LIGHTINGALE bridge API. Check that the FastAPI server is running; the console keeps retrying automatically.');
          }
        }
        return false;
      }
      throw err;
    } finally {
      if (seq === refreshSeq) state.refreshing = false;
      void generation;
    }
  }

  // -------------------------------------------------------------------------
  // WebSocket live stream with polling fallback
  // -------------------------------------------------------------------------

  function handleWsMessage(message) {
    const type = message?.type;
    const data = message?.data;
    if (!type || type === 'pong' || type === 'hello') return;

    if (type === 'alert.created') {
      if (!data || data.id == null) return;
      upsertAlert(data);
      renderQueue();
      renderNetwork();
      renderMarkers();
      if (state.selectedAlertId === data.id) {
        if (state.detailLoading !== data.id && !state.detailCache.has(data.id)) {
          state.detailLoading = data.id;
          renderDetailPane();
          loadAlertDetail(data.id, { quiet: true });
        } else {
          renderDetailPane();
        }
      } else if (state.selectedRelayId) {
        renderDetailPane();
      }
      scheduleStatsRefresh();
      const suppressed = (state.simBusy && data.source === 'simulation') || state.suppressNewToastIds.delete(data.id);
      if (!suppressed) {
        const title = data.source === 'simulation' ? 'Simulated SOS received' : 'New SOS received';
        const body = `${priorityLabel(data.priority)} · ${data.need_label || 'SOS'} via ${data.relay_name || data.relay_id || 'relay'}${data.text ? ` · “${data.text}”` : ''}`;
        toast('info', title, body);
      }
      return;
    }

    if (type === 'alert.updated') {
      if (!data || data.id == null) return;
      const previous = state.alerts.find((a) => a.id === data.id);
      const previousStatus = previous?.status;
      const full = Array.isArray(data.events) ? data : null;
      const wasSelected = state.selectedAlertId === data.id;
      upsertAlert(data);
      if (full) {
        state.detailCache.set(data.id, full);
        if (wasSelected && state.detailLoading === data.id) state.detailLoading = null;
      } else if (wasSelected) {
        state.detailCache.delete(data.id);
      }
      renderQueue();
      renderNetwork();
      renderMarkers();
      if (wasSelected) {
        if (state.detailCache.has(data.id)) {
          if (state.detailLoading === data.id) state.detailLoading = null;
          renderDetailPane();
        } else if (state.detailLoading !== data.id) {
          state.detailLoading = data.id;
          renderDetailPane();
          loadAlertDetail(data.id, { quiet: true });
        }
      } else if (state.selectedRelayId) {
        renderDetailPane();
      }
      scheduleStatsRefresh();
      if (!state.actionBusy && previousStatus && previousStatus !== data.status) {
        toast('info', 'Alert updated', `#LG-${String(data.id).padStart(4, '0')} · ${STATUS_LABELS[previousStatus] || previousStatus} → ${STATUS_LABELS[data.status] || data.status}`);
      }
      return;
    }

    if (type === 'node.updated') {
      if (!data || !data.id) return;
      upsertNode(data);
      renderNetwork();
      renderMarkers();
      if (state.selectedRelayId === data.id) renderDetailPane();
      scheduleStatsRefresh();
      return;
    }

    if (type === 'demo.cleared') {
      scheduleCoreReload(80);
      return;
    }

    if (type === 'demo.seeded') {
      scheduleCoreReload(120);
    }
  }

  function scheduleWsRetry() {
    if (!state.wsEnabled) return;
    clearTimeout(state.wsRetryTimer);
    const delay = Math.min(15000, 1000 * (2 ** Math.min(state.wsRetry, 4)));
    state.wsRetry += 1;
    state.wsRetryTimer = setTimeout(() => {
      state.wsRetryTimer = null;
      connectWS();
    }, delay);
  }

  function connectWS() {
    if (!state.wsEnabled) return;
    const existing = state.ws;
    if (existing && (existing.readyState === WebSocket.OPEN || existing.readyState === WebSocket.CONNECTING)) return;
    clearTimeout(state.wsRetryTimer);
    state.wsRetryTimer = null;
    const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    let socket;
    try {
      socket = new WebSocket(`${protocol}//${window.location.host}/ws`);
    } catch (_err) {
      scheduleWsRetry();
      return;
    }
    state.ws = socket;
    socket.addEventListener('open', () => {
      if (state.ws !== socket) return;
      state.wsRetry = 0;
      state.pollFailures = 0;
      setLive('live', 'Live');
      refreshCore({ silent: true });
    });
    socket.addEventListener('message', (event) => {
      if (state.ws !== socket) return;
      let message;
      try {
        message = JSON.parse(event.data);
      } catch (_err) {
        return;
      }
      handleWsMessage(message);
    });
    socket.addEventListener('close', () => {
      if (state.ws !== socket) return;
      state.ws = null;
      if (!state.wsEnabled) return;
      setLive('polling', 'Polling · 6s');
      scheduleWsRetry();
    });
    socket.addEventListener('error', () => {
      try { socket.close(); } catch (_err) { /* close event will follow */ }
    });
  }

  let pollBusy = false;

  function startPolling() {
    setInterval(async () => {
      if (pollBusy) return;
      if (state.ws && state.ws.readyState === WebSocket.OPEN) return;
      if (state.ws && state.ws.readyState === WebSocket.CONNECTING && state.booted) return;
      pollBusy = true;
      try {
        if (!state.booted) {
          await boot();
          return;
        }
        const ok = await refreshCore({ silent: true });
        if (ok) {
          setLive('polling', 'Polling · 6s');
          if (state.demoEnabled && !state.scenarios.length) await loadScenarios();
        }
      } finally {
        pollBusy = false;
      }
    }, 6000);
  }

  // -------------------------------------------------------------------------
  // Boot & static bindings
  // -------------------------------------------------------------------------

  async function boot() {
    if (state.booting) return;
    state.booting = true;
    hideFatal();
    setLive('connecting', 'Connecting');
    try {
      const health = await api('/api/v1/health');
      state.demoEnabled = health.demo_enabled !== false;
      applyDemoMode();
      state.booted = true;
      state.pollFailures = 0;
      await Promise.all([loadScenarios(), refreshCore({ silent: false, force: true })]);
      state.wsEnabled = true;
      connectWS();
    } catch (err) {
      state.booted = false;
      setLive('polling', 'Bridge offline');
      showFatal('The console could not reach the LIGHTINGALE bridge API. Check that the FastAPI server is running, then retry. The console also retries automatically every 6 seconds.');
    } finally {
      state.booting = false;
    }
  }

  function startClock() {
    const timeFmt = new Intl.DateTimeFormat('en-GB', {
      timeZone: 'Asia/Karachi', hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23',
    });
    const tick = () => {
      const now = new Date();
      setText('clockTime', timeFmt.format(now));
      setText('clockDate', `${fmtDatePkt.format(now)} · PKT · UTC+5`);
    };
    tick();
    setInterval(tick, 1000);
  }

  function handleAction(action) {
    switch (action) {
      case 'toggle-sim': toggleSim(); break;
      case 'close-sim': closeSim(); break;
      case 'seed': closeSim({ restoreFocus: false }); loadDemo(); break;
      case 'retry': boot(); break;
      case 'zoom-in': zoomBy(1.35); break;
      case 'zoom-out': zoomBy(1 / 1.35); break;
      case 'zoom-reset': resetMapView(); break;
      case 'show-all': setFilter('all'); break;
      case 'show-active': setFilter('active'); break;
      default: break;
    }
  }

  function bindStaticEvents() {
    document.addEventListener('click', (event) => {
      const target = event.target instanceof Element ? event.target : null;
      if (!target) return;
      const actionEl = target.closest('[data-action]');
      if (actionEl) {
        handleAction(actionEl.getAttribute('data-action'));
        return;
      }
      const tab = target.closest('.queue-tab[data-filter]');
      if (tab) {
        setFilter(tab.getAttribute('data-filter'));
        return;
      }
      const workflowBtn = target.closest('[data-workflow]');
      if (workflowBtn) {
        if (!workflowBtn.disabled) applyWorkflow(workflowBtn.getAttribute('data-workflow'));
        return;
      }
      const card = target.closest('.alert-card[data-alert-id]');
      if (card) {
        selectAlert(Number(card.getAttribute('data-alert-id')));
        return;
      }
      const alertMarker = target.closest('[data-marker-alert]');
      if (alertMarker) {
        selectAlert(Number(alertMarker.getAttribute('data-marker-alert')), { fromMap: true });
        return;
      }
      const relayMarker = target.closest('[data-marker-relay]');
      if (relayMarker) {
        selectRelay(relayMarker.getAttribute('data-marker-relay'), { focusMap: false });
        return;
      }
      const relayRow = target.closest('[data-relay-id]');
      if (relayRow) {
        selectRelay(relayRow.getAttribute('data-relay-id'), { focusMap: true });
      }
    });

    document.addEventListener('pointerdown', (event) => {
      const popover = $('simPopover');
      if (!popover || popover.hidden) return;
      const wrap = $('simWrap');
      if (wrap && event.target instanceof Node && wrap.contains(event.target)) return;
      closeSim({ restoreFocus: false });
    });

    document.addEventListener('keydown', (event) => {
      if (event.key === 'Escape') {
        const popover = $('simPopover');
        if (popover && !popover.hidden) {
          event.preventDefault();
          closeSim();
          return;
        }
      }
      const target = event.target instanceof Element ? event.target : null;
      const tab = target?.closest?.('.queue-tab[data-filter]');
      if (!tab) return;
      const order = ['active', 'all', 'resolved'];
      const current = order.indexOf(tab.getAttribute('data-filter'));
      let next = null;
      if (event.key === 'ArrowRight') next = (current + 1) % order.length;
      else if (event.key === 'ArrowLeft') next = (current - 1 + order.length) % order.length;
      else if (event.key === 'Home') next = 0;
      else if (event.key === 'End') next = order.length - 1;
      if (next === null) return;
      event.preventDefault();
      setFilter(order[next]);
      const focusTab = document.querySelector(`.queue-tab[data-filter="${order[next]}"]`);
      if (focusTab) focusTab.focus({ preventScroll: true });
    });

    const simForm = $('simForm');
    if (simForm) simForm.addEventListener('submit', (event) => {
      event.preventDefault();
      submitSim();
    });
    const simText = $('simText');
    if (simText) simText.addEventListener('input', updateByteHint);

    setInterval(() => {
      const ws = state.ws;
      if (ws && ws.readyState === WebSocket.OPEN) {
        try { ws.send('ping'); } catch (_err) { /* ignore */ }
      }
    }, 20000);

    window.addEventListener('beforeunload', () => {
      state.wsEnabled = false;
      clearTimeout(state.wsRetryTimer);
      if (state.ws) {
        try { state.ws.close(); } catch (_err) { /* ignore */ }
      }
    });
  }

  function init() {
    applyDemoMode();
    renderScenarioGrid();
    updateByteHint();
    initMapBase();
    bindMapInteractions();
    bindDetailForms();
    bindStaticEvents();
    startClock();
    startPolling();
    boot();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
