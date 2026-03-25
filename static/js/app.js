// ================================================================
//  NEXUS - Building Area Extractor | Frontend Controller
// ================================================================

const sessionId = 'sess_' + Date.now().toString(36) + '_' + Math.random().toString(36).substr(2, 9);
document.getElementById('sessionId').value = sessionId;

console.log('[NEXUS] Session ID:', sessionId);

const socket = io({
    transports: ['websocket', 'polling'],
    reconnection: true,
    reconnectionAttempts: 50,
    reconnectionDelay: 1000,
    timeout: 120000,
    pingTimeout: 120000,
    pingInterval: 25000
});

// ── State ───────────────────────────────────────────────────────
let appState = {
    fileUploaded: false,
    processing: false,
    resultsReady: false,
    downloadFilename: null,
    totalCompanies: 0,
    processedCount: 0,
    successCount: 0,
    phoneMatchCount: 0,
    emailMatchCount: 0,
    failedCount: 0,
    startTime: null,
    currentMode: null,
};

// ── Initialization ──────────────────────────────────────────────
document.addEventListener('DOMContentLoaded', () => {
    initParticles();
    initClock();
    initUploadZone();
    initRangeSliders();
    console.log('[NEXUS] Application initialized');

    // Phone Enter key listener
    const phoneInput = document.getElementById('phoneSearchInput');
    if (phoneInput) {
        phoneInput.addEventListener('keydown', (e) => {
            if (e.key === 'Enter') {
                e.preventDefault();
                phoneSearch();
            }
        });
    }

    // Postal Enter key listener
    const postalInput = document.getElementById('postalSearchInput');
    if (postalInput) {
        postalInput.addEventListener('keydown', (e) => {
            if (e.key === 'Enter') {
                e.preventDefault(); 
                postalSearch();
            }
        });
    }

    // SIRET Indv Enter key listener
    const siretIndvInput = document.getElementById('siretIndvSearchInput');
    if (siretIndvInput) {
        siretIndvInput.addEventListener('keydown', (e) => {
            if (e.key === 'Enter') {
                e.preventDefault();
                siretIndvSearch();
            }
        });
    }

    // Postal Measure Toggle listener
    const measureToggle = document.getElementById('postalMeasureToggle');
    if (measureToggle) {
        measureToggle.addEventListener('change', (e) => {
            const lblInstant = document.getElementById('lblInstant');
            const lblMeasured = document.getElementById('lblMeasured');
            if (e.target.checked) {
                lblInstant.style.color = 'var(--text-dim)';
                lblMeasured.style.color = 'var(--accent-cyan)';
            } else {
                lblInstant.style.color = 'var(--accent-cyan)';
                lblMeasured.style.color = 'var(--text-dim)';
            }
            
            // Re-trigger search on current page if a search is active
            if (typeof currentPostalSearch !== 'undefined' && currentPostalSearch) {
                postalSearch(currentPostalPage);
            }
        });
    }

    const mapsToggle = document.getElementById('mapsModeToggle');
    if (mapsToggle) {
        mapsToggle.addEventListener('change', (e) => {
            const lblMono = document.getElementById('lblMapsMono');
            const lblAll = document.getElementById('lblMapsAll');
            if (e.target.checked) {
                lblMono.style.color = 'var(--text-dim)';
                lblAll.style.color = 'var(--accent-cyan)';
            } else {
                lblMono.style.color = 'var(--accent-cyan)';
                lblAll.style.color = 'var(--text-dim)';
            }
        });
    }

});

// ── Socket Events ───────────────────────────────────────────────
socket.on('connect', () => {
    console.log('[WS] Connected, transport:', socket.io.engine.transport.name);
    const dot = document.querySelector('.indicator-dot');
    const txt = document.querySelector('.indicator-text');
    dot.classList.add('connected');
    txt.textContent = 'ONLINE';
});

socket.on('disconnect', (reason) => {
    console.log('[WS] Disconnected:', reason);
    const dot = document.querySelector('.indicator-dot');
    const txt = document.querySelector('.indicator-text');
    dot.classList.remove('connected');
    txt.textContent = 'OFFLINE';
});

socket.on('connect_error', (err) => {
    console.error('[WS] Connection error:', err.message);
});

socket.on('connected', (data) => {
    console.log('[WS] Server acknowledged connection:', data);
});

socket.on('processing_log', (data) => {
    handleProcessingLog(data);
});

socket.on('processing_complete', (data) => {
    console.log('[WS] Processing complete:', data);
    handleProcessingComplete(data);
});

socket.on('processing_error', (data) => {
    console.error('[WS] Processing error:', data);
    const termId = getTerminalForMode(appState.currentMode);
    termLog('❌ ERROR: ' + data.error, 'error', termId);
    appState.processing = false;
    setProcessingState(false, appState.currentMode);
});

// ── Particles ───────────────────────────────────────────────────
function initParticles() {
    const container = document.getElementById('particles');
    for (let i = 0; i < 30; i++) {
        const p = document.createElement('div');
        p.className = 'particle';
        p.style.left = Math.random() * 100 + '%';
        p.style.animationDuration = (8 + Math.random() * 12) + 's';
        p.style.animationDelay = Math.random() * 10 + 's';
        p.style.width = (1 + Math.random() * 2) + 'px';
        p.style.height = p.style.width;
        container.appendChild(p);
    }
}

// ── Clock ───────────────────────────────────────────────────────
function initClock() {
    function update() {
        const now = new Date();
        const h = String(now.getHours()).padStart(2, '0');
        const m = String(now.getMinutes()).padStart(2, '0');
        const s = String(now.getSeconds()).padStart(2, '0');
        document.getElementById('hudClock').textContent = `${h}:${m}:${s}`;
    }
    update();
    setInterval(update, 1000);
}

// ── Range Sliders ───────────────────────────────────────────────
function initRangeSliders() {
    const delay = document.getElementById('cfgDelay');
    const delayVal = document.getElementById('cfgDelayVal');
    if (delay && delayVal) {
        delay.addEventListener('input', () => { delayVal.textContent = delay.value + 's'; });
    }

    const radius = document.getElementById('cfgRadius');
    const radiusVal = document.getElementById('cfgRadiusVal');
    if (radius && radiusVal) {
        radius.addEventListener('input', () => { radiusVal.textContent = radius.value + 'm'; });
    }
}

// ── Panel Navigation ────────────────────────────────────────────
function switchPanel(panelName) {
    document.querySelectorAll('.panel').forEach(p => p.classList.remove('active'));
    document.querySelectorAll('.nav-btn').forEach(b => b.classList.remove('active'));

    const panel = document.getElementById('panel-' + panelName);
    if (panel) panel.classList.add('active');

    const btn = document.querySelector(`.nav-btn[data-panel="${panelName}"]`);
    if (btn) btn.classList.add('active');
}

// ── Upload Zone ─────────────────────────────────────────────────
function initUploadZone() {
    const zone = document.getElementById('uploadZone');
    const input = document.getElementById('fileInput');

    if (!zone || !input) return;

    zone.addEventListener('dragover', (e) => {
        e.preventDefault();
        zone.classList.add('dragover');
    });

    zone.addEventListener('dragleave', () => {
        zone.classList.remove('dragover');
    });

    zone.addEventListener('drop', (e) => {
        e.preventDefault();
        zone.classList.remove('dragover');
        if (e.dataTransfer.files.length > 0) {
            uploadFile(e.dataTransfer.files[0]);
        }
    });

    zone.addEventListener('click', (e) => {
        if (e.target.closest('.btn-cyber')) return;
        input.click();
    });

    input.addEventListener('change', () => {
        if (input.files.length > 0) {
            uploadFile(input.files[0]);
        }
    });
}

function uploadFile(file) {
    const formData = new FormData();
    formData.append('file', file);
    formData.append('sid', sessionId);

    console.log('[UPLOAD] Uploading file:', file.name, 'sid:', sessionId);

    const zone = document.getElementById('uploadZone');
    zone.innerHTML = `
        <div class="upload-icon-container">
            <div class="upload-ring" style="animation: ringPulse 0.5s ease-in-out infinite;"></div>
            <span class="upload-icon" style="font-size: 24px;">⟳</span>
        </div>
        <h3>UPLOADING...</h3>
        <p>${file.name}</p>
    `;

    fetch('/upload', {
        method: 'POST',
        body: formData
    })
    .then(r => {
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        return r.json();
    })
    .then(data => {
        console.log('[UPLOAD] Response:', data);
        if (data.error) {
            showUploadError(data.error);
            return;
        }
        handleUploadSuccess(data);
    })
    .catch(err => {
        console.error('[UPLOAD] Error:', err);
        showUploadError(err.toString());
    });
}

