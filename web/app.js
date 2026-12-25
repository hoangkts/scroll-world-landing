/* ============================================================================
   Scroll-World Studio — frontend (SPEC §10). Vanilla JS, zero dependencies.
   UI tiếng Việt; prompt cho model giữ tiếng Anh (nằm trong templates.json).
   Screens: danh sách dự án → wizard thiết lập → probe → stills → dives →
   connectors → build/done. Poll manifest mỗi 2s khi đang chờ server kiểm tra.
   v1.1 (SPEC §13): bật config.mobile → phase dives/connectors có thêm biến thể
   dọc 9:16 (job.variant === 'mobile'), bảng phase tách hai nhóm thẻ (ngang
   trước, dọc sau). Tắt mobile → giao diện y hệt v1 (không nhóm, không badge).
   ============================================================================ */
'use strict';

/* ---------------------------------------------------------------- state -- */

const state = {
  health: null,          // /api/health
  templates: null,       // /api/templates
  route: { view: 'list', slug: null },
  projects: [],
  manifest: null,
  manifestJson: '',      // JSON string của manifest — phát hiện thay đổi
  uploading: {},         // jobId -> true khi đang tải lên / server đang kiểm tra
  uploadStamps: {},      // jobId -> Date.now() của lần upload gần nhất (bust cache preview)
  openHowto: {},         // jobId -> true khi mục hướng dẫn đang mở
  probeChecks: { watermark: false, frame: false },
  editSetup: false,      // đang ở phase probe nhưng muốn sửa thiết lập
  wizard: null,          // state cục bộ của form thiết lập
  pollTimer: null,
  buildTimer: null,
  buildlog: null,
};

const PHASE_STEPS = [
  ['setup', 'Thiết lập'],
  ['probe', 'Probe'],
  ['stills', 'Ảnh cảnh'],
  ['dives', 'Clip dive'],
  ['connectors', 'Clip nối'],
  ['build', 'Build'],
];

const PHASE_INTRO = {
  probe: 'Bước bắt buộc: tạo thử 1 clip Frames-to-Video trên Flow từ ảnh probe bên dưới để xác nhận tài khoản của bạn không đóng watermark hiển thị và frame đầu khóa đúng ảnh đưa vào.',
  stills: 'Tạo ảnh nền cho từng cảnh bằng Gemini (Nano Banana Pro). Tải ảnh kết quả lên từng thẻ — hệ thống sẽ chuẩn hoá về 1920×1080. Duyệt bằng mắt: các cảnh phải đồng bộ phong cách.',
  dives: 'Tạo clip "bay vào cảnh" bằng Flow (Frames to Video) với frame đầu là canvas của cảnh. Hệ thống so PSNR frame đầu với canvas — chỉ để cảnh báo, mắt bạn quyết định.',
  connectors: 'Tạo clip nối giữa các cảnh: frame đầu = frame cuối cảnh trước, frame cuối = frame đầu cảnh sau (đều tải được ở từng thẻ). Lệch nhỏ ở frame cuối là bình thường — crossfade sẽ che.',
};

/* ----------------------------------------------------------- DOM helpers -- */

function $(sel) { return document.querySelector(sel); }

function el(tag, attrs) {
  const node = document.createElement(tag);
  if (attrs) {
    for (const k of Object.keys(attrs)) {
      const v = attrs[k];
      if (v === null || v === undefined || v === false) continue;
      if (k === 'class') node.className = v;
      else if (k === 'text') node.textContent = v;
      else if (k.slice(0, 2) === 'on') node.addEventListener(k.slice(2), v);
      else if (v === true) node.setAttribute(k, '');
      else node.setAttribute(k, String(v));
    }
  }
  for (let i = 2; i < arguments.length; i++) {
    const child = arguments[i];
    appendChild(node, child);
  }
  return node;
}

function appendChild(node, child) {
  if (child === null || child === undefined || child === false) return;
  if (Array.isArray(child)) { child.forEach((c) => appendChild(node, c)); return; }
  node.append(child.nodeType ? child : document.createTextNode(String(child)));
}

function clear(node) { while (node.firstChild) node.removeChild(node.firstChild); }

function toast(message, kind) {
  const root = $('#toast-root');
  const t = el('div', { class: 'toast' + (kind ? ' ' + kind : ''), text: message });
  root.append(t);
  setTimeout(() => { t.remove(); }, 4200);
}

function showModal(title, bodyNodes, actions) {
  const root = $('#modal-root');
  clear(root);
  const modal = el('div', { class: 'modal', role: 'dialog', 'aria-modal': 'true' },
    el('h3', { text: title }),
    el('div', { class: 'modal-body' }, bodyNodes),
    el('div', { class: 'modal-actions' }, actions));
  root.append(modal);
  root.classList.remove('hidden');
  root.setAttribute('aria-hidden', 'false');
}

function closeModal() {
  const root = $('#modal-root');
  clear(root);
  root.classList.add('hidden');
  root.setAttribute('aria-hidden', 'true');
}

/* ------------------------------------------------------------------- API -- */

function setOffline(off) {
  $('#offline-banner').classList.toggle('hidden', !off);
}

async function api(path, opts) {
  let resp;
  try {
    resp = await fetch(path, opts);
  } catch (err) {
    setOffline(true);
    throw new Error('Mất kết nối máy chủ — kiểm tra server.py đang chạy');
  }
  setOffline(false);
  let data = null;
  try { data = await resp.json(); } catch (err) { data = null; }
  if (!resp.ok) {
    const msg = (data && data.error) ? data.error : ('Lỗi máy chủ (HTTP ' + resp.status + ')');
    throw new Error(msg);
  }
  return data;
}

function apiPost(path, body) {
  return api(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body || {}),
  });
}

function slugPath(rest) {
  return '/api/projects/' + encodeURIComponent(state.route.slug) + rest;
}

function fileUrl(rel, bust) {
  let url = '/files/' + encodeURIComponent(state.route.slug) + '/' + rel;
  if (bust) url += '?v=' + encodeURIComponent(bust);
  return url;
}

/* ------------------------------------------------------------- polling ---- */

function stopPolling() {
  if (state.pollTimer) { clearTimeout(state.pollTimer); state.pollTimer = null; }
  if (state.buildTimer) { clearTimeout(state.buildTimer); state.buildTimer = null; }
}

function schedulePoll() {
  if (state.pollTimer) clearTimeout(state.pollTimer);
  state.pollTimer = null;
  if (state.route.view !== 'project' || !state.manifest) return;
  const ph = state.manifest.phase;
  if (['probe', 'stills', 'dives', 'connectors'].indexOf(ph) === -1) return;
  state.pollTimer = setTimeout(async () => {
    try { await refreshManifest(false); } catch (err) { /* offline banner lo rồi */ }
    schedulePoll();
  }, 2000);
}

async function refreshManifest(force) {
  const data = await api(slugPath(''));
  const json = JSON.stringify(data);
  if (force || json !== state.manifestJson) {
    state.manifest = data;
    state.manifestJson = json;
    render();
  }
  return data;
}

/* ---------------------------------------------------------------- boot ---- */

async function loadHealth() {
  try { state.health = await api('/api/health'); }
  catch (err) { state.health = null; }
  renderTopbar();
}

function parseRoute() {
  const m = /^#\/p\/([a-z0-9-]+)$/.exec(location.hash || '');
  if (m) return { view: 'project', slug: m[1] };
  return { view: 'list', slug: null };
}

async function onRoute() {
  stopPolling();
  state.route = parseRoute();
  state.manifest = null;
  state.manifestJson = '';
  state.editSetup = false;
  state.wizard = null;
  state.buildlog = null;
  state.probeChecks = { watermark: false, frame: false };
  render();
  if (state.route.view === 'list') {
    try {
      state.projects = await api('/api/projects');
      render();
    } catch (err) { toast(err.message, 'err'); }
  } else {
    try {
      await refreshManifest(true);
      schedulePoll();
      maybeResumeBuildPolling();
    } catch (err) {
      toast(err.message, 'err');
      location.hash = '#/';
    }
  }
}

