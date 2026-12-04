# DGEG Fuel Price Pipeline

[![Snapshot tests](https://github.com/Teleyyy/dgeg-fuel-pipeline/actions/workflows/checks.yml/badge.svg)](https://github.com/Teleyyy/dgeg-fuel-pipeline/actions/workflows/checks.yml)
[![Live snapshot](https://github.com/Teleyyy/dgeg-fuel-pipeline/actions/workflows/daily.yml/badge.svg)](https://github.com/Teleyyy/dgeg-fuel-pipeline/actions/workflows/daily.yml)

A daily capture of posted Portuguese fuel prices from the [public DGEG export](https://precoscombustiveis.dgeg.gov.pt/estatistica/postos/#download). The pipeline selects four fuels, validates prices and station–fuel keys, and publishes one ZIP per observed day under a monthly release. Git contains the code, tests and a synthetic example.

| Start here | What you get |
| --- | --- |
| [Browse releases](https://github.com/Teleyyy/dgeg-fuel-pipeline/releases) | Daily ZIP files with `prices.parquet` and a JSON manifest |
| [Check the capture schedule](https://github.com/Teleyyy/dgeg-fuel-pipeline/actions/workflows/daily.yml) | Run summaries, observed dates, station and fuel counts |
| [Go to the historical archive](https://github.com/Teleyyy/dgeg-fuel-data-archive) | Original public scrape, snapshots, daily files and historical code |


**First verified live snapshot: [2026-12-04](https://github.com/Teleyyy/dgeg-fuel-pipeline/releases/download/snapshots-2026-12/dgeg-2026-12-04.zip).** 9,973 station–fuel rows across 3,095 station keys. The [capture run](https://github.com/Teleyyy/dgeg-fuel-pipeline/actions/runs/47404693162) and the [same-day verification rerun](https://github.com/Teleyyy/dgeg-fuel-pipeline/actions/runs/47405062966) completed successfully.

## Run the example offline

    python -m pip install -r requirements.txt
    python pipeline.py demo --output out/dgeg-2026-01-01.zip
    python pipeline.py verify out/dgeg-2026-01-01.zip
    python -m unittest discover -s tests -v

The sample has two fictional stations and four fuels. The live publisher accepts only portal captures. Every published archive is downloaded again and rechecked for hashes, station–fuel keys and fuel coverage.

## Assemble a panel

Download the wanted daily files from [Releases](https://github.com/Teleyyy/dgeg-fuel-pipeline/releases) to a directory. Then run:

    python assemble_panel.py --snapshots downloads --output out/panel.parquet
    python model_ready.py --input out/panel.parquet --output out/model_ready.parquet

To include the previously published history, download [the archived panel through 3 December 2026](https://github.com/Teleyyy/dgeg-fuel-data-archive/blob/1394d46da4cb85c9ce0334c37d5a1e0bf8670098/panel/main_data.parquet) and add `--baseline path/to/main_data.parquet` to the first command. The assembler rejects overlapping dates so a panel has one capture per day. Daily price changes require two prices on adjacent dates.

## Coverage and provenance

- Fuels are regular diesel, premium diesel, gasoline 95 and gasoline 98. Prices are posted prices in EUR/litre.
- Dates use Lisbon time. The snapshot date records collection. The provider's price update timestamp remains a separate field. A missing capture date is a gap and is left unfilled.
- The station key follows the historical collector's name, brand and coordinate rule. A change to those fields can split a location's history. Use an independently verified site crosswalk if physical continuity matters.
- Each manifest records the capture time, source page, source CSV checksum, row counts, fuel coverage and Parquet SHA-256. The raw export is used for processing. The daily release carries the normalized table.
- This public scrape is separate from the historical data supplied directly for the research project. Cite the DGEG portal as the source of the posted prices and the relevant capture date when using a snapshot.

The original repository remains the historical archive. Scheduled collection runs daily at 12:10 UTC. GitHub may delay or drop a scheduled run. Check the Actions status and capture date if a daily file is missing. Run the workflow manually to collect the current day.
