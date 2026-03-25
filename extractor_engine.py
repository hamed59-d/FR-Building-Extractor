"""
NEXUS Building Area Extractor - Core Engine v4
Added: fetch_building_at_coords for reuse across all modules
"""

import pandas as pd
import requests
import time
import json
import numpy as np
import re
import math
import random
import io
import xml.etree.ElementTree as ET
from shapely.geometry import Point, Polygon
import shapely.geometry as sg
import warnings
warnings.filterwarnings('ignore')
from math import radians, cos, sin, asin, sqrt
import itertools

USER_AGENT = "CompanyAreaExtractor/4.0 (NEXUS-Flask)"

# --- Add these to your imports ---
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from webdriver_manager.chrome import ChromeDriverManager
import urllib


# ═══════════════════════════════════════════════════════════════════
#  PHONE NUMBER UTILITIES
# ═══════════════════════════════════════════════════════════════════

def normalize_french_phone(raw):
    if not raw or pd.isna(raw):
        return None
    
    s = str(raw).strip()
    cleaned = re.sub(r'[^\d+]', '', s)
    digits = re.sub(r'\D', '', cleaned)
    
    if len(digits) < 9:
        return None
    
    if digits.startswith('0033'):
        digits = '0' + digits[4:]
    elif digits.startswith('33') and len(digits) >= 11:
        digits = '0' + digits[2:]
    elif digits.startswith('33') and len(digits) == 11:
        digits = '0' + digits[2:]
    
    if len(digits) == 9 and digits[0] != '0':
        digits = '0' + digits
    
    if len(digits) >= 10:
        digits = digits[:10]
    
    if len(digits) == 10 and digits[0] == '0':
        return digits
    
    return None


def extract_all_phones(raw):
    if not raw or pd.isna(raw):
        return []
    
    raw_str = str(raw).strip()
    parts = re.split(r'[/]{1,2}', raw_str)
    
    phones = []
    for part in parts:
        part = part.strip()
        if not part:
            continue
        norm = normalize_french_phone(part)
        if norm:
            phones.append(norm)
    
    seen = set()
    unique = []
    for p in phones:
        if p not in seen:
            seen.add(p)
            unique.append(p)
    
    return unique


def phones_match(phone_a, phone_b):
    norm_a = normalize_french_phone(phone_a)
    norm_b = normalize_french_phone(phone_b)
    
    if not norm_a or not norm_b:
        da = re.sub(r'\D', '', str(phone_a or ''))
        db = re.sub(r'\D', '', str(phone_b or ''))
        if len(da) >= 9 and len(db) >= 9:
            return da[-9:] == db[-9:]
        return False
    
    return norm_a[-9:] == norm_b[-9:]


def build_overpass_phone_regex(phone_10digit):
    if not phone_10digit or len(phone_10digit) != 10:
        return None
    
    sig = phone_10digit[1:]
    parts = []
    for d in sig:
        parts.append(d)
    
    digit_pattern = '[^0-9]{0,3}'.join(parts)
    regex = digit_pattern
    
    return regex


# ═══════════════════════════════════════════════════════════════════
#  OVERPASS QUERY HELPER
# ═══════════════════════════════════════════════════════════════════

def overpass_query(query_str, timeout=45, max_retries=3):
    url = "https://overpass-api.de/api/interpreter"
    for attempt in range(max_retries):
        try:
            resp = requests.post(
                url,
                data={'data': query_str},
                timeout=timeout,
                headers={'User-Agent': USER_AGENT}
            )
            if resp.status_code == 200:
                return resp.json().get('elements', [])
            elif resp.status_code == 429:
                wait = (2 ** attempt) * 3 + random.uniform(2, 5)
                print(f"  [OVERPASS] Rate limited (429). Waiting {wait:.0f}s...")
                time.sleep(wait)
            elif resp.status_code >= 500:
                wait = (2 ** attempt) * 2 + random.uniform(1, 3)
                print(f"  [OVERPASS] Server error {resp.status_code}. Retrying in {wait:.0f}s...")
                time.sleep(wait)
            else:
                print(f"  [OVERPASS] HTTP {resp.status_code}")
                break
        except requests.exceptions.Timeout:
            print(f"  [OVERPASS] Timeout (attempt {attempt+1}/{max_retries})")
            time.sleep(3 * (attempt + 1))
        except Exception as e:
            print(f"  [OVERPASS] Exception: {e}")
            time.sleep(2)
    return []


# ═══════════════════════════════════════════════════════════════════
#  BUILDING FETCH AT COORDINATES (shared utility for all modules)
# ═══════════════════════════════════════════════════════════════════