async function boot() {
  window.addEventListener('hashchange', onRoute);
  loadHealth();
  setInterval(loadHealth, 15000);
  try { state.templates = await api('/api/templates'); }
  catch (err) { toast(err.message, 'err'); }
  onRoute();
}

/* -------------------------------------------------------------- topbar ---- */

function renderTopbar() {
  const bar = $('#topbar');
  clear(bar);
  const badges = [];
  const h = state.health;
  badges.push(el('span', { class: 'health-badge ' + (h && h.ffmpeg ? 'ok' : 'bad') },
    el('span', { class: 'dot' }), 'ffmpeg'));
  badges.push(el('span', { class: 'health-badge ' + (h && h.pillow ? 'ok' : 'bad') },
    el('span', { class: 'dot' }), 'Pillow'));
  const proj = [];
  if (state.route.view === 'project' && state.manifest) {
    proj.push(el('span', { class: 'sep' }, '/'));
    proj.push(el('span', { class: 'pname', text: state.manifest.name || state.route.slug }));
    proj.push(el('span', { class: 'phase-chip' + (state.manifest.phase === 'done' ? ' done' : ''),
      text: phaseLabel(state.manifest.phase) }));
  }
  bar.append(el('div', { class: 'topbar-inner' },
    el('a', { class: 'brand', href: '#/' }, el('span', { class: 'brand-dot' }), 'Scroll-World Studio'),
    el('div', { class: 'topbar-project' }, proj),
    el('div', { class: 'health-badges' }, badges)));
}

function phaseLabel(phase) {
  if (phase === 'done') return 'Hoàn tất';
  for (const p of PHASE_STEPS) if (p[0] === phase) return p[1];
  return phase;
}

/* ---------------------------------------------------------- main render --- */

function render() {
  renderTopbar();
  const app = $('#app');
  clear(app);
  if (state.route.view === 'list') { app.append(renderProjectList()); return; }
  if (!state.manifest) {
    app.append(el('div', { class: 'boot-note', text: 'Đang tải dự án…' }));
    return;
  }
  const phase = state.manifest.phase;
  app.append(renderStepper(phase));
  if (phase === 'setup' || (phase === 'probe' && state.editSetup)) {
    app.append(renderSetupWizard());
  } else if (phase === 'probe') {
    app.append(renderProbeScreen());
  } else if (phase === 'stills' || phase === 'dives' || phase === 'connectors') {
    app.append(renderJobPhase(phase));
  } else {
    app.append(renderBuildScreen(phase));
  }
}

/* ------------------------------------------------------- project list ----- */

function renderProjectList() {
  const wrap = el('div', {});
  wrap.append(el('div', { class: 'screen-head' },
    el('h1', { text: 'Dự án scroll-world' }),
    el('div', { class: 'sub', text: 'Chọn dự án để tiếp tục, hoặc tạo dự án mới. Mỗi dự án là một trang landing "cuộn để bay xuyên thế giới" lắp từ ảnh/clip bạn tạo bằng Gemini và Flow.' })));

  const input = el('input', {
    type: 'text', placeholder: 'Tên dự án mới, ví dụ: Trà sữa nhà làm',
    onkeydown: (e) => { if (e.key === 'Enter') createBtn.click(); },
  });
  const createBtn = el('button', {
    class: 'btn btn-primary', onclick: async () => {
      const name = input.value.trim();
      if (!name) { toast('Nhập tên dự án trước đã', 'err'); return; }
      createBtn.disabled = true;
      try {
        const manifest = await apiPost('/api/projects', { name });
        toast('Đã tạo dự án "' + manifest.name + '"', 'ok');
        location.hash = '#/p/' + manifest.slug;
      } catch (err) { toast(err.message, 'err'); }
      createBtn.disabled = false;
    },
  }, 'Tạo dự án');
  wrap.append(el('div', { class: 'create-row' }, input, createBtn));

  if (!state.projects.length) {
    wrap.append(el('div', { class: 'empty-state' },
      'Chưa có dự án nào. Đặt tên và bấm "Tạo dự án" để bắt đầu — form thiết lập đã điền sẵn ví dụ thương hiệu trà sữa để bạn chạy thử ngay.'));
  } else {
    const grid = el('div', { class: 'project-grid' });
    for (const p of state.projects) {
      grid.append(el('button', {
        class: 'project-card', onclick: () => { location.hash = '#/p/' + p.slug; },
      },
        el('div', { class: 'pc-name', text: p.name || p.slug }),
        el('span', { class: 'phase-chip' + (p.phase === 'done' ? ' done' : ''), text: phaseLabel(p.phase) }),
        el('div', { class: 'pc-meta' },
          el('span', { text: p.slug }),
          el('span', { text: (p.createdAt || '').slice(0, 10) }))));
    }
    wrap.append(grid);
  }
  return wrap;
}

/* ------------------------------------------------------------ stepper ----- */

function renderStepper(phase) {
  const idx = phase === 'done' ? PHASE_STEPS.length : PHASE_STEPS.findIndex((p) => p[0] === phase);
  const ol = el('ol', { class: 'stepper' });
  PHASE_STEPS.forEach((p, i) => {
    let cls = '';
    if (i === idx) cls = 'current';
    else if (i < idx) cls = 'done-step';
    ol.append(el('li', { class: cls },
      el('span', { class: 'step-dot', text: i < idx ? '✓' : String(i + 1) }),
      p[1]));
  });
  return ol;
}

/* ------------------------------------------------------- setup wizard ----- */

function defaultWizard() {
  return {
    config: {
      brandName: 'Pearl & Co.',
      subject: 'a bubble tea brand, from leaf to last sip',
      tone: 'cozy premium',
      styleKey: 'clay',
      mobile: false,          // v1.1 (SPEC §13): bật chuỗi dọc 9:16 cho điện thoại
      bgHex: '#F5EDE0',
      accentHex: '#9B7EBD',
      ctaPrimary: { label: 'Đặt ngay', href: '#' },
      ctaSecondary: { label: 'Tìm hiểu thêm', href: '#' },
      palette: [
        { name: 'taro', hex: '#9B7EBD' },
        { name: 'matcha', hex: '#8FB98A' },
        { name: 'milk tea', hex: '#C8A27A' },
        { name: 'cream', hex: '#F2E6D8' },
      ],
    },
    scenes: [
      { id: 'farm', label: 'Đồi chè', camera: 'dive',
        subjectPrompt: 'a hillside tea farm with pickers among terraced rows and a small drying barn',
        focalPoint: 'the drying racks inside the barn',
        eyebrow: 'Từ lá đến ngụm cuối', title: 'Bắt đầu từ những ngọn đồi.',
        body: 'Lá chè hái tay từ những luống chè bậc thang, phơi ngay tại chỗ.',
        tags: ['Chè nguyên bản'], accent: '#8FB98A' },
      { id: 'kitchen', label: 'Bếp trân châu', camera: 'dive',
        subjectPrompt: 'a cozy pearl kitchen where tapioca pearls are rolled by hand and simmered in copper pots',
        focalPoint: 'the bubbling copper pot of pearls',
        eyebrow: 'Nấu mỗi 4 giờ', title: 'Trân châu nhà làm, dai đúng độ.',
        body: 'Bột năng nhào tay, viên tròn, nấu mẻ nhỏ suốt ngày.',
        tags: ['Mẻ nhỏ'], accent: '#C8A27A' },
      { id: 'bar', label: 'Quầy pha chế', camera: 'dive',
        subjectPrompt: 'a bright bubble tea bar with a barista shaking a cup and one giant finished bubble tea cup as the centerpiece',
        focalPoint: 'the finished cup of bubble tea',
        eyebrow: 'Và tất cả rót vào', title: 'Một ly hoàn hảo.',
        body: 'Trà, sữa và trân châu gặp nhau — phần còn lại là của bạn.',
        tags: [], accent: '#9B7EBD' },
    ],
    error: '',
  };
}

