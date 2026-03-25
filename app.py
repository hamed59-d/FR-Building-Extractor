# app.py - NEXUS Building Area Extractor
# Uses threading mode (no eventlet needed - works perfectly on Windows)

import os
import io
import sys
import time
import json
import re
import threading
import uuid
import webbrowser
from datetime import datetime

import pandas as pd
from flask import (Flask, render_template, request, jsonify,
                   send_file, session, redirect, url_for)
from flask_socketio import SocketIO, emit
from openpyxl.styles import PatternFill, Font, Alignment, Border, Side
from openpyxl.utils import get_column_letter
from werkzeug.utils import secure_filename

# Make sure to import the new function at the top
from extractor_engine import calculate_pairwise_distances


# ── Path resolution for PyInstaller bundled exe ──────────────────
def get_base_path():
    """Get the base path whether running as script or frozen exe."""
    if getattr(sys, 'frozen', False):
        # Running as compiled exe
        return sys._MEIPASS
    return os.path.dirname(os.path.abspath(__file__))


def get_runtime_path():
    """Get the runtime path (where the exe actually lives) for writable files."""
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))

BASE_PATH = get_base_path()
RUNTIME_PATH = get_runtime_path()

# Add base path to sys.path so extractor_engine can be imported
if BASE_PATH not in sys.path:
    sys.path.insert(0, BASE_PATH)

from extractor_engine import (
    BuildingAreaExtractor, get_osm_tags, score_building_by_contact,
    query_osm_by_phone, compute_area_from_geometry,
    safe_get_column, clean_phone, clean_email, clean_siret,
    find_osm_poi_by_phone_near, find_building_for_poi,
    find_building_containing_point, phones_match,
    fetch_building_at_coords
)

import requests as requests_lib
import subprocess
import urllib.parse


app = Flask(
    __name__,
    template_folder=os.path.join(BASE_PATH, 'templates'),
    static_folder=os.path.join(BASE_PATH, 'static')
)
app.secret_key = 'scifi-building-extractor-2025'
#app.secret_key = 'nexus_secure_key_2026' # Requis pour les sessions Flask

# Base de données d'utilisateurs codée en dur (À remplacer par une vraie DB plus tard si besoin)
VALID_USERS = {
    "admin": "admin123",
    "equipe1": "nexus2026",
    "equipe2": "nexus2026"
}

socketio = SocketIO(
    app,
    cors_allowed_origins="*",
    async_mode='threading',
    ping_timeout=120,
    ping_interval=25,
    logger=False,
    engineio_logger=False
)

UPLOAD_FOLDER = os.path.join(RUNTIME_PATH, 'uploads')
os.makedirs(UPLOAD_FOLDER, exist_ok=True)

# ── Global session store (sid → data) ────────────────────────────
sessions = {}
sessions_lock = threading.Lock()


def get_or_create_session(sid):
    with sessions_lock:
        if sid not in sessions:
            sessions[sid] = {
                'df': None,
                'results_df': None,
                'output_file': None,
                'processing': False,
                'abort': False
            }
        return sessions[sid]


def style_excel_file(filename):
    from openpyxl import load_workbook
    intense_colors = [
        'FF6B6B', '4ECDC4', '45B7D1', '96CEB4', 'FFEAA7', 'DDA0DD',
        'FFB347', 'FF8C94', 'A8E6CF', 'FFD3B6', 'D4A5A5', '9B59B6',
        '3498DB', 'E74C3C', '2ECC71', 'F1C40F',
    ]
    try:
        wb = load_workbook(filename)
        if 'Building_Areas' in wb.sheetnames:
            ws = wb['Building_Areas']
            for col_idx in range(1, ws.max_column + 1):
                color = intense_colors[(col_idx - 1) % len(intense_colors)]
                cell = ws.cell(row=1, column=col_idx)
                cell.fill = PatternFill(start_color=color, end_color=color, fill_type='solid')
                cell.font = Font(bold=True, color='FFFFFF', size=11)
                cell.alignment = Alignment(horizontal='center', vertical='center')
                cell.border = Border(
                    left=Side(style='thin', color='000000'),
                    right=Side(style='thin', color='000000'),
                    top=Side(style='thin', color='000000'),
                    bottom=Side(style='thin', color='000000'))
            for column in ws.columns:
                max_length = 0
                col_letter = get_column_letter(column[0].column)
                for cell in column:
                    try:
                        if cell.value and len(str(cell.value)) > max_length:
                            max_length = len(str(cell.value))
                    except Exception:
                        pass
                ws.column_dimensions[col_letter].width = min(max_length + 2, 50)
            for row in ws.iter_rows(min_row=2, max_row=ws.max_row):
                for cell in row:
                    cell.alignment = Alignment(horizontal='left', vertical='center')
                    cell.border = Border(
                        left=Side(style='thin', color='DDDDDD'),
                        right=Side(style='thin', color='DDDDDD'),
                        top=Side(style='thin', color='DDDDDD'),
                        bottom=Side(style='thin', color='DDDDDD'))
        if 'Summary' in wb.sheetnames:
            ws = wb['Summary']
            for col_idx in range(1, ws.max_column + 1):
                cell = ws.cell(row=1, column=col_idx)
                cell.fill = PatternFill(start_color='2C3E50', end_color='2C3E50', fill_type='solid')
                cell.font = Font(bold=True, color='FFFFFF', size=12)
                cell.alignment = Alignment(horizontal='center', vertical='center')
            ws.column_dimensions['A'].width = 20
            ws.column_dimensions['B'].width = 15
        wb.save(filename)
    except Exception as e:
        print(f"[STYLE] Warning: {e}")


# ── Emit helper ──────────────────────────────────────────────────
def safe_emit(event, data, ws_sid):
    """Emit to a specific client socket. Thread-safe."""
    try:
        socketio.emit(event, data, to=ws_sid)
    except Exception as e:
        print(f"[EMIT] Error sending {event}: {e}")


def _safe_float(val):
    """Safely convert a value to float, returns None on failure."""
    if val is None:
        return None
    try:
        return float(val)
    except (ValueError, TypeError):
        return None


# ── Routes ───────────────────────────────────────────────────────

#@app.route('/')
#def index():
#    return render_template('index.html')

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')
        
        if username in VALID_USERS and VALID_USERS[username] == password:
            session['username'] = username # Enregistre l'utilisateur
            return redirect(url_for('index'))
        else:
            return render_template('login.html', error="Accès refusé. Identifiants invalides.")
            
    return render_template('login.html', error=None)

@app.route('/logout')
def logout():
    session.pop('username', None)
    return redirect(url_for('login'))

@app.route('/')
def index():
    # Bloque l'accès si l'utilisateur n'est pas connecté
    if 'username' not in session:
        return redirect(url_for('login'))
    return render_template('index.html', username=session['username'])


