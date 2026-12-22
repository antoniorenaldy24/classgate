"""TemplateStore terenkripsi AES-256-GCM.

Pemilik: ST — ST-04.
Rujukan: SSOT §5.2, §10.2, §11.1; INV-01, INV-02.
"""

from __future__ import annotations

import numpy as np
from classgate_common.crypto import NONCE_BYTES, decrypt, encrypt
from classgate_common.events import EventType

from classgate_node.interfaces import Emitter

from .database import NodeDatabase


def _aad(siswa_id: str, model_version: str, index: int) -> bytes:
    return f"{siswa_id}|{model_version}|{index}".encode()


class EncryptedTemplateStore:
    """Template wajah terenkripsi; vektor polos hanya ada di RAM.

    AAD mengikat ciphertext ke siswa, versi model, dan indeksnya, sehingga baris
    yang ditukar antar-siswa gagal didekripsi.
    """

    def __init__(
        self,
        database: NodeDatabase,
        key: bytes,
        emitter: Emitter,
        *,
        model_version: str | None = None,
    ) -> None:
        self.database = database
        self.model_version = model_version
        self._key = key
        self._emitter = emitter

    def put(self, siswa_id: str, model_version: str, vectors: np.ndarray) -> None:
        """Ganti seluruh template siswa untuk satu versi model."""

        if not siswa_id or not model_version:
            raise ValueError("siswa_id dan model_version wajib diisi")
        matrix = np.asarray(vectors, dtype="<f4")
        if matrix.ndim != 2 or 0 in matrix.shape or not np.isfinite(matrix).all():
            raise ValueError("vektor template harus berbentuk (k, d) dan terhingga")
        with self.database.transaction() as connection:
            connection.execute(
                "DELETE FROM template WHERE siswa_id = ? AND model_version = ?",
                (siswa_id, model_version),
            )
            for index, vector in enumerate(matrix):
                blob = encrypt(vector.tobytes(), self._key, _aad(siswa_id, model_version, index))
                connection.execute(
                    "INSERT INTO template (siswa_id, model_version, idx, nonce, ciphertext)"
                    " VALUES (?, ?, ?, ?, ?)",
                    (siswa_id, model_version, index, blob[:NONCE_BYTES], blob[NONCE_BYTES:]),
                )

    def roster_templates(self, kelas_id: str) -> dict[str, np.ndarray]:
        """Template siswa opt-in di satu kelas: ``siswa_id -> (k, d)``."""

        rows = self.database.query(
            "SELECT t.* FROM template t JOIN roster r ON r.siswa_id = t.siswa_id"
            " WHERE r.kelas_id = ? AND r.opt_in = 1 ORDER BY t.siswa_id, t.idx",
            (kelas_id,),
        )
        if self.model_version is not None:
            rows = [row for row in rows if row["model_version"] == self.model_version]
        elif len({row["model_version"] for row in rows}) > 1:
            raise ValueError("ada beberapa versi model; tentukan model_version aktif")
        grouped: dict[str, list[np.ndarray]] = {}
        for row in rows:
            plain = decrypt(
                bytes(row["nonce"]) + bytes(row["ciphertext"]),
                self._key,
                _aad(row["siswa_id"], row["model_version"], row["idx"]),
            )
            grouped.setdefault(row["siswa_id"], []).append(np.frombuffer(plain, dtype="<f4"))
        return {siswa_id: np.stack(vectors) for siswa_id, vectors in grouped.items()}

    def delete(self, siswa_id: str, alasan: str) -> None:
        """Hapus semua template siswa dan catat ``TEMPLATE_DELETED`` dalam satu transaksi."""

        with self.database.transaction() as connection:
            connection.execute("DELETE FROM template WHERE siswa_id = ?", (siswa_id,))
            self._emitter.emit(
                EventType.TEMPLATE_DELETED.value, {"siswa_id": siswa_id, "alasan": alasan}
            )
        self.database.truncate_wal()


__all__ = ["EncryptedTemplateStore"]