function wizardFromManifest(m) {
  const w = defaultWizard();
  if (m.config && m.config.brandName) {
    w.config = JSON.parse(JSON.stringify(m.config));
    delete w.config.stylePreamble;
  }
  if (Array.isArray(m.scenes) && m.scenes.length) {
    w.scenes = JSON.parse(JSON.stringify(m.scenes));
  }
  return w;
}

function renderSetupWizard() {
  if (!state.wizard) state.wizard = wizardFromManifest(state.manifest);
  const w = state.wizard;
  const wrap = el('div', {});
  const rerender = () => { render(); };

  wrap.append(el('div', { class: 'screen-head' },
    el('h1', { text: 'Thiết lập dự án' }),
    el('div', { class: 'sub', text: 'Điền thông tin thương hiệu và 3–8 cảnh của "thế giới". Các ô ghi (tiếng Anh) là văn bản đưa thẳng vào prompt cho model — giữ tiếng Anh để chất lượng tạo sinh tốt nhất.' })));

  if (state.manifest.phase === 'probe') {
    wrap.append(el('div', { class: 'form-error' },
      'Lưu ý: gửi lại thiết lập sẽ tạo lại ảnh probe và đặt lại trạng thái probe. Chỉ sửa được trước khi probe đạt.'));
  }

  // ---- panel: thương hiệu ----
  const cfg = w.config;
  const styles = (state.templates && state.templates.styles) || {};
  const styleSelect = el('select', {
    onchange: (e) => { cfg.styleKey = e.target.value; },
  });
  const styleKeys = Object.keys(styles);
  (styleKeys.length ? styleKeys : ['clay']).forEach((key) => {
    const opt = el('option', { value: key, text: (styles[key] && styles[key].label) || key });
    if (key === cfg.styleKey) opt.selected = true;
    styleSelect.append(opt);
  });

  const field = (label, node, span2, enHint) => el('div', { class: 'field' + (span2 ? ' span-2' : '') },
    el('label', {}, label, enHint ? el('span', { class: 'en-hint', text: ' (tiếng Anh)' }) : null), node);
  const textInput = (value, oninput, placeholder) => el('input', {
    type: 'text', value: value || '', placeholder: placeholder || '',
    oninput: (e) => oninput(e.target.value),
  });
  const colorPair = (value, onset) => {
    const txt = el('input', { type: 'text', value: value, oninput: (e) => { onset(e.target.value); picker.value = safeColor(e.target.value); } });
    const picker = el('input', { type: 'color', value: safeColor(value), oninput: (e) => { onset(e.target.value); txt.value = e.target.value; } });
    return el('div', { class: 'color-pair' }, picker, txt);
  };

  // v1.1 (SPEC §13): config.mobile — chuỗi dọc 9:16 song song cho điện thoại.
  const mobileCb = el('input', { type: 'checkbox', onchange: (e) => { cfg.mobile = e.target.checked; } });
  mobileCb.checked = !!cfg.mobile;

  wrap.append(el('div', { class: 'panel' },
    el('h2', {}, 'Thương hiệu & phong cách'),
    el('div', { class: 'form-grid' },
      field('Tên thương hiệu', textInput(cfg.brandName, (v) => { cfg.brandName = v; })),
      field('Tông giọng', textInput(cfg.tone, (v) => { cfg.tone = v; })),
      field('Chủ đề — subject', textInput(cfg.subject, (v) => { cfg.subject = v; }), true, true),
      field('Phong cách hình ảnh', styleSelect),
      field('Màu nền cảnh (bgHex)', colorPair(cfg.bgHex, (v) => { cfg.bgHex = v; })),
      field('Màu nhấn (accentHex)', colorPair(cfg.accentHex, (v) => { cfg.accentHex = v; })),
      field('Nút chính — nhãn', textInput(cfg.ctaPrimary.label, (v) => { cfg.ctaPrimary.label = v; })),
      field('Nút chính — liên kết', textInput(cfg.ctaPrimary.href, (v) => { cfg.ctaPrimary.href = v; })),
      field('Nút phụ — nhãn', textInput(cfg.ctaSecondary.label, (v) => { cfg.ctaSecondary.label = v; })),
      field('Nút phụ — liên kết', textInput(cfg.ctaSecondary.href, (v) => { cfg.ctaSecondary.href = v; }))),
    el('div', { class: 'mobile-opt-row' },
      el('label', { class: 'check-line' }, mobileCb,
        el('span', { text: 'Bản mobile 9:16 — dựng chuỗi dọc riêng cho điện thoại (~2× số lượt tạo video)' })),
      el('div', { class: 'opt-note', text: 'Bật: mỗi cảnh cần thêm 1 clip dive dọc và mỗi mối nối thêm 1 clip nối dọc, khoá frame theo chính bản render dọc (không crop từ bản ngang). Trang build ra sẽ tự phát chuỗi dọc cho điện thoại.' }))));

  // ---- panel: palette ----
  const palettePanel = el('div', { class: 'panel' },
    el('h2', {}, 'Bảng màu', el('span', { class: 'panel-note', text: '4–6 màu — đưa thẳng vào prompt để các cảnh đồng bộ' })));
  cfg.palette.forEach((p, i) => {
    const hexInput = el('input', { type: 'text', class: 'p-hex', value: p.hex || '', oninput: (e) => { p.hex = e.target.value; } });
    palettePanel.append(el('div', { class: 'palette-row' },
      el('input', { type: 'color', value: safeColor(p.hex), oninput: (e) => { p.hex = e.target.value; hexInput.value = e.target.value; } }),
      el('input', { type: 'text', class: 'p-name', value: p.name || '', placeholder: 'tên màu (tiếng Anh)', oninput: (e) => { p.name = e.target.value; } }),
      hexInput,
      el('button', { class: 'icon-btn danger', title: 'Xoá màu', disabled: cfg.palette.length <= 4,
        onclick: () => { cfg.palette.splice(i, 1); rerender(); } }, '×')));
  });
  palettePanel.append(el('button', {
    class: 'btn btn-sm', disabled: cfg.palette.length >= 6,
    onclick: () => { cfg.palette.push({ name: '', hex: '#cccccc' }); rerender(); },
  }, '+ Thêm màu'));
  wrap.append(palettePanel);

  // ---- panel: scenes ----
  const scenesPanel = el('div', { class: 'panel' },
    el('h2', {}, 'Các cảnh', el('span', { class: 'panel-note', text: '3–8 cảnh theo thứ tự bay; cảnh cuối là cảnh chốt (hero/finale) mang nút CTA' })));
  w.scenes.forEach((s, i) => {
    // Biến thể camera cho clip dive (SPEC §4/§8): 'dive' mở mái công trình,
    // 'diveOpen' bay thấp — dành cho cảnh trống không có nhà/công trình.
    const cameraSelect = el('select', { onchange: (e) => { s.camera = e.target.value; } });
    [['dive', 'Mở mái nhà (cảnh có công trình) — mặc định'],
     ['diveOpen', 'Bay thấp qua cảnh (cảnh trống, không công trình)']].forEach((opt) => {
      const o = el('option', { value: opt[0], text: opt[1] });
      if ((s.camera || 'dive') === opt[0]) o.selected = true;
      cameraSelect.append(o);
    });
    scenesPanel.append(el('div', { class: 'scene-card' },
      el('div', { class: 'scene-card-head' },
        el('span', { class: 'scene-no', text: 'Cảnh ' + (i + 1) }),
        el('div', { class: 'grow' }),
        el('div', { class: 'scene-tools' },
          el('button', { class: 'icon-btn', title: 'Chuyển lên', disabled: i === 0,
            onclick: () => { w.scenes.splice(i - 1, 0, w.scenes.splice(i, 1)[0]); rerender(); } }, '↑'),
          el('button', { class: 'icon-btn', title: 'Chuyển xuống', disabled: i === w.scenes.length - 1,
            onclick: () => { w.scenes.splice(i + 1, 0, w.scenes.splice(i, 1)[0]); rerender(); } }, '↓'),
          el('button', { class: 'icon-btn danger', title: 'Xoá cảnh', disabled: w.scenes.length <= 3,
            onclick: () => { w.scenes.splice(i, 1); rerender(); } }, '×'))),
      el('div', { class: 'form-grid' },
        field('Tên cảnh (label)', textInput(s.label, (v) => { s.label = v; })),
        field('Màu nhấn của cảnh', colorPair(s.accent || cfg.accentHex, (v) => { s.accent = v; })),
        field('Mô tả cảnh — subjectPrompt', el('textarea', { oninput: (e) => { s.subjectPrompt = e.target.value; } }, s.subjectPrompt || ''), true, true),
        field('Điểm nhìn — focalPoint', textInput(s.focalPoint, (v) => { s.focalPoint = v; }), true, true),
        field('Camera clip dive', cameraSelect, true),
        field('Eyebrow (dòng nhỏ phía trên)', textInput(s.eyebrow, (v) => { s.eyebrow = v; })),
        field('Tiêu đề', textInput(s.title, (v) => { s.title = v; })),
        field('Một câu mô tả', textInput(s.body, (v) => { s.body = v; }), true),
        field('Tags (phân cách bằng dấu phẩy)', textInput((s.tags || []).join(', '), (v) => {
          s.tags = v.split(',').map((t) => t.trim()).filter(Boolean);
        }), true))));
  });
  scenesPanel.append(el('button', {
    class: 'btn btn-sm', disabled: w.scenes.length >= 8,
    onclick: () => { w.scenes.push({ label: '', camera: 'dive', subjectPrompt: '', focalPoint: '', eyebrow: '', title: '', body: '', tags: [], accent: '' }); rerender(); },
  }, '+ Thêm cảnh'));
  wrap.append(scenesPanel);

  if (w.error) wrap.append(el('div', { class: 'form-error', text: w.error }));

  const submit = el('button', {
    class: 'btn btn-primary btn-big', onclick: async () => {
      w.error = validateWizard(w);
      if (w.error) { render(); return; }
      submit.disabled = true;
      try {
        const payload = { config: w.config, scenes: w.scenes };
        await apiPost(slugPath('/setup'), payload);
        state.editSetup = false;
        state.wizard = null;
        toast('Đã lưu thiết lập — sang bước probe', 'ok');
        await refreshManifest(true);
        schedulePoll();
      } catch (err) {
        w.error = err.message;
        render();
      }
    },
  }, 'Lưu thiết lập & tạo probe →');
  const footer = el('div', { class: 'wizard-footer' });
  if (state.manifest.phase === 'probe') {
    footer.append(el('button', { class: 'btn btn-ghost', onclick: () => { state.editSetup = false; state.wizard = null; render(); } }, 'Huỷ'));
  }
  footer.append(submit);
  wrap.append(footer);
  return wrap;
}

