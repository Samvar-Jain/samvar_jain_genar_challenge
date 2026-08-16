from __future__ import annotations

from pathlib import Path

import pytest

from pader.data_layer import load_csv

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="session")
def dataset():
    return load_csv(FIXTURES / "sample_icsr.csv")


@pytest.fixture(scope="session")
def rows(dataset):
    return dataset.rows


@pytest.fixture(scope="session")
def cases(dataset):
    return dataset.cases