function showUploadError(msg) {
    const zone = document.getElementById('uploadZone');
    zone.innerHTML = `
        <div class="upload-icon-container">
            <span class="upload-icon" style="color: var(--accent-red);">✕</span>
        </div>
        <h3 style="color: var(--accent-red);">UPLOAD FAILED</h3>
        <p>${msg}</p>
        <button class="btn-cyber" onclick="location.reload()" style="margin-top: 16px;">
            <span class="btn-text">RETRY</span>
        </button>
    `;
}

function handleUploadSuccess(data) {
    appState.fileUploaded = true;
    appState.totalCompanies = data.rows;

    document.getElementById('sysCompanies').textContent = data.rows;
    document.getElementById('navUploadStatus').textContent = '✓';

    document.getElementById('uploadZone').classList.add('hidden');
    const result = document.getElementById('uploadResult');
    result.classList.remove('hidden');

    document.getElementById('uploadedFileName').textContent = data.filename;
    document.getElementById('uploadedFileInfo').textContent =
        `${data.rows} rows × ${data.columns.length} columns`;

    const badges = document.getElementById('columnBadges');
    badges.innerHTML = '';
    const required = ['company_name', 'address'];

    data.columns.forEach(col => {
        const badge = document.createElement('span');
        badge.className = 'col-badge';
        if (required.includes(col)) {
            badge.classList.add(data.missing_columns.includes(col) ? 'missing' : 'found');
        } else {
            badge.classList.add('info');
        }
        badge.textContent = col;
        badges.appendChild(badge);
    });

    if (data.has_phone) {
        const badge = document.createElement('span');
        badge.className = 'col-badge found';
        badge.textContent = '✓ PHONE DETECTED';
        badges.appendChild(badge);
    }
    if (data.has_email) {
        const badge = document.createElement('span');
        badge.className = 'col-badge found';
        badge.textContent = '✓ EMAIL DETECTED';
        badges.appendChild(badge);
    }
    if (data.has_siret) {
        const badge = document.createElement('span');
        badge.className = 'col-badge found';
        badge.textContent = '✓ SIRET DETECTED';
        badges.appendChild(badge);
    }

    if (data.preview && data.preview.length > 0) {
        const head = document.getElementById('previewHead');
        const body = document.getElementById('previewBody');
        const cols = data.columns;

        head.innerHTML = '<tr>' + cols.map(c =>
            `<th>${escapeHtml(c)}</th>`
        ).join('') + '</tr>';

        body.innerHTML = data.preview.map(row =>
            '<tr>' + cols.map(c => {
                let val = row[c];
                if (val === undefined || val === null) val = '';
                return `<td>${escapeHtml(String(val).substring(0, 80))}</td>`;
            }).join('') + '</tr>'
        ).join('');
    }

    console.log('[UPLOAD] File loaded successfully');
}

function escapeHtml(text) {
    const div = document.createElement('div');
    div.textContent = text;
    return div.innerHTML;
}

// ── Mode helpers ────────────────────────────────────────────────
function getTerminalForMode(mode) {
    const map = {
        'address': 'terminalBody',
        'phone_only': 'phoneTerminalBody',
        'siret_lookup': 'siretTerminalBody',
        'siretindv': 'siretIndvTerminalBody',
        'name_search': 'nameTerminalBody',
        'email_intel': 'emailTerminalBody',
        'email_intel2': 'email2TerminalBody',
        'postal': 'postalTerminalBody',
        'phonegather': 'phonegatherTerminalBody', // NEW
        'specificlookup': 'specificlookupTerminalBody',
        'syndicfilter': 'syndicfilterTerminalBody'
    };
    return map[mode] || 'terminalBody';
}

function getProgressIdsForMode(mode) {
    const map = {
        'address': { fill: 'progressBarFill', glow: 'progressBarGlow', label: 'progressLabel', pct: 'progressPercent', container: 'progressContainer' },
        'phone_only': { fill: 'phoneProgressBarFill', glow: 'phoneProgressBarGlow', label: 'phoneProgressLabel', pct: 'phoneProgressPercent', container: 'phoneProgressContainer' },
        'siret_lookup': { fill: 'siretProgressBarFill', glow: 'siretProgressBarGlow', label: 'siretProgressLabel', pct: 'siretProgressPercent', container: 'siretProgressContainer' },
        'name_search': { fill: 'nameProgressBarFill', glow: 'nameProgressBarGlow', label: 'nameProgressLabel', pct: 'nameProgressPercent', container: 'nameProgressContainer' },
        'email_intel': { fill: 'emailProgressBarFill', glow: 'emailProgressBarGlow', label: 'emailProgressLabel', pct: 'emailProgressPercent', container: 'emailProgressContainer' },
        'email_intel2': { fill: 'email2ProgressBarFill', glow: 'email2ProgressBarGlow', label: 'email2ProgressLabel', pct: 'email2ProgressPercent', container: 'email2ProgressContainer' },
        'phonegather': { fill: 'phonegatherProgressBarFill', glow: 'phonegatherProgressBarGlow', label: 'phonegatherProgressLabel', pct: 'phonegatherProgressPercent', container: 'phonegatherProgressContainer' }, // NEW
        'specificlookup': { fill: 'specificlookupProgressBarFill', glow: '', label: 'specificlookupProgressLabel', pct: 'specificlookupProgressPercent', container: 'specificlookupProgressContainer' },
        'syndicfilter': { fill: 'syndicfilterProgressBarFill', glow: '', label: 'syndicfilterProgressLabel', pct: 'syndicfilterProgressPercent', container: 'syndicfilterProgressContainer' },
    };
    return map[mode] || null;
}

function getBtnForMode(mode) {
    const map = {
        'phone_only': { id: 'btnStartPhone', text: '► START PHONE SCAN' },
        'siret_lookup': { id: 'btnStartSiret', text: '► START SIRET LOOKUP' },
        'name_search': { id: 'btnStartName', text: '► START NAME SEARCH' },
        'email_intel': { id: 'btnStartEmail', text: '► START EMAIL ANALYSIS' },
        'email_intel2': { id: 'btnStartEmail2', text: '► START EMAIL COMPANY SEARCH' },
        'address': { id: 'btnStartProcess', text: '► INITIATE EXTRACTION' },
        'phonegather': { id: 'btnStartPhoneGather', text: '► INITIATE PHONE_NUM GATHERING' }, // NEW
        'specificlookup': { id: 'btnStartSpecificLookup', text: '► EXTRACT & FILTER LEADS' },
        'syndicfilter': { id: 'btnStartSyndicFilter', text: '► FILTER LEADS' },
    };
    return map[mode] || null;
}

function getPanelForMode(mode) {
    const map = {
        'address': 'process',
        'phone_only': 'phone',
        'siret_lookup': 'siret',
        'siretindv': 'siretindv',
        'name_search': 'namesearch',
        'email_intel': 'emailintel',
        'email_intel2': 'emailintel2',
        'postal': 'postal',
        'phonegather': 'phonegather', // NEW
        'specificlookup': 'specificlookup',
        'syndicfilter': 'syndicfilter'
    };
    return map[mode] || 'process';
}

function getNavStatusForMode(mode) {
    const map = {
        'address': 'navProcessStatus',
        'phone_only': 'navPhoneStatus', 'phone': 'navPhoneStatus',
        'siret_lookup': 'navSiretStatus', 'siret': 'navSiretStatus',
        'siretindv': 'navSiretIndvStatus',
        'name_search': 'navNameStatus', 'namesearch': 'navNameStatus',
        'email_intel': 'navEmailStatus', 'email': 'navEmailStatus',
        'email_intel2': 'navEmail2Status', 'email2': 'navEmail2Status',
        'postal': 'navPostalStatus',
        'phonegather': 'navPhoneGatherStatus', // NEW
        'specificlookup': 'navSpecificStatus'
    };
    return map[mode] || null;
}

// ── Processing ──────────────────────────────────────────────────
function startProcessing(mode) {
    if (!appState.fileUploaded) {
        alert('Please upload a file first.');
        switchPanel('upload');
        return;
    }

    if (appState.processing) {
        alert('Already processing. Please wait.');
        return;
    }

    if (!socket.connected) {
        alert('Not connected to server. Please wait for reconnection.');
        return;
    }

    const config = {
        geocoder: document.getElementById('cfgGeocoder').value,
        delay: document.getElementById('cfgDelay').value,
        radius: document.getElementById('cfgRadius').value,
        building_selection: document.getElementById('cfgSelection').value,
    };

    console.log('[PROCESS] Starting mode:', mode, 'config:', config, 'sid:', sessionId);

    appState.processing = true;
    appState.currentMode = mode;
    appState.processedCount = 0;
    appState.successCount = 0;
    appState.phoneMatchCount = 0;
    appState.emailMatchCount = 0;
    appState.failedCount = 0;
    appState.startTime = Date.now();

    resetModeMetrics();

    setProcessingState(true, mode);

    // Switch panel and show progress
    switchPanel(getPanelForMode(mode));
    const pids = getProgressIdsForMode(mode);
    if (pids) {
        const pc = document.getElementById(pids.container);
        if (pc) pc.classList.remove('hidden');
    }
    clearTerminal(getTerminalForMode(mode));

    socket.emit('start_processing', {
        sid: sessionId,
        config: config,
        mode: mode
    });

    console.log('[PROCESS] Emit sent to server');
}

