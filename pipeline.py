"""Collect or validate one DGEG snapshot. Each release asset contains one day."""

import argparse
from datetime import date, datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import re
import tempfile
import zipfile
from zoneinfo import ZoneInfo

import pandas as pd


SOURCE = "https://precoscombustiveis.dgeg.gov.pt/estatistica/postos/#download"
LISBON = ZoneInfo("Europe/Lisbon")
FUELS = {
    "Gasolina simples 95": "gasoline_95",
    "Gasolina especial 98": "gasoline_98",
    "Gasóleo simples": "diesel_regular",
    "Gasóleo especial": "diesel_premium",
}
KEY = ["snapshot_date", "station_id", "fuel_type"]
SOURCE_COLUMNS = {
    "Nome": "station_name",
    "Marca": "brand",
    "Municipio": "municipality",
    "Distrito": "district",
    "TipoPosto": "station_type",
    "Morada": "address",
    "Localidade": "locality",
    "CodPostal": "postcode",
}
REQUIRED = {*SOURCE_COLUMNS, "Combustivel", "Preco", "DataAtualizacao", "Latitude", "Longitude"}


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def normal_text(value) -> str:
    return "" if pd.isna(value) else re.sub(r"\s+", " ", str(value).strip().lower())


def station_key(name, brand, latitude, longitude) -> str:
    # Match the historical downloader's key for continuity across the cutover.
    fields = [
        normal_text(name),
        normal_text(brand),
        f"{latitude:.5f}" if pd.notna(latitude) else "",
        f"{longitude:.5f}" if pd.notna(longitude) else "",
    ]
    return hashlib.md5("||".join(fields).encode(), usedforsecurity=False).hexdigest()[:16]


def collect_csv(target: Path) -> None:
    """Use the same public CSV export as the legacy collector."""
    from playwright.sync_api import TimeoutError as PlaywrightTimeout, sync_playwright

    with sync_playwright() as browser_api:
        browser = browser_api.chromium.launch(headless=True)
        try:
            page = browser.new_page(accept_downloads=True)
            page.goto(SOURCE, wait_until="domcontentloaded", timeout=60_000)
            for label in ("NÃO OBRIGADO!", "Não obrigado!", "NAO OBRIGADO!"):
                try:
                    page.get_by_text(label, exact=True).first.click(timeout=1_500)
                    break
                except PlaywrightTimeout:
                    continue
            select = page.locator("select").first
            select.wait_for(timeout=25_000)
            page.wait_for_function(
                """labels => {
                    const select = document.querySelector('select');
                    if (!select) return false;
                    const options = [...select.options].map(x => x.text.trim().toLowerCase());
                    return labels.every(x => options.includes(x.toLowerCase()));
                }""", arg=list(FUELS), timeout=30_000,
            )
            options = select.locator("option").evaluate_all(
                "els => Object.fromEntries(els.map(e => [e.text.trim().toLowerCase(), e.value]))"
            )
            select.select_option(value=[options[name.lower()] for name in FUELS])
            page.get_by_role("button", name="Procurar").click(timeout=20_000)
            with page.expect_download(timeout=60_000) as download_info:
                page.get_by_text("Exportar para CSV", exact=True).click(timeout=30_000)
            download_info.value.save_as(target)
        finally:
            browser.close()


