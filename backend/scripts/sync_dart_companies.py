"""Download and build local Korean company dictionary from Open DART corpCode.xml."""

import argparse
import http.client
import io
import json
import os
import re
import sys
import unicodedata
import urllib.parse
import zipfile
from pathlib import Path
from xml.etree import ElementTree

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

DEFAULT_OUTPUT = BACKEND_DIR / "app" / "data" / "dart_companies.json"
LEGAL_AFFIX = re.compile(
    r"(?:\(주\)|㈜|주식회사|\(재\)|재단법인|\(사\)|사단법인|\(유\)|유한회사|\b(?:Inc|Ltd|Corp|Co)\.?)",
    re.IGNORECASE,
)


def _clean_name(value: str | None) -> str:
    return " ".join(unicodedata.normalize("NFC", value or "").split())


def _core_name(value: str) -> str:
    return " ".join(LEGAL_AFFIX.sub(" ", value).split())


def parse_dart_corpcode_zip(data: bytes) -> dict:
    """Parse an Open DART corpCode.xml ZIP archive into dictionary JSON entries."""
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        xml_names = [name for name in archive.namelist() if name.lower().endswith(".xml")]
        if not xml_names:
            raise ValueError("ZIP archive does not contain an XML file")
        xml_bytes = archive.read(xml_names[0])

    root = ElementTree.fromstring(xml_bytes)
    grouped: dict[str, dict] = {}

    for row in root.findall("list"):
        raw_name = _clean_name(row.findtext("corp_name"))
        if not raw_name:
            continue
        canonical = _core_name(raw_name) or raw_name
        eng_name = _clean_name(row.findtext("corp_eng_name"))
        stock_code = _clean_name(row.findtext("stock_code"))

        key = canonical.casefold()
        bucket = grouped.setdefault(key, {
            "name": canonical,
            "aliases": [],
            "domains": [],
            "listed": bool(stock_code),
        })
        if stock_code:
            bucket["listed"] = True
        for candidate in (raw_name, eng_name, _core_name(eng_name) if eng_name else ""):
            cleaned = candidate.strip()
            if cleaned and cleaned != canonical and cleaned not in bucket["aliases"]:
                bucket["aliases"].append(cleaned)

    entries = [
        {"name": item["name"], "aliases": item["aliases"], "domains": item["domains"]}
        for item in sorted(grouped.values(), key=lambda x: (not x["listed"], x["name"]))
    ]
    return {"version": 1, "source": "opendart", "entries": entries}


def fetch_dart_corpcode_zip(api_key: str) -> bytes:
    """Fetch corpCode.xml ZIP from Open DART HTTPS API without leaking the key."""
    query = urllib.parse.urlencode({"crtfc_key": api_key.strip()})
    conn = http.client.HTTPSConnection("opendart.fss.or.kr", timeout=60)
    try:
        conn.request("GET", f"/api/corpCode.xml?{query}")
        response = conn.getresponse()
        body = response.read()
        if response.status != 200:
            raise RuntimeError(f"Open DART HTTP error: {response.status}")
    finally:
        conn.close()

    if not body.startswith(b"PK"):
        try:
            err_root = ElementTree.fromstring(body)
            status = err_root.findtext("status") or "unknown"
            message = err_root.findtext("message") or "Open DART returned a non-ZIP error"
            raise RuntimeError(f"Open DART error ({status}): {message}")
        except ElementTree.ParseError as exc:
            raise RuntimeError("Open DART response was not a valid ZIP archive") from exc
    return body


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Sync local Korean company dictionary from Open DART.")
    parser.add_argument("--from-zip", type=Path, help="Build dictionary from an already-downloaded corpCode ZIP file.")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="Destination JSON file path.")
    args = parser.parse_args(argv)

    if args.from_zip:
        raw_zip = args.from_zip.read_bytes()
    else:
        from app.core.config import get_settings

        env_key = os.environ.get("OPENDART_API_KEY", "").strip()
        cfg_key = get_settings().opendart_api_key
        api_key = env_key or (cfg_key.get_secret_value().strip() if cfg_key else "")
        if not api_key:
            print("OPENDART_API_KEY is not configured.", file=sys.stderr)
            return 1
        raw_zip = fetch_dart_corpcode_zip(api_key)

    parsed = parse_dart_corpcode_zip(raw_zip)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(parsed, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Synced {len(parsed['entries'])} companies to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