function setProcessingState(isProcessing, mode) {
    appState.processing = isProcessing;

    const btnInfo = getBtnForMode(mode);
    if (btnInfo) {
        const btn = document.getElementById(btnInfo.id);
        if (btn) {
            btn.disabled = isProcessing;
            btn.querySelector('.btn-text').textContent =
                isProcessing ? '⟳ PROCESSING...' : btnInfo.text;
        }
    }

    if (mode === 'address') {
        const badge = document.getElementById('processStatusBadge');
        if (badge) {
            badge.textContent = isProcessing ? 'ACTIVE' : 'STANDBY';
            badge.style.color = isProcessing ? 'var(--accent-yellow)' : 'var(--accent-green)';
            badge.style.borderColor = isProcessing
                ? 'rgba(245, 158, 11, 0.3)' : 'rgba(16, 185, 129, 0.3)';
            badge.style.background = isProcessing
                ? 'rgba(245, 158, 11, 0.1)' : 'rgba(16, 185, 129, 0.1)';
        }
    }
}

// ── Per-mode metric tracking ────────────────────────────────────
let modeMetrics = {
    siret: { total: 0, found: 0, building: 0, nocoords: 0, failed: 0 },
    name: { total: 0, found: 0, building: 0, nocoords: 0, failed: 0 },
    email: { total: 0, success: 0, partial: 0, free: 0, failed: 0 },
    email2: { total: 0, found: 0, building: 0, partial: 0, failed: 0 },
    phonegather: { total: 0, found: 0, failed: 0 }, // NEW
    specificlookup: { total: 0, found: 0 },
    syndicfilter: { total: 0, found: 0, standard: 0 },
};

function resetModeMetrics() {
    modeMetrics = {
        siret: { total: 0, found: 0, building: 0, nocoords: 0, failed: 0 },
        name: { total: 0, found: 0, building: 0, nocoords: 0, failed: 0 },
        email: { total: 0, success: 0, partial: 0, free: 0, failed: 0 },
        email2: { total: 0, found: 0, building: 0, partial: 0, failed: 0 },
        phonegather: { total: 0, found: 0, failed: 0 }, // NEW
    };
    ['siretMetricTotal','siretMetricFound','siretMetricBuilding','siretMetricNoCoords','siretMetricFailed',
     'nameMetricTotal','nameMetricFound','nameMetricBuilding','nameMetricNoCoords','nameMetricFailed',
     'emailMetricTotal','emailMetricSuccess','emailMetricPartial','emailMetricFree','emailMetricFailed',
     'email2MetricTotal','email2MetricFound','email2MetricBuilding','email2MetricPartial','email2MetricFailed',
     'phonegatherMetricTotal','phonegatherMetricFound','phonegatherMetricFailed' // NEW
    ].forEach(id => {
        const el = document.getElementById(id);
        if (el) el.textContent = '0';
    });
    if(document.getElementById('specificlookupMetricTotal')) 
        document.getElementById('specificlookupMetricTotal').textContent = '0'; 
    if(document.getElementById('specificlookupMetricFound')) 
        document.getElementById('specificlookupMetricFound').textContent = '0';
    if(document.getElementById('syndicfilterMetricTotal')) 
        document.getElementById('syndicfilterMetricTotal').textContent = '0';
    if(document.getElementById('syndicfilterMetricFound')) 
        document.getElementById('syndicfilterMetricFound').textContent = '0';
    if(document.getElementById('syndicfilterMetricStandard')) 
        document.getElementById('syndicfilterMetricStandard').textContent = '0';
}

function updateSiretMetrics() {
    const m = modeMetrics.siret;
    const el = id => document.getElementById(id);
    if (el('siretMetricTotal')) el('siretMetricTotal').textContent = m.total;
    if (el('siretMetricFound')) el('siretMetricFound').textContent = m.found;
    if (el('siretMetricBuilding')) el('siretMetricBuilding').textContent = m.building;
    if (el('siretMetricNoCoords')) el('siretMetricNoCoords').textContent = m.nocoords;
    if (el('siretMetricFailed')) el('siretMetricFailed').textContent = m.failed;
}

function updateNameMetrics() {
    const m = modeMetrics.name;
    const el = id => document.getElementById(id);
    if (el('nameMetricTotal')) el('nameMetricTotal').textContent = m.total;
    if (el('nameMetricFound')) el('nameMetricFound').textContent = m.found;
    if (el('nameMetricBuilding')) el('nameMetricBuilding').textContent = m.building;
    if (el('nameMetricNoCoords')) el('nameMetricNoCoords').textContent = m.nocoords;
    if (el('nameMetricFailed')) el('nameMetricFailed').textContent = m.failed;
}

function updateEmailMetrics() {
    const m = modeMetrics.email;
    const el = id => document.getElementById(id);
    if (el('emailMetricTotal')) el('emailMetricTotal').textContent = m.total;
    if (el('emailMetricSuccess')) el('emailMetricSuccess').textContent = m.success;
    if (el('emailMetricPartial')) el('emailMetricPartial').textContent = m.partial;
    if (el('emailMetricFree')) el('emailMetricFree').textContent = m.free;
    if (el('emailMetricFailed')) el('emailMetricFailed').textContent = m.failed;
}

function updateEmail2Metrics() {
    const m = modeMetrics.email2;
    const el = id => document.getElementById(id);
    if (el('email2MetricTotal')) el('email2MetricTotal').textContent = m.total;
    if (el('email2MetricFound')) el('email2MetricFound').textContent = m.found;
    if (el('email2MetricBuilding')) el('email2MetricBuilding').textContent = m.building;
    if (el('email2MetricPartial')) el('email2MetricPartial').textContent = m.partial;
    if (el('email2MetricFailed')) el('email2MetricFailed').textContent = m.failed;
}

function updatePhoneGatherMetrics() {
    const m = modeMetrics.phonegather;
    const el = id => document.getElementById(id);
    if (el('phonegatherMetricTotal')) el('phonegatherMetricTotal').textContent = m.total;
    if (el('phonegatherMetricFound')) el('phonegatherMetricFound').textContent = m.found;
    if (el('phonegatherMetricFailed')) el('phonegatherMetricFailed').textContent = m.failed;
}