function validateWizard(w) {
  const errs = [];
  if (!w.config.brandName.trim()) errs.push('Thiếu tên thương hiệu.');
  if (!w.config.subject.trim()) errs.push('Thiếu chủ đề (subject).');
  if (w.config.palette.length < 4 || w.config.palette.length > 6) errs.push('Bảng màu cần 4–6 màu.');
  if (w.scenes.length < 3 || w.scenes.length > 8) errs.push('Cần 3–8 cảnh.');
  w.scenes.forEach((s, i) => {
    if (!s.subjectPrompt || !s.subjectPrompt.trim()) errs.push('Cảnh ' + (i + 1) + ' thiếu mô tả (subjectPrompt).');
  });
  return errs.join('\n');
}

function safeColor(v) {
  return /^#[0-9a-fA-F]{6}$/.test(String(v || '')) ? v : '#888888';
}

/* ------------------------------------------------------------ job cards --- */

function jobsOfKind(kind) {
  return (state.manifest.jobs || []).filter((j) => j.kind === kind);
}

function sceneById(id) {
  return (state.manifest.scenes || []).find((s) => s.id === id) || null;
}

function jobTitle(job, index) {
  if (job.kind === 'probe') return 'Probe — clip kiểm tra Flow';
  if (job.kind === 'still') {
    const s = sceneById(job.sceneId);
    return 'Cảnh ' + (index + 1) + ' — ' + ((s && s.label) || job.sceneId);
  }
  if (job.kind === 'dive') {
    const s = sceneById(job.sceneId);
    return 'Dive ' + (index + 1) + ' — ' + ((s && s.label) || job.sceneId);
  }
  const f = sceneById(job.from); const t = sceneById(job.to);
  return 'Nối ' + (index + 1) + ' — ' + ((f && f.label) || job.from) + ' → ' + ((t && t.label) || job.to);
}

function statusPill(job) {
  if (state.uploading[job.id]) return el('span', { class: 'status-pill pending-server', text: 'Đang kiểm tra…' });
  if (job.status === 'approved') return el('span', { class: 'status-pill approved', text: 'Đã duyệt' });
  if (job.status === 'uploaded') return el('span', { class: 'status-pill uploaded', text: 'Đã tải lên — chờ duyệt' });
  if (job.status === 'skipped') {
    // Conn dọc bị bỏ qua → điện thoại phát tạm clip nối ngang (SPEC §13),
    // khác với conn ngang (engine crossfade thẳng). Nếu bản ngang CŨNG bị bỏ
    // qua thì không còn gì để phát tạm — mối nối biến mất trên mọi thiết bị.
    const text = job.variant === 'mobile'
      ? (connDesktopTwinSkipped(job) ? 'Đã bỏ qua — sẽ crossfade (bản ngang cũng bỏ)' : 'Đã bỏ qua — điện thoại dùng bản ngang')
      : 'Đã bỏ qua — sẽ crossfade';
    return el('span', { class: 'status-pill skipped', text: text });
  }
  return el('span', { class: 'status-pill', text: 'Chờ file' });
}

function copyButton(text) {
  const btn = el('button', {
    class: 'btn btn-sm copy-btn', onclick: async () => {
      let done = false;
      try {
        await navigator.clipboard.writeText(text);
        done = true;
      } catch (err) {
        const ta = el('textarea', {}, text);
        document.body.append(ta);
        ta.select();
        try { done = document.execCommand('copy'); } catch (e2) { done = false; }
        ta.remove();
      }
      if (done) {
        btn.classList.add('copied');
        btn.textContent = 'Đã chép ✓';
        setTimeout(() => { btn.classList.remove('copied'); btn.textContent = 'Copy prompt'; }, 1600);
      } else {
        toast('Không truy cập được clipboard — chọn và chép thủ công', 'err');
      }
    },
  }, 'Copy prompt');
  return btn;
}

function howtoBlock(job) {
  const steps = (state.templates && state.templates.flowSteps && state.templates.flowSteps[job.tool]) || [];
  if (!steps.length) return null;
  const details = el('details', { class: 'howto' },
    el('summary', {}, 'Cách làm trên ' + (job.tool === 'gemini' ? 'Gemini' : 'Flow') + ' (bấm để mở)'),
    el('ol', {}, steps.map((s) => el('li', { text: s }))));
  if (state.openHowto[job.id]) details.open = true;
  details.addEventListener('toggle', () => { state.openHowto[job.id] = details.open; });
  return details;
}