def fetch_building_at_coords(lat, lon, radius=100):
    """
    Fetch the building footprint at given coordinates from OSM.
    Returns dict with osm_id, area_m2, building_type, floors, or None.
    """
    query = f"""
    [out:json][timeout:25];
    (
      way["building"](around:{radius},{lat},{lon});
    );
    out body;
    >;
    out skel qt;
    """
    elements = overpass_query(query, timeout=30, max_retries=2)
    if not elements:
        return None

    nodes = {}
    for el in elements:
        if el['type'] == 'node':
            nodes[el['id']] = (el['lon'], el['lat'])

    buildings = []
    for el in elements:
        if el['type'] == 'way' and 'building' in el.get('tags', {}):
            coords = []
            for nid in el.get('nodes', []):
                if nid in nodes:
                    coords.append(nodes[nid])
            if len(coords) >= 3:
                if coords[0] != coords[-1]:
                    coords.append(coords[0])
                try:
                    poly = Polygon(coords)
                    if not poly.is_valid:
                        continue
                    m_lat = 111319.488
                    m_lon = m_lat * np.cos(np.radians(lat))
                    area_m2 = abs(poly.area) * m_lat * m_lon

                    tags = el.get('tags', {})
                    floors = tags.get('building:levels')
                    if floors:
                        try:
                            floors = int(float(floors))
                        except (ValueError, TypeError):
                            floors = None

                    buildings.append({
                        'osm_id': el['id'],
                        'polygon': poly,
                        'area_m2': area_m2,
                        'tags': tags,
                        'building_type': tags.get('building', 'yes'),
                        'floors': floors,
                        'distance': Point(lon, lat).distance(poly.centroid)
                    })
                except Exception:
                    pass

    if not buildings:
        return None

    # Check containment first
    target = Point(lon, lat)
    for b in buildings:
        if b['polygon'].contains(target):
            return b

    # Fall back to nearest
    return min(buildings, key=lambda b: b['distance'])


# ═══════════════════════════════════════════════════════════════════
#  PHONE-BASED POI SEARCH (used by Address Processing)
# ═══════════════════════════════════════════════════════════════════

def find_osm_poi_by_phone_near(phone_raw, lat, lon, radius=1000):
    phones = extract_all_phones(phone_raw)
    if not phones:
        return []
    
    all_results = []
    seen_ids = set()
    
    for phone in phones:
        regex = build_overpass_phone_regex(phone)
        if not regex:
            continue
        
        query = f"""
        [out:json][timeout:25];
        (
          node["phone"~"{regex}"](around:{radius},{lat},{lon});
          way["phone"~"{regex}"](around:{radius},{lat},{lon});
          node["contact:phone"~"{regex}"](around:{radius},{lat},{lon});
          way["contact:phone"~"{regex}"](around:{radius},{lat},{lon});
          node["mobile"~"{regex}"](around:{radius},{lat},{lon});
          way["mobile"~"{regex}"](around:{radius},{lat},{lon});
        );
        out body geom;
        """
        
        print(f"  [POI-PHONE] Searching for {phone} within {radius}m of ({lat:.4f},{lon:.4f})")
        elements = overpass_query(query, timeout=30, max_retries=2)
        print(f"  [POI-PHONE] Overpass returned {len(elements)} raw elements")
        
        for el in elements:
            el_key = (el.get('type'), el.get('id'))
            if el_key in seen_ids:
                continue
            
            tags = el.get('tags', {})
            matched = False
            for key in ['phone', 'contact:phone', 'mobile', 'contact:mobile']:
                tag_val = tags.get(key, '')
                if tag_val and phones_match(phone, tag_val):
                    matched = True
                    print(f"  [POI-PHONE] ✓ Verified match: {key}={tag_val}")
                    break
            
            if matched:
                seen_ids.add(el_key)
                all_results.append(el)
            elif elements:
                for key in ['phone', 'contact:phone', 'mobile']:
                    tag_val = tags.get(key, '')
                    if tag_val:
                        print(f"  [POI-PHONE] ✗ Verification failed: {key}={tag_val} vs {phone}")
    
    return all_results


def find_building_containing_point(lat, lon, radius=80):
    """Find the building footprint that contains or is nearest to a point."""
    return fetch_building_at_coords(lat, lon, radius)