// ── Process Log Handler ─────────────────────────────────────────
function handleProcessingLog(data) {
    const progress = data.progress || 0;
    const type = data.type;
    const info = data.data;
    const mode = appState.currentMode;
    const termId = getTerminalForMode(mode);
    const pids = getProgressIdsForMode(mode);

    // Update progress
    if (pids) {
        const fillEl = document.getElementById(pids.fill);
        const glowEl = document.getElementById(pids.glow);
        const pctEl = document.getElementById(pids.pct);
        if (fillEl) fillEl.style.width = progress + '%';
        if (glowEl) glowEl.style.width = progress + '%';
        if (pctEl) pctEl.textContent = Math.round(progress) + '%';
    }

    switch (type) {
        case 'company_start':
            if (pids) {
                const le = document.getElementById(pids.label);
                if (le) le.textContent = `PROCESSING ${info.index}/${info.total}`;
            }
            termLog(`┌──────────────────────────────────────────`, 'separator', termId);
            termLog(`│ 🔍 COMPANY ${info.index}/${info.total}`, 'highlight', termId);
            termLog(`│ Name    : ${info.company}`, 'info', termId);
            if (info.address) termLog(`│ Address : ${info.address}`, 'system', termId);
            if (info.phone)   termLog(`│ Phone   : ${info.phone}`, 'system', termId);
            if (info.email)   termLog(`│ Email   : ${info.email}`, 'system', termId);
            termLog(`└──────────────────────────────────────────`, 'separator', termId);
            appState.processedCount = info.index;
            document.getElementById('sysProcessed').textContent = info.index;
            break;

        case 'scanning':
            termLog(`  🛰️ ${info.detail || 'Scanning...'}`, 'info', termId);
            break;

        case 'match_found':
            termLog(`  ✅ MATCH: ${info.method} (${info.confidence}%) → ${info.value}`, 'success', termId);
            if (info.method === 'phone') appState.phoneMatchCount++;
            if (info.method === 'email' || info.method === 'email_partial') appState.emailMatchCount++;
            document.getElementById('metricPhone').textContent = appState.phoneMatchCount;
            document.getElementById('metricEmail').textContent = appState.emailMatchCount;
            document.getElementById('sysMatched').textContent =
                appState.phoneMatchCount + appState.emailMatchCount;
            break;

        case 'company_result':
            if (info.status === 'success' || info.status === 'fallback') {
                appState.successCount++;
                termLog(`  📊 Area: ${info.area}m² | Type: ${info.building_type} | Method: ${info.method}`, 'success', termId);
            } else {
                appState.failedCount++;
                termLog(`  ⚠️ Status: ${info.status || 'unknown'}`, 'warning', termId);
            }
            updateLiveMetrics();
            updateETA();
            break;

        case 'item_start':
            if (mode === 'specificlookup') { 
                modeMetrics.specificlookup.total = info.index; 
                document.getElementById('specificlookupMetricTotal').textContent = info.index; }
            if (pids) {
                const le = document.getElementById(pids.label);
                if (le) le.textContent = `PROCESSING ${info.index}/${info.total}`;
            }
            termLog(`┌──────────────────────────────────────────`, 'separator', termId);
            termLog(`│ 🔍 ${info.label || 'ITEM'} ${info.index}/${info.total}`, 'highlight', termId);
            if (info.company) termLog(`│ Name    : ${info.company}`, 'info', termId);
            if (info.value)   termLog(`│ Value   : ${info.value}`, 'info', termId);
            if (info.siret)   termLog(`│ SIRET   : ${info.siret}`, 'system', termId);
            if (info.email)   termLog(`│ Email   : ${info.email}`, 'system', termId);
            termLog(`└──────────────────────────────────────────`, 'separator', termId);
            appState.processedCount = info.index;
            document.getElementById('sysProcessed').textContent = info.index;

            // Update total for the current mode
            if (mode === 'siret_lookup') { modeMetrics.siret.total = info.index; updateSiretMetrics(); }
            if (mode === 'name_search') { modeMetrics.name.total = info.index; updateNameMetrics(); }
            if (mode === 'email_intel') { modeMetrics.email.total = info.index; updateEmailMetrics(); }
            if (mode === 'email_intel2') { modeMetrics.email2.total = info.index; updateEmail2Metrics(); }
            if (mode === 'phonegather') { modeMetrics.phonegather.total = info.index; updatePhoneGatherMetrics(); }
            break;

        case 'item_result':
            if (mode === 'specificlookup') { modeMetrics.specificlookup.found += (info.count || 0); 
                document.getElementById('specificlookupMetricFound').textContent = modeMetrics.specificlookup.found; }
            if (info.status === 'found' || info.status === 'success') {
                appState.successCount++;
                termLog(`  ✅ ${info.detail || 'Found'}`, 'success', termId);

                // Mode-specific metric tracking
                if (mode === 'siret_lookup') {
                    modeMetrics.siret.found++;
                    if (info.detail && info.detail.includes('m²') && !info.detail.includes('No building')) {
                        modeMetrics.siret.building++;
                    }
                    updateSiretMetrics();
                }
                if (mode === 'name_search') {
                    modeMetrics.name.found++;
                    if (info.detail && info.detail.includes('m²') && !info.detail.includes('No building')) {
                        modeMetrics.name.building++;
                    }
                    updateNameMetrics();
                }
                if (mode === 'email_intel') {
                    if (info.status === 'success' || (info.detail && info.detail.includes('Area:'))) {
                        modeMetrics.email.success++;
                    }
                    updateEmailMetrics();
                }
                if (mode === 'email_intel2') {
                    modeMetrics.email2.found++;
                    if (info.detail && info.detail.includes('Area:')) {
                        modeMetrics.email2.building++;
                    }
                    updateEmail2Metrics();
                }
                if (mode === 'phonegather') {
                    modeMetrics.phonegather.found += info.count || 1;
                    updatePhoneGatherMetrics();
                }
            } else if (info.status === 'partial') {
                appState.successCount++;
                termLog(`  ⚡ ${info.detail || 'Partial'}`, 'warning', termId);

                if (mode === 'siret_lookup') {
                    modeMetrics.siret.found++;
                    modeMetrics.siret.nocoords++;
                    updateSiretMetrics();
                }
                if (mode === 'name_search') {
                    modeMetrics.name.found++;
                    modeMetrics.name.nocoords++;
                    updateNameMetrics();
                }
                if (mode === 'email_intel') {
                    modeMetrics.email.partial++;
                    updateEmailMetrics();
                }
                if (mode === 'email_intel2') {
                    modeMetrics.email2.found++;
                    modeMetrics.email2.partial++;
                    updateEmail2Metrics();
                }
            } else if (info.status === 'searching') {
                termLog(`  🔎 ${info.detail || 'Searching...'}`, 'info', termId);
            } else {
                appState.failedCount++;
                termLog(`  ⚠️ ${info.detail || 'Not found'}`, 'warning', termId);

                if (mode === 'siret_lookup') { modeMetrics.siret.failed++; updateSiretMetrics(); }
                if (mode === 'name_search') { modeMetrics.name.failed++; updateNameMetrics(); }
                if (mode === 'email_intel') {
                    if (info.detail && info.detail.includes('Free email')) {
                        modeMetrics.email.free++;
                    } else {
                        modeMetrics.email.failed++;
                    }
                    updateEmailMetrics();
                }
                if (mode === 'email_intel2') { modeMetrics.email2.failed++; updateEmail2Metrics(); }
                if (mode === 'phonegather') { modeMetrics.phonegather.failed++; updatePhoneGatherMetrics(); }
            }
            updateLiveMetrics();
            updateETA();
            break;

        case 'error':
            termLog(`  ❌ ${info.message}`, 'error', termId);
            appState.failedCount++;
            updateLiveMetrics();
            break;

        default:
            console.log('[LOG] Unknown type:', type, info);
    }
}


function updateLiveMetrics() {
    document.getElementById('metricTotal').textContent = appState.processedCount;
    document.getElementById('metricSuccess').textContent = appState.successCount;
    document.getElementById('metricFailed').textContent = appState.failedCount;
}

function updateETA() {
    if (!appState.startTime || appState.processedCount === 0) return;
    const elapsed = (Date.now() - appState.startTime) / 1000;
    const perItem = elapsed / appState.processedCount;
    const remaining = appState.totalCompanies - appState.processedCount;
    const eta = Math.round(remaining * perItem);

    const etaEl = document.getElementById('etaDisplay');
    const speedEl = document.getElementById('speedDisplay');

    if (etaEl) {
        if (eta > 60) {
            etaEl.textContent = Math.round(eta / 60) + 'min';
        } else {
            etaEl.textContent = eta + 's';
        }
    }
    if (speedEl) {
        speedEl.textContent = perItem.toFixed(1) + 's/item';
    }
}

// ================================================================
//  POSTAL SEARCH MODULE (Module 08)
// ================================================================

let currentPostalSearch = '';
let currentPostalPage = 1;
let totalPostalPages = 1;

function postalSearch(targetPage = 1) {
    const input = document.getElementById('postalSearchInput');
    const rawPostal = (input.value || '').trim();

    // If text box is empty but we click Next/Prev, use the cached search term
    const searchVal = rawPostal || currentPostalSearch;

    if (!searchVal || searchVal.length < 2) {
        termLog('⚠️ Please enter a valid postal code', 'warning', 'postalTerminalBody');
        input.focus();
        return;
    }

    const btn = document.getElementById('btnPostalSearch');
    if (btn.disabled) return;
    btn.disabled = true;
    btn.querySelector('.btn-text').textContent = '⟳ SCANNING...';

    // Cache the search and page
    currentPostalSearch = searchVal;
    currentPostalPage = targetPage;

    document.getElementById('postalSearching').classList.remove('hidden');
    document.getElementById('postalResultsArea').classList.add('hidden');
    document.getElementById('postalSearchStatus').textContent = `Scanning Postal Zone (Page ${targetPage})...`;

    termLog('', 'separator', 'postalTerminalBody');
    termLog(`  🔍 SCANNING POSTAL CODE: ${searchVal} [PAGE ${targetPage}]`, 'highlight', 'postalTerminalBody');

    const measureToggleEl = document.getElementById('postalMeasureToggle');
    const doMeasure = measureToggleEl ? measureToggleEl.checked : false;

    socket.emit('postal_realtime_search', {
        sid: sessionId,
        postal: searchVal,
        page: targetPage,
        measure: doMeasure
    });
}

function postalChangePage(delta) {
    let newPage = currentPostalPage + delta;
    if (newPage < 1) newPage = 1;
    if (newPage > totalPostalPages) newPage = totalPostalPages;
    
    if (newPage !== currentPostalPage) {
        postalSearch(newPage);
    }
}

socket.on('postal_search_progress', (data) => {
    const statusEl = document.getElementById('postalSearchStatus');
    if (statusEl) statusEl.textContent = data.message || 'Scanning...';
    if (data.log) termLog(`  🛰️ ${data.log}`, 'info', 'postalTerminalBody');
});

