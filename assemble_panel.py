"""Rebuild a price panel from verified daily release archives and an optional baseline."""

import argparse
from pathlib import Path

import pandas as pd

from pipeline import KEY, verify_bundle


def assemble(bundles: list[Path], baseline: Path | None = None,
             require_live: bool = True) -> pd.DataFrame:
    if not bundles:
        raise ValueError("No daily snapshot archives found.")
    frames = []
    present_days = set()
    if baseline:
        frames.append(pd.read_parquet(baseline))
        historic_days = pd.to_datetime(frames[0]["snapshot_date"], errors="raise")
        present_days.update(historic_days.dt.date.astype(str))
    for path in sorted(bundles):
        manifest, frame = verify_bundle(path, require_live=require_live)
        day = manifest["snapshot_date"]
        if day in present_days:
            raise ValueError(f"{day} occurs more than once. Pick one source for that date.")
        present_days.add(day)
        frames.append(frame)
    if frames[0][KEY].isna().any().any():
        raise ValueError("Baseline or first archive contains incomplete keys.")
    for frame in frames:
        frame["snapshot_date"] = pd.to_datetime(frame["snapshot_date"], errors="raise")
        frame["downloaded_at"] = frame["downloaded_at"].astype("string")
    panel = pd.concat(frames, ignore_index=True)
    if panel.duplicated(KEY).any() or panel[KEY].isna().any().any():
        raise ValueError("Assembled station/fuel/date keys are not complete and unique.")
    return panel.sort_values(KEY).reset_index(drop=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshots", type=Path, required=True)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--allow-synthetic", action="store_true", help="For local examples only")
    args = parser.parse_args()
    if args.output.exists():
        raise FileExistsError(args.output)
    panel = assemble(list(args.snapshots.glob("dgeg-*.zip")), args.baseline,
                     require_live=not args.allow_synthetic)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    panel.to_parquet(args.output, index=False)
    print(f"{len(panel):,} rows across {panel['snapshot_date'].nunique():,} days")


if __name__ == "__main__":
    main()