def find_building_for_poi(poi_element):
    """Given a POI from Overpass, find the building it's in."""
    if poi_element['type'] == 'node':
        lat = poi_element['lat']
        lon = poi_element['lon']
        return fetch_building_at_coords(lat, lon, radius=80)
    
    elif poi_element['type'] == 'way':
        geom = poi_element.get('geometry', [])
        tags = poi_element.get('tags', {})
        
        # If the way itself IS a building, return it directly
        if 'building' in tags and geom and len(geom) >= 3:
            coords = [(g['lon'], g['lat']) for g in geom]
            try:
                poly = sg.Polygon(coords)
                if poly.is_valid and not poly.is_empty:
                    centroid = poly.centroid
                    m_lat = 111319.488
                    m_lon = m_lat * math.cos(math.radians(centroid.y))
                    area_m2 = abs(poly.area) * m_lat * m_lon

                    floors = tags.get('building:levels')
                    if floors:
                        try:
                            floors = int(float(floors))
                        except (ValueError, TypeError):
                            floors = None

                    return {
                        'osm_id': poi_element['id'],
                        'polygon': poly,
                        'area_m2': area_m2,
                        'tags': tags,
                        'building_type': tags.get('building', 'commercial'),
                        'floors': floors,
                        'distance': 0
                    }
            except Exception:
                pass
        
        # Otherwise find the building at the center of this way
        if geom:
            lats = [g['lat'] for g in geom]
            lons = [g['lon'] for g in geom]
            center_lat = sum(lats) / len(lats)
            center_lon = sum(lons) / len(lons)
            return fetch_building_at_coords(center_lat, center_lon, radius=80)
    
    return None


# ═══════════════════════════════════════════════════════════════════
#  PHONE-ONLY LOOKUP (Module 4 - Global search, no location needed)
# ═══════════════════════════════════════════════════════════════════

def query_osm_by_phone(phone_raw):
    if not phone_raw or pd.isna(phone_raw):
        return []
    
    phones = extract_all_phones(phone_raw)
    if not phones:
        digits = re.sub(r'\D', '', str(phone_raw))
        if len(digits) >= 9:
            norm = normalize_french_phone(phone_raw)
            if norm:
                phones = [norm]
    
    if not phones:
        return []
    
    all_results = []
    seen_ids = set()
    
    for phone in phones:
        regex = build_overpass_phone_regex(phone)
        if not regex:
            continue
        
        query = f"""
        [out:json][timeout:30];
        (
          node["phone"~"{regex}"];
          way["phone"~"{regex}"];
          relation["phone"~"{regex}"];
          node["contact:phone"~"{regex}"];
          way["contact:phone"~"{regex}"];
          relation["contact:phone"~"{regex}"];
        );
        out body geom;
        """
        
        elements = overpass_query(query, timeout=35, max_retries=3)
        
        for el in elements:
            el_key = (el.get('type'), el.get('id'))
            if el_key in seen_ids:
                continue
            
            tags = el.get('tags', {})
            matched = False
            for key in ['phone', 'contact:phone', 'mobile', 'contact:mobile']:
                tag_val = tags.get(key, '')
                if tag_val and phones_match(phone, tag_val):
                    matched = True
                    break
            
            if matched:
                seen_ids.add(el_key)
                all_results.append(el)
    
    return all_results


def compute_area_from_geometry(osm_type, geom):
    if osm_type == 'node' or not geom:
        return None
    try:
        if isinstance(geom, list) and len(geom) > 2:
            coords = [(g['lon'], g['lat']) for g in geom]
            poly = sg.Polygon(coords)
            if poly.is_valid and not poly.is_empty:
                centroid = poly.centroid
                lat = centroid.y
                factor = (111320 * 111320) * math.cos(math.radians(lat))
                return round(abs(poly.area) * factor, 2)
    except Exception as e:
        print(f"  [AREA] Error: {e}")
    return None


# ═══════════════════════════════════════════════════════════════════
#  BUILDING AREA EXTRACTOR (Proximity-based fallback)
# ═══════════════════════════════════════════════════════════════════

