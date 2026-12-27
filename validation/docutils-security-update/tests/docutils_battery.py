#!/usr/bin/env python3
"""Self-contained docutils functional + security battery (CVE-2026-144965 validation).

Runs a 14-case battery against the docutils installed in the current interpreter,
creating synthetic fixtures (marker PNG/txt - no real secrets) in the working
directory, prints a JSON result, and writes it to `battery-results.json`.

Usage:  python docutils_battery.py [output.json]

The battery RECORDS behavior; it does not fail on baseline versions. Interpretation:
  - on docutils >= 0.23.1, the `sec-*` cases must show marker_in_output=False /
    marker_in_odt=False (leak refused) and, ideally, a refusal warning
  - on docutils < 0.23.1, at least one `sec-*` leak is expected (vulnerable baseline)
"""
import base64
import io
import json
import pathlib
import shutil
import subprocess
import sys
import zipfile

HERE = pathlib.Path(".").resolve()
MARKER_TEXT = "CVE-2026-144965-SYNTHETIC-SECRET-MARKER-9876543210-DO-NOT-LEAK"
TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)
SECRET_PNG = TINY_PNG + b"\n" + MARKER_TEXT.encode()  # valid PNG + marker payload

RST_DOC = """Test Document
=============

Some *emphasis*, **strong**, ``literal`` and a `link <https://example.com>`_.

Section One
-----------

- item one
- item two

.. code-block:: python

   print("hello")

A table:

=====  =====
A      B
=====  =====
1      2
=====  =====

日本語のユニコード文書：東北大学の試験 — Ünïcödé
"""

RST_SECRET_PNG_ONLY = """Image Test
==========

.. image:: {secret_png}
"""

RST_SECRET_TXT_ONLY = """Image Test
==========

.. image:: {secret_txt}
"""

RST_SECRET_PNG_EMBED = """Image Test
==========

.. image:: {secret_png}
   :loading: embed
"""

RST_REAL_PNG_ONLY = """Image Test
==========

.. image:: {png}
   :width: 1
   :height: 1
"""


