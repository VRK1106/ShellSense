# -*- mode: python ; coding: utf-8 -*-
import sys
import os
sys.setrecursionlimit(sys.getrecursionlimit() * 5)


a = Analysis(
    [os.path.join(SPECPATH, 'src', 'main.py')],
    pathex=[os.path.join(SPECPATH, 'src')],
    binaries=[],
    datas=[
        (os.path.join(SPECPATH, 'shellsense_v3.pkl'), '.'),
        (os.path.join(SPECPATH, 'src', 'shellsense', 'web', 'static'), 'static'),
    ],
    hiddenimports=[
        'shellsense',
        'shellsense.ui.interface',
        'shellsense.web.server',
        'uvicorn',
        'uvicorn.logging',
        'uvicorn.loops',
        'uvicorn.loops.auto',
        'uvicorn.loops.asyncio',
        'uvicorn.protocols',
        'uvicorn.protocols.http',
        'uvicorn.protocols.http.auto',
        'uvicorn.protocols.http.h11_impl',
        'uvicorn.protocols.websockets',
        'uvicorn.protocols.websockets.auto',
        'uvicorn.lifespan',
        'uvicorn.lifespan.on',
        'uvicorn.lifespan.off',
        'sklearn',
        'sklearn.feature_extraction.text',
        'sklearn.preprocessing',
        'sklearn.neural_network',
        'sklearn.utils._typedefs',
        'sklearn.tree._utils',
        'win32com',
        'win32com.client',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'matplotlib',
        'IPython',
        'notebook',
        'pytest',
        'torch',
        'tensorflow',
        'tensorboard',
        'cv2',
        'transformers',
        'onnxruntime',
        'nltk',
        'keras',
        'h5py',
        'pandas',   # training-only, not needed at runtime
        # Pulled in by hooks when present on the build PC; the app never imports them.
        'pyarrow',
        'PIL',
        'tkinter',
        'zmq',
        'tornado',
        'aiohttp',
        'psutil',
        'pythonnet',
        'clr_loader',
        'yaml',
        'watchfiles',
        'pyreadline3',
        'Pythonwin',
        'win32ui',
        'setuptools',
        'pkg_resources',
    ],
    noarchive=False,
    optimize=0,
)
# Widgets-only app: no Qt software OpenGL, PDF or translations.
_UNUSED_QT = ('opengl32sw.dll', 'Qt6Pdf.dll', 'qpdf.dll')
a.binaries = [b for b in a.binaries if os.path.basename(b[0]) not in _UNUSED_QT]
a.datas = [d for d in a.datas if not d[0].replace('\\', '/').startswith('PyQt6/Qt6/translations/')]

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,   # one-folder build: no 250MB unpack on every launch
    name='ShellSense',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    icon=os.path.join(SPECPATH, 'assets', 'shellsense.ico'),
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name='ShellSense',
)