class BuildingAreaExtractor:
    def __init__(self, geocoder='nominatim', delay=2, radius=200,
                 building_selection='Best match only'):
        self.geocoder = geocoder
        self.delay = delay
        self.radius = radius
        self.building_selection = building_selection
        self.retry_count = 2

    def geocode_with_nominatim(self, address, company_name=""):
        if not address or pd.isna(address):
            if company_name and not pd.isna(company_name):
                address = company_name
            else:
                return None

        for attempt in range(self.retry_count + 1):
            try:
                url = "https://nominatim.openstreetmap.org/search"
                params = {
                    'q': address,
                    'format': 'json',
                    'limit': 1,
                    'addressdetails': 1,
                    'countrycodes': 'fr'
                }
                headers = {'User-Agent': USER_AGENT}
                resp = requests.get(url, params=params, headers=headers, timeout=15)

                if resp.status_code == 200:
                    data = resp.json()
                    if data:
                        return {
                            'lat': float(data[0]['lat']),
                            'lon': float(data[0]['lon']),
                            'display_name': data[0]['display_name'],
                        }
                elif resp.status_code == 429:
                    wait = (attempt + 1) * 5
                    print(f"  [GEOCODE] Rate limited, waiting {wait}s")
                    time.sleep(wait)
                    continue
            except requests.exceptions.Timeout:
                print(f"  [GEOCODE] Timeout attempt {attempt+1}")
                if attempt < self.retry_count:
                    time.sleep(3)
                    continue
            except Exception as e:
                print(f"  [GEOCODE] Error: {e}")
                break
        return None

    def query_osm_buildings(self, lat, lon, radius=200):
        query = f"""
        [out:json][timeout:60];
        (
          way["building"](around:{radius},{lat},{lon});
          way["landuse"~"commercial|industrial|retail"](around:{radius},{lat},{lon});
        );
        out body;
        >;
        out skel qt;
        """
        elements = overpass_query(query, timeout=60, max_retries=self.retry_count + 1)
        if not elements:
            return []
        
        buildings = []
        nodes = {}
        for el in elements:
            if el['type'] == 'node':
                nodes[el['id']] = (el['lon'], el['lat'])
        
        for el in elements:
            is_bldg = 'building' in el.get('tags', {})
            is_land = 'landuse' in el.get('tags', {})
            
            if el['type'] == 'way' and (is_bldg or is_land):
                coords = []
                for nid in el.get('nodes', []):
                    if nid in nodes:
                        coords.append(nodes[nid])
                if len(coords) >= 3:
                    if coords[0] != coords[-1]:
                        coords.append(coords[0])
                    try:
                        polygon = Polygon(coords)
                        if not polygon.is_valid:
                            continue
                        m_lat = 111319.488
                        m_lon = m_lat * np.cos(np.radians(lat))
                        area_m2 = abs(polygon.area) * m_lat * m_lon
                        
                        btype = "unknown"
                        if is_bldg:
                            btype = el['tags'].get('building', 'building')
                        elif is_land:
                            btype = f"landuse_{el['tags'].get('landuse', '')}"
                        
                        buildings.append({
                            'osm_id': el['id'],
                            'geometry': polygon,
                            'area_m2': area_m2,
                            'center': polygon.centroid,
                            'tags': el.get('tags', {}),
                            'building_type': btype,
                            'distance': Point(lon, lat).distance(polygon.centroid)
                        })
                    except Exception:
                        pass
        return buildings

    def find_best_building_match(self, lat, lon, buildings, company_name=""):
        if not buildings:
            return None
        
        scored = []
        for bldg in buildings:
            score = 0
            dist = bldg['distance']
            score += np.exp(-dist / (self.radius / 3)) * 0.5
            
            btype = bldg.get('building_type', '')
            weights = {
                'commercial': 0.3, 'office': 0.3, 'retail': 0.25,
                'industrial': 0.2, 'warehouse': 0.2,
                'landuse_commercial': 0.25, 'landuse_industrial': 0.2,
                'yes': 0.1, 'house': 0.05, 'residential': 0.05,
            }
            score += weights.get(btype, 0.1) * 0.3
            
            area = bldg['area_m2']
            if 50 <= area <= 10000:
                score += min(area / 5000, 0.2)
            
            if company_name and 'name' in bldg['tags']:
                bname = bldg['tags'].get('name', '').lower()
                cname = str(company_name).lower()
                if any(w in bname for w in cname.split()[:2] if len(w) > 2):
                    score += 0.5
            
            scored.append({**bldg, 'match_score': min(score, 1.0)})
        
        if scored:
            best = max(scored, key=lambda x: x['match_score'])
            if best['match_score'] > 0.15:
                return best
        return None

    def process_company(self, company_name, address):
        if pd.isna(company_name):
            company_name = ""
        if pd.isna(address):
            address = ""
        company_name = str(company_name).strip()
        address = str(address).strip()

        result = {
            'company_name': company_name, 'address': address,
            'latitude': None, 'longitude': None,
            'osm_display_name': None, 'building_area_m2': None,
            'building_osm_id': None, 'building_type': None,
            'match_confidence': None, 'notes': '', 'status': 'pending'
        }

        try:
            geo = self.geocode_with_nominatim(address, company_name)
            if not geo and address != company_name:
                geo = self.geocode_with_nominatim(company_name, "")
            if not geo:
                result['notes'] = 'Geocoding failed'
                result['status'] = 'failed'
                return result

            lat, lon = geo['lat'], geo['lon']
            result.update({
                'latitude': lat, 'longitude': lon,
                'osm_display_name': geo['display_name'],
                'status': 'geocoded'
            })

            buildings = []
            for r_attempt in [self.radius, self.radius * 2, self.radius * 3]:
                buildings = self.query_osm_buildings(lat, lon, r_attempt)
                if buildings:
                    if r_attempt > self.radius:
                        result['notes'] += f' (expanded to {r_attempt}m)'
                    break

            if not buildings:
                result['notes'] = 'No buildings found'
                result['status'] = 'no_buildings'
                return result

            best = self.find_best_building_match(lat, lon, buildings, company_name)
            if best:
                result.update({
                    'building_area_m2': round(best['area_m2'], 2),
                    'building_osm_id': best['osm_id'],
                    'building_type': best.get('building_type', 'unknown'),
                    'match_confidence': round(best['match_score'], 3),
                    'notes': f"Best from {len(buildings)} building(s)",
                    'status': 'success'
                })
            else:
                largest = max(buildings, key=lambda x: x['area_m2'])
                result.update({
                    'building_area_m2': round(largest['area_m2'], 2),
                    'building_osm_id': largest['osm_id'],
                    'building_type': largest.get('building_type', 'unknown'),
                    'match_confidence': 0.1,
                    'notes': f"Fallback from {len(buildings)}",
                    'status': 'fallback'
                })
        except Exception as e:
            print(f"  [EXTRACT] Error: {e}")
            result['notes'] = f"Error: {str(e)[:100]}"
            result['status'] = 'error'
        return result