function inputsRow(job) {
  const row = el('div', { class: 'inputs-row' });
  const inputs = job.inputs || {};
  // v1.1: job mobile trỏ sẵn vào file dọc (canvas_m_*, frames/m_*) — chỉ đổi
  // nhãn nút cho rõ; job desktop giữ nguyên nhãn v1.
  const mobile = job.variant === 'mobile';
  if (inputs.start) {
    let startLabel = 'Tải frame đầu';
    if (job.kind === 'conn') startLabel = mobile ? 'Tải frame đầu dọc (frame cuối cảnh trước)' : 'Tải frame đầu (frame cuối cảnh trước)';
    else if (job.kind === 'dive' && mobile) startLabel = 'Tải canvas dọc';
    row.append(el('a', { class: 'btn btn-sm', href: fileUrl(inputs.start, job.attempt), download: '' }, startLabel));
  }
  if (inputs.end) {
    row.append(el('a', { class: 'btn btn-sm', href: fileUrl(inputs.end, job.attempt), download: '' },
      mobile ? 'Tải frame cuối dọc (frame đầu cảnh sau)' : 'Tải frame cuối (frame đầu cảnh sau)'));
  }
  return row.childNodes.length ? row : null;
}

function checksBlock(job) {
  const c = job.checks || {};
  const rows = [];
  if (c.width !== null && c.width !== undefined) {
    rows.push(['Kích thước ' + (job.kind === 'still' ? 'ảnh gốc' : 'video'), c.width + ' × ' + c.height]);
  }
  if (c.duration !== null && c.duration !== undefined) rows.push(['Thời lượng', c.duration + ' s']);
  if (c.psnrStart !== null && c.psnrStart !== undefined) rows.push(['PSNR frame đầu', c.psnrStart + ' dB']);
  if (c.psnrEnd !== null && c.psnrEnd !== undefined) rows.push(['PSNR frame cuối', c.psnrEnd + ' dB']);
  if (!rows.length && !(c.warnings || []).length) return null;
  const table = el('table', { class: 'checks' },
    rows.map((r) => el('tr', {}, el('td', { text: r[0] }), el('td', { class: 'val', text: r[1] }))));
  const parts = [el('div', { class: 'checks-scroll' }, table)];
  const warns = c.warnings || [];
  if (warns.length) {
    parts.push(el('div', { class: 'warnings' },
      warns.map((wtext) => el('div', { class: 'warning-item' }, '⚠', el('span', { text: wtext })))));
  }
  return el('div', {}, parts);
}

function previewBlock(job) {
  if (!job.upload) return null;
  // attempt chỉ tăng khi Tạo lại; upload thay-thế không đổi attempt nên phải kèm
  // stamp thời gian — nếu không, preview (nhất là probe/frame0) hiển thị file cũ.
  const bust = job.attempt + '-' + (state.uploadStamps[job.id] || 0);
  const nodes = [];
  if (job.kind === 'still') {
    nodes.push(el('div', { class: 'compare' },
      el('div', { class: 'compare-col' },
        el('h5', { text: 'Ảnh bạn tải lên' }),
        el('img', { src: fileUrl(job.upload, bust), alt: 'Ảnh tải lên' })),
      el('div', { class: 'compare-col' },
        el('h5', { text: 'Canvas 1920×1080 (đã chuẩn hoá — dùng cho bước dive)' }),
        el('img', { src: fileUrl('canvas/canvas_' + job.sceneId + '.png', bust), alt: 'Canvas' }))));
  } else {
    let refRel = null; let refLabel = '';
    // v1.1: job mobile so với file dọc của chính nó (canvas_m_*, frames/m_*) —
    // không bao giờ so với frame bản ngang. Class "portrait" cho ảnh cao nằm gọn.
    const mobile = job.variant === 'mobile';
    if (job.kind === 'probe') { refRel = 'probe/probe.png'; refLabel = 'Ảnh probe gốc'; }
    if (job.kind === 'dive') {
      refRel = 'canvas/canvas_' + (mobile ? 'm_' : '') + job.sceneId + '.png';
      refLabel = mobile ? 'Canvas dọc 9:16 (ảnh gốc của cảnh)' : 'Canvas (ảnh gốc của cảnh)';
    }
    if (job.kind === 'conn') {
      refRel = 'frames/' + (mobile ? 'm_' : '') + job.from + '_last.png';
      refLabel = mobile ? 'Frame cuối cảnh trước — bản dọc (ảnh đích của frame đầu)' : 'Frame cuối cảnh trước (ảnh đích của frame đầu)';
    }
    const right = (job.kind === 'probe')
      ? el('img', { src: fileUrl('probe/frame0.png', bust), alt: 'Frame đầu clip' })
      : el('video', { muted: true, playsinline: true, preload: 'auto', src: fileUrl(job.upload, bust) });
    nodes.push(el('div', { class: 'compare' + (mobile ? ' portrait' : '') },
      el('div', { class: 'compare-col' }, el('h5', { text: refLabel }), el('img', { src: fileUrl(refRel, bust), alt: refLabel })),
      el('div', { class: 'compare-col' }, el('h5', { text: 'Frame đầu clip của bạn' }), right)));
    nodes.push(el('div', { class: 'preview-box' + (mobile ? ' portrait' : '') },
      el('video', { controls: true, preload: 'metadata', src: fileUrl(job.upload, bust) })));
  }
  return el('div', { class: 'result-grid' }, nodes);
}

function uploadZone(job) {
  if (state.uploading[job.id]) {
    return el('div', { class: 'upload-progress' },
      el('span', { class: 'spinner' }),
      'Đang tải lên và kiểm tra (ffprobe/PSNR)… giữ nguyên trang.');
  }
  const accept = job.kind === 'still' ? '.png,.jpg,.jpeg,.webp' : '.mp4,.webm,.mov';
  const fileInput = el('input', {
    type: 'file', accept, style: 'display:none',
    onchange: (e) => { if (e.target.files[0]) doUpload(job, e.target.files[0]); },
  });
  const zone = el('div', {
    class: 'dropzone',
    onclick: () => fileInput.click(),
    ondragover: (e) => { e.preventDefault(); zone.classList.add('dragover'); },
    ondragleave: () => zone.classList.remove('dragover'),
    ondrop: (e) => {
      e.preventDefault();
      zone.classList.remove('dragover');
      if (e.dataTransfer.files[0]) doUpload(job, e.dataTransfer.files[0]);
    },
  },
    el('div', { class: 'dz-title', text: job.upload ? 'Kéo file mới vào đây để thay thế' : 'Kéo file vào đây hoặc bấm để chọn' }),
    el('div', { class: 'dz-sub', text: job.kind === 'still' ? 'Ảnh png / jpg / webp — tải bản gốc từ Gemini, không chụp màn hình' : 'Video mp4 / webm / mov — tải bản chất lượng cao nhất từ Flow' }),
    fileInput);
  return zone;
}

async function doUpload(job, file) {
  state.uploading[job.id] = true;
  render();
  try {
    // Header values phải là ByteString (≤ U+00FF) — tên file tiếng Việt có dấu
    // (ữ, ệ, ồ…) sẽ làm fetch() ném TypeError nếu gửi thô. percent-encode toàn bộ
    // tên file: kết quả thuần ASCII, server chỉ dùng phần mở rộng (không bị mã hoá).
    const resp = await fetch(slugPath('/upload/' + encodeURIComponent(job.id)), {
      method: 'POST',
      headers: { 'Content-Type': 'application/octet-stream', 'X-Filename': encodeURIComponent(file.name) },
      body: file,
    });
    let data = null;
    try { data = await resp.json(); } catch (err) { data = null; }
    if (!resp.ok) throw new Error((data && data.error) || ('Lỗi tải lên (HTTP ' + resp.status + ')'));
    state.uploadStamps[job.id] = Date.now();
    toast('Đã nhận file — kiểm tra xong', 'ok');
  } catch (err) {
    toast(err.message, 'err');
  }
  delete state.uploading[job.id];
  try { await refreshManifest(true); } catch (err) { render(); }
}

async function doApprove(job) {
  try {
    await apiPost(slugPath('/jobs/' + encodeURIComponent(job.id) + '/approve'));
    toast('Đã duyệt "' + job.id + '"', 'ok');
    await refreshManifest(true);
  } catch (err) { toast(err.message, 'err'); }
}