@app.route('/upload', methods=['POST'])
def upload_file():
    sid = request.form.get('sid', '')
    if not sid:
        return jsonify({'error': 'No session ID provided'}), 400

    sess = get_or_create_session(sid)

    if 'file' not in request.files:
        return jsonify({'error': 'No file in request'}), 400

    file = request.files['file']
    if file.filename == '':
        return jsonify({'error': 'Empty filename'}), 400

    try:
        content = file.read()
        df = pd.read_excel(io.BytesIO(content))
        sess['df'] = df
        sess['abort'] = False

        print(f"[UPLOAD] sid={sid[:12]}... | {len(df)} rows | cols={list(df.columns)}")

        required_cols = ['company_name', 'address']
        missing = [c for c in required_cols if c not in df.columns]

        preview = df.head(10).fillna('').to_dict(orient='records')
        columns = list(df.columns)

        col_lower = [c.lower() for c in df.columns]

        return jsonify({
            'success': True,
            'filename': file.filename,
            'rows': len(df),
            'columns': columns,
            'preview': preview,
            'missing_columns': missing,
            'has_phone': any('phone' in c or 'telephone' in c or 'tel' == c for c in col_lower),
            'has_email': any('mail' in c or 'email' in c for c in col_lower),
            'has_siret': any('siret' in c or 'siren' in c for c in col_lower),
        })
    except Exception as e:
        print(f"[UPLOAD] Error: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({'error': str(e)}), 500


@app.route('/download/<filename>')
def download_file(filename):
    # Basic security check to prevent directory traversal
    if not filename.endswith('.xlsx') or '/' in filename or '\\' in filename:
        return "Invalid file request", 400
    
    # ── THE FIX: Whitelist the phone_gather prefix ──
    allowed_prefixes = ('extracted_areas', 'siret_results', 'name_search', 'email_intel', 'postal_scan', 'phone_gather', 'specific_lookup', 'syndic_filter')
    if not filename.startswith(allowed_prefixes):
        return "Invalid file prefix", 400
        
    filepath = os.path.join(UPLOAD_FOLDER, filename)
    if not os.path.exists(filepath):
        return "File not found", 404
        
    return send_file(filepath, as_attachment=True, download_name=filename)


@app.route('/purge', methods=['POST'])
def purge_cache():
    if 'username' not in session:
        return jsonify({'error': 'Accès refusé'}), 403
        
    try:
        # 1. Clear physical temporary files in the uploads folder
        upload_dir = os.path.join(RUNTIME_PATH, 'uploads')
        if os.path.exists(upload_dir):
            for filename in os.listdir(upload_dir):
                filepath = os.path.join(upload_dir, filename)
                try:
                    if os.path.isfile(filepath):
                        os.remove(filepath)
                except Exception as e:
                    print(f"Impossible de supprimer {filename}: {e}")
                    
        # 2. If you are using a global USER_FILES dictionary or active_sessions dictionary, 
        # you would clear the user's keys here. (e.g., clearing the RAM)
        
        print(f"[SYSTEM] Cache purgé par l'opérateur: {session['username']}")
        return jsonify({'success': True, 'message': 'Mémoire système et fichiers temporaires purgés.'})
    except Exception as e:
        return jsonify({'error': str(e)}), 500



# ── Socket Events ────────────────────────────────────────────────

@socketio.on('connect')
def handle_connect():
    print(f"[WS] Connected: {request.sid}")
    emit('connected', {'status': 'ok', 'ws_sid': request.sid})


@socketio.on('disconnect')
def handle_disconnect():
    print(f"[WS] Disconnected: {request.sid}")


@socketio.on('start_processing')
def handle_start_processing(data):
    sid = data.get('sid', '')
    if not sid:
        emit('processing_error', {'error': 'No session ID'})
        return

    sess = get_or_create_session(sid)

    if sess['df'] is None:
        emit('processing_error', {'error': 'No data loaded. Upload a file first.'})
        return

    if sess.get('processing', False):
        emit('processing_error', {'error': 'Already processing. Please wait.'})
        return

    config = data.get('config', {})
    mode = data.get('mode', 'address')
    ws_sid = request.sid

    print(f"[START] mode={mode} | sid={sid[:12]}... | rows={len(sess['df'])} | ws_sid={ws_sid}")

    sess['processing'] = True
    sess['abort'] = False

    # Launch in a daemon thread (threading mode supports this properly)
    t = threading.Thread(
        target=_run_processing,
        args=(sid, config, mode, ws_sid),
        daemon=True
    )
    t.start()


@socketio.on('abort_processing')
def handle_abort(data):
    sid = data.get('sid', '')
    if sid:
        sess = get_or_create_session(sid)
        sess['abort'] = True
        print(f"[ABORT] Requested for sid={sid[:12]}...")



@socketio.on('postal_realtime_search')
def handle_postal_realtime_search(data):
    """Real-time single postal code lookup with pagination and measurement toggle."""
    sid = data.get('sid', '')
    postal_code = data.get('postal', '').strip()
    page = data.get('page', 1)
    measure = data.get('measure', False) # Check if user toggled "Measured"
    ws_sid = request.sid

    if not postal_code:
        emit('postal_search_result', {'error': 'No postal code provided'})
        return

    print(f"[POSTAL-RT] Search: {postal_code} (Page {page}, Measure={measure}) | sid={sid[:12]}...")

    t = threading.Thread(
        target=_postal_realtime_worker,
        args=(postal_code, page, measure, ws_sid),
        daemon=True
    )
    t.start()


def _postal_realtime_worker(postal_code, page, measure, ws_sid):
    try:
        mode_text = "Measured" if measure else "Instant"
        safe_emit('postal_search_progress', {
            'message': f'Querying zone {postal_code} (Page {page}) - {mode_text}...',
            'log': f'Querying data.gouv.fr for postal code {postal_code} [Page {page}]...'
        }, ws_sid)
        
        url = f"https://recherche-entreprises.api.gouv.fr/search?code_postal={urllib.parse.quote(postal_code)}&per_page=25&page={page}"
        
        max_retries = 3
        resp = None
        
        for attempt in range(max_retries):
            resp = requests_lib.get(url, timeout=15, headers={'User-Agent': 'NEXUS/4.0'})
            
            if resp.status_code == 200:
                break
            elif resp.status_code == 429:
                wait_time = 2 ** attempt
                safe_emit('postal_search_progress', {
                    'message': f'Rate limited. Retrying in {wait_time}s...',
                    'log': f'⚠️ HTTP 429 Too Many Requests. Retrying in {wait_time}s (Attempt {attempt+1}/{max_retries})...'
                }, ws_sid)
                time.sleep(wait_time)
            else:
                break

        if resp and resp.status_code == 200:
            data = resp.json()
            results_list = data.get('results', [])
            total_pages = data.get('total_pages', 1)
            total_results = data.get('total_results', 0)
            
            companies = []
            for i, co in enumerate(results_list):
                # Only show analyzing progress text if we are actually doing the slow measure process
                if measure:
                    safe_emit('postal_search_progress', {
                        'message': f'Analyzing entity {i+1}/{len(results_list)}...',
                        'log': f'Fetching building footprint for {co.get("nom_complet", "N/A")}...'
                    }, ws_sid)

                target_etab = co.get('siege', {})
                matching_etabs = co.get('matching_etablissements', [])
                for etab in matching_etabs:
                    if etab.get('code_postal') == postal_code:
                        target_etab = etab
                        break
                    
                cp = target_etab.get('code_postal', '')
                city = target_etab.get('libelle_commune', 'N/A')
                full_city = f"{cp} {city}".strip()
                
                # --- Fetch Building Area (ONLY IF MEASURE TOGGLE IS ON) ---
                area_m2 = 'N/A'
                if measure:
                    lat = _safe_float(target_etab.get('latitude'))
                    lon = _safe_float(target_etab.get('longitude'))
                    if lat is not None and lon is not None:
                        bldg = fetch_building_at_coords(lat, lon, radius=80)
                        if bldg and bldg.get('area_m2'):
                            area_m2 = f"{round(bldg['area_m2'], 2)} m²"
                
                # --- Extract Email ---
                email_val = target_etab.get('email') or co.get('email', 'N/A')
                if not email_val:
                    email_val = 'N/A'
                    
                companies.append({
                    'company_name': co.get('nom_complet', 'N/A'),
                    'siret': target_etab.get('siret', 'N/A'),
                    'address': target_etab.get('adresse', 'N/A'),
                    'city': full_city,
                    'activity': co.get('libelle_activite_principale', 'N/A'),
                    'area': area_m2,
                    'email': email_val
                })
                
            safe_emit('postal_search_result', {
                'postal': postal_code,
                'results': companies,
                'page': page,
                'total_pages': total_pages,
                'total_results': total_results
            }, ws_sid)
            
        elif resp and resp.status_code == 429:
             safe_emit('postal_search_result', {
                'error': 'API is heavily rate limited. Please wait a minute before searching again.'
            }, ws_sid)
        else:
            status = resp.status_code if resp else 'Unknown'
            safe_emit('postal_search_result', {
                'error': f'Registry API returned HTTP {status}'
            }, ws_sid)

    except Exception as e:
        print(f"[POSTAL-RT] Critical error: {e}")
        safe_emit('postal_search_result', {
            'error': f'Search failed: {str(e)}'
        }, ws_sid)



@socketio.on('siret_indv_realtime_search')
def handle_siret_indv_realtime_search(data):
    """Real-time individual SIRET lookup."""
    sid = data.get('sid', '')
    siret_raw = data.get('siret', '').strip()
    ws_sid = request.sid

    if not siret_raw:
        emit('siret_indv_search_result', {'error': 'No SIRET provided'})
        return

    print(f"[SIRET-INDV] Search: {siret_raw} | sid={sid[:12]}...")

    t = threading.Thread(
        target=_siret_indv_realtime_worker,
        args=(siret_raw, ws_sid),
        daemon=True
    )
    t.start()


def _siret_indv_realtime_worker(siret_raw, ws_sid):
    try:
        # 1. Clean and validate the input
        clean_sir = re.sub(r'\D', '', siret_raw)
        if len(clean_sir) < 9:
            safe_emit('siret_indv_search_result', {
                'error': f'Invalid SIRET/SIREN: Found {len(clean_sir)} digits, need at least 9.'
            }, ws_sid)
            return
            
        siren_9 = clean_sir[:9]
        full_siret = clean_sir[:14] if len(clean_sir) >= 14 else None
        
        safe_emit('siret_indv_search_progress', {
            'message': f'Searching registry for {clean_sir}...', 
            'log': f'Querying French Registry API for {clean_sir}...'
        }, ws_sid)
        
        # 2. Query the registry
        res = _query_siret_api(siren_9, full_siret)
        
        # 3. If found, attempt to grab the area via coordinates
        if res.get('status') == 'found':
            lat = _safe_float(res.get('latitude'))
            lon = _safe_float(res.get('longitude'))
            
            if lat is not None and lon is not None:
                safe_emit('siret_indv_search_progress', {
                    'message': 'Analyzing building footprint...', 
                    'log': f'Fetching building at coordinates ({lat:.4f}, {lon:.4f})...'
                }, ws_sid)
                
                bldg = fetch_building_at_coords(lat, lon, radius=120)
                if bldg:
                    res['building_area_m2'] = round(bldg.get('area_m2', 0), 2)
                    res['building_osm_id'] = bldg.get('osm_id')
                    res['building_type'] = bldg.get('building_type', 'unknown')
                    res['building_floors'] = bldg.get('floors')
                else:
                    res['notes'] = res.get('notes', '') + ' | No building footprint found'
            else:
                res['notes'] = res.get('notes', '') + ' | No coordinates provided by registry'
                
            safe_emit('siret_indv_search_result', {'result': res}, ws_sid)
        else:
            safe_emit('siret_indv_search_result', {'error': res.get('notes', 'Entity not found')}, ws_sid)
            
    except Exception as e:
        print(f"[SIRET-INDV] Critical error: {e}")
        safe_emit('siret_indv_search_result', {'error': str(e)}, ws_sid)



@socketio.on('phone_realtime_search')
def handle_phone_realtime_search(data):
    """Bridge: Replaces old Phone Lookup with direct Google Maps Scraping."""
    address_query = data.get('phone', '').strip()
    search_mode = data.get('mode', 'mono') # NEW
    ws_sid = request.sid

    if not address_query:
        emit('phone_search_result', {'error': 'No address provided', 'phone': ''})
        return

    safe_emit('phone_search_progress', {
        'message': f'Initiating Google Maps Bridge ({search_mode.upper()})...',
        'log': f'Targeting: {address_query}'
    }, ws_sid)

    def worker():
        try:
            from extractor_engine import google_maps_bridge_search
            # Pass the mode to the engine
            found_items = google_maps_bridge_search(address_query, mode=search_mode)
            
            if not found_items:
                safe_emit('phone_search_result', {
                    'error': 'No matching cards found in Google Maps.',
                    'phone': address_query
                }, ws_sid)
            else:
                for item in found_items:
                    safe_emit('phone_search_result', {
                        'result': item, 
                        'phone': address_query
                    }, ws_sid)
                    
        except Exception as e:
            safe_emit('phone_search_result', {'error': str(e), 'phone': address_query}, ws_sid)
        finally:
            # Tell the frontend the loop is finished
            safe_emit('phone_search_complete', {}, ws_sid)

    threading.Thread(target=worker, daemon=True).start()


def _phone_realtime_worker(phone_raw, ws_sid):
    """
    Worker thread for real-time phone search.
    Multi-source pipeline:
      1. Normalize phone number
      2. Search OpenStreetMap (Overpass) for POIs with this phone
      3. Search annuaire-entreprises.data.gouv.fr (supports phone search!)
      4. Search societe.com / pappers style via data.gouv geo API
      5. If we have a company name from any source, enrich via govt registry
      6. If we have coordinates, fetch building footprint
      7. Merge all data and return
    """
    try:
        # ── Step 1: Clean & normalize the phone ──
        clean_tel = clean_phone(phone_raw)
        if not clean_tel:
            digits = re.sub(r'\D', '', str(phone_raw))
            if len(digits) >= 9:
                if len(digits) == 9:
                    clean_tel = '0' + digits
                elif digits.startswith('33') and len(digits) >= 11:
                    clean_tel = '0' + digits[2:12]
                elif digits.startswith('0') and len(digits) >= 10:
                    clean_tel = digits[:10]
                else:
                    clean_tel = digits[:10]

        if not clean_tel or len(clean_tel) < 10:
            safe_emit('phone_search_result', {
                'error': f'Invalid phone number: "{phone_raw}". Use format: 01 23 45 67 89',
                'phone': phone_raw
            }, ws_sid)
            return

        formatted_phone = f"{clean_tel[0:2]} {clean_tel[2:4]} {clean_tel[4:6]} {clean_tel[6:8]} {clean_tel[8:10]}"
        intl_phone = '+33' + clean_tel[1:]
        intl_nospace = '+33' + clean_tel[1:]

        print(f"[PHONE-RT] Normalized: {clean_tel} ({formatted_phone}) intl: {intl_phone}")

        safe_emit('phone_search_progress', {
            'message': f'Searching for {formatted_phone}...',
            'log': f'Normalized: {formatted_phone} | International: {intl_phone}'
        }, ws_sid)

        osm_data = {}
        osm_found = False
        company_data = {}
        company_found = False
        building_data = {}

        # ── Step 2: Search OSM (Overpass) ──
        safe_emit('phone_search_progress', {
            'message': 'Step 1/4: Querying OpenStreetMap...',
            'log': 'Querying Overpass API for phone match...'
        }, ws_sid)

        try:
            elements = query_osm_by_phone(phone_raw)
        except Exception as e:
            print(f"[PHONE-RT] OSM query error: {e}")
            elements = []

        if elements:
            osm_found = True
            best = elements[0]
            tags = best.get('tags', {})

            print(f"[PHONE-RT] OSM found: {best['type']}/{best['id']} - {tags.get('name', 'unnamed')}")
            safe_emit('phone_search_progress', {
                'message': f'OSM match: {tags.get("name", "unnamed")}',
                'log': f'✓ OSM match: {best["type"]}/{best["id"]} → {tags.get("name", "unnamed")}'
            }, ws_sid)

            osm_data = {
                'osm_name': tags.get('name', ''),
                'osm_type': best.get('type', ''),
                'osm_id': best.get('id', ''),
                'phone_found': tags.get('phone', tags.get('contact:phone', '')),
                'email': tags.get('email', tags.get('contact:email', '')),
                'website': tags.get('website', tags.get('contact:website', '')),
            }

            # Address from OSM tags
            osm_addr_parts = []
            if tags.get('addr:housenumber'):
                osm_addr_parts.append(tags['addr:housenumber'])
            if tags.get('addr:street'):
                osm_addr_parts.append(tags['addr:street'])
            if osm_addr_parts:
                osm_data['address'] = ' '.join(osm_addr_parts)
            if tags.get('addr:postcode'):
                osm_data['postal_code'] = tags['addr:postcode']
            if tags.get('addr:city'):
                osm_data['city'] = tags['addr:city']

            # Coordinates
            poi_lat, poi_lon = None, None
            if best['type'] == 'node':
                poi_lat = best.get('lat')
                poi_lon = best.get('lon')
            elif best.get('geometry'):
                geom = best['geometry']
                if geom:
                    lats = [g['lat'] for g in geom]
                    lons = [g['lon'] for g in geom]
                    poi_lat = sum(lats) / len(lats)
                    poi_lon = sum(lons) / len(lons)

            if poi_lat and poi_lon:
                osm_data['latitude'] = round(poi_lat, 6)
                osm_data['longitude'] = round(poi_lon, 6)

                safe_emit('phone_search_progress', {
                    'message': 'Fetching building footprint from OSM...',
                    'log': f'Fetching building at ({poi_lat:.4f}, {poi_lon:.4f})...'
                }, ws_sid)

                bldg = find_building_for_poi(best)
                if bldg:
                    building_data = {
                        'building_area_m2': round(bldg.get('area_m2', 0), 2),
                        'building_osm_id': bldg.get('osm_id'),
                        'building_type': bldg.get('building_type', 'unknown'),
                        'building_floors': bldg.get('floors'),
                    }
                    safe_emit('phone_search_progress', {
                        'message': f'Building: {building_data["building_area_m2"]}m²',
                        'log': f'✓ Building: {building_data["building_area_m2"]}m² (way/{building_data["building_osm_id"]})'
                    }, ws_sid)
                else:
                    if 'building' in tags:
                        area = compute_area_from_geometry(best['type'], best.get('geometry'))
                        if area:
                            building_data = {
                                'building_area_m2': round(area, 2),
                                'building_osm_id': best['id'],
                                'building_type': tags.get('building', 'yes'),
                            }
        else:
            safe_emit('phone_search_progress', {
                'message': 'No OSM match. Continuing search...',
                'log': '✗ No POI with this phone in OpenStreetMap'
            }, ws_sid)

        # ── Step 3: Search data.gouv.fr établissements API ──
        # This API actually indexes phone numbers!
        safe_emit('phone_search_progress', {
            'message': 'Step 2/4: Searching French establishment database...',
            'log': 'Querying data.gouv.fr establishment search...'
        }, ws_sid)

        try:
            company_data, company_found = _search_etablissements_by_phone(
                clean_tel, intl_phone, ws_sid
            )
        except Exception as e:
            print(f"[PHONE-RT] Etablissement search error: {e}")

        # ── Step 4: If OSM gave us a name but no company data, search registry ──
        if not company_found and osm_data.get('osm_name') and len(osm_data['osm_name']) >= 3:
            search_name = osm_data['osm_name']
            safe_emit('phone_search_progress', {
                'message': f'Step 3/4: Searching registry for "{search_name}"...',
                'log': f'Company registry search: "{search_name}"'
            }, ws_sid)

            try:
                gov_r = _query_govt_api(search_name, is_name=True)
                if gov_r.get('status') == 'found':
                    company_found = True
                    company_data = _extract_company_fields(gov_r)
                    print(f"[PHONE-RT] Registry match: {company_data.get('company_name', '')}")
                    safe_emit('phone_search_progress', {
                        'message': f'Registry: {company_data.get("company_name", "")[:30]}',
                        'log': f'✓ Registry match: {company_data.get("company_name", "")} (SIRET: {company_data.get("siret", "")})'
                    }, ws_sid)
            except Exception as e:
                print(f"[PHONE-RT] Registry search error: {e}")
        elif not company_found:
            safe_emit('phone_search_progress', {
                'message': 'Step 3/4: No company name to search...',
                'log': '✗ No company name available for registry search'
            }, ws_sid)

        # ── Step 5: If we have coords but no building yet, fetch building ──
        if not building_data.get('building_area_m2'):
            lat = _safe_float(company_data.get('latitude') or osm_data.get('latitude'))
            lon = _safe_float(company_data.get('longitude') or osm_data.get('longitude'))
            if lat and lon:
                safe_emit('phone_search_progress', {
                    'message': 'Step 4/4: Fetching building footprint...',
                    'log': f'Building search at ({lat:.4f}, {lon:.4f})...'
                }, ws_sid)
                bldg = fetch_building_at_coords(lat, lon, radius=150)
                if bldg:
                    building_data = {
                        'building_area_m2': round(bldg.get('area_m2', 0), 2),
                        'building_osm_id': bldg.get('osm_id'),
                        'building_type': bldg.get('building_type', 'unknown'),
                        'building_floors': bldg.get('floors'),
                    }
                    safe_emit('phone_search_progress', {
                        'message': f'Building found: {building_data["building_area_m2"]}m²',
                        'log': f'✓ Building: {building_data["building_area_m2"]}m²'
                    }, ws_sid)
                else:
                    safe_emit('phone_search_progress', {
                        'message': 'No building footprint found at coordinates',
                        'log': f'✗ No building footprint at ({lat:.4f}, {lon:.4f})'
                    }, ws_sid)
            else:
                safe_emit('phone_search_progress', {
                    'message': 'Step 4/4: No coordinates for building search',
                    'log': '✗ No coordinates available for building search'
                }, ws_sid)

        # ── Step 6: Merge everything ──
        merged = {}
        # Start with company data (official source)
        merged.update(company_data)
        # OSM data fills gaps
        for k, v in osm_data.items():
            if v and v != '' and v != 0 and not merged.get(k):
                merged[k] = v
        # Building data always overwrites
        merged.update(building_data)

        # Company name priority: registry > OSM
        if company_data.get('company_name'):
            merged['company_name'] = company_data['company_name']
        elif osm_data.get('osm_name'):
            merged['company_name'] = osm_data['osm_name']

        # Build full address string
        if not merged.get('address'):
            addr_parts = []
            if company_data.get('address'):
                addr_parts.append(str(company_data['address']))
            elif osm_data.get('address'):
                addr_parts.append(str(osm_data['address']))
            if merged.get('postal_code'):
                addr_parts.append(str(merged['postal_code']))
            if merged.get('city'):
                addr_parts.append(str(merged['city']))
            if addr_parts:
                merged['address'] = ', '.join(addr_parts)
        else:
            # Enrich existing address
            full_addr = str(merged['address'])
            if merged.get('postal_code') and str(merged['postal_code']) not in full_addr:
                full_addr += f", {merged['postal_code']}"
            if merged.get('city') and str(merged['city']).lower() not in full_addr.lower():
                full_addr += f" {merged['city']}"
            merged['address'] = full_addr

        # Status
        if osm_found or company_found:
            has_key_data = merged.get('company_name') and (
                merged.get('siret') or merged.get('building_area_m2') or merged.get('address')
            )
            merged['status'] = 'found' if has_key_data else 'partial'

            sources = []
            if osm_found:
                sources.append('OpenStreetMap')
            if company_found:
                sources.append('Company Registry')
            merged['notes'] = 'Sources: ' + ' + '.join(sources)
        else:
            merged['status'] = 'not_found'
            merged['notes'] = 'Phone number not found in any source'

        print(f"[PHONE-RT] Final: status={merged['status']} | "
              f"company={merged.get('company_name', 'N/A')} | "
              f"siret={merged.get('siret', 'N/A')} | "
              f"area={merged.get('building_area_m2', 'N/A')}m²")

        safe_emit('phone_search_result', {
            'phone': phone_raw,
            'result': merged
        }, ws_sid)

    except Exception as e:
        print(f"[PHONE-RT] Critical error: {e}")
        import traceback
        traceback.print_exc()
        safe_emit('phone_search_result', {
            'error': f'Search failed: {str(e)}',
            'phone': phone_raw
        }, ws_sid)


def _search_etablissements_by_phone(clean_tel, intl_phone, ws_sid):
    """
    Search French establishment databases for a phone number.
    Tries multiple API endpoints and phone formats.
    Returns (company_data_dict, found_bool)
    """
    import requests as req

    company_data = {}
    found = False

    # Build phone format variations for searching
    phone_formats = set()
    phone_formats.add(clean_tel)  # 0608062141
    phone_formats.add(intl_phone)  # +33608062141
    # Spaced: 06 08 06 21 41
    if len(clean_tel) == 10:
        spaced = f"{clean_tel[0:2]} {clean_tel[2:4]} {clean_tel[4:6]} {clean_tel[6:8]} {clean_tel[8:10]}"
        phone_formats.add(spaced)
        # Dotted: 06.08.06.21.41
        dotted = f"{clean_tel[0:2]}.{clean_tel[2:4]}.{clean_tel[4:6]}.{clean_tel[6:8]}.{clean_tel[8:10]}"
        phone_formats.add(dotted)
        # International spaced: +33 6 08 06 21 41
        intl_spaced = f"+33 {clean_tel[1:2]} {clean_tel[2:4]} {clean_tel[4:6]} {clean_tel[6:8]} {clean_tel[8:10]}"
        phone_formats.add(intl_spaced)

    # ── Try 1: annuaire-entreprises.data.gouv.fr full-text search ──
    # This API does full-text search across company data
    for phone_fmt in [clean_tel, intl_phone]:
        if found:
            break
        try:
            url = f"https://recherche-entreprises.api.gouv.fr/search?q={urllib.parse.quote(phone_fmt)}&page=1&per_page=5"
            resp = req.get(url, timeout=15, headers={'User-Agent': 'NEXUS/4.0'})

            if resp.status_code == 200:
                data = resp.json()
                results_list = data.get('results', [])

                if results_list:
                    # The API might return results that matched on the phone digits
                    # in the company name or other fields. Take the first one.
                    co = results_list[0]
                    siege = co.get('siege', {})

                    company_data = _extract_company_fields_from_raw(co, siege)
                    found = True

                    print(f"[PHONE-RT] Govt API match (q={phone_fmt}): {company_data.get('company_name', '')}")
                    safe_emit('phone_search_progress', {
                        'message': f'Found: {company_data.get("company_name", "")[:30]}',
                        'log': f'✓ Govt API match: {company_data.get("company_name", "")} (SIRET: {company_data.get("siret", "")})'
                    }, ws_sid)
                    break

            time.sleep(0.3)
        except Exception as e:
            print(f"[PHONE-RT] Govt search error for '{phone_fmt}': {e}")

    # ── Try 2: Search SIRENE API (INSEE) via proxy ──
    # api.insee.fr requires auth, but data.gouv.fr geo API is open
    if not found:
        try:
            # Try geo.api.gouv.fr to reverse-search by matching on communes, etc.
            # This is a long shot but sometimes works
            safe_emit('phone_search_progress', {
                'message': 'Trying additional databases...',
                'log': 'Trying alternative search strategies...'
            }, ws_sid)

            # Try searching with just the significant digits as a "name"
            # Some companies have phone-like names or the digits appear in addresses
            sig_digits = clean_tel[1:]  # Remove leading 0
            if len(sig_digits) >= 9:
                # Try the last 8 digits as they're most unique
                search_chunk = sig_digits[-8:]
                url = f"https://recherche-entreprises.api.gouv.fr/search?q={search_chunk}&page=1&per_page=3"
                resp = req.get(url, timeout=12, headers={'User-Agent': 'NEXUS/4.0'})

                if resp.status_code == 200:
                    data = resp.json()
                    results_list = data.get('results', [])
                    # This is very unlikely to match correctly, so skip it
                    # unless we get very few results (suggesting a real match)
                    if len(results_list) == 1:
                        co = results_list[0]
                        siege = co.get('siege', {})
                        company_data = _extract_company_fields_from_raw(co, siege)
                        found = True
                        print(f"[PHONE-RT] Digit chunk match: {company_data.get('company_name', '')}")
        except Exception as e:
            print(f"[PHONE-RT] Alternative search error: {e}")

    # ── Try 3: Reverse lookup via pagesjaunes-style scraping ──
    if not found:
        try:
            safe_emit('phone_search_progress', {
                'message': 'Trying reverse phone directory...',
                'log': 'Querying reverse phone lookup service...'
            }, ws_sid)

            found_via_reverse = _reverse_phone_lookup(clean_tel, ws_sid)
            if found_via_reverse:
                company_data = found_via_reverse
                found = True
        except Exception as e:
            print(f"[PHONE-RT] Reverse lookup error: {e}")

    return company_data, found


def _extract_company_fields(gov_r):
    """Extract standard company fields from a _query_govt_api result."""
    return {
        'company_name': gov_r.get('legal_name', ''),
        'siret': gov_r.get('siret', ''),
        'siren': gov_r.get('siren', ''),
        'address': gov_r.get('street', ''),
        'postal_code': gov_r.get('postal_code', ''),
        'city': gov_r.get('city', ''),
        'naf_label': gov_r.get('naf_label', ''),
        'activity_code': gov_r.get('activity_main', ''),
        'legal_form': gov_r.get('legal_form', ''),
        'employee_range': gov_r.get('employee_range', ''),
        'creation_date': gov_r.get('creation_date', ''),
        'latitude': gov_r.get('latitude'),
        'longitude': gov_r.get('longitude'),
    }


def _extract_company_fields_from_raw(co, siege):
    """Extract company fields directly from raw API JSON response."""
    return {
        'company_name': co.get('nom_complet', ''),
        'siret': siege.get('siret', ''),
        'siren': co.get('siren', ''),
        'address': siege.get('adresse', ''),
        'postal_code': siege.get('code_postal', ''),
        'city': siege.get('libelle_commune', ''),
        'naf_label': co.get('libelle_activite_principale', ''),
        'activity_code': co.get('activite_principale', ''),
        'legal_form': co.get('nature_juridique', ''),
        'employee_range': co.get('tranche_effectif_salarie', ''),
        'creation_date': co.get('date_creation', ''),
        'latitude': siege.get('latitude'),
        'longitude': siege.get('longitude'),
    }

def _reverse_phone_lookup(clean_tel, ws_sid):
    """
    Try to find company info via reverse phone lookup.
    Uses the 118712/annuaire approach - scrapes public directory data.
    Falls back to searching the company name if found.
    """
    import requests as req

    # Try 118712.fr API (public phone directory)
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
        'Accept': 'application/json, text/html, */*',
        'Accept-Language': 'fr-FR,fr;q=0.9',
    }

    # Format for search: 0608062141
    formatted = clean_tel

    # Try local.fr (has a JSON-like endpoint)
    try:
        url = f"https://www.local.fr/recherche/telephone?q={formatted}"
        resp = req.get(url, timeout=10, headers=headers, allow_redirects=True)
        if resp.status_code == 200 and resp.text:
            # Try to extract company name from the HTML
            html = resp.text
            # Look for structured data
            import re as regex
            # Many directory sites embed JSON-LD
            ld_match = regex.search(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', html, regex.DOTALL)
            if ld_match:
                try:
                    ld_data = json.loads(ld_match.group(1))
                    if isinstance(ld_data, dict):
                        name = ld_data.get('name', '')
                        if name and len(name) >= 2:
                            print(f"[PHONE-RT] local.fr found: {name}")
                            safe_emit('phone_search_progress', {
                                'message': f'Directory found: {name[:30]}',
                                'log': f'✓ Phone directory match: {name}'
                            }, ws_sid)
                            # Now search the company registry with this name
                            gov_r = _query_govt_api(name, is_name=True)
                            if gov_r.get('status') == 'found':
                                result = _extract_company_fields(gov_r)
                                result['phone_directory_name'] = name
                                return result
                except json.JSONDecodeError:
                    pass

            # Fallback: try regex for common patterns
            title_match = regex.search(r'<title[^>]*>([^<]+)</title>', html)
            if title_match:
                title = title_match.group(1).strip()
                # Remove common suffixes
                for suffix in [' - local.fr', ' - Annuaire', ' | local.fr', ' - Téléphone']:
                    title = title.replace(suffix, '')
                if title and len(title) >= 3 and title.lower() not in ['recherche', 'annuaire', 'local.fr']:
                    print(f"[PHONE-RT] local.fr title: {title}")
                    gov_r = _query_govt_api(title, is_name=True)
                    if gov_r.get('status') == 'found':
                        result = _extract_company_fields(gov_r)
                        result['phone_directory_name'] = title
                        return result
    except Exception as e:
        print(f"[PHONE-RT] local.fr error: {e}")

    # Try pagesjaunes.fr search
    try:
        url = f"https://www.pagesjaunes.fr/annuaire/chercherlespros?quoiqui={formatted}&ou="
        resp = req.get(url, timeout=10, headers=headers, allow_redirects=True)
        if resp.status_code == 200 and resp.text:
            html = resp.text
            import re as regex
            # PagesJaunes uses specific CSS classes for business names
            name_match = regex.search(
                r'class="[^"]*denomination[^"]*"[^>]*>([^<]+)<',
                html
            )
            if name_match:
                name = name_match.group(1).strip()
                if name and len(name) >= 2:
                    print(f"[PHONE-RT] PagesJaunes found: {name}")
                    safe_emit('phone_search_progress', {
                        'message': f'PagesJaunes: {name[:30]}',
                        'log': f'✓ PagesJaunes match: {name}'
                    }, ws_sid)
                    gov_r = _query_govt_api(name, is_name=True)
                    if gov_r.get('status') == 'found':
                        result = _extract_company_fields(gov_r)
                        result['phone_directory_name'] = name
                        return result

            # Try another pattern
            name_match2 = regex.search(
                r'<h2[^>]*class="[^"]*bi-denomination[^"]*"[^>]*>\s*<a[^>]*>([^<]+)</a>',
                html
            )
            if name_match2:
                name = name_match2.group(1).strip()
                if name and len(name) >= 2:
                    print(f"[PHONE-RT] PagesJaunes (h2): {name}")
                    gov_r = _query_govt_api(name, is_name=True)
                    if gov_r.get('status') == 'found':
                        result = _extract_company_fields(gov_r)
                        return result
    except Exception as e:
        print(f"[PHONE-RT] PagesJaunes error: {e}")

    # Try 118000.fr
    try:
        url = f"https://www.118000.fr/search?who={formatted}"
        resp = req.get(url, timeout=10, headers=headers, allow_redirects=True)
        if resp.status_code == 200 and resp.text:
            html = resp.text
            import re as regex
            # 118000 uses specific patterns
            name_match = regex.search(
                r'<span[^>]*class="[^"]*name[^"]*"[^>]*>([^<]+)</span>',
                html
            )
            if not name_match:
                name_match = regex.search(
                    r'itemprop="name"[^>]*>([^<]+)<',
                    html
                )
            if name_match:
                name = name_match.group(1).strip()
                if name and len(name) >= 2:
                    print(f"[PHONE-RT] 118000.fr found: {name}")
                    safe_emit('phone_search_progress', {
                        'message': f'118000: {name[:30]}',
                        'log': f'✓ 118000.fr match: {name}'
                    }, ws_sid)
                    gov_r = _query_govt_api(name, is_name=True)
                    if gov_r.get('status') == 'found':
                        result = _extract_company_fields(gov_r)
                        result['phone_directory_name'] = name
                        return result
    except Exception as e:
        print(f"[PHONE-RT] 118000 error: {e}")

    return None


# ── Processing Workers ───────────────────────────────────────────

def _run_processing(sid, config, mode, ws_sid):
    sess = get_or_create_session(sid)
    try:
        df = sess['df']
        if mode == 'siret_lookup':
            _run_siret_lookup(sid, df, config, ws_sid)
        elif mode == 'name_search':
            _run_name_search(sid, df, config, ws_sid)
        elif mode == 'email_intel':
            _run_email_intel(sid, df, config, ws_sid)
        elif mode == 'email_intel2':
            _run_email_intel2(sid, df, config, ws_sid)
        elif mode == 'phonegather':
            _run_phone_gather(sid, df, config, ws_sid)
        else:
            _run_address_processing(sid, df, config, ws_sid)
    except Exception as e:
        print(f"[PROCESS] Critical error: {e}")
        import traceback
        traceback.print_exc()
        safe_emit('processing_error', {'error': str(e)}, ws_sid)
    finally:
        sess['processing'] = False


def _run_address_processing(sid, df, config, ws_sid):
    sess = get_or_create_session(sid)
    geocoder = config.get('geocoder', 'nominatim')
    delay = max(1, int(config.get('delay', 2)))
    radius = max(50, int(config.get('radius', 200)))

    print(f"[ADDR] geocoder={geocoder} delay={delay}s radius={radius}m")

    # Import the new phone-based POI search
    from extractor_engine import (
        find_osm_poi_by_phone_near, find_building_for_poi,
        find_building_containing_point, phones_match
    )

    extractor = BuildingAreaExtractor(
        geocoder=geocoder, delay=delay, radius=radius,
        building_selection='Best match only'  # We handle selection ourselves
    )

    total = len(df)
    results = []

    for idx, row in df.iterrows():
        if sess.get('abort', False):
            safe_emit('processing_log', {
                'type': 'error',
                'data': {'message': 'Processing aborted by user.'},
                'progress': (idx / max(total, 1)) * 100
            }, ws_sid)
            break

        progress = (idx / max(total, 1)) * 100

        company_name = safe_get_column(
            row, ['company_name', 'Company', 'COMPANY', 'Name', 'company', 'Nom'], "")
        address = safe_get_column(
            row, ['address', 'Address', 'ADDRESS', 'Adresse', 'adresse'], "")
        telephone = safe_get_column(
            row, ['Telephone', 'Phone', 'PHONE', 'TEL', 'telephone', 'phone', 'Tel'], "")
        email_val = safe_get_column(
            row, ['MAIL', 'Email', 'EMAIL', 'mail', 'e-mail', 'Mail', 'email'], "")
        siret = safe_get_column(
            row, ['SIRET', 'Siret', 'siret', 'SIREN', 'Siren'], "")

        clean_tel = clean_phone(telephone)
        clean_em = clean_email(email_val)
        clean_sir = clean_siret(siret)

        company_display = str(company_name)[:50] if company_name else f"Company_{idx+1}"

        safe_emit('processing_log', {
            'type': 'company_start',
            'data': {
                'company': company_display,
                'address': str(address)[:70] if address else '',
                'phone': clean_tel or '',
                'email': clean_em or '',
                'siret': clean_sir or '',
                'index': idx + 1,
                'total': total
            },
            'progress': progress
        }, ws_sid)

        print(f"[ADDR] [{idx+1}/{total}] {company_display}")

        result_row = {
            'company_name': str(company_name),
            'address': str(address),
            'latitude': None, 'longitude': None,
            'osm_display_name': None, 'building_area_m2': None,
            'building_osm_id': None, 'building_type': None,
            'match_confidence': None, 'matching_method': 'default',
            'matched_phone': None, 'matched_email': None,
            'notes': '', 'status': 'pending'
        }

        # Step 1: Geocode
        geo = extractor.geocode_with_nominatim(
            str(address) if address else "",
            str(company_name) if company_name else ""
        )
        if not geo and address != company_name:
            geo = extractor.geocode_with_nominatim(str(company_name), "")

        if not geo:
            result_row['status'] = 'failed'
            result_row['notes'] = 'Geocoding failed'
            tagged = _tag_result(result_row, idx, company_name, address,
                                 siret, telephone, email_val,
                                 clean_tel, clean_em, clean_sir)
            results.append(tagged)
            safe_emit('processing_log', {
                'type': 'company_result',
                'data': {'status': 'failed', 'area': None},
                'progress': progress
            }, ws_sid)
            time.sleep(delay)
            continue

        lat, lon = geo['lat'], geo['lon']
        result_row.update({
            'latitude': lat, 'longitude': lon,
            'osm_display_name': geo['display_name'],
        })
        print(f"  [ADDR] Geocoded: {lat:.5f}, {lon:.5f}")

        # Step 2: Try phone-based POI search
        phone_matched = False
        if clean_tel:
            print(f"  [ADDR] Searching for phone {clean_tel} near ({lat:.4f}, {lon:.4f})...")
            safe_emit('processing_log', {
                'type': 'scanning',
                'data': {'count': 0, 'detail': f'Phone search: {clean_tel}'},
                'progress': progress
            }, ws_sid)

            try:
                pois = find_osm_poi_by_phone_near(telephone, lat, lon, radius=1000)
            except Exception as e:
                print(f"  [ADDR] Phone POI search error: {e}")
                pois = []

            if pois:
                print(f"  [ADDR] ✓ Found {len(pois)} POI(s) with matching phone!")
                # Take the closest POI
                best_poi = pois[0]
                poi_tags = best_poi.get('tags', {})
                matched_phone_val = None
                for key in ['phone', 'contact:phone', 'mobile']:
                    if key in poi_tags:
                        matched_phone_val = poi_tags[key]
                        break

                # Find the building containing this POI
                building = find_building_for_poi(best_poi)

                if building:
                    result_row.update({
                        'building_area_m2': round(building['area_m2'], 2),
                        'building_osm_id': building['osm_id'],
                        'building_type': building.get('building_type', 'commercial'),
                        'match_confidence': 95,
                        'matching_method': 'phone_match',
                        'matched_phone': matched_phone_val,
                        'notes': f"Phone matched POI (OSM {best_poi['type']}/{best_poi['id']}), building found",
                        'status': 'success'
                    })
                    phone_matched = True

                    safe_emit('processing_log', {
                        'type': 'match_found',
                        'data': {
                            'method': 'phone',
                            'confidence': 95,
                            'value': matched_phone_val or clean_tel
                        },
                        'progress': progress
                    }, ws_sid)
                else:
                    # POI found but no building around it - use POI info
                    poi_name = poi_tags.get('name', 'Unknown')
                    print(f"  [ADDR] Phone POI found ({poi_name}) but no building footprint")
                    
                    # Try to compute area if POI is a way
                    area = None
                    if best_poi['type'] == 'way':
                        geom = best_poi.get('geometry', [])
                        area = compute_area_from_geometry('way', geom)
                    
                    result_row.update({
                        'building_area_m2': area,
                        'building_osm_id': best_poi['id'],
                        'building_type': poi_tags.get('building', poi_tags.get('shop', poi_tags.get('amenity', 'poi'))),
                        'match_confidence': 85,
                        'matching_method': 'phone_match',
                        'matched_phone': matched_phone_val,
                        'notes': f"Phone matched POI '{poi_name}' (no separate building footprint)",
                        'status': 'success'
                    })
                    phone_matched = True

                    safe_emit('processing_log', {
                        'type': 'match_found',
                        'data': {
                            'method': 'phone',
                            'confidence': 85,
                            'value': matched_phone_val or clean_tel
                        },
                        'progress': progress
                    }, ws_sid)
            else:
                print(f"  [ADDR] No POI with phone {clean_tel} found nearby")

        # Step 3: If no phone match, fall back to proximity-based building search
        if not phone_matched:
            safe_emit('processing_log', {
                'type': 'scanning',
                'data': {'count': 0, 'detail': 'Proximity building search...'},
                'progress': progress
            }, ws_sid)

            try:
                fallback = extractor.process_company(
                    str(company_name) if company_name else "",
                    str(address) if address else ""
                )
            except Exception as e:
                print(f"  [ADDR] Fallback error: {e}")
                fallback = None

            if isinstance(fallback, list):
                fallback = fallback[0] if fallback else None

            if fallback and fallback.get('status') in ('success', 'fallback'):
                result_row.update({
                    'building_area_m2': fallback.get('building_area_m2'),
                    'building_osm_id': fallback.get('building_osm_id'),
                    'building_type': fallback.get('building_type'),
                    'match_confidence': fallback.get('match_confidence', 30),
                    'matching_method': 'proximity',
                    'notes': fallback.get('notes', ''),
                    'status': fallback.get('status', 'fallback'),
                    'latitude': fallback.get('latitude', lat),
                    'longitude': fallback.get('longitude', lon),
                    'osm_display_name': fallback.get('osm_display_name', ''),
                })
            else:
                result_row.update({
                    'status': 'no_buildings',
                    'notes': 'No buildings found by proximity'
                })

        # Tag and collect
        tagged = _tag_result(result_row, idx, company_name, address,
                             siret, telephone, email_val,
                             clean_tel, clean_em, clean_sir)
        results.append(tagged)

        # Emit result
        safe_emit('processing_log', {
            'type': 'company_result',
            'data': {
                'area': result_row.get('building_area_m2', 'N/A'),
                'osm_id': result_row.get('building_osm_id', 'N/A'),
                'building_type': result_row.get('building_type', 'N/A'),
                'confidence': result_row.get('match_confidence', 'N/A'),
                'method': result_row.get('matching_method', 'unknown'),
                'status': result_row.get('status', 'unknown'),
                'buildings_found': 1
            },
            'progress': progress
        }, ws_sid)

        time.sleep(delay)

    _save_results(sid, results, total, 'address', ws_sid)


def _tag_result(r, idx, company_name, address, siret, telephone, email_val,
                clean_tel, clean_em, clean_sir):
    """Add original input columns to a result dict and clean for JSON."""
    r = dict(r)
    r['input_row_id'] = int(idx)
    r['original_company_name'] = str(company_name) if company_name else ""
    r['original_address'] = str(address) if address else ""
    r['original_siret'] = str(siret) if siret else ""
    r['original_telephone'] = str(telephone) if telephone else ""
    r['original_email'] = str(email_val) if email_val else ""
    r['clean_telephone'] = clean_tel
    r['clean_email'] = clean_em
    r['clean_siret'] = clean_sir
    # Remove non-serializable
    for key in ['geometry', 'center', 'osm_tags', 'polygon']:
        r.pop(key, None)
    # Force all values to JSON-safe types
    for key, val in r.items():
        if not isinstance(val, (str, int, float, bool, type(None))):
            r[key] = str(val)
    return r



def _run_phone_processing(sid, df, config, ws_sid):
    import random
    sess = get_or_create_session(sid)

    phone_col = None
    for col in df.columns:
        cl = col.lower()
        if 'phone' in cl or 'telephone' in cl or cl == 'tel':
            phone_col = col
            break

    if phone_col is None:
        safe_emit('processing_error',
                  {'error': f'No phone column found. Available: {list(df.columns)}'},
                  ws_sid)
        return

    print(f"[PHONE] Using column: {phone_col}")

    total = len(df)
    results = []

    for idx, row in df.iterrows():
        if sess.get('abort', False):
            break

        progress = (idx / max(total, 1)) * 100
        phone_raw = row[phone_col]

        safe_emit('processing_log', {
            'type': 'phone_start',
            'data': {
                'phone': str(phone_raw) if not pd.isna(phone_raw) else '',
                'index': idx + 1,
                'total': total
            },
            'progress': progress
        }, ws_sid)

        print(f"[PHONE] [{idx+1}/{total}] {phone_raw}")

        if pd.isna(phone_raw) or not str(phone_raw).strip():
            results.append({
                'input_index': idx,
                'original_phone': '',
                'osm_type': None, 'osm_id': None,
                'area_m2': None, 'tags': None,
                'note': 'No valid phone number'
            })
            safe_emit('processing_log', {
                'type': 'phone_result',
                'data': {'found': False, 'phone': ''},
                'progress': progress
            }, ws_sid)
            continue

        try:
            elements = query_osm_by_phone(phone_raw)
        except Exception as e:
            print(f"[PHONE] Query error: {e}")
            elements = []

        if not elements:
            results.append({
                'input_index': idx,
                'original_phone': str(phone_raw),
                'osm_type': None, 'osm_id': None,
                'area_m2': None, 'tags': None,
                'note': 'No OSM object found'
            })
            safe_emit('processing_log', {
                'type': 'phone_result',
                'data': {'found': False, 'phone': str(phone_raw)},
                'progress': progress
            }, ws_sid)
        else:
            for el in elements:
                osm_type = el.get('type')
                osm_id = el.get('id')
                tags = el.get('tags', {})
                geom = el.get('geometry')
                area = compute_area_from_geometry(osm_type, geom)
                results.append({
                    'input_index': idx,
                    'original_phone': str(phone_raw),
                    'osm_type': osm_type,
                    'osm_id': osm_id,
                    'area_m2': area,
                    'tags': json.dumps(tags) if isinstance(tags, dict) else str(tags),
                    'note': 'Found'
                })

            safe_emit('processing_log', {
                'type': 'phone_result',
                'data': {
                    'found': True,
                    'count': len(elements),
                    'phone': str(phone_raw)
                },
                'progress': progress
            }, ws_sid)

        time.sleep(random.uniform(2, 4))

    _save_results(sid, results, total, 'phone', ws_sid)


# ── SIRET LOOKUP ─────────────────────────────────────────────────

def _run_siret_lookup(sid, df, config, ws_sid):
    """
    SIRET lookup using recherche-entreprises.api.gouv.fr
    which accepts both SIRET and SIREN as search query,
    then fetches building from OSM at the returned coordinates.
    """
    sess = get_or_create_session(sid)

    siret_col = None
    for c in df.columns:
        if 'siret' in c.lower() or 'siren' in c.lower():
            siret_col = c
            break
    if not siret_col:
        safe_emit('processing_error',
                  {'error': f'No SIRET column found. Available: {list(df.columns)}'},
                  ws_sid)
        return

    print(f"[SIRET] Using column: {siret_col}")
    total = len(df)
    results = []

    for idx, row in df.iterrows():
        if sess.get('abort', False):
            break

        progress = (idx / max(total, 1)) * 100
        raw_siret = row[siret_col]
        company_name = safe_get_column(row, ['company_name', 'Company', 'Name', 'Nom'], '')

        # Clean: extract digits only
        siret_digits = ''
        if not pd.isna(raw_siret):
            siret_digits = re.sub(r'\D', '', str(raw_siret).replace('#', ''))

        safe_emit('processing_log', {
            'type': 'item_start',
            'data': {
                'label': 'SIRET',
                'index': idx + 1,
                'total': total,
                'company': str(company_name)[:40],
                'siret': siret_digits[:20] if siret_digits else str(raw_siret)[:20],
                'value': siret_digits[:20] if siret_digits else str(raw_siret)[:20],
            },
            'progress': progress
        }, ws_sid)

        print(f"[SIRET] [{idx+1}/{total}] raw='{raw_siret}' digits='{siret_digits}'")

        # Validate: need at least 9 digits (SIREN) or 14 (full SIRET)
        if len(siret_digits) < 9:
            results.append({
                'input_index': idx,
                'original_siret': str(raw_siret) if not pd.isna(raw_siret) else '',
                'original_company': str(company_name),
                'status': 'invalid',
                'notes': f'Invalid: only {len(siret_digits)} digits (need 9+ for SIREN or 14 for SIRET)',
            })
            safe_emit('processing_log', {
                'type': 'item_result',
                'data': {'status': 'failed', 'detail': f'Invalid: {len(siret_digits)} digits'},
                'progress': progress
            }, ws_sid)
            time.sleep(0.3)
            continue

        # Extract SIREN (first 9 digits) - this is what the API searches best on
        siren_9 = siret_digits[:9]
        full_siret = siret_digits[:14] if len(siret_digits) >= 14 else None

        # ── Query recherche-entreprises.api.gouv.fr ──
        r = _query_siret_api(siren_9, full_siret)
        r['input_index'] = idx
        r['original_siret'] = str(raw_siret) if not pd.isna(raw_siret) else ''
        r['original_company'] = str(company_name)

        # ── If found with coords, get building from OSM ──
        lat = _safe_float(r.get('latitude'))
        lon = _safe_float(r.get('longitude'))

        if r.get('status') == 'found' and lat is not None and lon is not None:
            r['latitude'] = lat
            r['longitude'] = lon
            print(f"  [SIRET] Found: {r.get('legal_name', '')} at ({lat:.4f}, {lon:.4f})")

            safe_emit('processing_log', {
                'type': 'item_result',
                'data': {'status': 'found', 'detail': f"{r.get('legal_name', '')[:30]} - fetching building..."},
                'progress': progress
            }, ws_sid)

            bldg = fetch_building_at_coords(lat, lon, radius=120)
            if bldg:
                r['building_osm_id'] = bldg.get('osm_id')
                r['building_area_m2'] = round(bldg.get('area_m2', 0), 2)
                r['building_type'] = bldg.get('building_type', 'unknown')
                r['building_floors'] = bldg.get('floors')
                print(f"  [SIRET] Building: {r['building_area_m2']}m²")
            else:
                r['building_osm_id'] = None
                r['building_area_m2'] = None
                r['building_type'] = None
                r['building_floors'] = None
                r['notes'] = (r.get('notes', '') + ' | No building footprint at coords').strip(' |')
                print(f"  [SIRET] No building footprint at ({lat:.4f}, {lon:.4f})")
        elif r.get('status') == 'found':
            print(f"  [SIRET] Found but no coordinates: {r.get('legal_name', '')}")
            r['notes'] = (r.get('notes', '') + ' | No coordinates from API').strip(' |')

        results.append(r)

        status = r.get('status', 'not_found')
        area_str = f"{r.get('building_area_m2')}m²" if r.get('building_area_m2') else 'No building'
        if status == 'found':
            detail = f"{r.get('legal_name', '')[:30]} | {r.get('city', '')} | {area_str}"
            safe_emit('processing_log', {
                'type': 'item_result',
                'data': {'status': 'found', 'detail': detail},
                'progress': progress
            }, ws_sid)
        else:
            safe_emit('processing_log', {
                'type': 'item_result',
                'data': {'status': 'failed', 'detail': r.get('notes', 'Not found')},
                'progress': progress
            }, ws_sid)

        time.sleep(0.6)

    _save_results(sid, results, total, 'siret', ws_sid)


def _query_siret_api(siren_9, full_siret_14=None):
    """
    Query recherche-entreprises.api.gouv.fr using SIREN.
    This API is reliable and free with no auth needed.
    If full_siret_14 is given, tries to match the specific establishment.
    """
    import requests as req
    result = {'status': 'not_found', 'notes': ''}

    try:
        # Search by SIREN (most reliable)
        url = f"https://recherche-entreprises.api.gouv.fr/search?q={siren_9}&page=1&per_page=3"
        resp = req.get(url, timeout=15, headers={'User-Agent': 'NEXUS/4.0'})

        if resp.status_code == 200:
            data = resp.json()
            results_list = data.get('results', [])

            # Find the result matching our SIREN
            matched_co = None
            for co in results_list:
                if co.get('siren') == siren_9:
                    matched_co = co
                    break

            if not matched_co and results_list:
                # Fallback: use first result
                matched_co = results_list[0]

            if matched_co:
                siege = matched_co.get('siege', {})

                # If we have a full SIRET, try to find the matching establishment
                target_etab = siege  # default to HQ
                if full_siret_14:
                    # Check if HQ matches
                    if siege.get('siret') == full_siret_14:
                        target_etab = siege
                    else:
                        # Check matching_etablissements
                        for etab in matched_co.get('matching_etablissements', []):
                            if etab.get('siret') == full_siret_14:
                                target_etab = etab
                                break

                result.update({
                    'status': 'found',
                    'legal_name': matched_co.get('nom_complet', ''),
                    'legal_form': matched_co.get('nature_juridique', ''),
                    'siren': matched_co.get('siren', ''),
                    'siret': target_etab.get('siret', siege.get('siret', '')),
                    'creation_date': matched_co.get('date_creation', ''),
                    'activity_main': matched_co.get('activite_principale', ''),
                    'naf_label': matched_co.get('libelle_activite_principale', ''),
                    'employee_range': matched_co.get('tranche_effectif_salarie', ''),
                    'is_hq': target_etab.get('est_siege', True),
                    'street': target_etab.get('adresse', siege.get('adresse', '')),
                    'postal_code': target_etab.get('code_postal', siege.get('code_postal', '')),
                    'city': target_etab.get('libelle_commune', siege.get('libelle_commune', '')),
                    'latitude': target_etab.get('latitude', siege.get('latitude')),
                    'longitude': target_etab.get('longitude', siege.get('longitude')),
                    'notes': 'From recherche-entreprises.api.gouv.fr',
                })
                return result
            else:
                result['notes'] = 'No matching company found for this SIREN'
        elif resp.status_code == 429:
            time.sleep(3)
            result['notes'] = 'API rate limited - try again later'
        else:
            result['notes'] = f'API returned HTTP {resp.status_code}'

    except Exception as e:
        result['notes'] = f'API error: {str(e)[:80]}'
        print(f"  [SIRET] API error: {e}")

    return result


# ── NAME SEARCH ──────────────────────────────────────────────────

def _run_name_search(sid, df, config, ws_sid):
    sess = get_or_create_session(sid)

    name_col = None
    for c in df.columns:
        if any(k in c.lower() for k in ['company_name', 'company', 'name', 'nom']):
            name_col = c
            break
    if not name_col:
        safe_emit('processing_error',
                  {'error': f'No company name column found. Available: {list(df.columns)}'},
                  ws_sid)
        return

    print(f"[NAME] Using column: {name_col}")
    total = len(df)
    results = []

    for idx, row in df.iterrows():
        if sess.get('abort', False):
            break

        progress = (idx / max(total, 1)) * 100
        name = row[name_col]

        if pd.isna(name) or not str(name).strip():
            results.append({
                'input_index': idx,
                'original_name': '',
                'status': 'invalid',
                'notes': 'Empty name',
            })
            safe_emit('processing_log', {
                'type': 'item_result',
                'data': {'status': 'failed', 'detail': 'Empty name'},
                'progress': progress
            }, ws_sid)
            time.sleep(0.2)
            continue

        name_str = str(name).strip()

        safe_emit('processing_log', {
            'type': 'item_start',
            'data': {
                'label': 'NAME',
                'index': idx + 1,
                'total': total,
                'company': name_str[:50],
                'value': name_str[:50],
            },
            'progress': progress
        }, ws_sid)

        print(f"[NAME] [{idx+1}/{total}] {name_str[:50]}")

        r = _query_govt_api(name_str, is_name=True)
        r['input_index'] = idx
        r['original_name'] = name_str

        # Copy any other useful columns from input
        for col_name in ['address', 'Address', 'Telephone', 'Phone', 'MAIL', 'Email', 'SIRET']:
            if col_name in row.index and not pd.isna(row[col_name]):
                r[f'input_{col_name.lower()}'] = str(row[col_name])

        # ── If found with coordinates, fetch building from OSM ──
        lat = _safe_float(r.get('latitude'))
        lon = _safe_float(r.get('longitude'))

        if r.get('status') == 'found' and lat is not None and lon is not None:
            r['latitude'] = lat
            r['longitude'] = lon
            print(f"  [NAME] Found: {r.get('legal_name', '')} at ({lat:.4f}, {lon:.4f})")

            safe_emit('processing_log', {
                'type': 'item_result',
                'data': {'status': 'found', 'detail': f"Company located, fetching building..."},
                'progress': progress
            }, ws_sid)

            bldg = fetch_building_at_coords(lat, lon, radius=120)
            if bldg:
                r['building_osm_id'] = bldg.get('osm_id')
                r['building_area_m2'] = round(bldg.get('area_m2', 0), 2)
                r['building_type'] = bldg.get('building_type', 'unknown')
                r['building_floors'] = bldg.get('floors')
                print(f"  [NAME] Building: {r['building_area_m2']}m², type={r['building_type']}")
            else:
                r['building_osm_id'] = None
                r['building_area_m2'] = None
                r['building_type'] = None
                r['building_floors'] = None
                r['notes'] = (r.get('notes', '') + ' | No building footprint at coords').strip(' |')
                print(f"  [NAME] No building footprint at ({lat:.4f}, {lon:.4f})")

        results.append(r)

        if r.get('status') == 'found':
            score = r.get('match_score', '')
            area_str = f"{r.get('building_area_m2')}m²" if r.get('building_area_m2') else 'No building'
            detail = f"SIRET: {r.get('siret', '')} | {r.get('city', '')} | {area_str}"
            if score:
                detail += f" | Match: {score}%"
            safe_emit('processing_log', {
                'type': 'item_result',
                'data': {'status': 'found', 'detail': detail},
                'progress': progress
            }, ws_sid)
        else:
            safe_emit('processing_log', {
                'type': 'item_result',
                'data': {'status': 'failed', 'detail': r.get('notes', 'No match found')},
                'progress': progress
            }, ws_sid)

        time.sleep(0.6)

    _save_results(sid, results, total, 'namesearch', ws_sid)


def _query_govt_api(siret_or_query, is_name=False):
    """Query recherche-entreprises.api.gouv.fr."""
    import requests as req
    result = {'status': 'not_found', 'notes': ''}

    try:
        if is_name:
            q = urllib.parse.quote(str(siret_or_query))
            url = f"https://recherche-entreprises.api.gouv.fr/search?q={q}&page=1&per_page=5"
        else:
            url = f"https://recherche-entreprises.api.gouv.fr/search?q={siret_or_query}&page=1&per_page=1"

        resp = req.get(url, timeout=15, headers={'User-Agent': 'NEXUS/4.0'})

        if resp.status_code == 200:
            data = resp.json()
            results_list = data.get('results', [])

            if is_name and results_list:
                # Score matches for name search
                best = None
                best_score = 0
                query_lower = str(siret_or_query).lower()
                for co in results_list:
                    co_name = (co.get('nom_complet', '') or '').lower()
                    if co_name == query_lower:
                        score = 100
                    elif query_lower in co_name or co_name in query_lower:
                        score = 80
                    else:
                        cw = set(co_name.split())
                        qw = set(query_lower.split())
                        overlap = {w for w in cw & qw if len(w) > 2}
                        score = min(len(overlap) * 25, 75)
                    if score > best_score:
                        best_score = score
                        best = co
                if best and best_score >= 25:
                    results_list = [best]
                    result['match_score'] = best_score
                else:
                    result['notes'] = 'No matching company found'
                    return result

            if results_list:
                co = results_list[0]
                siege = co.get('siege', {})
                result.update({
                    'status': 'found',
                    'legal_name': co.get('nom_complet', ''),
                    'legal_form': co.get('nature_juridique', ''),
                    'siren': co.get('siren', ''),
                    'siret': siege.get('siret', ''),
                    'creation_date': co.get('date_creation', ''),
                    'activity_main': co.get('activite_principale', ''),
                    'naf_label': co.get('libelle_activite_principale', ''),
                    'employee_range': co.get('tranche_effectif_salarie', ''),
                    'is_hq': True,
                    'street': siege.get('adresse', ''),
                    'postal_code': siege.get('code_postal', ''),
                    'city': siege.get('libelle_commune', ''),
                    'latitude': siege.get('latitude'),
                    'longitude': siege.get('longitude'),
                    'notes': 'From recherche-entreprises.api.gouv.fr',
                })
                return result
        elif resp.status_code == 429:
            time.sleep(3)
            result['notes'] = 'Rate limited'
    except Exception as e:
        result['notes'] = f'API error: {str(e)[:60]}'

    return result


# ── EMAIL INTELLIGENCE ───────────────────────────────────────────

def _run_email_intel(sid, df, config, ws_sid):
    """
    Email-based building lookup:
    1) Extract domain from email
    2) Use domain name to search company registry
    3) Get coordinates from registry
    4) Fetch building footprint from OSM
    """
    import requests as req
    sess = get_or_create_session(sid)

    email_col = None
    for c in df.columns:
        if any(k in c.lower() for k in ['mail', 'email', 'e-mail']):
            email_col = c
            break
    if not email_col:
        safe_emit('processing_error',
                  {'error': f'No email column found. Available: {list(df.columns)}'},
                  ws_sid)
        return

    print(f"[EMAIL] Using column: {email_col}")
    total = len(df)
    results = []
    domain_cache = {}

    FREE_PROVIDERS = {
        'gmail.com', 'yahoo.fr', 'yahoo.com', 'hotmail.com', 'hotmail.fr',
        'outlook.com', 'outlook.fr', 'wanadoo.fr', 'orange.fr', 'free.fr',
        'sfr.fr', 'laposte.net', 'live.fr', 'live.com', 'aol.com',
        'icloud.com', 'protonmail.com', 'gmx.fr', 'gmx.com',
    }

    for idx, row in df.iterrows():
        if sess.get('abort', False):
            break

        progress = (idx / max(total, 1)) * 100
        email = row[email_col]
        company_name = safe_get_column(row, ['company_name', 'Company', 'Name', 'Nom'], '')

        if pd.isna(email) or '@' not in str(email):
            results.append({
                'input_index': idx,
                'original_email': str(email) if not pd.isna(email) else '',
                'original_company': str(company_name),
                'status': 'invalid',
                'notes': 'Invalid email',
            })
            safe_emit('processing_log', {
                'type': 'item_result',
                'data': {'status': 'failed', 'detail': 'Invalid email'},
                'progress': progress
            }, ws_sid)
            time.sleep(0.2)
            continue

        email_str = str(email).strip().lower()
        domain = email_str.split('@')[1] if '@' in email_str else ''

        safe_emit('processing_log', {
            'type': 'item_start',
            'data': {
                'label': 'EMAIL',
                'index': idx + 1,
                'total': total,
                'company': str(company_name)[:40],
                'email': email_str,
                'value': email_str,
            },
            'progress': progress
        }, ws_sid)

        print(f"[EMAIL] [{idx+1}/{total}] {email_str}")

        is_free = domain in FREE_PROVIDERS

        r = {
            'input_index': idx,
            'original_email': email_str,
            'original_company': str(company_name),
            'domain': domain,
            'is_free_provider': is_free,
        }

        # Determine search term: company name > domain name
        search_term = None
        if company_name and str(company_name).strip():
            search_term = str(company_name).strip()
        elif not is_free and domain:
            # Use domain name (e.g., "mfmg" from "mfmg.fr")
            domain_name = domain.split('.')[0]
            if len(domain_name) >= 3:
                search_term = domain_name

        if not search_term:
            r['status'] = 'no_search_term'
            r['notes'] = 'Free email, no company name provided'
            results.append(r)
            safe_emit('processing_log', {
                'type': 'item_result',
                'data': {'status': 'failed', 'detail': f'Free email ({domain}), no company name to search'},
                'progress': progress
            }, ws_sid)
            time.sleep(0.3)
            continue

        # Use cache for repeated search terms
        cache_key = search_term.lower().strip()
        if cache_key not in domain_cache:
            gov_r = _query_govt_api(search_term, is_name=True)
            domain_cache[cache_key] = gov_r
            time.sleep(0.4)  # rate limiting
        else:
            gov_r = domain_cache[cache_key]

        if gov_r.get('status') == 'found':
            r['company_legal_name'] = gov_r.get('legal_name', '')
            r['company_siret'] = gov_r.get('siret', '')
            r['company_siren'] = gov_r.get('siren', '')
            r['company_activity'] = gov_r.get('naf_label', '')
            r['company_street'] = gov_r.get('street', '')
            r['company_city'] = gov_r.get('city', '')
            r['company_postal_code'] = gov_r.get('postal_code', '')

            lat = _safe_float(gov_r.get('latitude'))
            lon = _safe_float(gov_r.get('longitude'))
            r['latitude'] = lat
            r['longitude'] = lon

            if lat is not None and lon is not None:
                print(f"  [EMAIL] Company: {r['company_legal_name'][:30]} at ({lat:.4f}, {lon:.4f})")

                safe_emit('processing_log', {
                    'type': 'item_result',
                    'data': {'status': 'found', 'detail': f"Company: {r['company_legal_name'][:30]}, fetching building..."},
                    'progress': progress
                }, ws_sid)

                bldg = fetch_building_at_coords(lat, lon, radius=120)
                if bldg:
                    r['building_osm_id'] = bldg.get('osm_id')
                    r['building_area_m2'] = round(bldg.get('area_m2', 0), 2)
                    r['building_type'] = bldg.get('building_type', 'unknown')
                    r['building_floors'] = bldg.get('floors')
                    r['status'] = 'success'
                    print(f"  [EMAIL] Building: {r['building_area_m2']}m²")
                else:
                    r['status'] = 'partial'
                    r['notes'] = 'Company found, no building footprint at coords'
                    print(f"  [EMAIL] No building at ({lat:.4f}, {lon:.4f})")
            else:
                r['status'] = 'partial'
                r['notes'] = 'Company found but no coordinates from registry'
                print(f"  [EMAIL] Company found but no coords")
        else:
            r['status'] = 'not_found'
            r['notes'] = f'No company found for "{search_term}"'
            print(f"  [EMAIL] No company for search: {search_term}")

        results.append(r)

        # Emit final result
        detail_parts = [f"Domain: {domain}"]
        if r.get('company_legal_name'):
            detail_parts.append(f"Company: {r['company_legal_name'][:25]}")
        if r.get('building_area_m2'):
            detail_parts.append(f"Area: {r['building_area_m2']}m²")
        if r.get('company_city'):
            detail_parts.append(f"City: {r['company_city']}")
        if r.get('status') == 'not_found':
            detail_parts.append('No match')

        emit_status = 'found' if r.get('building_area_m2') else ('partial' if r.get('company_legal_name') else 'failed')
        safe_emit('processing_log', {
            'type': 'item_result',
            'data': {'status': emit_status, 'detail': ' | '.join(detail_parts)},
            'progress': progress
        }, ws_sid)

        time.sleep(0.4)

    _save_results(sid, results, total, 'email', ws_sid)


# ── EMAIL INTELLIGENCE 2 (Company Search by Email) ───────────────

def _run_email_intel2(sid, df, config, ws_sid):
    """
    Email-based company lookup:
    1) Extract domain from email
    2) If custom domain → use domain name as company search term
    3) If free provider → use company_name column if available
    4) Search recherche-entreprises.api.gouv.fr
    5) Return company info + building if coords available

    Works with EMAIL column only — no other columns required.
    """
    import requests as req
    sess = get_or_create_session(sid)

    email_col = None
    for c in df.columns:
        if any(k in c.lower() for k in ['mail', 'email', 'e-mail']):
            email_col = c
            break
    if not email_col:
        safe_emit('processing_error',
                  {'error': f'No email column found. Available: {list(df.columns)}'},
                  ws_sid)
        return

    print(f"[EMAIL2] Using column: {email_col}")
    total = len(df)
    results = []
    domain_cache = {}

    FREE_PROVIDERS = {
        'gmail.com', 'yahoo.fr', 'yahoo.com', 'hotmail.com', 'hotmail.fr',
        'outlook.com', 'outlook.fr', 'wanadoo.fr', 'orange.fr', 'free.fr',
        'sfr.fr', 'laposte.net', 'live.fr', 'live.com', 'aol.com',
        'icloud.com', 'protonmail.com', 'gmx.fr', 'gmx.com', 'msn.com',
        'bbox.fr', 'numericable.fr', 'neuf.fr', 'club-internet.fr',
        'cegetel.net', 'noos.fr', 'voila.fr', 'aliceadsl.fr',
    }

    for idx, row in df.iterrows():
        if sess.get('abort', False):
            break

        progress = (idx / max(total, 1)) * 100
        email = row[email_col]

        # Try to grab company name if column exists
        company_name = safe_get_column(row, ['company_name', 'Company', 'Name', 'Nom', 'COMPANY', 'company'], '')

        if pd.isna(email) or '@' not in str(email):
            results.append({
                'input_index': idx,
                'original_email': str(email) if not pd.isna(email) else '',
                'original_company': str(company_name),
                'status': 'invalid',
                'notes': 'Invalid email (no @ sign)',
            })
            safe_emit('processing_log', {
                'type': 'item_result',
                'data': {'status': 'failed', 'detail': 'Invalid email'},
                'progress': progress
            }, ws_sid)
            time.sleep(0.2)
            continue

        email_str = str(email).strip().lower()
        domain = email_str.split('@')[1] if '@' in email_str else ''
        domain_root = domain.split('.')[0] if domain else ''
        is_free = domain in FREE_PROVIDERS

        safe_emit('processing_log', {
            'type': 'item_start',
            'data': {
                'label': 'EMAIL',
                'index': idx + 1,
                'total': total,
                'company': str(company_name)[:40] if company_name else '',
                'email': email_str,
                'value': email_str,
            },
            'progress': progress
        }, ws_sid)

        print(f"[EMAIL2] [{idx+1}/{total}] {email_str} | domain={domain} | free={is_free}")

        r = {
            'input_index': idx,
            'original_email': email_str,
            'original_company': str(company_name) if company_name else '',
            'domain': domain,
            'is_free_provider': is_free,
        }

        # ── Build search terms in priority order ──
        search_terms = []

        # Priority 1: custom domain name
        if not is_free and domain_root and len(domain_root) >= 3:
            search_terms.append(('domain', domain_root))

        # Priority 2: company_name column
        if company_name and str(company_name).strip() and len(str(company_name).strip()) >= 2:
            cn = str(company_name).strip()
            if cn.lower() != domain_root.lower():
                search_terms.append(('company_name', cn))
            elif not search_terms:
                search_terms.append(('company_name', cn))

        # Priority 3: email username (last resort)
        if not search_terms:
            username = email_str.split('@')[0] if '@' in email_str else ''
            clean_user = re.sub(r'[._\-\d]+', ' ', username).strip()
            if len(clean_user) >= 4 and clean_user not in ('info', 'contact', 'admin', 'hello', 'bonjour'):
                search_terms.append(('username', clean_user))

        if not search_terms:
            r['status'] = 'not_found'
            r['notes'] = f'Free email ({domain}), no usable search term'
            results.append(r)
            safe_emit('processing_log', {
                'type': 'item_result',
                'data': {'status': 'failed', 'detail': f'Free email ({domain}), cannot identify company'},
                'progress': progress
            }, ws_sid)
            time.sleep(0.3)
            continue

        # ── Try each search term ──
        found = False
        for source, term in search_terms:
            cache_key = term.lower().strip()

            if cache_key in domain_cache:
                gov_r = domain_cache[cache_key]
                print(f"  [EMAIL2] Cache hit for '{term}' ({source})")
            else:
                print(f"  [EMAIL2] Searching: '{term}' (from {source})")
                safe_emit('processing_log', {
                    'type': 'item_result',
                    'data': {'status': 'searching', 'detail': f'Searching: "{term}" ({source})...'},
                    'progress': progress
                }, ws_sid)

                gov_r = _query_govt_api(term, is_name=True)
                domain_cache[cache_key] = gov_r
                time.sleep(0.4)

            if gov_r.get('status') == 'found':
                r['search_term'] = term
                r['search_source'] = source
                r['company_legal_name'] = gov_r.get('legal_name', '')
                r['company_siret'] = gov_r.get('siret', '')
                r['company_siren'] = gov_r.get('siren', '')
                r['company_activity'] = gov_r.get('naf_label', '')
                r['company_street'] = gov_r.get('street', '')
                r['company_city'] = gov_r.get('city', '')
                r['company_postal_code'] = gov_r.get('postal_code', '')
                r['creation_date'] = gov_r.get('creation_date', '')
                r['employee_range'] = gov_r.get('employee_range', '')
                r['match_score'] = gov_r.get('match_score', '')

                lat = _safe_float(gov_r.get('latitude'))
                lon = _safe_float(gov_r.get('longitude'))
                r['latitude'] = lat
                r['longitude'] = lon

                # ── Fetch building ──
                if lat is not None and lon is not None:
                    print(f"  [EMAIL2] Found: {r['company_legal_name'][:30]} at ({lat:.4f}, {lon:.4f})")
                    safe_emit('processing_log', {
                        'type': 'item_result',
                        'data': {'status': 'found', 'detail': f"{r['company_legal_name'][:25]} - fetching building..."},
                        'progress': progress
                    }, ws_sid)

                    bldg = fetch_building_at_coords(lat, lon, radius=120)
                    if bldg:
                        r['building_osm_id'] = bldg.get('osm_id')
                        r['building_area_m2'] = round(bldg.get('area_m2', 0), 2)
                        r['building_type'] = bldg.get('building_type', 'unknown')
                        r['building_floors'] = bldg.get('floors')
                        r['status'] = 'success'
                        print(f"  [EMAIL2] Building: {r['building_area_m2']}m²")
                    else:
                        r['status'] = 'found_no_building'
                        r['notes'] = 'Company found, no building footprint at coordinates'
                        print(f"  [EMAIL2] No building at ({lat:.4f}, {lon:.4f})")
                else:
                    r['status'] = 'found_no_coords'
                    r['notes'] = 'Company found but no coordinates from registry'
                    print(f"  [EMAIL2] Company found, no coords")

                found = True
                break

        if not found:
            r['status'] = 'not_found'
            tried = ', '.join(f'"{t}"' for _, t in search_terms)
            r['notes'] = f'No company found (tried: {tried})'
            print(f"  [EMAIL2] No company found")

        results.append(r)

        # ── Emit final ──
        detail_parts = []
        if r.get('company_legal_name'):
            detail_parts.append(f"Company: {r['company_legal_name'][:25]}")
        if r.get('company_siret'):
            detail_parts.append(f"SIRET: {r['company_siret']}")
        if r.get('company_city'):
            detail_parts.append(f"City: {r['company_city']}")
        if r.get('building_area_m2'):
            detail_parts.append(f"Area: {r['building_area_m2']}m²")
        if not detail_parts:
            detail_parts.append(r.get('notes', 'No data')[:60])

        emit_status = 'found'
        if r.get('status') in ('not_found', 'invalid'):
            emit_status = 'failed'
        elif r.get('status') in ('found_no_building', 'found_no_coords'):
            emit_status = 'partial'

        safe_emit('processing_log', {
            'type': 'item_result',
            'data': {'status': emit_status, 'detail': ' | '.join(detail_parts)},
            'progress': progress
        }, ws_sid)

        time.sleep(0.3)

    _save_results(sid, results, total, 'email2', ws_sid)


def _save_results(sid, results, total, mode, ws_sid):
    if not results:
        safe_emit('processing_complete', {
            'success': False,
            'error': 'No results generated'
        }, ws_sid)
        return

    sess = get_or_create_session(sid)
    results_df = pd.DataFrame(results)
    sess['results_df'] = results_df

    timestamp = time.strftime("%Y%m%d_%H%M%S")
    filename = f'building_results_{mode}_{timestamp}.xlsx'
    filepath = os.path.join(UPLOAD_FOLDER, filename)

    try:
        with pd.ExcelWriter(filepath, engine='openpyxl') as writer:
            results_df.to_excel(writer, sheet_name='Building_Areas', index=False)

            if mode == 'address':
                status_col = results_df.get('status', pd.Series(dtype=str))
                mm_col = results_df.get('matching_method', pd.Series(dtype=str))
                success_count = int((status_col == 'success').sum())
                summary_data = {
                    'Metric': ['Total Companies', 'Success', 'Phone Match',
                               'Email Match', 'Default', 'Failed'],
                    'Value': [
                        total, success_count,
                        int((mm_col == 'phone_match').sum()),
                        int((mm_col == 'email_match').sum()),
                        int((mm_col == 'default').sum()),
                        total - success_count,
                    ]
                }
            elif mode == 'phone':
                found = int(results_df['osm_id'].notna().sum()) if 'osm_id' in results_df.columns else 0
                summary_data = {
                    'Metric': ['Total Phones', 'Found', 'Not Found'],
                    'Value': [total, found, total - found]
                }
            elif mode in ('siret', 'namesearch'):
                status_col = results_df.get('status', pd.Series(dtype=str))
                found = int((status_col == 'found').sum())
                with_bldg = int(results_df['building_area_m2'].notna().sum()) if 'building_area_m2' in results_df.columns else 0
                summary_data = {
                    'Metric': ['Total Queries', 'Company Found', 'With Building', 'Not Found', 'Invalid'],
                    'Value': [
                        total, found, with_bldg,
                        int((status_col == 'not_found').sum()),
                        int((status_col == 'invalid').sum()),
                    ]
                }
            elif mode == 'email':
                status_col = results_df.get('status', pd.Series(dtype=str))
                with_bldg = int(results_df['building_area_m2'].notna().sum()) if 'building_area_m2' in results_df.columns else 0
                with_company = int(results_df['company_legal_name'].notna().sum()) if 'company_legal_name' in results_df.columns else 0
                summary_data = {
                    'Metric': ['Total Emails', 'Company Found', 'With Building',
                               'Not Found', 'Invalid'],
                    'Value': [
                        total, with_company, with_bldg,
                        int((status_col == 'not_found').sum()) + int((status_col == 'no_search_term').sum()),
                        int((status_col == 'invalid').sum()),
                    ]
                }
            elif mode == 'email2':
                status_col = results_df.get('status', pd.Series(dtype=str))
                with_bldg = int(results_df['building_area_m2'].notna().sum()) if 'building_area_m2' in results_df.columns else 0
                with_company = int(results_df['company_legal_name'].notna().sum()) if 'company_legal_name' in results_df.columns else 0
                summary_data = {
                    'Metric': ['Total Emails', 'Company Found', 'With Building',
                               'No Building', 'Not Found', 'Invalid'],
                    'Value': [
                        total, with_company, with_bldg,
                        int((status_col.isin(['found_no_building', 'found_no_coords'])).sum()),
                        int((status_col == 'not_found').sum()),
                        int((status_col == 'invalid').sum()),
                    ]
                }
            else:
                status_col = results_df.get('status', pd.Series(dtype=str))
                found = int((status_col.isin(['found', 'success', 'analyzed'])).sum())
                summary_data = {
                    'Metric': ['Total', 'Found/Success', 'Failed'],
                    'Value': [total, found, total - found]
                }

            pd.DataFrame(summary_data).to_excel(writer, sheet_name='Summary', index=False)

        style_excel_file(filepath)
        sess['output_file'] = filepath

        # Preview
        preview_df = results_df.head(20).copy()
        for col in preview_df.columns:
            preview_df[col] = preview_df[col].apply(
                lambda x: str(x) if not isinstance(x, (str, int, float, type(None))) else x
            )
        preview = preview_df.fillna('').to_dict(orient='records')

        if mode == 'address':
            status_col = results_df.get('status', pd.Series(dtype=str))
            success_count = int((status_col == 'success').sum())
            avg_area = 0
            if 'building_area_m2' in results_df.columns:
                valid = pd.to_numeric(results_df['building_area_m2'], errors='coerce').dropna()
                if len(valid) > 0:
                    avg_area = float(valid.mean())
            stats = {
                'total': total,
                'success': success_count,
                'failed': total - success_count,
                'avg_area': round(avg_area, 1),
            }
        elif mode == 'phone':
            stats = {
                'total': total,
                'found': int(results_df['osm_id'].notna().sum()) if 'osm_id' in results_df.columns else 0,
            }
        elif mode in ('siret', 'namesearch'):
            status_col = results_df.get('status', pd.Series(dtype=str))
            found = int((status_col == 'found').sum())
            with_bldg = int(results_df['building_area_m2'].notna().sum()) if 'building_area_m2' in results_df.columns else 0
            stats = {'total': total, 'found': found, 'with_building': with_bldg,
                     'not_found': total - found}
        elif mode == 'email':
            status_col = results_df.get('status', pd.Series(dtype=str))
            success = int((status_col == 'success').sum())
            partial = int((status_col == 'partial').sum())
            with_bldg = int(results_df['building_area_m2'].notna().sum()) if 'building_area_m2' in results_df.columns else 0
            stats = {'total': total, 'success': success, 'partial': partial,
                     'with_building': with_bldg,
                     'invalid': int((status_col == 'invalid').sum())}
        elif mode == 'email2':
            status_col = results_df.get('status', pd.Series(dtype=str))
            found = int(results_df['company_legal_name'].notna().sum()) if 'company_legal_name' in results_df.columns else 0
            with_bldg = int(results_df['building_area_m2'].notna().sum()) if 'building_area_m2' in results_df.columns else 0
            partial = int((status_col.isin(['found_no_building', 'found_no_coords'])).sum())
            not_found = int((status_col == 'not_found').sum())
            stats = {'total': total, 'found': found, 'with_building': with_bldg,
                     'partial': partial, 'not_found': not_found}
        else:
            stats = {'total': total}

        print(f"[SAVE] {filepath} | stats={stats}")

        safe_emit('processing_complete', {
            'success': True,
            'filename': filename,
            'preview': preview,
            'stats': stats,
            'mode': mode
        }, ws_sid)

    except Exception as e:
        print(f"[SAVE] Error: {e}")
        import traceback
        traceback.print_exc()
        safe_emit('processing_complete', {
            'success': False,
            'error': str(e)
        }, ws_sid)



# ── PHONE GATHER (Bulk Maps Bridge) ──────────────────────────────

def _run_phone_gather(sid, df, config, ws_sid):
    sess = get_or_create_session(sid)

    addr_col = None
    for c in df.columns:
        if any(k in c.lower() for k in ['address', 'adresse', 'street', 'location']):
            addr_col = c
            break
            
    name_col = None
    for c in df.columns:
        if any(k in c.lower() for k in ['company_name', 'company', 'name', 'nom']):
            name_col = c
            break
            
    if not addr_col:
        safe_emit('processing_error', {'error': f'No address column found. Available: {list(df.columns)}'}, ws_sid)
        return

    total = len(df)
    results = []
    
    # IMPORT the new init function
    from extractor_engine import google_maps_bridge_search, init_maps_driver

    # 🚀 INITIALIZE PERSISTENT BROWSER ONCE 🚀
    safe_emit('processing_log', {
        'type': 'scanning',
        'data': {'detail': 'Initializing persistent Chrome engine. Stand by...'},
        'progress': 0
    }, ws_sid)
    
    persistent_driver = None
    try:
        persistent_driver = init_maps_driver()
        
        for idx, row in df.iterrows():
            if sess.get('abort', False):
                break

            progress = (idx / max(total, 1)) * 100
            address = str(row[addr_col]).strip() if pd.notna(row[addr_col]) else ""
            company = str(row[name_col]).strip() if name_col and pd.notna(row[name_col]) else ""

            if not address and not company:
                continue

            display_val = address[:60] if address else company[:60]
            safe_emit('processing_log', {
                'type': 'item_start',
                'data': {'label': 'ADDRESS', 'index': idx + 1, 'total': total, 'value': display_val},
                'progress': progress
            }, ws_sid)

            search_query = address if address else company

            try:
                # PASSTHROUGH the persistent driver to bypass spin-up times
                found_items = google_maps_bridge_search(search_query, mode='all', driver=persistent_driver)
                
                has_phone = any(item.get('phone') and item.get('phone') != 'N/A' for item in found_items) if found_items else False
                
                # Fallback logic
                if not has_phone and company and company.lower() not in str(address).lower():
                    fallback_query = f"{company} {address}".strip()
                    safe_emit('processing_log', {
                        'type': 'scanning',
                        'data': {'detail': f'Missing phone. Retrying with Company Name: {company[:30]}...'},
                        'progress': progress
                    }, ws_sid)
                    
                    fallback_items = google_maps_bridge_search(fallback_query, mode='all', driver=persistent_driver)
                    
                    fallback_has_phone = any(item.get('phone') and item.get('phone') != 'N/A' for item in fallback_items) if fallback_items else False
                    if fallback_items and (fallback_has_phone or not found_items):
                        found_items = fallback_items
                        for item in found_items:
                            item['notes'] = item.get('notes', '') + " (Fallback: Name+Address used)"
                
                if found_items:
                    for item in found_items:
                        item['input_address'] = address
                        if company:
                            item['input_company'] = company
                        item['group_index'] = idx
                        results.append(item)
                        
                    safe_emit('processing_log', {
                        'type': 'item_result',
                        'data': {'status': 'found', 'detail': f"Extracted {len(found_items)} business cards", 'count': len(found_items)},
                        'progress': progress
                    }, ws_sid)
                else:
                    safe_emit('processing_log', {
                        'type': 'item_result',
                        'data': {'status': 'failed', 'detail': 'No entities found in Google Maps'},
                        'progress': progress
                    }, ws_sid)
            except Exception as e:
                safe_emit('processing_log', {
                    'type': 'item_result',
                    'data': {'status': 'failed', 'detail': f'Scraper Error: {str(e)[:40]}'},
                    'progress': progress
                }, ws_sid)
                
    finally:
        # 🛑 KILL BROWSER ONLY WHEN THE WHOLE EXCEL FILE IS DONE 🛑
        if persistent_driver:
            persistent_driver.quit()
            
    _save_phone_gather_results(sid, results, total, ws_sid)


def _save_phone_gather_results(sid, results, total_input_rows, ws_sid):
    if not results:
        safe_emit('processing_complete', {'success': False, 'error': 'No results generated'}, ws_sid)
        return

    sess = get_or_create_session(sid)
    
    # Process results to insert an empty row between different addresses
    formatted_data = []
    current_group = None
    
    for r in results:
        if current_group is not None and r['group_index'] != current_group:
            # Insert empty row separator
            empty_row = {k: "" for k in r.keys()}
            empty_row['group_index'] = -1 # identifier for empty row
            formatted_data.append(empty_row)
            
        formatted_data.append(r)
        current_group = r['group_index']

    df_export = pd.DataFrame(formatted_data)
    
    # Store group index for openpyxl styling, then drop it so it doesn't show in the file
    group_indexes = df_export['group_index'].tolist() if 'group_index' in df_export.columns else []
    if 'group_index' in df_export.columns:
        df_export.drop(columns=['group_index'], inplace=True)
        
    sess['results_df'] = df_export

    timestamp = time.strftime("%Y%m%d_%H%M%S")
    filename = f'phone_gather_results_{timestamp}.xlsx'
    filepath = os.path.join(UPLOAD_FOLDER, filename)

    try:
        with pd.ExcelWriter(filepath, engine='openpyxl') as writer:
            df_export.to_excel(writer, sheet_name='Maps_Gathered', index=False)
            
            # --- CUSTOM STYLING ---
            worksheet = writer.sheets['Maps_Gathered']
            from openpyxl.styles import PatternFill, Font, Alignment, Border, Side
            from openpyxl.utils import get_column_letter
            
            # 1. Column headers: Degradation / unique color per column
            header_colors = [
                'FF6B6B', '4ECDC4', '45B7D1', '96CEB4', 'FFEAA7', 'DDA0DD',
                'FFB347', 'FF8C94', 'A8E6CF', 'FFD3B6', 'D4A5A5', '9B59B6'
            ]
            for col_idx in range(1, worksheet.max_column + 1):
                color = header_colors[(col_idx - 1) % len(header_colors)]
                cell = worksheet.cell(row=1, column=col_idx)
                cell.fill = PatternFill(start_color=color, end_color=color, fill_type='solid')
                cell.font = Font(bold=True, color='FFFFFF', size=11)
                cell.alignment = Alignment(horizontal='center', vertical='center')
                col_letter = get_column_letter(col_idx)
                worksheet.column_dimensions[col_letter].width = 30 # Slightly wider for clarity
                
            # 2. Row styling: Unique pastel color per address block, and empty rows
            pastel_colors = [
                'FFF0F0', 'F0FFF0', 'F0F8FF', 'FFF5E6', 'F8F0FF', 'FFFFF0', 'F5FFFA', 'FFE4E1'
            ]
            
            color_pointer = 0
            
            for row_idx in range(2, worksheet.max_row + 1):
                list_idx = row_idx - 2
                g_id = group_indexes[list_idx]
                
                if g_id == -1:
                    # It's an empty separator row
                    for col_idx in range(1, worksheet.max_column + 1):
                        cell = worksheet.cell(row=row_idx, column=col_idx)
                        cell.fill = PatternFill(start_color='FFFFFF', end_color='FFFFFF', fill_type='solid')
                        cell.border = Border() # No borders
                    # Advance to the next color for the next block
                    color_pointer = (color_pointer + 1) % len(pastel_colors)
                else:
                    bg_color = pastel_colors[color_pointer]
                    for col_idx in range(1, worksheet.max_column + 1):
                        cell = worksheet.cell(row=row_idx, column=col_idx)
                        cell.fill = PatternFill(start_color=bg_color, end_color=bg_color, fill_type='solid')
                        cell.alignment = Alignment(horizontal='left', vertical='center')
                        cell.border = Border(
                            left=Side(style='thin', color='DDDDDD'),
                            right=Side(style='thin', color='DDDDDD'),
                            top=Side(style='thin', color='DDDDDD'),
                            bottom=Side(style='thin', color='DDDDDD')
                        )
                        
        sess['output_file'] = filepath

        # Create a preview for the UI (filter out the empty rows we injected)
        preview_df = df_export[df_export['input_address'] != ""].head(20).copy()
        for col in preview_df.columns:
            preview_df[col] = preview_df[col].apply(lambda x: str(x) if not pd.isna(x) else "")
        preview = preview_df.fillna('').to_dict(orient='records')

        stats = {
            'total': total_input_rows,
            'found': len([r for r in results if r.get('status') == 'found'])
        }

        print(f"[SAVE] Phone Gather saved to {filepath} | Cards Extracted: {stats['found']}")

        safe_emit('processing_complete', {
            'success': True,
            'filename': filename,
            'preview': preview,
            'stats': stats,
            'mode': 'phonegather'
        }, ws_sid)

    except Exception as e:
        print(f"[SAVE] Error: {e}")
        safe_emit('processing_complete', {'success': False, 'error': str(e)}, ws_sid)


# ── PHASE 2: PHONE GATHER ENHANCE ────────────────────────────

@socketio.on('phonegather_enhance')
def handle_phonegather_enhance(data):
    sid = data.get('sid', '')
    ws_sid = request.sid
    sess = get_or_create_session(sid)
    
    df = sess.get('results_df')
    if df is None or df.empty:
        safe_emit('enhance_complete', {'success': False, 'error': 'No gathered data found in memory. Run Phase 1 first.'}, ws_sid)
        return
        
    threading.Thread(target=_run_enhance, args=(sid, df, ws_sid), daemon=True).start()

def _run_enhance(sid, df, ws_sid):
    from extractor_engine import enhance_maps_card, fetch_building_at_coords
    import time
    
    total = len(df)
    enhanced_data = []
    
    for idx, row in df.iterrows():
        progress = (idx / max(total, 1)) * 100
        row_dict = row.to_dict()
        
        # Keep empty spacer rows formatting intact
        if row_dict.get('group_index') == -1 or not str(row_dict.get('company_name', '')).strip():
            enhanced_data.append(row_dict)
            continue
            
        name = str(row_dict.get('company_name', '')).strip()
        address = str(row_dict.get('address', '')).strip()
        
        safe_emit('enhance_progress', {'pct': progress}, ws_sid)
        
        # 1. EMIT SCANNING START INSTANTLY
        safe_emit('enhance_log', {'html': f"<div class='terminal-line system'>[ENHANCE] Scanning: {name[:40]}...</div>"}, ws_sid)
        
        # Search for SIRET
        siret, lat, lon = enhance_maps_card(name, address)
        
        if siret and siret != "N/A":
            # 2. EMIT SIRET INSTANTLY
            safe_emit('enhance_log', {'html': f"<div class='terminal-line system'>&nbsp;&nbsp;↳ Found SIRET: <span style='color: var(--accent-yellow); font-weight: bold;'>{siret}</span></div>"}, ws_sid)
            
            row_dict['SIRET'] = siret
            row_dict['latitude'] = lat
            row_dict['longitude'] = lon
            
            # Fetch Area Using Coords
            if lat and lon:
                # 3. EMIT OVERPASS PING
                safe_emit('enhance_log', {'html': f"<div class='terminal-line system' style='color: var(--text-dim);'>&nbsp;&nbsp;↳ Querying Overpass API for geometry...</div>"}, ws_sid)
                
                try:
                    area_info = fetch_building_at_coords(lat, lon)
                    if area_info is not None:
                        area = area_info.get('building_area_m2')
                        if area:
                            # 4. EMIT AREA SUCCESS
                            safe_emit('enhance_log', {'html': f"<div class='terminal-line system'>&nbsp;&nbsp;↳ <span style='color: var(--text-dim);'>No building polygon found within 25m.</span></div>"}, ws_sid)
                            row_dict['area_m2'] = area
                        else:
                            row_dict['area_m2'] = "N/A"
                            safe_emit('enhance_log', {'html': f"<div class='terminal-line system'>&nbsp;&nbsp;↳ <span style='color: var(--text-dim);'>No building polygon found within 25m.</span></div>"}, ws_sid)
                    else:
                        row_dict['area_m2'] = "N/A"
                        safe_emit('enhance_log', {'html': f"<div class='terminal-line system'>&nbsp;&nbsp;↳ <span style='color: var(--text-dim);'>No building polygon found within 25m.</span></div>"}, ws_sid)
                except Exception as e:
                    row_dict['area_m2'] = "N/A"
                    safe_emit('enhance_log', {'html': f"<div class='terminal-line system'>&nbsp;&nbsp;↳ <span style='color: var(--text-dim);'>Overpass Error: {str(e)[:30]}</span></div>"}, ws_sid)
        else:
            row_dict['SIRET'] = "N/A"
            row_dict['area_m2'] = "N/A"
            safe_emit('enhance_log', {'html': f"<div class='terminal-line system'>&nbsp;&nbsp;↳ <span style='color: var(--text-dim);'>No SIRET matched in Gov DB.</span></div>"}, ws_sid)
            
        enhanced_data.append(row_dict)
        
        # 🛑 CRITICAL FIX: The Rate Limiter 🛑
        # Pause for 1.5 seconds so Overpass and Gov APIs don't block your IP
        time.sleep(1.5)
        
    safe_emit('enhance_progress', {'pct': 100}, ws_sid)
    _save_enhanced_results(sid, enhanced_data, ws_sid)


    

def _save_enhanced_results(sid, results, ws_sid):
    sess = get_or_create_session(sid)
    df_export = pd.DataFrame(results)
    
    group_indexes = df_export['group_index'].tolist() if 'group_index' in df_export.columns else []
    if 'group_index' in df_export.columns:
        df_export.drop(columns=['group_index'], inplace=True)
        
    timestamp = time.strftime("%Y%m%d_%H%M%S")
    filename = f'phone_gather_enhanced_{timestamp}.xlsx'
    filepath = os.path.join(UPLOAD_FOLDER, filename)

    try:
        with pd.ExcelWriter(filepath, engine='openpyxl') as writer:
            df_export.to_excel(writer, sheet_name='Enhanced_Data', index=False)
            
            worksheet = writer.sheets['Enhanced_Data']
            from openpyxl.styles import PatternFill, Font, Alignment, Border, Side
            from openpyxl.utils import get_column_letter
            
            # Repaint Headers
            header_colors = ['FF6B6B', '4ECDC4', '45B7D1', '96CEB4', 'FFEAA7', 'DDA0DD', 'FFB347', 'FF8C94', 'A8E6CF', 'FFD3B6', 'D4A5A5', '9B59B6']
            for col_idx in range(1, worksheet.max_column + 1):
                color = header_colors[(col_idx - 1) % len(header_colors)]
                cell = worksheet.cell(row=1, column=col_idx)
                cell.fill = PatternFill(start_color=color, end_color=color, fill_type='solid')
                cell.font = Font(bold=True, color='FFFFFF', size=11)
                cell.alignment = Alignment(horizontal='center', vertical='center')
                worksheet.column_dimensions[get_column_letter(col_idx)].width = 30
                
            # Repaint Blocks
            pastel_colors = ['FFF0F0', 'F0FFF0', 'F0F8FF', 'FFF5E6', 'F8F0FF', 'FFFFF0', 'F5FFFA', 'FFE4E1']
            color_pointer = 0
            
            for row_idx in range(2, worksheet.max_row + 1):
                list_idx = row_idx - 2
                
                # --- THE FIX: Safe Index Extraction ---
                if list_idx < len(group_indexes):
                    g_id = group_indexes[list_idx]
                else:
                    # Fallback: Check if the row is visually empty (spacer row)
                    is_empty = not str(worksheet.cell(row=row_idx, column=1).value or "").strip()
                    g_id = -1 if is_empty else 0
                # --------------------------------------
                
                if g_id == -1:
                    for col_idx in range(1, worksheet.max_column + 1):
                        worksheet.cell(row=row_idx, column=col_idx).fill = PatternFill(start_color='FFFFFF', end_color='FFFFFF', fill_type='solid')
                        worksheet.cell(row=row_idx, column=col_idx).border = Border()
                    color_pointer = (color_pointer + 1) % len(pastel_colors)
                else:
                    bg_color = pastel_colors[color_pointer]
                    for col_idx in range(1, worksheet.max_column + 1):
                        cell = worksheet.cell(row=row_idx, column=col_idx)
                        cell.fill = PatternFill(start_color=bg_color, end_color=bg_color, fill_type='solid')
                        cell.border = Border(left=Side(style='thin', color='DDDDDD'), right=Side(style='thin', color='DDDDDD'), top=Side(style='thin', color='DDDDDD'), bottom=Side(style='thin', color='DDDDDD'))
                        
        sess['output_file'] = filepath

        safe_emit('enhance_complete', {
            'success': True,
            'filename': filename
        }, ws_sid)

    except Exception as e:
        safe_emit('enhance_complete', {'success': False, 'error': str(e)}, ws_sid)




# ── SPECIFIC LOOKUP (Lead Generation) ────────────────────────────

@socketio.on('start_specific_lookup')
def handle_specific_lookup(data):
    sid = data.get('sid', '')
    depts_str = data.get('departments', '')
    ws_sid = request.sid
    
    depts = [d.strip() for d in depts_str.replace(';', ',').split(',') if d.strip()]
    if not depts:
        safe_emit('processing_error', {'error': 'No departments provided.'}, ws_sid)
        return
        
    threading.Thread(target=_run_specific_lookup, args=(sid, depts, ws_sid), daemon=True).start()

def _run_specific_lookup(sid, depts, ws_sid):
    from extractor_engine import fetch_syndics_by_department, process_and_filter_syndics
    sess = get_or_create_session(sid)
    
    all_raw_data = []
    total_depts = len(depts)
    
    for idx, dept in enumerate(depts):
        if sess.get('abort', False): break
        progress = (idx / max(total_depts, 1)) * 100
        
        safe_emit('processing_log', {
            'type': 'item_start',
            'data': {'label': 'DEPARTMENT', 'index': idx + 1, 'total': total_depts, 'value': dept},
            'progress': progress
        }, ws_sid)
        
        safe_emit('processing_log', {
            'type': 'scanning', 'data': {'detail': f'Fetching NAF 68.32A for Dept {dept}...'}, 'progress': progress
        }, ws_sid)
        
        dept_data = fetch_syndics_by_department(dept)
        all_raw_data.extend(dept_data)
        
        safe_emit('processing_log', {
            'type': 'item_result',
            'data': {'status': 'found', 'detail': f'Extracted {len(dept_data)} raw entities', 'count': len(dept_data)},
            'progress': progress
        }, ws_sid)
        
    safe_emit('processing_log', {
        'type': 'scanning', 'data': {'detail': 'Applying High Priority Keyword Filters & Formatting...'}, 'progress': 95
    }, ws_sid)
    
    final_data = process_and_filter_syndics(all_raw_data)
    
    # Save Results
    df_export = pd.DataFrame(final_data)
    timestamp = time.strftime("%Y%m%d_%H%M%S")
    #filename = f'specific_lookup_{timestamp}.xlsx'
    username = session.get('username', 'guest')
    filename = f'specific_lookup_{username}_{timestamp}.xlsx'
    filepath = os.path.join(UPLOAD_FOLDER, filename)
    
    with pd.ExcelWriter(filepath, engine='openpyxl') as writer:
        df_export.to_excel(writer, sheet_name='Leads', index=False)
        worksheet = writer.sheets['Leads']
        from openpyxl.styles import PatternFill, Font
        from openpyxl.utils import get_column_letter
        for col_idx in range(1, worksheet.max_column + 1):
            cell = worksheet.cell(row=1, column=col_idx)
            cell.fill = PatternFill(start_color='8B5CF6', end_color='8B5CF6', fill_type='solid') # Purple header
            cell.font = Font(bold=True, color='FFFFFF')
            worksheet.column_dimensions[get_column_letter(col_idx)].width = 30
            
    priority_count = len(df_export[df_export['Lead_Quality'] == 'HIGH PRIORITY']) if not df_export.empty else 0
    stats = {'total': len(all_raw_data), 'found': len(final_data), 'priority': priority_count}
    preview = df_export.head(20).fillna('').to_dict(orient='records') if not df_export.empty else []
    
    safe_emit('processing_complete', {
        'success': True, 'filename': filename, 'preview': preview, 'stats': stats, 'mode': 'specificlookup'
    }, ws_sid)


# ── SYNDIC FILTER (Offline Lead Sorter) ────────────────────────────

@socketio.on('start_syndic_filter')
def handle_syndic_filter(data):
    sid = data.get('sid', '')
    ws_sid = request.sid
    
    sess = get_or_create_session(sid)
    if 'df' not in sess or sess['df'] is None:
        safe_emit('processing_error', {'error': 'No file detected. Please upload an Excel/CSV file first.'}, ws_sid)
        return
        
    threading.Thread(target=_run_syndic_filter, args=(sid, ws_sid), daemon=True).start()

def _run_syndic_filter(sid, ws_sid):
    from extractor_engine import apply_syndic_filter
    sess = get_or_create_session(sid)
    df = sess['df'].copy()
    total_rows = len(df)
    
    safe_emit('processing_log', {
        'type': 'scanning', 'data': {'detail': f'Scanning {total_rows} rows for Syndic keywords...'}, 'progress': 50
    }, ws_sid)
    
    # 1. Apply the filter
    df_filtered = apply_syndic_filter(df)
    
    # 2. Save Results
    timestamp = time.strftime("%Y%m%d_%H%M%S")
    filename = f'syndic_filter_{timestamp}.xlsx'
    filepath = os.path.join(UPLOAD_FOLDER, filename)
    
    with pd.ExcelWriter(filepath, engine='openpyxl') as writer:
        df_filtered.to_excel(writer, sheet_name='Filtered_Leads', index=False)
        worksheet = writer.sheets['Filtered_Leads']
        from openpyxl.styles import PatternFill, Font
        from openpyxl.utils import get_column_letter
        for col_idx in range(1, worksheet.max_column + 1):
            cell = worksheet.cell(row=1, column=col_idx)
            cell.fill = PatternFill(start_color='10B981', end_color='10B981', fill_type='solid') # Green Header
            cell.font = Font(bold=True, color='FFFFFF')
            worksheet.column_dimensions[get_column_letter(col_idx)].width = 25
            
    priority_count = len(df_filtered[df_filtered['Lead_Quality'] == 'HIGH PRIORITY']) if not df_filtered.empty else 0
    stats = {'total': total_rows, 'found': priority_count, 'standard': total_rows - priority_count}
    preview = df_filtered.head(20).fillna('').to_dict(orient='records') if not df_filtered.empty else []
    
    safe_emit('processing_complete', {
        'success': True, 'filename': filename, 'preview': preview, 'stats': stats, 'mode': 'syndicfilter'
    }, ws_sid)


# Add this event handler with your other socketio.on decorators
@socketio.on('calculate_siret_distances')
def handle_distance_measure(data):
    ws_sid = request.sid
    sirets = data.get('sirets', [])
    
    try:
        # Run the engine function
        distances = calculate_pairwise_distances(sirets)
        
        # Emit results back to the client
        emit('distance_measure_complete', {
            'success': True,
            'results': distances
        }, room=ws_sid)
        
    except Exception as e:
        emit('distance_measure_complete', {
            'success': False,
            'error': str(e)
        }, room=ws_sid)



# ── Main ─────────────────────────────────────────────────────────
if __name__ == '__main__':
    print("=" * 60)
    print("  NEXUS Building Area Extractor")
    print("  http://127.0.0.1:5000")
    print("  Mode: threading (Windows compatible)")
    print("=" * 60)

    # Auto-open browser when running as exe
    if getattr(sys, 'frozen', False):
        def open_browser():
            time.sleep(1.5)
            webbrowser.open('http://127.0.0.1:5000')
        threading.Thread(target=open_browser, daemon=True).start()

    socketio.run(
        app,
        host='127.0.0.1',
        port=5000,
        debug=False,
        allow_unsafe_werkzeug=True
    )