# ═══════════════════════════════════════════════════════════════════
#  LEGACY COMPATIBILITY (used by app.py)
# ═══════════════════════════════════════════════════════════════════

def get_osm_tags(osm_type, osm_id):
    url = f"https://api.openstreetmap.org/api/0.6/{osm_type}/{osm_id}"
    try:
        resp = requests.get(url, headers={'User-Agent': USER_AGENT}, timeout=10)
        if resp.status_code == 200:
            root = ET.fromstring(resp.text)
            elem = root.find(f"./{osm_type}")
            if elem is not None:
                return {tag.get('k'): tag.get('v') for tag in elem.findall('tag')}
    except Exception:
        pass
    return {}


def score_building_by_contact(building_tags, company_phone, company_email):
    score = 0
    matched_field = None
    matched_value = None

    if company_phone:
        for key in ['phone', 'contact:phone', 'mobile', 'contact:mobile']:
            tag_val = building_tags.get(key, '')
            if tag_val and phones_match(company_phone, tag_val):
                return 100, 'phone', tag_val

    if company_email:
        norm_email = str(company_email).strip().lower()
        for key in ['email', 'contact:email']:
            tag_val = building_tags.get(key, '')
            if tag_val:
                tag_norm = tag_val.strip().lower()
                if norm_email == tag_norm:
                    return 95, 'email', tag_val
                elif norm_email in tag_norm or tag_norm in norm_email:
                    return 80, 'email_partial', tag_val

    return score, matched_field, matched_value


def safe_get_column(row, column_names, default=""):
    for col in column_names:
        if col in row.index and not pd.isna(row[col]):
            return row[col]
    return default


def clean_phone(phone):
    if not phone:
        return None
    return normalize_french_phone(phone)


def clean_email(email):
    if not email:
        return None
    return str(email).strip().lower().replace(',', '.')


def clean_siret(siret):
    if not siret:
        return None
    digits = ''.join(filter(str.isdigit, str(siret).replace('#', '')))
    if len(digits) >= 14:
        return digits[:14]
    return None


def init_maps_driver():
    """Initializes a highly optimized, persistent headless Chrome session."""
    chrome_options = Options()
    chrome_options.add_argument("--headless")
    chrome_options.add_argument("--no-sandbox")
    chrome_options.add_argument("--disable-dev-shm-usage")
    chrome_options.add_argument("--window-size=1920,1080")
    chrome_options.add_argument("--lang=en-US")
    # Tell Chrome to load DOM only, don't wait for heavy images/iframes
    chrome_options.page_load_strategy = 'eager'
    chrome_options.add_argument("user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36")
    
    # Block images and stylesheets to drastically increase speed
    prefs = {
        "profile.managed_default_content_settings.images": 2,
        "profile.managed_default_content_settings.stylesheets": 2
    }
    chrome_options.add_experimental_option("prefs", prefs)

    return webdriver.Chrome(service=Service(ChromeDriverManager().install()), options=chrome_options)