def normalise(raw: bytes, captured: datetime, source_file: str) -> tuple[pd.DataFrame, dict]:
    if captured.tzinfo is None:
        raise ValueError("Capture timestamp must include a timezone.")
    source = pd.read_csv(io.BytesIO(raw), sep=";", encoding="utf-8-sig",
                         dtype={"CodPostal": str}, low_memory=False)
    if missing := REQUIRED.difference(source.columns):
        raise ValueError(f"Missing export columns: {', '.join(sorted(missing))}")
    fuel = source["Combustivel"].astype("string").str.strip().map(FUELS)
    bad_fuels = fuel.isna()
    if bad_fuels.any():
        raise ValueError(f"Unexpected fuel label in {int(bad_fuels.sum())} source rows.")
    result = pd.DataFrame()
    result["snapshot_date"] = [captured.astimezone(LISBON).date()] * len(source)
    result["downloaded_at"] = captured.astimezone(timezone.utc).isoformat()
    result["price_update_ts"] = pd.to_datetime(
        source["DataAtualizacao"], format="mixed", errors="coerce"
    )
    result["fuel_type"] = fuel
    result["fuel_type_label"] = source["Combustivel"].astype("string").str.strip()
    for field, column in SOURCE_COLUMNS.items():
        result[column] = source[field].astype("string").str.strip()
    result["latitude"] = pd.to_numeric(source["Latitude"], errors="coerce")
    result["longitude"] = pd.to_numeric(source["Longitude"], errors="coerce")
    result["price_raw"] = source["Preco"].astype("string")
    result["price_eur"] = pd.to_numeric(
        result["price_raw"].str.replace(r"[€\s]", "", regex=True)
        .str.replace(",", ".", regex=False), errors="coerce",
    )
    result["station_id"] = [
        station_key(*row) for row in result[
            ["station_name", "brand", "latitude", "longitude"]
        ].itertuples(index=False, name=None)
    ]
    result["station_fuel_id"] = result["station_id"] + "_" + result["fuel_type"]
    result["source_file"] = source_file
    for col in ("station_name", "brand", "address"):
        result[f"{col}_norm"] = result[col].map(normal_text)
    result["row_hash"] = [
        hashlib.md5("||".join(map(str, row)).encode(), usedforsecurity=False).hexdigest()[:16]
        for row in result[KEY + ["price_eur"]].itertuples(index=False, name=None)
    ]

    if set(result["fuel_type"]) != set(FUELS.values()):
        raise ValueError("Export does not contain all four requested fuels.")
    invalid_price = ~result["price_eur"].between(0.01, 20).fillna(False)
    if invalid_price.any():
        raise ValueError(f"Missing or implausible price in {int(invalid_price.sum())} rows.")
    duplicate_rows = result[result.duplicated(KEY, keep=False)]
    conflicts = duplicate_rows.groupby(KEY, observed=True)["price_eur"].nunique()
    if conflicts.gt(1).any():
        raise ValueError("Conflicting prices under a station/fuel/date key.")
    result = result.drop_duplicates(KEY, keep="last").sort_values(KEY).reset_index(drop=True)
    return result, {
        "source_rows": len(source),
        "duplicate_keys_collapsed": len(source) - len(result),
        "unparsed_price_update_rows": int(result["price_update_ts"].isna().sum()),
        "missing_coordinates_rows": int(result[["latitude", "longitude"]].isna().any(axis=1).sum()),
    }


