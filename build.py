"""
NEXUS Building Area Extractor - Build Script
Run: python build.py
"""

import PyInstaller.__main__
import os
import shutil

APP_NAME = "NEXUS_Building_Extractor"
ICON_FILE = "shinki.ico"
MAIN_SCRIPT = "app.py"

# Get the project directory
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# Check icon exists
icon_path = os.path.join(BASE_DIR, ICON_FILE)
if not os.path.exists(icon_path):
    print(f"[WARNING] Icon file '{ICON_FILE}' not found at {icon_path}")
    print("[WARNING] Building without icon...")
    icon_path = None

# Clean previous builds
for folder in ['build', 'dist']:
    path = os.path.join(BASE_DIR, folder)
    if os.path.exists(path):
        print(f"[CLEAN] Removing {path}")
        shutil.rmtree(path)

spec_file = os.path.join(BASE_DIR, f"{APP_NAME}.spec")
if os.path.exists(spec_file):
    os.remove(spec_file)

# Build arguments
args = [
    MAIN_SCRIPT,
    '--name', APP_NAME,
    '--onedir',
    '--noconsole',
    '--noconfirm',

    # Add template and static folders
    '--add-data', f'templates{os.pathsep}templates',
    '--add-data', f'static{os.pathsep}static',

    # Add the engine module
    '--add-data', f'extractor_engine.py{os.pathsep}.',

    # Hidden imports that PyInstaller often misses
    '--hidden-import', 'flask',
    '--hidden-import', 'flask_socketio',
    '--hidden-import', 'engineio.async_drivers.threading',
    '--hidden-import', 'engineio.async_threading',
    '--hidden-import', 'socketio',
    '--hidden-import', 'engineio',
    '--hidden-import', 'dns.resolver',
    '--hidden-import', 'dns.rdatatype',
    '--hidden-import', 'dns.name',
    '--hidden-import', 'shapely',
    '--hidden-import', 'shapely.geometry',
    '--hidden-import', 'shapely.geos',
    # ⚡ THE FIX: Explicitly pack all dynamic Selenium & Webdriver modules
    '--hidden-import', 'selenium',
    '--hidden-import', 'selenium.webdriver',
    '--hidden-import', 'selenium.webdriver.chrome.webdriver',
    '--hidden-import', 'selenium.webdriver.chrome.options',
    '--hidden-import', 'selenium.webdriver.chrome.service',
    '--hidden-import', 'selenium.webdriver.common.by',
    '--hidden-import', 'selenium.webdriver.support.ui',
    '--hidden-import', 'webdriver_manager',
    '--hidden-import', 'openpyxl',
    '--hidden-import', 'openpyxl.cell._writer',
    '--hidden-import', 'pandas',
    '--hidden-import', 'numpy',
    '--hidden-import', 'requests',
    '--hidden-import', 'urllib3',
    '--hidden-import', 'charset_normalizer',
    '--hidden-import', 'certifi',
    '--hidden-import', 'idna',
    '--hidden-import', 'jinja2',
    '--hidden-import', 'markupsafe',
    '--hidden-import', 'werkzeug',
    '--hidden-import', 'click',
    '--hidden-import', 'itsdangerous',
    '--hidden-import', 'blinker',
    '--hidden-import', 'bidict',
    '--hidden-import', 'simple_websocket',
    '--hidden-import', 'wsproto',
    '--hidden-import', 'h11',
    '--hidden-import', 'xml.etree.ElementTree',

    # Collect all submodules for these packages
    '--collect-submodules', 'engineio',
    '--collect-submodules', 'socketio',
    '--collect-submodules', 'flask_socketio',
    '--collect-submodules', 'dns',
    '--collect-submodules', 'shapely',

    # Collect data files for these packages
    '--collect-data', 'shapely',
    '--collect-data', 'certifi',
]

# Add icon if available
if icon_path:
    args.extend(['--icon', icon_path])

print("=" * 60)
print(f"  Building {APP_NAME}")
print(f"  Main script: {MAIN_SCRIPT}")
print(f"  Icon: {ICON_FILE if icon_path else 'None'}")
print("=" * 60)

PyInstaller.__main__.run(args)

# Post-build: create uploads folder in dist
dist_dir = os.path.join(BASE_DIR, 'dist', APP_NAME)
if os.path.exists(dist_dir):
    uploads_dir = os.path.join(dist_dir, 'uploads')
    os.makedirs(uploads_dir, exist_ok=True)
    print(f"[POST] Created uploads folder: {uploads_dir}")

    # Create a launcher batch file for convenience
    bat_path = os.path.join(dist_dir, f'Launch_{APP_NAME}.bat')
    with open(bat_path, 'w') as f:
        f.write(f'@echo off\n')
        f.write(f'echo Starting NEXUS Building Area Extractor...\n')
        f.write(f'echo.\n')
        f.write(f'echo Open your browser to: http://127.0.0.1:5000\n')
        f.write(f'echo.\n')
        f.write(f'start "" "http://127.0.0.1:5000"\n')
        f.write(f'"{APP_NAME}.exe"\n')
        f.write(f'pause\n')
    print(f"[POST] Created launcher: {bat_path}")

    print()
    print("=" * 60)
    print("  BUILD COMPLETE!")
    print(f"  Output: {dist_dir}")
    print(f"  Run: {os.path.join(dist_dir, APP_NAME + '.exe')}")
    print(f"  Or double-click: Launch_{APP_NAME}.bat")
    print("=" * 60)
else:
    print("[ERROR] Build output not found. Check errors above.")