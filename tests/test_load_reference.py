from pathlib import Path
import sys
import json
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src' / 'database'))
from load_reference import discover_days, timestamp, number, text_value


def test_empty_reference_rejected(tmp_path):
    with pytest.raises(ValueError, match='Aucun dossier'):
        discover_days(tmp_path)


def test_missing_files_rejected(tmp_path):
    d=tmp_path / 'date=2026-11-16'
    d.mkdir()
    with pytest.raises(FileNotFoundError):
        discover_days(tmp_path)


def test_naive_timestamp_rejected():
    with pytest.raises(ValueError, match='fuseau'):
        timestamp('2026-11-16 08:00:00')


def test_utc_timestamp_accepted():
    assert timestamp('2026-11-16T08:00:00+00:00').tzinfo is not None


def test_non_finite_rejected():
    with pytest.raises(ValueError,match='non fini'):
        number(float('inf'))


def test_identifier_validation():
    with pytest.raises(ValueError):
        text_value(None)