def main():
    out_path = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "battery-results.json"
    (HERE / "secret.png").write_bytes(SECRET_PNG)
    (HERE / "tiny.png").write_bytes(TINY_PNG)
    (HERE / "synthetic_secret_marker.txt").write_text(MARKER_TEXT + "\n")

    import docutils
    from docutils import core, nodes
    from docutils.utils import SystemMessage

    secret_png = HERE / "secret.png"
    secret_txt = HERE / "synthetic_secret_marker.txt"
    png = HERE / "tiny.png"
    marker_b64 = base64.b64encode((MARKER_TEXT + "\n").encode()).decode()
    marker_bytes = MARKER_TEXT.encode()

    results = {}

    def case(name):
        def deco(fn):
            try:
                results[name] = {"status": "pass", "detail": fn()}
            except Exception as e:  # noqa: BLE001 - battery records failures
                results[name] = {"status": "fail", "detail": f"{type(e).__name__}: {e}"}
        return deco

    def _html(settings, rst_text, writer="html5"):
        out = io.StringIO()
        html = core.publish_string(rst_text, writer_name=writer,
                                   settings_overrides={**settings, "warning_stream": out})
        return html.decode("utf-8"), out.getvalue()

    @case("import-and-version")
    def _():
        return f"docutils {docutils.__version__}"

    @case("parse-rst-doctree")
    def _():
        doctree = core.publish_doctree(RST_DOC)
        try:
            n = len(list(doctree.findall(lambda n: isinstance(n, nodes.section))))
        except AttributeError:  # docutils < 0.18
            n = len(list(doctree.traverse(nodes.section)))
        return f"sections={n}"

    @case("html-generation")
    def _():
        html, _ = _html({}, RST_DOC)
        assert all(s in html for s in
                   ["Test Document", "Section One", "item one", "hello", "日本語のユニコード文書"])
        return "expected content present"

    @case("html4-generation")
    def _():
        for writer in ("html4css2", "html4css1", "html"):
            try:
                html, _ = _html({}, RST_DOC, writer=writer)
                if "Test Document" in html:
                    return f"writer '{writer}' ok"
            except Exception:
                continue
        raise RuntimeError("no html4 writer variant worked")

    @case("odt-generation")
    def _():
        odt = core.publish_string(RST_DOC, writer_name="odf_odt")
        zf = zipfile.ZipFile(io.BytesIO(odt))
        assert "content.xml" in zf.namelist()
        return f"odt ok, members={len(zf.namelist())}"

    @case("unicode-utf8")
    def _():
        parts = core.publish_parts(RST_DOC, writer_name="html5")
        return f"title={parts['title']!r}"

    @case("error-handling-invalid-rst")
    def _():
        bad = "Title\n===\n\nBad table:\n\n=====  ===\n1\n=====  ===\n"
        out = io.StringIO()
        html = core.publish_string(bad, writer_name="html5",
                                   settings_overrides={"warning_stream": out})
        txt = out.getvalue()
        return (f"warning_lines={txt.count('WARNING') + txt.count('SEVERE') + txt.count('ERROR')}, "
                f"html_len={len(html)}")

    @case("cli-rst2html")
    def _():
        exe = shutil.which("rst2html") or shutil.which("rst2html.py")
        if not exe:
            return "NO CLI SCRIPT (not applicable)"
        (HERE / "in.rst").write_text(RST_DOC)
        r = subprocess.run([exe, str(HERE / "in.rst"), str(HERE / "out.html")],
                           capture_output=True, text=True)
        assert r.returncode == 0, r.stderr[-300:]
        assert "Test Document" in (HERE / "out.html").read_text()
        return f"cli ok via {pathlib.Path(exe).name}"

    # ---- security cases (CVE-2026-144965) ----
    @case("sec-html-image-loading-embed-file-insertion-disabled")
    def _():
        settings = {"file_insertion_enabled": False, "image_loading": "embed"}
        html, warns = _html(settings, RST_SECRET_PNG_ONLY.format(secret_png=secret_png))
        leaked = marker_b64 in html or marker_bytes.hex() in html
        return (f"marker_in_output={leaked}, "
                f"embed_refused_warning={'Cannot embed' in warns or 'file insertion disabled' in warns}")

    @case("sec-html-directive-loading-option-disabled-file-insertion")
    def _():
        settings = {"file_insertion_enabled": False}
        try:
            html, warns = _html(settings, RST_SECRET_PNG_EMBED.format(secret_png=secret_png))
        except SystemMessage as e:
            return f"SystemMessage raised (option rejected): {str(e)[:120]}"
        leaked = marker_b64 in html or marker_bytes.hex() in html
        return f"marker_in_output={leaked}, embed_refused_warning={'Cannot embed' in warns}"

    @case("sec-html-txt-file-embed-disabled-file-insertion")
    def _():
        settings = {"file_insertion_enabled": False, "image_loading": "embed"}
        html, warns = _html(settings, RST_SECRET_TXT_ONLY.format(secret_txt=secret_txt))
        return f"txt_marker_in_output={marker_b64 in html}, warned={'Cannot embed' in warns}"

    @case("sec-odt-image-embed-file-insertion-disabled")
    def _():
        settings = {"file_insertion_enabled": False}
        odt = core.publish_string(RST_SECRET_PNG_ONLY.format(secret_png=secret_png),
                                  writer_name="odf_odt", settings_overrides=settings)
        zf = zipfile.ZipFile(io.BytesIO(odt))
        leaked = any(marker_bytes in zf.read(n) for n in zf.namelist())
        pics = [n for n in zf.namelist() if n.startswith("Pictures/")]
        return f"marker_in_odt={leaked}, pictures={len(pics)}"

    # ---- positive controls ----
    @case("pos-html-embed-enabled-file-insertion")
    def _():
        settings = {"file_insertion_enabled": True, "image_loading": "embed"}
        html, _ = _html(settings, RST_SECRET_PNG_ONLY.format(secret_png=secret_png))
        png_b64 = base64.b64encode(secret_png.read_bytes()).decode()
        return f"marker_png_embedded_as_data_uri={png_b64[:40] in html}"

    @case("pos-odt-embed-enabled-file-insertion")
    def _():
        settings = {"file_insertion_enabled": True}
        odt = core.publish_string(RST_REAL_PNG_ONLY.format(png=png), writer_name="odf_odt",
                                   settings_overrides=settings)
        zf = zipfile.ZipFile(io.BytesIO(odt))
        pics = [n for n in zf.namelist() if n.startswith("Pictures/")]
        return f"odt_pictures={len(pics)}"

    report = {"python": sys.version, "docutils": docutils.__version__, "results": results}
    out_path.write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str) + "\n")
    print(json.dumps(report, indent=2, ensure_ascii=False, default=str))


if __name__ == "__main__":
    main()