def make_bundle(raw: bytes, captured: datetime, target: Path, synthetic: bool = False) -> dict:
    day = captured.astimezone(LISBON).date().isoformat()
    if target.name != f"dgeg-{day}.zip":
        raise ValueError("Archive name does not match the capture date.")
    frame, quality = normalise(raw, captured, f"{day}_dgeg_postos_raw.csv")
    if not synthetic and len(frame) < 1_000:
        raise ValueError(f"Live export appears incomplete: {len(frame)} usable rows.")
    data = frame.to_parquet(index=False)
    manifest = {
        "schema_version": 1,
        "synthetic": synthetic,
        "snapshot_date": day,
        "captured_at_utc": captured.astimezone(timezone.utc).isoformat(),
        "source_url": None if synthetic else SOURCE,
        "source_csv_sha256": sha256(raw),
        "collector_commit": os.environ.get("GITHUB_SHA"),
        "rows": len(frame),
        "stations": frame["station_id"].nunique(),
        "rows_by_fuel": {str(k): int(v) for k, v in frame.groupby("fuel_type").size().items()},
        "quality": quality,
        "sha256_prices_parquet": sha256(data),
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(target, "x", compression=zipfile.ZIP_DEFLATED) as bundle:
        bundle.writestr("manifest.json", json.dumps(manifest, indent=2, ensure_ascii=False))
        bundle.writestr("prices.parquet", data)
    verify_bundle(target, require_live=not synthetic)
    return manifest


def verify_bundle(path: Path, require_live: bool = False) -> tuple[dict, pd.DataFrame]:
    with zipfile.ZipFile(path) as bundle:
        if sorted(bundle.namelist()) != ["manifest.json", "prices.parquet"]:
            raise ValueError("Unexpected archive members.")
        if bundle.getinfo("manifest.json").file_size > 64 * 1024:
            raise ValueError("Manifest exceeds the expected size.")
        if bundle.getinfo("prices.parquet").file_size > 100 * 1024**2:
            raise ValueError("Snapshot exceeds the expected size.")
        manifest = json.loads(bundle.read("manifest.json"))
        data = bundle.read("prices.parquet")
    if manifest["schema_version"] != 1:
        raise ValueError("Unsupported snapshot schema.")
    if require_live and (manifest["synthetic"] or manifest["source_url"] != SOURCE):
        raise ValueError("Expected a live DGEG snapshot.")
    day = date.fromisoformat(manifest["snapshot_date"])
    if path.name != f"dgeg-{day.isoformat()}.zip" or sha256(data) != manifest["sha256_prices_parquet"]:
        raise ValueError("Snapshot name or SHA-256 mismatch.")
    frame = pd.read_parquet(io.BytesIO(data))
    if frame.empty or frame.duplicated(KEY).any() or frame[KEY].isna().any().any():
        raise ValueError("Empty, duplicate or incomplete snapshot key.")
    if set(frame["snapshot_date"]) != {day} or len(frame) != manifest["rows"]:
        raise ValueError("Snapshot date or row count mismatch.")
    counts = {str(k): int(v) for k, v in frame.groupby("fuel_type").size().items()}
    if counts != manifest["rows_by_fuel"] or set(counts) != set(FUELS.values()):
        raise ValueError("Fuel coverage mismatch.")
    if frame["station_id"].nunique() != manifest["stations"]:
        raise ValueError("Station count mismatch.")
    if not frame["price_eur"].between(0.01, 20).fillna(False).all():
        raise ValueError("Snapshot contains invalid prices.")
    return manifest, frame


def main() -> None:
    cli = argparse.ArgumentParser(description=__doc__)
    actions = cli.add_subparsers(dest="action", required=True)
    live = actions.add_parser("collect", help="Download and validate today's public snapshot")
    live.add_argument("--output", type=Path, required=True)
    demo = actions.add_parser("demo", help="Build and validate a synthetic snapshot")
    demo.add_argument("--output", type=Path, required=True)
    check = actions.add_parser("verify", help="Check archive hashes, keys and coverage")
    check.add_argument("archive", type=Path)
    check.add_argument("--live", action="store_true")
    args = cli.parse_args()
    if args.action == "verify":
        manifest, _ = verify_bundle(args.archive, require_live=args.live)
    elif args.action == "demo":
        example = Path(__file__).parent / "examples" / "synthetic_snapshot.csv"
        manifest = make_bundle(example.read_bytes(), datetime(2026, 1, 1, 12, tzinfo=timezone.utc),
                               args.output, synthetic=True)
    else:
        start = datetime.now(timezone.utc)
        with tempfile.TemporaryDirectory(prefix="dgeg-") as tmp:
            raw_path = Path(tmp) / "dgeg.csv"
            collect_csv(raw_path)
            captured = datetime.now(timezone.utc)
            if start.astimezone(LISBON).date() != captured.astimezone(LISBON).date():
                raise ValueError("Capture crossed midnight in Lisbon. Rerun for the new date.")
            manifest = make_bundle(raw_path.read_bytes(), captured, args.output)
    print(json.dumps(manifest, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