def google_maps_bridge_search(query, mode='mono', driver=None):
    """Headless Selenium scraper to extract Google Maps card data directly."""
    
    # If no persistent driver is passed (e.g., single phone lookup), spin one up locally
    close_after = False
    if driver is None:
        driver = init_maps_driver()
        close_after = True
        
    results = []
    
    try:
        import urllib.parse
        encoded_query = urllib.parse.quote(query)
        url = f"https://www.google.com/maps/search/{encoded_query}?hl=en"
        driver.get(url)
        
        # 2. INSTANT Cookie Consent Handler (No waiting 4 seconds if it doesn't exist!)
        try:
            consent_btns = driver.find_elements(By.XPATH, "//button[.//span[contains(text(), 'Accept all')] or contains(text(), 'Accept all') or contains(text(), 'Tout accepter')]")
            if consent_btns and consent_btns[0].is_displayed():
                driver.execute_script("arguments[0].click();", consent_btns[0])
                time.sleep(0.5) # Just enough time for the overlay to vanish
        except: pass
        
        # 3. Wait for the array feed OR a single card
        try:
            WebDriverWait(driver, 6).until(
                lambda d: d.find_elements(By.CSS_SELECTOR, "div[role='feed']") or d.find_elements(By.CSS_SELECTOR, "h1.DUwDvf")
            )
        except: pass
        
        time.sleep(1) # Let React/Angular DOM settle
        
        list_items = driver.find_elements(By.CSS_SELECTOR, "a.hfpxzc, a[href*='/maps/place/']")
        
        if list_items:
            # --- ARRAY MODE ---
            place_urls = []
            for item in list_items:
                href = item.get_attribute("href")
                if href and "/maps/place/" in href and href not in place_urls:
                    place_urls.append(href)
            
            limit = 1 if mode == 'mono' else min(5, len(place_urls))
            urls_to_scrape = place_urls[:limit]
            
            for i, p_url in enumerate(urls_to_scrape):
                try:
                    driver.get(p_url)
                    WebDriverWait(driver, 5).until(EC.presence_of_element_located((By.CSS_SELECTOR, "h1.DUwDvf")))
                    time.sleep(0.5) 
                    
                    name = driver.find_element(By.CSS_SELECTOR, "h1.DUwDvf").text
                    addr_el = driver.find_elements(By.CSS_SELECTOR, "button[data-item-id='address']")
                    address = addr_el[0].text if addr_el else "N/A"
                    
                    phone_elements = driver.find_elements(By.CSS_SELECTOR, "button[data-item-id*='phone']")
                    if phone_elements:
                        aria_text = phone_elements[0].get_attribute("aria-label")
                        phone = aria_text.replace("Phone:", "").replace("Téléphone :", "").strip() if aria_text else phone_elements[0].text
                    else:
                        phone = "N/A"
                        
                    web_el = driver.find_elements(By.CSS_SELECTOR, "a[data-item-id='authority']")
                    website = web_el[0].text if web_el else "N/A"
                    
                    results.append({
                        "company_name": name,
                        "address": address,
                        "phone": phone,
                        "website": website,
                        "status": "found",
                        "notes": f"List Result {i+1} of {limit}"
                    })
                except Exception as e:
                    pass
                    
        else:
            # --- MONO MODE / SINGLE PIN ---
            try:
                name_el = driver.find_elements(By.CSS_SELECTOR, "h1.DUwDvf")
                name = name_el[0].text if name_el else "Unknown Pin"
                
                addr_el = driver.find_elements(By.CSS_SELECTOR, "button[data-item-id='address']")
                address = addr_el[0].text if addr_el else "N/A"
                
                phone_elements = driver.find_elements(By.CSS_SELECTOR, "button[data-item-id*='phone']")
                if phone_elements:
                    aria_text = phone_elements[0].get_attribute("aria-label")
                    phone = aria_text.replace("Phone:", "").replace("Téléphone :", "").strip() if aria_text else phone_elements[0].text
                else:
                    phone = "N/A"
                    
                web_el = driver.find_elements(By.CSS_SELECTOR, "a[data-item-id='authority']")
                website = web_el[0].text if web_el else "N/A"

                results.append({
                    "company_name": name,
                    "address": address,
                    "phone": phone,
                    "website": website,
                    "status": "found",
                    "notes": "Direct Google Match (Single Card)"
                })
            except Exception:
                results.append({"error": "Failed to extract entity from Google Maps."})
                
    except Exception as e:
        print(f"Critical Bridge Error: {e}")
    finally:
        # ONLY quit if we spun up a temporary local driver
        if close_after and driver:
            driver.quit()
        
    return results