function doRejectModal(job) {
  const ta = el('textarea', { placeholder: 'Ghi chú chỉnh sửa (tuỳ chọn) — sẽ được nối vào prompt dạng "Adjustment: …"' });
  showModal('Tạo lại "' + job.id + '"', [
    el('div', {}, 'File hiện tại sẽ được giữ làm lịch sử, phiếu quay về trạng thái chờ và số lần thử tăng lên. Ghi chú của bạn (nếu có) được thêm vào cuối prompt để lần tạo sau bám sát hơn.'),
    ta,
  ], [
    el('button', { class: 'btn', onclick: closeModal }, 'Huỷ'),
    el('button', {
      class: 'btn btn-danger-outline', onclick: async () => {
        closeModal();
        try {
          await apiPost(slugPath('/jobs/' + encodeURIComponent(job.id) + '/reject'), { note: ta.value.trim() });
          toast('Đã đưa phiếu về trạng thái chờ — tạo lại với prompt đã cập nhật', 'ok');
          await refreshManifest(true);
        } catch (err) { toast(err.message, 'err'); }
      },
    }, 'Tạo lại'),
  ]);
}

function connTwin(job) {
  // v1.1 (SPEC §13): phiếu "song sinh" của một clip nối — conn_<f>_<t> ↔
  // conn_m_<f>_<t>. Null khi chuỗi mobile tắt (variant vắng mặt) hoặc không có.
  if (job.kind !== 'conn' || !job.variant) return null;
  const twinId = (job.variant === 'mobile' ? 'conn_' : 'conn_m_') + job.from + '_' + job.to;
  return (state.manifest.jobs || []).find((j) => j.id === twinId) || null;
}

function connDesktopTwinSkipped(job) {
  // v1.1 (SPEC §13): engine chỉ tạo segment mối nối khi slot desktop có clip
  // (scrub-engine.js) — bản NGANG bị bỏ qua thì clip dọc của mối đó không bao
  // giờ được phát, mọi thiết bị crossfade thẳng.
  if (job.variant !== 'mobile') return false;
  const twin = connTwin(job);
  return !!twin && twin.status === 'skipped';
}

function doSkipModal(job) {
  // v1.1 (SPEC §13): bỏ qua clip nối DỌC nặng hơn bản desktop — điện thoại sẽ
  // phát tạm clip nối NGANG tại mối nối đó (hành vi engine), khung sai tỷ lệ.
  // Ngược lại, bỏ qua bản NGANG khiến engine bỏ hẳn mối nối: phiếu dọc chưa
  // duyệt bị bỏ qua theo (server), phiếu dọc đã duyệt sẽ không được dùng.
  const mobile = job.variant === 'mobile';
  const twin = connTwin(job);
  const body = mobile
    ? [
      el('div', { class: 'modal-warning', text: 'Đây là clip nối DỌC 9:16: nếu bỏ qua, tại mối nối này điện thoại sẽ phát tạm clip nối NGANG 16:9 (hành vi engine) — khung hình sai tỷ lệ, lộ rõ hơn nhiều so với bỏ qua bản desktop.' }),
      el('div', {}, 'Chỉ dùng khi Flow từ chối tạo vĩnh viễn (content filter) hoặc mọi lần tạo đều tệ. Nếu đổi ý, chỉ cần kéo file mới vào thẻ — phiếu sẽ hoạt động lại.'),
    ]
    : [
      el('div', {}, 'Clip nối này sẽ bị bỏ hẳn: trang vẫn build được, engine sẽ crossfade thẳng giữa hai cảnh (chấp nhận được nhưng kém mượt hơn). Dùng khi Flow từ chối tạo vĩnh viễn (content filter) hoặc mọi lần tạo đều tệ. Nếu đổi ý, chỉ cần kéo file mới vào thẻ — phiếu sẽ hoạt động lại.'),
      twin ? el('div', { class: 'modal-warning', text: twin.status === 'approved'
        ? 'Mối nối này có clip DỌC 9:16 đã duyệt: engine bỏ hẳn mối nối khi bản ngang bị bỏ qua, nên clip dọc đó sẽ KHÔNG được dùng khi build — điện thoại cũng crossfade thẳng. Nó chỉ phát lại nếu bạn làm lại và duyệt bản ngang.'
        : 'Phiếu clip nối DỌC 9:16 của mối này sẽ được bỏ qua theo: engine bỏ hẳn mối nối khi bản ngang bị bỏ qua, nên đừng tốn lượt Flow tạo clip dọc cho mối này.' }) : null,
    ];
  showModal('Bỏ qua clip nối ' + (mobile ? 'dọc ' : '') + '"' + job.id + '"?', body, [
    el('button', { class: 'btn', onclick: closeModal }, 'Quay lại'),
    el('button', {
      class: 'btn btn-danger-outline', onclick: async () => {
        closeModal();
        try {
          await apiPost(slugPath('/jobs/' + encodeURIComponent(job.id) + '/skip'));
          toast(mobile
            ? 'Đã bỏ qua clip nối dọc — điện thoại sẽ dùng clip nối ngang tại mối nối này'
            : (twin && twin.status !== 'approved'
              ? 'Đã bỏ qua clip nối (cả phiếu dọc của mối này) — engine sẽ crossfade thẳng'
              : 'Đã bỏ qua clip nối — trang vẫn build, engine sẽ crossfade thẳng'), 'ok');
          await refreshManifest(true);
        } catch (err) { toast(err.message, 'err'); }
      },
    }, 'Bỏ qua clip nối'),
  ]);
}

function renderJobCard(job, index) {
  const card = el('div', { class: 'job-card' + (job.status === 'approved' ? ' approved' : '') + (job.status === 'skipped' ? ' skipped' : '') });
  card.append(el('div', { class: 'job-head' },
    el('span', { class: 'job-num', text: '#' + (index + 1) }),
    el('h3', { text: jobTitle(job, index) }),
    job.attempt > 1 ? el('span', { class: 'attempt-tag', text: 'lần thử #' + job.attempt }) : null,
    job.variant === 'mobile' ? el('span', { class: 'variant-pill mobile', text: 'Dọc 9:16' }) : null,
    el('span', { class: 'tool-badge ' + job.tool, text: job.tool === 'gemini' ? 'Gemini' : 'Flow' }),
    statusPill(job)));

  const howto = howtoBlock(job);
  if (howto) card.append(howto);

  card.append(el('div', { class: 'prompt-wrap' },
    el('pre', { class: 'prompt-box', text: job.prompt || '' }),
    copyButton(job.prompt || '')));

  const inputs = inputsRow(job);
  if (inputs) card.append(inputs);

  card.append(uploadZone(job));

  const checks = checksBlock(job);
  const preview = previewBlock(job);
  if (checks || preview) {
    card.append(el('div', { class: 'result-grid' }, checks, preview));
  }

  const actions = [];
  if (job.status === 'uploaded') {
    actions.push(el('button', { class: 'btn btn-ok', onclick: () => doApprove(job) }, 'Duyệt'));
    actions.push(el('button', { class: 'btn btn-danger-outline', onclick: () => doRejectModal(job) }, 'Tạo lại'));
  } else if (job.status === 'approved') {
    actions.push(el('span', { class: 'approved-note', text: '✓ Đã duyệt' }));
    actions.push(el('button', { class: 'btn btn-ghost btn-sm', onclick: () => doRejectModal(job) }, 'Tạo lại'));
  } else if (job.status === 'skipped') {
    actions.push(el('span', { class: 'skipped-note', text: job.variant === 'mobile'
      ? (connDesktopTwinSkipped(job)
        ? 'Đã bỏ qua — bản ngang của mối này cũng bị bỏ qua nên engine bỏ hẳn mối nối, mọi thiết bị crossfade thẳng. Muốn dùng lại clip dọc, phải làm lại bản ngang trước.'
        : 'Đã bỏ qua — tại mối nối này điện thoại sẽ phát tạm clip nối ngang 16:9. Kéo file mới vào thẻ nếu muốn làm lại.')
      : 'Đã bỏ qua — engine sẽ crossfade thẳng giữa hai cảnh. Kéo file mới vào thẻ nếu muốn làm lại.' }));
  }
  // Chỉ clip nối (conn) mới được bỏ qua vĩnh viễn — SPEC §5.5: trang vẫn build,
  // engine crossfade qua slot null. Dive/still không có đường tắt này.
  if (job.kind === 'conn' && job.status !== 'skipped' && job.status !== 'approved' && !state.uploading[job.id]) {
    actions.push(el('button', { class: 'btn btn-ghost btn-sm', onclick: () => doSkipModal(job) }, 'Bỏ qua clip nối này'));
  }
  if (actions.length) card.append(el('div', { class: 'job-actions' }, actions));
  return card;
}

