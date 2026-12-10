import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from ocr_worker.config import Settings


@pytest.fixture(scope="session")
def settings() -> Settings:
    return Settings(precharger_modeles=False)


@pytest.fixture(scope="session")
def rendu():
    import synthetique

    return synthetique.rendu()