def enhance_maps_card(name, address):
    """Phase 2: Cross-references Maps data with Gov API to find SIRET and Coords."""
    import urllib.parse
    import requests
    import re
    
    # Extract postal code from address if possible (5 digits)
    postal_match = re.search(r'\b\d{5}\b', str(address))
    postal_code = postal_match.group(0) if postal_match else ""
    
    # Build a targeted search
    encoded_name = urllib.parse.quote(name)
    url = f"https://recherche-entreprises.api.gouv.fr/search?q={encoded_name}"
    if postal_code:
        url += f"&code_postal={postal_code}"
        
    try:
        r = requests.get(url, timeout=10)
        if r.status_code == 200:
            data = r.json()
            if data.get('results'):
                # Grab the highest confidence match
                best = data['results'][0]
                siret = best.get('siege', {}).get('siret', 'N/A')
                lat = best.get('siege', {}).get('latitude')
                lon = best.get('siege', {}).get('longitude')
                return siret, lat, lon
    except Exception as e:
        print(f"Enhance API Error: {e}")
        
    return "N/A", None, None


# ═══════════════════════════════════════════════════════════════════
#  SPECIFIC LOOKUP (LEAD GENERATOR)
# ═══════════════════════════════════════════════════════════════════

def fetch_syndics_by_department(dept_code):
    import requests
    import time
    import urllib.parse
    
    base_url = "https://recherche-entreprises.api.gouv.fr/search"
    results = []
    page = 1
    total_pages = 1 
    
    # Use a persistent session to look more like a normal browser
    session = requests.Session()
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
        "Accept": "application/json"
    }
    
    # API hard caps at 10,000 results (400 pages)
    while page <= total_pages and page <= 400:
        params = {
            "activite_principale": "68.32A",
            "departement": str(dept_code).strip().zfill(2),
            "per_page": 25,
            "page": page
        }
        
        try:
            # 1. Prepare the exact URL we want to hit
            req = requests.Request('GET', base_url, params=params, headers=headers)
            prepared = session.prepare_request(req)
            
            # 2. Try the direct front door first
            response = session.send(prepared, timeout=15)
            
            # 3. THE TWIST: If the front door is blocked (429), use the Phantom Proxy!
            if response.status_code == 429:
                print(f"⚠️ IP Blocked (429) on Dept {dept_code}, Page {page}! Routing through Phantom Proxy...")
                
                # Wrap our exact URL inside the free AllOrigins proxy API
                proxy_url = f"https://api.allorigins.win/raw?url={urllib.parse.quote(prepared.url)}"
                
                # Fetch it through the proxy
                response = session.get(proxy_url, headers=headers, timeout=20)
                
                if response.status_code == 200:
                    print(f"👻 Phantom Proxy Success! Bypassed the firewall.")
                else:
                    print(f"❌ Proxy also choked (Status: {response.status_code}). Pausing for 10s...")
                    time.sleep(10)
                    continue # Try this exact page again after resting
            
            # 4. If we successfully got data (either directly or via proxy), extract it
            if response.status_code == 200:
                data = response.json()
                total_pages = data.get('total_pages', 1)
                
                for company in data.get('results', []):
                    siege = company.get('siege', {})
                    address_parts = [
                        siege.get('numero_voie'), siege.get('type_voie'),
                        siege.get('libelle_voie'), siege.get('code_postal'),
                        siege.get('libelle_commune')
                    ]
                    clean_address = " ".join([str(p) for p in address_parts if p])
                    
                    results.append({
                        "raw_name": company.get('nom_complet', 'Unknown'),
                        "siret": siege.get('siret', ''),
                        "raw_address": clean_address,
                        "is_active": company.get('etat_administratif') == 'A'
                    })
                
                page += 1
                time.sleep(0.3) # Short delay to remain stealthy
                
            elif response.status_code != 429:
                print(f"❌ Fatal Gov API Error: {response.status_code}")
                break
                
        except Exception as e:
            print(f"❌ Connection Glitch: {e}. Retrying in 5s...")
            time.sleep(5)
            
    return results


def process_and_filter_syndics(raw_list):
    import pandas as pd
    
    if not raw_list:
        return []
    df = pd.DataFrame(raw_list)
    df = df[df['is_active'] == True].copy()
    
    # ⚡ THE FIX: Added 'synd' and 'copro' to catch all abbreviations
    keywords = [
        # Core Syndic & Co-ownership terms
        'syndic', 'synd', 'copro', 'co-pro', 'copropriete', 'copropriété', 
        
        # Professional Management & Real Estate terms
        'gestion', 'cabinet', 'admin', 'immo', 'regie', 'régie', 
        'agence', 'patrimoine', 'property', 'gerance', 'gérance', 
        'fonciere', 'foncière', 'transaction',
        
        # Major Corporate Players & Franchises
        'foncia', 'citya', 'nexity', 'oralia', 'square habitat', 
        'sergic', 'lamy', 'loiselet', 'orpi', 'century 21', 'century21', 
        'laforet', 'laforêt',
        
        # Legal Structures for Housing Estates
        'aful', 'asl', 'ass synd', 'association'
    ]
    
    # ⚡ THE FIX: Now scans BOTH the Company Name and the Address for keywords
    def check_keywords(row):
        name_lower = str(row.get('raw_name', '')).lower()
        addr_lower = str(row.get('raw_address', '')).lower()
        
        for kw in keywords:
            if kw in name_lower or kw in addr_lower:
                return "HIGH PRIORITY"
        return "Standard"

    # Apply across the entire row (axis=1) instead of just the name column
    df['Lead_Quality'] = df.apply(check_keywords, axis=1)
    
    # Sort so High Priority is at the top
    df = df.sort_values(by='Lead_Quality')
    
    nexus_df = pd.DataFrame({
        'company_name': df['raw_name'],
        'address': df['raw_address'],
        'SIRET_provided': df['siret'],
        'Lead_Quality': df['Lead_Quality']
    })
    
    nexus_df = nexus_df.dropna(subset=['company_name', 'address'])
    return nexus_df.to_dict('records')