/* --------------------------------------------------------- phase screens -- */

function phaseHeading(phase) {
  const titles = {
    probe: 'Probe — kiểm tra Flow trước khi làm thật',
    stills: 'Ảnh cảnh (Gemini — Nano Banana Pro)',
    dives: 'Clip dive (Flow — Frames to Video)',
    connectors: 'Clip nối các cảnh (Flow — Frames to Video)',
  };
  return el('div', { class: 'screen-head' },
    el('h1', { text: titles[phase] || phase }),
    PHASE_INTRO[phase] ? el('div', { class: 'sub', text: PHASE_INTRO[phase] }) : null);
}

function renderPhaseFooter(kind) {
  const jobs = jobsOfKind(kind);
  const approved = jobs.filter((j) => j.status === 'approved').length;
  // Clip nối có thể bị bỏ qua vĩnh viễn (skipped) — vẫn tính là "xong" để advance.
  const skipped = kind === 'conn' ? jobs.filter((j) => j.status === 'skipped').length : 0;
  const pending = jobs.filter((j) => j.status !== 'approved' && !(kind === 'conn' && j.status === 'skipped'));
  let ready = pending.length === 0;
  let hint = '';
  if (kind === 'probe') {
    ready = (state.manifest.probe || {}).status === 'passed';
    hint = ready ? 'Probe đạt — có thể tiếp tục.' : 'Cần xác nhận probe đạt (2 ô kiểm bên trên) hoặc bỏ qua có chủ đích.';
  } else if (!ready) {
    // Số thứ tự trong hint phải khớp số trên thẻ: khi bật mobile, thẻ được đánh
    // số theo từng nhóm biến thể (ngang/dọc) — hint thêm "(dọc)" cho job mobile.
    const hintTitle = (j) => {
      const group = jobs.filter((x) => (x.variant === 'mobile') === (j.variant === 'mobile'));
      return jobTitle(j, group.indexOf(j)) + (j.variant === 'mobile' ? ' (dọc)' : '');
    };
    hint = 'Còn chờ: ' + pending.slice(0, 4).map(hintTitle).join(' · ') + (pending.length > 4 ? ' …' : '');
  } else if (skipped > 0) {
    hint = 'Đã duyệt hoặc bỏ qua đủ — bấm Tiếp tục để sang bước sau.';
  } else {
    hint = 'Tất cả đã duyệt — bấm Tiếp tục để sang bước sau.';
  }
  const btn = el('button', {
    class: 'btn btn-primary', disabled: !ready, onclick: async () => {
      btn.disabled = true;
      try {
        await apiPost(slugPath('/advance'));
        toast('Đã chuyển bước', 'ok');
        state.probeChecks = { watermark: false, frame: false };
        await refreshManifest(true);
        schedulePoll();
      } catch (err) {
        toast(err.message, 'err');
        btn.disabled = !ready;
      }
    },
  }, 'Tiếp tục →');
  return el('div', { class: 'phase-footer' },
    el('span', { class: 'count' }, el('span', { class: 'count-ok', text: String(approved) }), ' / ' + jobs.length + ' đã duyệt' + (skipped > 0 ? ' · ' + skipped + ' bỏ qua' : '')),
    el('span', { class: 'hint', text: hint }),
    btn);
}

function variantGroupHead(kind, mobile) {
  const notes = {
    dive: {
      desktop: 'Clip bay vào cảnh khung ngang — dùng cho máy tính, làm như bình thường.',
      mobile: 'Khung dọc cho điện thoại — frame đầu là canvas dọc (nút "Tải canvas dọc" ở từng thẻ), nhớ chọn tỷ lệ 9:16 trong Flow.',
    },
    conn: {
      desktop: 'Clip nối khung ngang — frame đầu/cuối lấy từ các clip dive ngang.',
      mobile: 'Khung dọc cho điện thoại — frame đầu/cuối lấy từ chính các clip dive dọc đã duyệt (không dùng frame bản ngang), chọn tỷ lệ 9:16 trong Flow.',
    },
  };
  const note = (notes[kind] || {})[mobile ? 'mobile' : 'desktop'] || '';
  return el('div', { class: 'variant-group-head' },
    el('h2', { text: mobile ? 'Bản dọc 9:16' : 'Bản ngang 16:9' }),
    el('span', { class: 'variant-pill ' + (mobile ? 'mobile' : 'desktop'), text: mobile ? 'Điện thoại' : 'Máy tính' }),
    note ? el('span', { class: 'vg-note', text: note }) : null);
}

function renderJobPhase(phase) {
  const kind = { stills: 'still', dives: 'dive', connectors: 'conn' }[phase];
  const wrap = el('div', {});
  wrap.append(phaseHeading(phase));
  const jobs = jobsOfKind(kind);
  if (!jobs.length) {
    wrap.append(el('div', { class: 'empty-state', text: 'Chưa có phiếu việc nào cho bước này — thử tải lại trang.' }));
    return wrap;
  }
  // v1.1 (SPEC §13): bật mobile thì dives/connectors chứa cả hai biến thể —
  // nhóm desktop trước, mobile sau, đánh số lại trong từng nhóm. Không có job
  // mobile → render một mạch y hệt v1.
  const mobileJobs = jobs.filter((j) => j.variant === 'mobile');
  if (!mobileJobs.length) {
    jobs.forEach((job, i) => wrap.append(renderJobCard(job, i)));
  } else {
    const desktopJobs = jobs.filter((j) => j.variant !== 'mobile');
    wrap.append(variantGroupHead(kind, false));
    desktopJobs.forEach((job, i) => wrap.append(renderJobCard(job, i)));
    wrap.append(variantGroupHead(kind, true));
    mobileJobs.forEach((job, i) => wrap.append(renderJobCard(job, i)));
  }
  wrap.append(renderPhaseFooter(kind));
  return wrap;
}

/* --------------------------------------------------------------- probe ---- */