socket.on('postal_search_result', (data) => {
    document.getElementById('postalSearching').classList.add('hidden');
    
    const btn = document.getElementById('btnPostalSearch');
    btn.disabled = false;
    btn.querySelector('.btn-text').textContent = 'SEARCH ZONE';

    if (data.error) {
        termLog(`  ❌ Error: ${data.error}`, 'error', 'postalTerminalBody');
        return;
    }

    // Update pagination state
    currentPostalPage = data.page || 1;
    totalPostalPages = data.total_pages || 1;

    // Handle UI controls for pagination
    const pagContainer = document.getElementById('postalPagination');
    const prevBtn = document.getElementById('btnPostalPrev');
    const nextBtn = document.getElementById('btnPostalNext');
    const pageInfo = document.getElementById('postalPageInfo');

    if (totalPostalPages > 1) {
        if(pagContainer) pagContainer.classList.remove('hidden');
        if(pageInfo) pageInfo.textContent = `PAGE ${currentPostalPage} / ${totalPostalPages}`;
        if(prevBtn) prevBtn.disabled = currentPostalPage <= 1;
        if(nextBtn) nextBtn.disabled = currentPostalPage >= totalPostalPages;
    } else {
        if(pagContainer) pagContainer.classList.add('hidden');
    }

    const results = data.results || [];
    const area = document.getElementById('postalResultsArea');
    const grid = document.getElementById('postalResultsGrid');
    const badge = document.getElementById('postalResultBadge');
    const title = document.getElementById('postalResultTitle');

    area.classList.remove('hidden');
    title.textContent = `ENTITIES IN ${data.postal}`;

    if (results.length > 0) {
        badge.className = 'phone-result-badge success';
        badge.textContent = `${data.total_results || results.length} ENTITIES FOUND`;
        termLog(`  ✅ FOUND ${data.total_results || results.length} ENTITIES IN ${data.postal} (Showing Page ${currentPostalPage}/${totalPostalPages})`, 'success', 'postalTerminalBody');

        grid.innerHTML = results.map(co => `
            <div class="postal-company-card">
                <div class="postal-company-name" title="${escapeHtml(co.company_name)}">
                    ${escapeHtml(co.company_name)}
                </div>
                <div class="postal-company-detail"><strong>SIRET:</strong> ${escapeHtml(co.siret)}</div>
                <div class="postal-company-detail"><strong>ADDRESS:</strong> ${escapeHtml(co.address)}</div>
                <div class="postal-company-detail"><strong>CITY:</strong> ${escapeHtml(co.city)}</div>
                <div class="postal-company-detail"><strong>ACTIVITY:</strong> ${escapeHtml(co.activity)}</div>
                <div class="postal-company-detail"><strong>AREA:</strong> <span style="color: var(--accent-green); font-weight: 600;">${escapeHtml(co.area || 'N/A')}</span></div>
                <div class="postal-company-detail"><strong>EMAIL:</strong> <span style="color: var(--accent-blue);">${escapeHtml(co.email || 'N/A')}</span></div>
            </div>
        `).join('');
    } else {
        badge.className = 'phone-result-badge failed';
        badge.textContent = 'NO ENTITIES FOUND';
        if(pagContainer) pagContainer.classList.add('hidden');
        termLog(`  ⚠️ No entities found for ${data.postal}`, 'warning', 'postalTerminalBody');
        grid.innerHTML = `<div class="phone-result-item" style="grid-column: 1 / -1; text-align: center; padding: 30px;">
                            <span class="result-field-value" style="color: var(--text-secondary);">No entities detected in this zone.</span>
                          </div>`;
    }

    const input = document.getElementById('postalSearchInput');
    // Don't clear the input if we just changed pages, so they know what they are searching
    if (input.value !== currentPostalSearch) {
        input.value = currentPostalSearch; 
    }
});


// ================================================================
//  PHONE LOOKUP - REAL-TIME SEARCH (Module 04)
// ================================================================

let phoneStats = { searches: 0, found: 0, partial: 0, failed: 0 };

function phoneSearch() {
    const input = document.getElementById('phoneSearchInput');
    const addressQuery = (input.value || '').trim();
    
    // Read the toggle switch
    const modeToggle = document.getElementById('mapsModeToggle');
    const searchMode = (modeToggle && modeToggle.checked) ? 'all' : 'mono';

    if (!addressQuery) {
        termLog('⚠️ Please enter an address to search', 'warning', 'phoneTerminalBody');
        return;
    }

    const btn = document.getElementById('btnPhoneSearch');
    btn.disabled = true;
    btn.querySelector('.btn-text').textContent = '🛰️ SYNCING...';

    document.getElementById('phoneSearching').classList.remove('hidden');
    document.getElementById('phoneResultsGrid').innerHTML = ''; 
    document.getElementById('phoneResultsArea').classList.remove('hidden');

    termLog(`[BRIDGE] Querying Maps for: ${addressQuery} [Mode: ${searchMode.toUpperCase()}]`, 'highlight', 'phoneTerminalBody');

    // Send the mode to the backend
    socket.emit('phone_realtime_search', {
        phone: addressQuery,
        mode: searchMode
    });
}

// ── Google Maps Result Listener ──
socket.on('phone_search_result', (data) => {
    const grid = document.getElementById('phoneResultsGrid');

    if (data.error) {
        termLog(`❌ ${data.error}`, 'error', 'phoneTerminalBody');
        phoneStats.failed++;
        updatePhoneStats();
        return;
    }

    const res = data.result;
    const cardHtml = `
        <div class="phone-result-item highlight" style="margin-bottom: 15px; border-left: 4px solid var(--accent-cyan);">
            <div class="result-field-label">GOOGLE MAPS ENTITY</div>
            <div class="result-field-value large">${escapeHtml(res.company_name)}</div>
            ${res.address && res.address !== 'N/A' ? `<div class="postal-company-detail" style="margin-top: 8px;"><strong>ADDR:</strong> ${escapeHtml(res.address)}</div>` : ''}
            ${res.phone && res.phone !== 'N/A' ? `<div class="postal-company-detail"><strong>TEL:</strong> <span style="color:var(--accent-green); font-size: 13px;">${escapeHtml(res.phone)}</span></div>` : ''}
            ${res.website && res.website !== 'N/A' ? `<div class="postal-company-detail"><strong>WEB:</strong> <a href="${escapeHtml(res.website)}" target="_blank" style="color:var(--accent-blue)">${escapeHtml(res.website)}</a></div>` : ''}
            <div class="result-field-label" style="margin-top:10px; opacity:0.5;">${res.notes}</div>
        </div>
    `;

    grid.insertAdjacentHTML('beforeend', cardHtml);
    
    termLog(`✅ Captured: ${res.company_name}`, 'success', 'phoneTerminalBody');
    if (res.phone && res.phone !== 'N/A') termLog(`   Phone: ${res.phone}`, 'info', 'phoneTerminalBody');
    
    phoneStats.searches++;
    phoneStats.found++;
    updatePhoneStats();
});

// NEW: Turns off the loading states ONLY when the backend says it's totally done
socket.on('phone_search_complete', () => {
    document.getElementById('phoneSearching').classList.add('hidden');
    const btn = document.getElementById('btnPhoneSearch');
    btn.disabled = false;
    btn.querySelector('.btn-text').textContent = 'SYNC MAPS DATA';
    termLog(`🏁 Sync sequence complete.`, 'system', 'phoneTerminalBody');
});

// Listen for search progress updates
socket.on('phone_search_progress', (data) => {
    const statusEl = document.getElementById('phoneSearchStatus');
    if (statusEl) statusEl.textContent = data.message || 'Searching...';
    if (data.log) {
        termLog(`  🛰️ ${data.log}`, 'info', 'phoneTerminalBody');
    }
});

