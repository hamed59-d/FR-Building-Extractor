# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_data_files
from PyInstaller.utils.hooks import collect_submodules

datas = [('templates', 'templates'), ('static', 'static'), ('extractor_engine.py', '.')]
hiddenimports = ['flask', 'flask_socketio', 'engineio.async_drivers.threading', 'engineio.async_threading', 'socketio', 'engineio', 'dns.resolver', 'dns.rdatatype', 'dns.name', 'shapely', 'shapely.geometry', 'shapely.geos', 'selenium', 'selenium.webdriver', 'selenium.webdriver.chrome.webdriver', 'selenium.webdriver.chrome.options', 'selenium.webdriver.chrome.service', 'selenium.webdriver.common.by', 'selenium.webdriver.support.ui', 'webdriver_manager', 'openpyxl', 'openpyxl.cell._writer', 'pandas', 'numpy', 'requests', 'urllib3', 'charset_normalizer', 'certifi', 'idna', 'jinja2', 'markupsafe', 'werkzeug', 'click', 'itsdangerous', 'blinker', 'bidict', 'simple_websocket', 'wsproto', 'h11', 'xml.etree.ElementTree']
datas += collect_data_files('shapely')
datas += collect_data_files('certifi')
hiddenimports += collect_submodules('engineio')
hiddenimports += collect_submodules('socketio')
hiddenimports += collect_submodules('flask_socketio')
hiddenimports += collect_submodules('dns')
hiddenimports += collect_submodules('shapely')


a = Analysis(
    ['app.py'],
    pathex=[],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='NEXUS_Building_Extractor',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['C:\\Users\\Hamed\\Desktop\\Scripts\\building_extractor\\shinki.ico'],
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='NEXUS_Building_Extractor',
)
