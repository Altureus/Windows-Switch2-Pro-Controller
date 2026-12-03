"""Write the Windows version resource for the exe (PyInstaller --version-file).

    python tools/make_version_info.py version_info.txt

Takes the numbers from procon2/version.py, so the version lives in one place. It
is what Explorer shows under Properties > Details and what Windows shows in the
"Do you want to allow this app" prompt.
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "procon2"))

from version import APP_NAME, __version__  # noqa: E402

PUBLISHER = "Altureus"
EXE = "Switch2ProBridge.exe"

TEMPLATE = """\
# UTF-8
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers={quad},
    prodvers={quad},
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo([
      StringTable('040904B0', [
        StringStruct('CompanyName', {publisher!r}),
        StringStruct('FileDescription', {name!r}),
        StringStruct('FileVersion', {dotted!r}),
        StringStruct('InternalName', 'Switch2ProBridge'),
        StringStruct('LegalCopyright', {copyright!r}),
        StringStruct('OriginalFilename', {exe!r}),
        StringStruct('ProductName', {name!r}),
        StringStruct('ProductVersion', {version!r})
      ])
    ]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""


def quad(version):
    """'1.2.3' -> (1, 2, 3, 0); only the leading digits of each part count."""
    parts = []
    for piece in version.split(".")[:4]:
        digits = ""
        for ch in piece:
            if not ch.isdigit():
                break
            digits += ch
        parts.append(int(digits) if digits else 0)
    return tuple(parts + [0] * (4 - len(parts)))


def render(version=__version__):
    q = quad(version)
    return TEMPLATE.format(quad=q, dotted=".".join(map(str, q)), version=version,
                           name=APP_NAME, publisher=PUBLISHER, exe=EXE,
                           copyright=f"(c) {PUBLISHER}. MIT License.")


def main(argv):
    out = argv[1] if len(argv) > 1 else "version_info.txt"
    with open(out, "w", encoding="utf-8") as f:
        f.write(render())
    print(f"wrote {out} ({__version__})")


if __name__ == "__main__":
    main(sys.argv)