function showPhoneResultCards(phone, result) {
    const area = document.getElementById('phoneResultsArea');
    const grid = document.getElementById('phoneResultsGrid');
    const badge = document.getElementById('phoneResultBadge');
    const title = document.getElementById('phoneResultTitle');

    area.classList.remove('hidden');
    title.textContent = `RESULTS FOR ${phone}`;

    const status = result.status || 'not_found';
    badge.className = 'phone-result-badge ' + (status === 'found' ? 'success' : 'partial');
    badge.textContent = status === 'found' ? 'MATCH FOUND' : 'PARTIAL MATCH';

    // Build result cards
    const fields = [];

    // Primary fields (highlighted)
    if (result.company_name) {
        fields.push({ label: 'COMPANY NAME', value: result.company_name, cls: 'large', highlight: true });
    }
    if (result.building_area_m2) {
        fields.push({ label: 'SURFACE AREA', value: result.building_area_m2 + ' m²', cls: 'area', highlight: true });
    }
    if (result.siret) {
        fields.push({ label: 'SIRET', value: result.siret, highlight: true });
    }
    if (result.address) {
        fields.push({ label: 'ADDRESS', value: result.address, highlight: true });
    }
    // 👇 ADD THIS NEW BLOCK 👇
    if (result.phone && result.phone !== "N/A") {
        fields.push({ label: 'PHONE NUMBER', value: result.phone, highlight: true });
    }
    // 👆 ------------------ 👆

    // Secondary fields
    if (result.siren) fields.push({ label: 'SIREN', value: result.siren });
    if (result.postal_code) fields.push({ label: 'POSTAL CODE', value: result.postal_code });
    if (result.city) fields.push({ label: 'CITY', value: result.city });
    if (result.email) fields.push({ label: 'EMAIL', value: result.email });
    if (result.website) fields.push({ label: 'WEBSITE', value: `<a href="${escapeHtml(result.website)}" target="_blank">${escapeHtml(result.website)}</a>` });
    if (result.phone_found) fields.push({ label: 'PHONE (OSM)', value: result.phone_found });
    if (result.naf_label) fields.push({ label: 'ACTIVITY (NAF)', value: result.naf_label });
    if (result.activity_code) fields.push({ label: 'NAF CODE', value: result.activity_code });
    if (result.legal_form) fields.push({ label: 'LEGAL FORM', value: result.legal_form });
    if (result.employee_range) fields.push({ label: 'EMPLOYEES', value: result.employee_range });
    if (result.creation_date) fields.push({ label: 'CREATION DATE', value: result.creation_date });
    if (result.building_type) fields.push({ label: 'BUILDING TYPE', value: result.building_type });
    if (result.building_floors) fields.push({ label: 'FLOORS', value: result.building_floors });
    if (result.building_osm_id) fields.push({ label: 'OSM BUILDING ID', value: `<a href="https://www.openstreetmap.org/way/${result.building_osm_id}" target="_blank">${result.building_osm_id}</a>` });
    if (result.osm_name) fields.push({ label: 'OSM NAME', value: result.osm_name });
    if (result.osm_type) fields.push({ label: 'OSM TYPE', value: result.osm_type + '/' + (result.osm_id || '') });
    if (result.latitude && result.longitude) {
        fields.push({ label: 'COORDINATES', value: `${result.latitude}, ${result.longitude}` });
    }
    if (result.notes) fields.push({ label: 'NOTES', value: result.notes });

    grid.innerHTML = fields.map(f => `
        <div class="phone-result-item ${f.highlight ? 'highlight' : ''}">
            <span class="result-field-label">${f.label}</span>
            <span class="result-field-value ${f.cls || ''}">${f.cls ? f.value : escapeHtml(String(f.value))}</span>
        </div>
    `).join('');

    // For fields with HTML (website, osm links), re-render without escaping
    grid.querySelectorAll('.phone-result-item').forEach((item, i) => {
        const field = fields[i];
        if (field && (field.label === 'WEBSITE' || field.label === 'OSM BUILDING ID')) {
            item.querySelector('.result-field-value').innerHTML = field.value;
        }
    });
}

function showPhoneNoResult(phone, message) {
    const area = document.getElementById('phoneResultsArea');
    const grid = document.getElementById('phoneResultsGrid');
    const badge = document.getElementById('phoneResultBadge');
    const title = document.getElementById('phoneResultTitle');

    area.classList.remove('hidden');
    title.textContent = `RESULTS FOR ${phone}`;
    badge.className = 'phone-result-badge failed';
    badge.textContent = 'NOT FOUND';

    grid.innerHTML = `
        <div class="phone-result-item" style="grid-column: 1 / -1; text-align: center; padding: 30px;">
            <span class="result-field-label">NO RESULTS</span>
            <span class="result-field-value" style="color: var(--text-secondary);">${escapeHtml(message)}</span>
        </div>
    `;
}

function logPhoneResult(phone, result) {
    termLog(`  ✅ MATCH FOUND`, 'success', 'phoneTerminalBody');
    if (result.company_name) termLog(`     Company   : ${result.company_name}`, 'info', 'phoneTerminalBody');
    if (result.siret) termLog(`     SIRET     : ${result.siret}`, 'info', 'phoneTerminalBody');
    if (result.address) termLog(`     Address   : ${result.address}`, 'info', 'phoneTerminalBody');
    if (result.postal_code || result.city) termLog(`     Location  : ${result.postal_code || ''} ${result.city || ''}`, 'info', 'phoneTerminalBody');
    if (result.building_area_m2) termLog(`     Area      : ${result.building_area_m2} m²`, 'success', 'phoneTerminalBody');
    if (result.email) termLog(`     Email     : ${result.email}`, 'info', 'phoneTerminalBody');
    if (result.naf_label) termLog(`     Activity  : ${result.naf_label}`, 'system', 'phoneTerminalBody');
    if (result.building_type) termLog(`     Building  : ${result.building_type}`, 'system', 'phoneTerminalBody');
    termLog(`  ─────────────────────────────────────────`, 'separator', 'phoneTerminalBody');
}

function updatePhoneStats() {
    const el = id => document.getElementById(id);
    if(el('phoneMetricSearches')) el('phoneMetricSearches').textContent = phoneStats.searches;
    if(el('phoneMetricFound')) el('phoneMetricFound').textContent = phoneStats.found;
    if(el('phoneMetricPartial')) el('phoneMetricPartial').textContent = phoneStats.partial;
    if(el('phoneMetricFailed')) el('phoneMetricFailed').textContent = phoneStats.failed;
}

// ── Processing Complete ─────────────────────────────────────────
function handleProcessingComplete(data) {
    const mode = data.mode || appState.currentMode;
    setProcessingState(false, mode);
    appState.processing = false;

    // Progress to 100%
    const pids = getProgressIdsForMode(mode);
    if (pids) {
        const fe = document.getElementById(pids.fill);
        const ge = document.getElementById(pids.glow);
        const pe = document.getElementById(pids.pct);
        if (fe) fe.style.width = '100%';
        if (ge) ge.style.width = '100%';
        if (pe) pe.textContent = '100%';
    }

    const termId = getTerminalForMode(mode);

    if (data.success) {
        appState.resultsReady = true;
        appState.downloadFilename = data.filename;

        termLog('', 'separator', termId);
        termLog('═══════════════════════════════════════════', 'highlight', termId);
        termLog('  ✨ PROCESSING COMPLETE', 'success', termId);
        termLog(`  📁 File: ${data.filename}`, 'info', termId);
        termLog('═══════════════════════════════════════════', 'highlight', termId);

        const navId = getNavStatusForMode(mode);
        if (navId) document.getElementById(navId).textContent = '✓';
        document.getElementById('navResultsStatus').textContent = '✓';

        populateResults(data);

        setTimeout(() => switchPanel('results'), 2000);
    } else {
        termLog(`❌ Processing failed: ${data.error}`, 'error', termId);
    }
}

