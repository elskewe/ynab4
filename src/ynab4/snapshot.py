"""Read and validate saved YNAB 4 budget snapshots."""

import csv
import io
import json
import re
import subprocess
import sys
from decimal import Decimal
from pathlib import Path


def _read_json(path: Path) -> dict:
    """Read a YNAB JSON object while preserving decimal amounts."""
    with path.open(encoding="utf-8-sig") as file:
        data = json.load(file, parse_float=Decimal)
    if not isinstance(data, dict):
        raise ValueError(f"{path}: expected a JSON object.")
    return data


def _sync_versions(value: object, path: Path) -> dict[str, int]:
    """Parse YNAB's per-device version string, such as A-76,B-5."""
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z]+-\d+(?:,[A-Za-z]+-\d+)*", value):
        raise ValueError(f"{path}: unrecognized YNAB synchronization version.")
    versions: dict[str, int] = {}
    for item in value.split(","):
        device, version = item.split("-")
        if device in versions:
            raise ValueError(f"{path}: duplicate device in YNAB synchronization version.")
        versions[device] = int(version)
    return versions


def _require_versions_in_snapshot(snapshot_versions: dict[str, int], value: object, path: Path) -> None:
    """Reject device versions newer than those in the chosen snapshot."""
    if any(version > snapshot_versions.get(device, 0) for device, version in _sync_versions(value, path).items()):
        raise ValueError(f"{path}: YNAB has changes not present in the selected snapshot; synchronize and close YNAB.")


def ensure_ynab_closed() -> None:
    """Reject reads while YNAB 4 is running on Windows."""
    if sys.platform != "win32":
        return
    result = subprocess.run(
        ["tasklist", "/FI", "IMAGENAME eq YNAB 4.exe", "/FO", "CSV", "/NH"],
        check=True,
        capture_output=True,
        text=True,
    )
    if any(row and row[0].casefold() == "ynab 4.exe" for row in csv.reader(io.StringIO(result.stdout))):
        raise ValueError("Close YNAB 4 before reading the budget.")


def _validate_snapshot_sync(
    diff_files: list[Path], snapshot_path: Path, snapshot: dict, device_path: Path, device: dict,
    devices: list[tuple[Path, dict]],
) -> None:
    """Ensure every locally visible device and change is included in the snapshot."""
    if not isinstance(snapshot, dict) or not isinstance(snapshot.get("fileMetaData"), dict):
        raise ValueError(f"{snapshot_path}: missing YNAB snapshot metadata.")
    snapshot_versions = _sync_versions(snapshot["fileMetaData"].get("currentKnowledge"), snapshot_path)
    if _sync_versions(device.get("knowledgeInFullBudgetFile"), device_path) != snapshot_versions:
        raise ValueError(f"{snapshot_path}: snapshot version does not match the YNAB device metadata.")
    for path, entry in devices:
        _require_versions_in_snapshot(snapshot_versions, entry.get("knowledge"), path)
    for path in diff_files:
        _require_versions_in_snapshot(snapshot_versions, _read_json(path).get("endVersion"), path)


def _latest_full_device(devices: list[tuple[Path, dict]], devices_path: Path) -> tuple[Path, dict]:
    """Choose a full snapshot whose versions include every other full snapshot."""
    full_devices = [
        (path, device, _sync_versions(device.get("knowledgeInFullBudgetFile"), path))
        for path, device in devices if device.get("hasFullKnowledge") is True
    ]
    if not full_devices:
        raise ValueError(f"{devices_path}: no device has a full YNAB snapshot.")
    for path, device, versions in full_devices:
        if all(
            all(versions.get(source, 0) >= version for source, version in other_versions.items())
            for _, _, other_versions in full_devices
        ):
            return path, device
    raise ValueError(f"{devices_path}: full YNAB snapshots have conflicting versions; synchronize and close YNAB.")


def _file_versions(paths: list[Path]) -> dict[Path, int]:
    """Record modification times for files used by a read."""
    return {path: path.stat().st_mtime_ns for path in paths}


def read_snapshot(budget_path: str | Path, *, require_closed: bool = False) -> dict:
    """Read the latest consistent full snapshot in a .ynab4 directory.

    Only changes visible on disk can be checked.
    Set require_closed to check for a running YNAB 4 process on Windows.
    """
    if require_closed:
        ensure_ynab_closed()

    metadata_path = Path(budget_path) / "Budget.ymeta"
    versions = _file_versions([metadata_path])
    metadata = _read_json(metadata_path)
    folder = metadata.get("relativeDataFolderName")
    if not isinstance(folder, str) or Path(folder).name != folder or folder in ("", ".", ".."):
        raise ValueError(f"{metadata_path}: invalid YNAB data folder.")
    data_path = metadata_path.parent / folder
    devices_path = data_path / "devices"
    device_files = sorted(devices_path.glob("*.ydevice"))
    if not device_files:
        raise ValueError(f"{devices_path}: no YNAB devices found.")
    diff_files = sorted(data_path.glob("*/*.ydiff"))
    versions.update(_file_versions(device_files + diff_files))
    devices = [(path, _read_json(path)) for path in device_files]
    device_path, device = _latest_full_device(devices, devices_path)
    guid = device.get("deviceGUID")
    if not isinstance(guid, str) or Path(guid).name != guid or guid in ("", ".", ".."):
        raise ValueError(f"{device_path}: invalid YNAB device ID.")
    snapshot_path = data_path / guid / "Budget.yfull"
    versions.update(_file_versions([snapshot_path]))
    snapshot = _read_json(snapshot_path)
    _validate_snapshot_sync(diff_files, snapshot_path, snapshot, device_path, device, devices)
    current_files = [metadata_path, snapshot_path, *devices_path.glob("*.ydevice"), *data_path.glob("*/*.ydiff")]
    if _file_versions(current_files) != versions:
        raise ValueError("YNAB budget files changed during the read; synchronize and try again.")
    return snapshot