# ═══════════════════════════════════════════════════════════════════
#  SYNDIC FILTER (OFFLINE SORTER)
# ═══════════════════════════════════════════════════════════════════

def apply_syndic_filter(df):
    keywords = [
        # Core Syndic & Co-ownership terms
        'syndic', 'synd', 'copro', 'co-pro', 'copropriete', 'copropriété', 
        
        # Professional Management & Real Estate terms
        'gestion', 'cabinet', 'admin', 'immo', 'regie', 'régie', 
        'agence', 'patrimoine', 'property', 'gerance', 'gérance', 
        'fonciere', 'foncière', 'transaction',
        
        # Major Corporate Players & Franchises
        'foncia', 'citya', 'nexity', 'oralia', 'square habitat', 
        'sergic', 'lamy', 'loiselet', 'orpi', 'century 21', 'century21', 
        'laforet', 'laforêt',
        
        # Legal Structures for Housing Estates
        'aful', 'asl', 'ass synd', 'association'
    ]
    
    def check_keywords(row):
        # Scan the entire row's contents as one giant lowercase string
        row_str = " ".join([str(val).lower() for val in row.values])
        
        for kw in keywords:
            if kw in row_str:
                return "HIGH PRIORITY"
        return "Standard"

    # Create the new column and sort the dataframe
    df['Lead_Quality'] = df.apply(check_keywords, axis=1)
    df = df.sort_values(by='Lead_Quality')
    
    return df

def haversine(lon1, lat1, lon2, lat2):
    """Calculate the great circle distance in kilometers between two points on the earth."""
    # Convert decimal degrees to radians 
    lon1, lat1, lon2, lat2 = map(radians, [lon1, lat1, lon2, lat2])

    # Haversine formula 
    dlon = lon2 - lon1 
    dlat = lat2 - lat1 
    a = sin(dlat/2)**2 + cos(lat1) * cos(lat2) * sin(dlon/2)**2
    c = 2 * asin(sqrt(a)) 
    r = 6371 # Radius of earth in kilometers
    return round(c * r, 2)

def get_siret_coordinates(siret):
    """Fetch latitude and longitude for a given SIRET using the French Gov API."""
    try:
        url = f"https://recherche-entreprises.api.gouv.fr/search?q={siret}"
        response = requests.get(url, timeout=10)
        data = response.json()
        
        if data.get('results') and len(data['results']) > 0:
            siege = data['results'][0].get('siege', {})
            lat = siege.get('latitude')
            lon = siege.get('longitude')
            if lat and lon:
                return float(lat), float(lon)
    except Exception as e:
        print(f"Error fetching coords for {siret}: {e}")
    
    return None, None

def calculate_pairwise_distances(sirets):
    """Processes a list of SIRETs and returns distances between all unique pairs."""
    coords_dict = {}
    results = []
    
    # 1. Fetch all coordinates
    for siret in set(sirets): # Use set to avoid duplicate API calls
        lat, lon = get_siret_coordinates(siret)
        if lat and lon:
            coords_dict[siret] = (lat, lon)
        else:
            coords_dict[siret] = None # Mark as not found
            
    # 2. Generate unique pairs and calculate distance
    pairs = list(itertools.combinations(set(sirets), 2))
    
    for siret_a, siret_b in pairs:
        coords_a = coords_dict.get(siret_a)
        coords_b = coords_dict.get(siret_b)
        
        if coords_a and coords_b:
            dist = haversine(coords_a[1], coords_a[0], coords_b[1], coords_b[0])
            results.append({
                'siret_a': siret_a,
                'siret_b': siret_b,
                'distance_km': dist
            })
        else:
            results.append({
                'siret_a': siret_a,
                'siret_b': siret_b,
                'distance_km': "Erreur (Coordonnées introuvables)"
            })
            
    return results