// ── Results Panel ───────────────────────────────────────────────
function populateResults(data) {
    document.getElementById('resultsPlaceholder').classList.add('hidden');
    document.getElementById('resultsContent').classList.remove('hidden');

    const badge = document.getElementById('resultsBadge');
    badge.textContent = 'DATA READY';
    badge.style.color = 'var(--accent-green)';
    badge.style.borderColor = 'rgba(16, 185, 129, 0.3)';
    badge.style.background = 'rgba(16, 185, 129, 0.1)';

    document.getElementById('downloadFilename').textContent = data.filename;

    // Summary stats
    const summaryEl = document.getElementById('resultsSummary');
    summaryEl.innerHTML = '';

    const stats = data.stats || {};
    const mode = data.mode || appState.currentMode;
    const statItems = [];

    if (mode === 'phone' || mode === 'phone_only') {
        statItems.push({ label: 'TOTAL PHONES', value: stats.total || 0 });
        statItems.push({ label: 'FOUND', value: stats.found || 0 });
        statItems.push({ label: 'NOT FOUND', value: (stats.total || 0) - (stats.found || 0) });
    } else if (mode === 'siret' || mode === 'siret_lookup' || mode === 'namesearch' || mode === 'name_search') {
        statItems.push({ label: 'TOTAL', value: stats.total || 0 });
        statItems.push({ label: 'FOUND', value: stats.found || 0 });
        statItems.push({ label: 'WITH BUILDING', value: stats.with_building || 0 });
        statItems.push({ label: 'NOT FOUND', value: stats.not_found || 0 });
    } else if (mode === 'email' || mode === 'email_intel') {
        statItems.push({ label: 'TOTAL', value: stats.total || 0 });
        statItems.push({ label: 'WITH BUILDING', value: stats.with_building || 0 });
        statItems.push({ label: 'SUCCESS', value: stats.success || 0 });
        statItems.push({ label: 'PARTIAL', value: stats.partial || 0 });
        statItems.push({ label: 'INVALID', value: stats.invalid || 0 });
    } else if (mode === 'email2' || mode === 'email_intel2') {
        statItems.push({ label: 'TOTAL', value: stats.total || 0 });
        statItems.push({ label: 'COMPANY FOUND', value: stats.found || 0 });
        statItems.push({ label: 'WITH BUILDING', value: stats.with_building || 0 });
        statItems.push({ label: 'NO BUILDING', value: stats.partial || 0 });
        statItems.push({ label: 'NOT FOUND', value: stats.not_found || 0 });
    } else if (mode === 'phonegather') {
        statItems.push({ label: 'INPUT ADDRESSES', value: stats.total || 0 });
        statItems.push({ label: 'EXTRACTED CARDS', value: stats.found || 0 });
    } else if (mode === 'specificlookup') {
        statItems.push({ label: 'RAW ENTITIES', value: stats.total || 0 });
        statItems.push({ label: 'ACTIVE & FILTERED', value: stats.found || 0 });
        statItems.push({ label: 'HIGH PRIORITY', value: stats.priority || 0 });
    } else if (mode === 'syndicfilter') {
        statItems.push({ label: 'TOTAL ROWS', value: stats.total || 0 });
        statItems.push({ label: 'HIGH PRIORITY', value: stats.found || 0 });
        statItems.push({ label: 'STANDARD (IGNORED)', value: stats.standard || 0 });
        
        // Update the live dashboard metrics one last time
        document.getElementById('syndicfilterMetricTotal').textContent = stats.total || 0;
        document.getElementById('syndicfilterMetricFound').textContent = stats.found || 0;
        document.getElementById('syndicfilterMetricStandard').textContent = stats.standard || 0; 
    } else {
        statItems.push({ label: 'TOTAL', value: stats.total || 0 });
        statItems.push({ label: 'SUCCESS', value: stats.success || 0 });
        statItems.push({ label: 'FAILED', value: stats.failed || 0 });
        if (stats.avg_area) {
            statItems.push({ label: 'AVG AREA (m²)', value: stats.avg_area });
        }
    }

    statItems.forEach(item => {
        const div = document.createElement('div');
        div.className = 'summary-stat';
        div.innerHTML = `
            <div class="summary-stat-value">${item.value}</div>
            <div class="summary-stat-label">${item.label}</div>
        `;
        summaryEl.appendChild(div);
    });

    // Results table
    if (data.preview && data.preview.length > 0) {
        const head = document.getElementById('resultsHead');
        const body = document.getElementById('resultsBody');

        const allCols = Object.keys(data.preview[0]);
        const skipCols = new Set(['osm_tags', 'geometry', 'center', 'tags', 'polygon']);
        const displayCols = allCols.filter(c => !skipCols.has(c));

        head.innerHTML = '<tr>' + displayCols.map(c =>
            `<th>${escapeHtml(c)}</th>`
        ).join('') + '</tr>';

        body.innerHTML = data.preview.map(row => {
            return '<tr>' + displayCols.map(c => {
                let val = row[c];
                if (val === null || val === undefined || val === 'None') val = '';
                val = String(val);
                if (val.length > 60) val = val.substring(0, 57) + '...';
                return `<td>${escapeHtml(val)}</td>`;
            }).join('') + '</tr>';
        }).join('');
    }
}

function downloadResults() {
    if (appState.downloadFilename) {
        window.open('/download/' + appState.downloadFilename, '_blank');
    } else {
        alert('No results file available yet.');
    }
}

// ── Terminal Helpers ────────────────────────────────────────────
function termLog(text, cls, terminalId) {
    cls = cls || 'system';
    terminalId = terminalId || 'terminalBody';

    const term = document.getElementById(terminalId);
    if (!term) {
        console.warn('[termLog] Terminal not found:', terminalId);
        return;
    }

    const line = document.createElement('div');
    line.className = `terminal-line ${cls}`;
    line.textContent = text;
    term.appendChild(line);

    term.scrollTop = term.scrollHeight;

    while (term.children.length > 800) {
        term.removeChild(term.firstChild);
    }
}

function clearTerminal(terminalId) {
    terminalId = terminalId || 'terminalBody';
    const term = document.getElementById(terminalId);
    if (term) {
        term.innerHTML = '<div class="terminal-line system">[SYSTEM] Initializing extraction pipeline...</div>';
    }
}

// ================================================================
//  SIRET INDIVIDUAL SEARCH (Module 05b)
// ================================================================

function siretIndvSearch() {
    const input = document.getElementById('siretIndvSearchInput');
    const rawSiret = (input.value || '').trim();

    if (!rawSiret || rawSiret.replace(/\D/g, '').length < 9) {
        termLog('⚠️ Please enter a valid SIRET or SIREN (at least 9 digits)', 'warning', 'siretIndvTerminalBody');
        input.focus();
        return;
    }

    const btn = document.getElementById('btnSiretIndvSearch');
    if (btn.disabled) return;
    btn.disabled = true;
    btn.querySelector('.btn-text').textContent = '⟳ SEARCHING...';

    document.getElementById('siretIndvSearching').classList.remove('hidden');
    document.getElementById('siretIndvResultsArea').classList.add('hidden');
    document.getElementById('siretIndvSearchStatus').textContent = 'Querying Company Registry...';

    termLog('', 'separator', 'siretIndvTerminalBody');
    termLog(`  🔍 SEARCHING SIRET: ${rawSiret}`, 'highlight', 'siretIndvTerminalBody');

    socket.emit('siret_indv_realtime_search', {
        sid: sessionId,
        siret: rawSiret
    });
}

socket.on('siret_indv_search_progress', (data) => {
    const statusEl = document.getElementById('siretIndvSearchStatus');
    if (statusEl) statusEl.textContent = data.message || 'Searching...';
    if (data.log) termLog(`  🛰️ ${data.log}`, 'info', 'siretIndvTerminalBody');
});

socket.on('siret_indv_search_result', (data) => {
    document.getElementById('siretIndvSearching').classList.add('hidden');
    
    const btn = document.getElementById('btnSiretIndvSearch');
    btn.disabled = false;
    btn.querySelector('.btn-text').textContent = 'SEARCH SIRET';

    if (data.error) {
        termLog(`  ❌ Error: ${data.error}`, 'error', 'siretIndvTerminalBody');
        return;
    }

    const res = data.result || {};
    const area = document.getElementById('siretIndvResultsArea');
    const grid = document.getElementById('siretIndvResultsGrid');
    const badge = document.getElementById('siretIndvResultBadge');

    area.classList.remove('hidden');

    if (res.status === 'found') {
        badge.className = 'phone-result-badge success';
        badge.textContent = 'ENTITY FOUND';
        termLog(`  ✅ FOUND: ${res.legal_name}`, 'success', 'siretIndvTerminalBody');

        const fields = [];
        if (res.legal_name) fields.push({ label: 'COMPANY NAME', value: res.legal_name, cls: 'large', highlight: true });
        if (res.building_area_m2) fields.push({ label: 'SURFACE AREA', value: res.building_area_m2 + ' m²', cls: 'area', highlight: true });
        if (res.siret) fields.push({ label: 'SIRET', value: res.siret, highlight: true });
        if (res.siren) fields.push({ label: 'SIREN', value: res.siren });
        if (res.street) fields.push({ label: 'ADDRESS', value: res.street, highlight: true });
        if (res.postal_code || res.city) fields.push({ label: 'LOCATION', value: `${res.postal_code || ''} ${res.city || ''}` });
        if (res.naf_label) fields.push({ label: 'ACTIVITY (NAF)', value: res.naf_label });
        if (res.activity_main) fields.push({ label: 'NAF CODE', value: res.activity_main });
        if (res.legal_form) fields.push({ label: 'LEGAL FORM', value: res.legal_form });
        if (res.employee_range) fields.push({ label: 'EMPLOYEES', value: res.employee_range });
        if (res.creation_date) fields.push({ label: 'CREATION DATE', value: res.creation_date });
        if (res.is_hq !== undefined) fields.push({ label: 'HEADQUARTERS?', value: res.is_hq ? 'YES' : 'NO' });
        if (res.building_type) fields.push({ label: 'BUILDING TYPE', value: res.building_type });
        if (res.building_floors) fields.push({ label: 'FLOORS', value: res.building_floors });
        if (res.latitude && res.longitude) fields.push({ label: 'COORDINATES', value: `${res.latitude}, ${res.longitude}` });

        grid.innerHTML = fields.map(f => `
            <div class="phone-result-item ${f.highlight ? 'highlight' : ''}">
                <span class="result-field-label">${f.label}</span>
                <span class="result-field-value ${f.cls || ''}">${escapeHtml(String(f.value))}</span>
            </div>
        `).join('');
    } else {
        badge.className = 'phone-result-badge failed';
        badge.textContent = 'NOT FOUND';
        termLog(`  ⚠️ Entity not found`, 'warning', 'siretIndvTerminalBody');
        grid.innerHTML = `
            <div class="phone-result-item" style="grid-column: 1 / -1; text-align: center; padding: 30px;">
                <span class="result-field-label">NO RESULTS</span>
                <span class="result-field-value" style="color: var(--text-secondary);">The SIRET/SIREN provided yielded no results.</span>
            </div>
        `;
    }

    const input = document.getElementById('siretIndvSearchInput');
    input.value = '';
    input.focus();
});