function renderProbeScreen() {
  const wrap = el('div', {});
  wrap.append(phaseHeading('probe'));
  wrap.append(el('div', { style: 'margin: -12px 0 18px;' },
    el('button', { class: 'btn btn-ghost btn-sm', onclick: () => { state.editSetup = true; state.wizard = null; render(); } },
      '← Sửa thiết lập / các cảnh')));

  const job = (state.manifest.jobs || []).find((j) => j.id === 'probe');
  if (job) wrap.append(renderJobCard(job, 0));

  const probe = state.manifest.probe || {};
  if (probe.status === 'passed') {
    wrap.append(el('div', { class: 'probe-passed', text: '✓ Probe đạt' + (probe.watermarkClear === null ? ' (đã bỏ qua kiểm tra — tự chịu rủi ro watermark)' : '') + (probe.psnr !== null && probe.psnr !== undefined ? ' — PSNR ' + probe.psnr + ' dB' : '') }));
  } else {
    const cbWatermark = el('input', { type: 'checkbox', onchange: (e) => { state.probeChecks.watermark = e.target.checked; syncConfirm(); } });
    cbWatermark.checked = state.probeChecks.watermark;
    const cbFrame = el('input', { type: 'checkbox', onchange: (e) => { state.probeChecks.frame = e.target.checked; syncConfirm(); } });
    cbFrame.checked = state.probeChecks.frame;
    const confirmBtn = el('button', {
      class: 'btn btn-ok', disabled: true, onclick: async () => {
        try {
          await apiPost(slugPath('/probe/confirm'), { watermarkClear: true, frameLock: true });
          toast('Probe đạt — sang bước ảnh cảnh', 'ok');
          await refreshManifest(true);
        } catch (err) { toast(err.message, 'err'); }
      },
    }, 'Xác nhận probe đạt');
    const syncConfirm = () => {
      confirmBtn.disabled = !(state.probeChecks.watermark && state.probeChecks.frame && job && (job.status === 'uploaded' || job.status === 'approved'));
    };
    syncConfirm();
    const skipBtn = el('button', {
      class: 'btn btn-danger-outline btn-sm', onclick: () => {
        showModal('Bỏ qua probe?', [
          el('div', { class: 'modal-warning', text: 'CẢNH BÁO: bỏ qua probe nghĩa là bạn CHƯA xác nhận tài khoản Flow của mình không đóng watermark hiển thị (người dùng tại Việt Nam có thể bị bắt buộc). Nếu watermark xuất hiện, TOÀN BỘ clip của dự án sẽ phải làm lại. Chỉ bỏ qua khi bạn đã chắc chắn từ dự án trước.' }),
        ], [
          el('button', { class: 'btn', onclick: closeModal }, 'Quay lại'),
          el('button', {
            class: 'btn btn-danger-outline', onclick: async () => {
              closeModal();
              try {
                await apiPost(slugPath('/probe/confirm'), { skip: true });
                toast('Đã bỏ qua probe — tự chịu rủi ro watermark', 'ok');
                await refreshManifest(true);
              } catch (err) { toast(err.message, 'err'); }
            },
          }, 'Tôi hiểu rủi ro — bỏ qua'),
        ]);
      },
    }, 'Bỏ qua probe');
    wrap.append(el('div', { class: 'probe-confirm-panel' },
      el('h3', { text: 'Xác nhận bằng mắt (bắt buộc)' }),
      el('div', { class: 'desc', text: 'Sau khi tải clip thử lên, mở xem clip và ảnh so sánh phía trên rồi xác nhận cả hai điều dưới đây. Nếu một trong hai sai — dừng lại: cân nhắc đường Gemini API thay vì Flow.' }),
      el('label', { class: 'check-line' }, cbWatermark, el('span', { text: 'Video KHÔNG có watermark chìm góc phải' })),
      el('label', { class: 'check-line' }, cbFrame, el('span', { text: 'Frame đầu khớp ảnh gốc' })),
      el('div', { class: 'probe-actions' }, confirmBtn),
      el('div', { class: 'probe-skip-zone' },
        el('span', { class: 'skip-note', text: 'Chỉ dành cho người đã probe đạt ở dự án trước trên cùng tài khoản.' }),
        skipBtn)));
  }
  wrap.append(renderPhaseFooter('probe'));
  return wrap;
}

/* --------------------------------------------------------------- build ---- */

function maybeResumeBuildPolling() {
  const m = state.manifest;
  if (!m) return;
  if ((m.phase === 'build' || m.phase === 'done') && Array.isArray(m.buildLog) && m.buildDone === false) {
    startBuildPolling();
  }
}

function startBuildPolling() {
  if (state.buildTimer) clearTimeout(state.buildTimer);
  const tick = async () => {
    state.buildTimer = null;
    // Cùng guard như schedulePoll: rời trang dự án giữa lúc build thì dừng hẳn —
    // không guard, tick sau await sẽ tự lên lịch lại mãi với slug=null (404/giây).
    if (state.route.view !== 'project' || !state.route.slug) return;
    try {
      const log = await api(slugPath('/buildlog'));
      state.buildlog = log;
      if (log.done) {
        await refreshManifest(true);
        return;
      }
      render();
    } catch (err) { /* offline banner lo rồi */ }
    if (state.route.view !== 'project' || !state.route.slug) return;
    state.buildTimer = setTimeout(tick, 1000);
  };
  tick();
}

function sitePath() {
  // Đường dẫn thư mục output: lấy từ dòng cuối buildLog nếu có, fallback tương đối.
  const lines = state.manifest.buildLog || [];
  for (let i = lines.length - 1; i >= 0; i--) {
    const m = /thư mục: (.+)$/.exec(lines[i]);
    if (m) return m[1];
  }
  return 'projects/' + state.route.slug + '/site/';
}

function renderBuildScreen(phase) {
  const wrap = el('div', {});
  const m = state.manifest;
  const lines = (state.buildlog && state.buildlog.lines) || m.buildLog || [];
  const building = Array.isArray(m.buildLog) && m.buildDone === false;

  wrap.append(el('div', { class: 'screen-head' },
    el('h1', { text: phase === 'done' ? 'Hoàn tất' : 'Build trang' }),
    el('div', { class: 'sub', text: phase === 'done'
      ? 'Trang đã được lắp xong. Xem thử bên dưới, hoặc copy thư mục site/ lên bất kỳ hosting tĩnh nào.'
      : 'Mọi asset đã được duyệt. Bấm build: hệ thống encode clip (libx264, GOP ngắn để scrub mượt), tạo poster, chép engine và sinh index.html.' })));

  const buildBtn = el('button', {
    class: 'btn btn-primary btn-big', disabled: building, onclick: async () => {
      buildBtn.disabled = true;
      try {
        await apiPost(slugPath('/build'));
        toast('Bắt đầu build…', 'ok');
        await refreshManifest(true);
        startBuildPolling();
      } catch (err) {
        toast(err.message, 'err');
        buildBtn.disabled = false;
      }
    },
  }, phase === 'done' ? 'Build lại' : 'Build site');

  if (phase !== 'done') {
    wrap.append(el('div', { class: 'build-hero' },
      el('h2', { text: building ? 'Đang build…' : 'Sẵn sàng build' }),
      el('p', { text: building ? 'Encode có thể mất một lúc — log chạy bên dưới.' : 'Toàn bộ diễn ra trên máy của bạn.' }),
      buildBtn));
  } else {
    const siteUrl = '/site/' + encodeURIComponent(state.route.slug) + '/index.html';
    const mobileOn = !!(m.config && m.config.mobile);
    wrap.append(el('div', { class: 'success-panel' },
      el('div', { class: 'big-check', text: '✓' }),
      el('h2', { text: 'Trang scroll-world đã sẵn sàng' }),
      el('p', { text: 'Mở xem thử, cuộn để bay xuyên thế giới của bạn.' }),
      mobileOn ? el('p', { class: 'mobile-note', text: 'Dự án có bản mobile 9:16 — trang tự nhận diện điện thoại và phát chuỗi dọc, không cần cấu hình gì thêm.' }) : null,
      el('div', {},
        el('a', { class: 'btn btn-primary', href: siteUrl, target: '_blank', rel: 'noopener' }, 'Mở trang trong tab mới'),
        ' ', buildBtn),
      el('div', { class: 'path-box' },
        el('span', { class: 'path-label', text: 'Thư mục output (copy lên hosting tĩnh bất kỳ):' }),
        sitePath())));
    wrap.append(el('div', { class: 'preview-frame-wrap' },
      el('iframe', { src: siteUrl, title: 'Xem thử trang' })));
  }

  if (lines.length) {
    wrap.append(el('div', { class: 'buildlog-title' },
      building ? el('span', { class: 'live-dot' }) : null,
      building ? 'Log build (đang chạy)' : 'Log build'));
    const box = el('div', { class: 'buildlog-box' }, lines.join('\n'));
    wrap.append(box);
    if (building) box.scrollTop = box.scrollHeight;
  }
  return wrap;
}

/* ---------------------------------------------------------------- start --- */

boot();
