"""ST-19 / TC-36: pemeriksa disk menemukan citra dan template polos."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from classgate_node.fakes import FakeEmitter
from classgate_node.identity import DATABASE_NAME, initialize, load_identity
from classgate_node.store import EncryptedTemplateStore, NodeDatabase

SCRIPT = Path(__file__).resolve().parents[1] / "tools" / "audit_disk.sh"
JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + b"\0" * 64
pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="skrip node Linux")


@pytest.fixture
def node_dir(tmp_path: Path) -> Path:
    """Folder data node dengan dua template terenkripsi."""

    initialize(tmp_path, "node-x1")
    database = NodeDatabase(tmp_path / DATABASE_NAME)
    identity = load_identity(tmp_path, database)
    with database.transaction() as connection:
        connection.execute("INSERT INTO roster VALUES ('sis-0101', 'kls-x1', 1)")
    vectors = np.random.default_rng(1).normal(size=(2, 128)).astype(np.float32)
    vectors /= np.linalg.norm(vectors, axis=1, keepdims=True)
    store = EncryptedTemplateStore(database, identity.template_key, FakeEmitter())
    store.put("sis-0101", "uji-v1", vectors)
    database.close()
    return tmp_path


def audit(folder: Path) -> tuple[int, str]:
    result = subprocess.run(["bash", str(SCRIPT), str(folder)], capture_output=True, text=True)
    return result.returncode, result.stdout + result.stderr


def test_clean_node_passes(node_dir: Path) -> None:
    code, output = audit(node_dir)
    assert code == 0, output
    assert "2 template, 0 temuan" in output


@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("crop.jpg", b"x"),
        ("tanpa-ekstensi", JPEG),
        ("sub/log.txt", b"catatan " * 200_000 + JPEG),
        ("wajah.npy", b"\x93NUMPY"),
        ("log-webp.txt", b"catatan " * 200 + b"RIFF\x10\0\0\0WEBPVP8 "),
        ("video", b"\0\0\0\x18ftypmp42"),
    ],
)
def test_images_are_found(node_dir: Path, name: str, content: bytes) -> None:
    path = node_dir / name
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(content)
    code, output = audit(node_dir)
    assert code == 1
    assert name in output


def test_plain_vectors_and_unknown_blobs_are_found(node_dir: Path) -> None:
    database = NodeDatabase(node_dir / DATABASE_NAME)
    plain = np.full(128, 0.09, dtype=np.float32).tobytes()
    with database.transaction() as connection:
        connection.execute("UPDATE template SET ciphertext = ? WHERE idx = 0", (plain,))
        connection.execute("CREATE TABLE debug (crop BLOB)")
    database.close()
    code, output = audit(node_dir)
    assert code == 1
    assert "template tidak terenkripsi" in output and "debug.crop" in output


def test_script_does_not_flag_itself(tmp_path: Path) -> None:
    (tmp_path / "audit_disk.sh").write_bytes(SCRIPT.read_bytes())
    assert audit(tmp_path)[0] == 0


def test_missing_folder_is_not_reported_clean(tmp_path: Path) -> None:
    assert audit(tmp_path / "tidak-ada")[0] == 2
