"""Fix #814: Docker deposundan kaybolan katman gecici indirme hatasidir (mateaix/mateclaw)."""
import pytest

from backend.services.image_mirror import interrupted_pull

LOST = "docker: Error response from daemon: NotFound: content digest sha256:" + "e7" * 32 + ": not found"


@pytest.mark.parametrize("error", ["Unable to find image 'postgres:16' locally\n" + LOST, LOST])
def test_lost_layer_is_retried(error):
    assert interrupted_pull(error)


@pytest.mark.parametrize("error", [
    "Unable to find image 'postgres:99' locally\ndocker: Error response from daemon: manifest for postgres:99 not found: manifest unknown",
    LOST + "\nwrite /var/lib/docker: no space left on device",
    "docker: Error response from daemon: Conflict. The container name is already in use",
    "",
])
def test_lasting_errors_are_not_retried(error):
    assert not interrupted_pull(error)
