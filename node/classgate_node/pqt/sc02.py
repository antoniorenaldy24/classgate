"""Jembatan data SC-02 (``labels.csv``) ke observasi PQT (SC-13).

Pipeline SC-10 menilai keputusan per lintasan terhadap ``labels.csv`` SC-02
lewat :func:`classgate_node.vision.pipeline.evaluate_against_labels`. Fungsi di
sini mengubah laporan itu menjadi :class:`TrackObservation` agar metrik PQT
S1–S6 dapat dihitung dari data rekaman yang sama.

Lintasan keluar (``arah=keluar``) tidak pernah menghasilkan keputusan pada
pipeline normal. Bila sebuah keputusan tidak cocok dengan label masuk tetapi
waktunya berdekatan dengan label keluar, keputusan itu dianggap pencatatan
lintasan keluar dan ditandai ``dicatat=True`` supaya S1 gagal pada
``catat_saat_keluar``. Tidak ada citra yang dibaca atau ditulis di sini.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from classgate_common.timeutil import parse_timestamp

from ..vision.decide import DecisionKind, TrackDecision
from ..vision.pipeline import LabelRecord, evaluate_against_labels
from .types import CAPTURED_DECISIONS, TrackObservation


def _decision_map(decisions: Sequence[TrackDecision]) -> dict[int, list[TrackDecision]]:
    mapping: dict[int, list[TrackDecision]] = {}
    for decision in decisions:
        if decision.kind is DecisionKind.IGNORED:
            continue
        mapping.setdefault(decision.track_id, []).append(decision)
    return mapping


def _take_decision(
    mapping: dict[int, list[TrackDecision]],
    *,
    track_id: int | None,
    jenis: str,
    waktu: str | None,
) -> TrackDecision | None:
    if track_id is None:
        return None
    bucket = mapping.get(track_id)
    if not bucket:
        return None
    for index, decision in enumerate(bucket):
        if decision.kind.value == jenis and decision.waktu_lintas == waktu:
            return bucket.pop(index)
    return None


def _nearest_exit(
    exits: Sequence[LabelRecord],
    *,
    used: set[int],
    waktu: str | None,
    tolerance_s: float,
) -> int | None:
    if waktu is None:
        return None
    epoch = parse_timestamp(waktu).timestamp()
    best_index: int | None = None
    best_diff: float | None = None
    for index, label in enumerate(exits):
        if index in used:
            continue
        diff = abs(parse_timestamp(label.waktu).timestamp() - epoch)
        if diff <= tolerance_s and (best_diff is None or diff < best_diff):
            best_index = index
            best_diff = diff
    return best_index


def observations_from_sc02(
    decisions: Sequence[TrackDecision],
    labels: Sequence[LabelRecord],
    *,
    identitas_map: Mapping[str, str] | None = None,
    time_tolerance_s: float = 2.0,
    kondisi: str | None = None,
    lebar_wajah_px: Mapping[int, float] | None = None,
    latensi_keputusan_s: Mapping[int, float] | None = None,
) -> tuple[TrackObservation, ...]:
    """Ubah keputusan SC-10 + ``labels.csv`` SC-02 menjadi observasi PQT.

    ``identitas_map`` memetakan pseudonim label (mis. ``R01``) ke ``siswa_id``
    fiktif. ``lebar_wajah_px``/``latensi_keputusan_s`` opsional dipetakan per
    ``track_id``; keduanya wajib untuk metrik S1 yang lengkap.
    """

    report = evaluate_against_labels(
        decisions,
        labels,
        identitas_map=identitas_map,
        time_tolerance_s=time_tolerance_s,
    )
    mapping = _decision_map(decisions)
    exits = [label for label in labels if label.arah == "keluar"]
    used_exits: set[int] = set()
    entries: list[TrackObservation] = []
    exit_observations: list[TrackObservation] = []
    widths = lebar_wajah_px or {}
    latencies = latensi_keputusan_s or {}

    for row in report.rows:
        if row.track_id is None:
            entries.append(
                TrackObservation(
                    tercapai=False,
                    waktu=row.waktu_lintas,
                    arah="masuk",
                    kondisi=kondisi,
                    keputusan="TIDAK_ADA",
                    identitas_label=row.identitas_label,
                    terdaftar=row.terdaftar_label,
                    salah_identitas=False,
                )
            )
            continue
        decision = _take_decision(
            mapping,
            track_id=row.track_id,
            jenis=row.jenis,
            waktu=row.waktu_lintas,
        )
        width = widths.get(row.track_id)
        latency = latencies.get(row.track_id)
        if row.catatan == "label_tidak_ada":
            exit_index = _nearest_exit(
                exits,
                used=used_exits,
                waktu=row.waktu_lintas,
                tolerance_s=time_tolerance_s,
            )
            if exit_index is not None:
                used_exits.add(exit_index)
                label = exits[exit_index]
                exit_observations.append(
                    TrackObservation(
                        tercapai=row.jenis in CAPTURED_DECISIONS,
                        waktu=label.waktu,
                        track_id=row.track_id,
                        arah="keluar",
                        lebar_wajah_px=width,
                        latensi_keputusan_s=latency,
                        kondisi=kondisi,
                        keputusan=row.jenis,
                        prediksi=decision.siswa_id if decision is not None else None,
                        identitas_label=label.identitas,
                        terdaftar=label.terdaftar,
                        salah_identitas=False,
                        dicatat=True,
                    )
                )
                continue
            entries.append(
                TrackObservation(
                    tercapai=row.jenis in CAPTURED_DECISIONS,
                    waktu=row.waktu_lintas,
                    track_id=row.track_id,
                    arah="masuk",
                    lebar_wajah_px=width,
                    latensi_keputusan_s=latency,
                    kondisi=kondisi,
                    keputusan=row.jenis,
                    prediksi=decision.siswa_id if decision is not None else None,
                    identitas_label=None,
                    terdaftar=None,
                    salah_identitas=None,
                )
            )
            continue
        entries.append(
            TrackObservation(
                tercapai=row.jenis in CAPTURED_DECISIONS,
                waktu=row.waktu_lintas,
                track_id=row.track_id,
                arah="masuk",
                lebar_wajah_px=width,
                latensi_keputusan_s=latency,
                kondisi=kondisi,
                keputusan=row.jenis,
                prediksi=decision.siswa_id if decision is not None else None,
                identitas_label=row.identitas_label,
                terdaftar=row.terdaftar_label,
                salah_identitas=row.catatan == "salah_identitas",
            )
        )

    for index, label in enumerate(exits):
        if index in used_exits:
            continue
        exit_observations.append(
            TrackObservation(
                tercapai=False,
                waktu=label.waktu,
                arah="keluar",
                kondisi=kondisi,
                identitas_label=label.identitas,
                terdaftar=label.terdaftar,
                salah_identitas=False,
                dicatat=False,
            )
        )
    return tuple([*entries, *exit_observations])


__all__ = ["observations_from_sc02"]