// ── PHONE GATHER ENHANCEMENT (Phase 2) ──

function enhancePhoneGather() {
    const btn = document.getElementById('btnEnhancePhoneGather');
    const sid = document.getElementById('sessionId').value;
    
    btn.disabled = true;
    btn.querySelector('.btn-text').textContent = '⚡ ENHANCING...';
    
    document.getElementById('phonegatherEnhanceProgressContainer').classList.remove('hidden');
    document.getElementById('phonegatherEnhanceTerminalBody').innerHTML = '';
    
    socket.emit('phonegather_enhance', { sid: sid });
}

socket.on('enhance_progress', data => {
    const pct = Math.round(data.pct);
    document.getElementById('phonegatherEnhanceProgressPercent').textContent = pct + '%';
    document.getElementById('phonegatherEnhanceProgressBarFill').style.width = pct + '%';
});

socket.on('enhance_log', data => {
    const term = document.getElementById('phonegatherEnhanceTerminalBody');
    term.insertAdjacentHTML('beforeend', data.html);
    term.scrollTop = term.scrollHeight;
});

socket.on('enhance_complete', data => {
    const btn = document.getElementById('btnEnhancePhoneGather');
    btn.disabled = false;
    btn.querySelector('.btn-text').textContent = '⚡ ENHANCE SEARCH (SIRET & AREA)';
    
    if(data.success) {
        // Automatically link the new enhanced file to the download button
        appState.downloadFilename = data.filename;
        const dBtn = document.getElementById('downloadFilename');
        if(dBtn) dBtn.textContent = data.filename;
        
        termLog(`🏁 Enhancement complete. File ready for download.`, 'success', 'phonegatherEnhanceTerminalBody');
    } else {
        termLog(`❌ Error: ${data.error}`, 'error', 'phonegatherEnhanceTerminalBody');
    }
});

function startSpecificLookup() {
    const depts = document.getElementById('deptInput').value;
    if (!depts.trim()) {
        alert("Please enter at least one department code.");
        return;
    }
    
    appState.currentMode = 'specificlookup';
    resetModeMetrics();
    
    document.getElementById('specificlookupProgressContainer').classList.remove('hidden');
    document.getElementById('specificlookupTerminalBody').innerHTML = '';
    
    const btn = document.getElementById('btnStartSpecificLookup');
    btn.disabled = true;
    btn.querySelector('.btn-text').textContent = '► EXTRACTING...';
    
    socket.emit('start_specific_lookup', { 
        sid: document.getElementById('sessionId').value, 
        departments: depts 
    });
}

// ==========================================
// 01c SYNDIC FILTER LOGIC
// ==========================================

const syndicUploadZone = document.getElementById('syndicUploadZone');
const syndicFileInput = document.getElementById('syndicFileInput');

if (syndicUploadZone && syndicFileInput) {
    syndicUploadZone.addEventListener('click', () => syndicFileInput.click());
    syndicUploadZone.addEventListener('dragover', (e) => { 
        e.preventDefault(); 
        syndicUploadZone.classList.add('dragover'); 
    });
    syndicUploadZone.addEventListener('dragleave', () => syndicUploadZone.classList.remove('dragover'));
    syndicUploadZone.addEventListener('drop', (e) => {
        e.preventDefault();
        syndicUploadZone.classList.remove('dragover');
        if (e.dataTransfer.files.length) {
            syndicFileInput.files = e.dataTransfer.files;
            uploadSyndicFile();
        }
    });
    syndicFileInput.addEventListener('change', uploadSyndicFile);
}

function uploadSyndicFile() {
    const file = syndicFileInput.files[0];
    if (!file) return;
    
    document.getElementById('syndicUploadStatus').textContent = 'Uploading ' + file.name + '...';
    
    const formData = new FormData();
    formData.append('file', file);
    formData.append('sid', document.getElementById('sessionId').value);
    
    fetch('/upload', { method: 'POST', body: formData })
    .then(res => res.json())
    .then(data => {
        if(data.success) {
            document.getElementById('syndicUploadStatus').textContent = `Uploaded: ${file.name} (${data.rows} rows)`;
            // FIXED: Changed to termLog and added the correct terminal ID
            termLog(`[UPLOAD] Successfully loaded ${data.rows} rows. Ready to filter.`, 'success', 'syndicfilterTerminalBody');
        } else {
            document.getElementById('syndicUploadStatus').textContent = 'Error: ' + data.error;
            // FIXED: Changed to termLog
            termLog(`[ERROR] ${data.error}`, 'error', 'syndicfilterTerminalBody');
        }
    })
    .catch(err => {
        document.getElementById('syndicUploadStatus').textContent = 'Upload failed.';
        // FIXED: Changed to termLog
        termLog(`[ERROR] Upload failed.`, 'error', 'syndicfilterTerminalBody');
    });
}

function startSyndicFilter() {
    // 1. Check if a file was uploaded by looking at the status text
    const statusText = document.getElementById('syndicUploadStatus').textContent;
    if (!statusText.includes("Uploaded:")) {
        alert("Please upload an Excel or CSV file first!");
        return;
    }

    // 2. Setup the UI for processing
    appState.currentMode = 'syndicfilter';
    resetModeMetrics();
    
    document.getElementById('syndicfilterProgressContainer').classList.remove('hidden');
    document.getElementById('syndicfilterTerminalBody').innerHTML = '';
    
    const btn = document.getElementById('btnStartSyndicFilter');
    btn.disabled = true;
    btn.querySelector('.btn-text').textContent = '► FILTERING...';
    
    // 3. Tell the Python backend to start
    socket.emit('start_syndic_filter', { 
        sid: document.getElementById('sessionId').value 
    });
}

// ==========================================
// SYSTEM CACHE PURGE
// ==========================================
function purgeSystemCache() {
    if(!confirm("⚠️ Attention : Voulez-vous vraiment purger le cache ? Cela effacera la mémoire de l'application et les fichiers temporaires de votre session actuelle.")) {
        return;
    }

    fetch('/purge', {
        method: 'POST',
        headers: {
            'Content-Type': 'application/json'
        },
        body: JSON.stringify({ sid: window.sessionId })
    })
    .then(response => response.json())
    .then(data => {
        if(data.success) {
            alert("✅ " + data.message);
            // Force a hard reload of the page to completely reset the WebSocket and JavaScript RAM
            window.location.reload(true); 
        } else {
            alert("❌ Erreur lors de la purge : " + data.error);
        }
    })
    .catch(error => {
        console.error("Purge Error:", error);
        alert("❌ Erreur de connexion avec le serveur.");
    });
}


function switchMode(mode) {
    if (appState.processing) {
        alert("⚠️ Veuillez patienter, une opération est en cours.");
        return;
    }

    appState.currentMode = mode;

    // List all your possible modes here
    const modes = ['extract', 'syndicfilter', 'distance'];

    modes.forEach(m => {
        const btn = document.getElementById('btn-' + m);
        const view = document.getElementById('view-' + m);

        if (btn) {
            (m === mode) ? btn.classList.add('active') : btn.classList.remove('active');
        }
        
        if (view) {
            (m === mode) ? view.classList.remove('hidden') : view.classList.add('hidden');
        }
    });
}


function startDistanceMeasure() {
    const rawText = document.getElementById('siretList').value;
    // Clean up the input: split by lines, trim whitespace, remove empty lines
    const sirets = rawText.split('\n').map(s => s.trim()).filter(s => s.length > 0);

    if (sirets.length < 2) {
        alert("⚠️ Veuillez entrer au moins 2 numéros SIRET pour calculer une distance.");
        return;
    }

    const btn = document.getElementById('btnStartDistance');
    btn.disabled = true;
    btn.querySelector('.btn-text').textContent = '► CALCUL EN COURS...';
    document.getElementById('distanceResultsContainer').classList.add('hidden');
    document.getElementById('distanceBody').innerHTML = '';

    // Emit to backend
    socket.emit('calculate_siret_distances', { 
        sid: document.getElementById('sessionId').value,
        sirets: sirets
    });
}

// Listen for the results from the backend
socket.on('distance_measure_complete', (data) => {
    const btn = document.getElementById('btnStartDistance');
    btn.disabled = false;
    btn.querySelector('.btn-text').textContent = '► CALCULER LES DISTANCES';

    if (data.success) {
        document.getElementById('distanceResultsContainer').classList.remove('hidden');
        const tbody = document.getElementById('distanceBody');
        
        data.results.forEach(pair => {
            const tr = document.createElement('tr');
            tr.innerHTML = `
                <td>${pair.siret_a}</td>
                <td>${pair.siret_b}</td>
                <td style="color: #10B981; font-weight: bold;">${pair.distance_km}</td>
            `;
            tbody.appendChild(tr);
        });
    } else {
        alert("❌ Erreur lors du calcul : " + data.error);
    }
});