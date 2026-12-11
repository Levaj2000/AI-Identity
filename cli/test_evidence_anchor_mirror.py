"""Tests for the Evidence Anchor mirror's append-only check (no live feed calls)."""

import json

import pytest

from scripts import evidence_anchor_mirror as mirror


def entry(n, **overrides):
    checkpoint = {
        "org_id": "org-a",
        "first_audit_id": n * 10 + 1,
        "last_audit_id": n * 10 + 10,
        "merkle_root": f"{n:064x}",
        "tree_size": 10,
        "signed_at": f"2026-12-0{n}T00:00:00Z",
        "signer_key_id": "key-1",
        "envelope": {"payloadType": "t", "payload": f"p{n}", "signatures": [{"sig": f"s{n}"}]},
    }
    checkpoint.update(overrides)
    return checkpoint


def test_growing_history_passes():
    held = [entry(1)]
    assert mirror.check_append_only(held, held + [entry(2)]) == []


def test_field_added_to_held_checkpoints_is_not_a_mutation():
    held = [entry(1), entry(2)]
    fresh = [entry(1, pq_envelope=None), entry(2, pq_envelope=None), entry(3, pq_envelope=None)]
    assert mirror.check_append_only(held, fresh) == []
    assert mirror.added_fields(held, fresh) == {"pq_envelope": 2}


def test_changed_envelope_is_a_mutation():
    held = [entry(1)]
    tampered = entry(1, envelope={"payloadType": "t", "payload": "p1", "signatures": []})
    violations = mirror.check_append_only(held, [tampered])
    assert len(violations) == 1
    assert violations[0].startswith("MUTATED:")
    assert "'envelope'" in violations[0]


def test_changed_field_is_a_mutation_even_when_a_field_is_added():
    held = [entry(1)]
    violations = mirror.check_append_only(held, [entry(1, tree_size=11, pq_envelope=None)])
    assert len(violations) == 1
    assert violations[0].startswith("MUTATED:")
    assert "'tree_size'" in violations[0]


def test_dropped_field_is_a_mutation():
    held = [entry(1)]
    served = entry(1)
    del served["signer_key_id"]
    violations = mirror.check_append_only(held, [served])
    assert len(violations) == 1
    assert violations[0].startswith("MUTATED:")
    assert "'signer_key_id'" in violations[0]


def test_vanished_checkpoint_is_reported():
    violations = mirror.check_append_only([entry(1), entry(2)], [entry(2)])
    assert violations == [
        f"DISAPPEARED: mirrored checkpoint {entry(1)['merkle_root']} is no longer served"
    ]


def test_rewritten_batch_slot_is_reported():
    rewritten = entry(1, merkle_root="f" * 64)
    violations = mirror.check_append_only([entry(1)], [rewritten])
    assert len(violations) == 1
    assert violations[0].startswith("REWRITTEN:")


def run_main(monkeypatch, tmp_path, fresh):
    monkeypatch.setattr(mirror, "fetch_history", lambda base_url: fresh)
    monkeypatch.setattr("sys.argv", ["evidence_anchor_mirror.py", "--out", str(tmp_path)])
    return mirror.main()


def read_snapshot(tmp_path):
    return [json.loads(line) for line in (tmp_path / mirror.SNAPSHOT).read_text().splitlines()]


@pytest.fixture
def held_snapshot(tmp_path):
    (tmp_path / mirror.SNAPSHOT).write_text(
        "".join(mirror._canonical(e) + "\n" for e in [entry(1), entry(2)])
    )
    return tmp_path


def test_added_field_is_mirrored_and_then_held_append_only(monkeypatch, held_snapshot, capsys):
    fresh = [entry(1, pq_envelope=None), entry(2, pq_envelope=None), entry(3, pq_envelope=None)]
    assert run_main(monkeypatch, held_snapshot, fresh) == 0
    assert read_snapshot(held_snapshot) == fresh
    assert "pq_envelope" in capsys.readouterr().out

    swapped = [entry(1, pq_envelope={"sig": "x"}), entry(2, pq_envelope=None), entry(3)]
    before = (held_snapshot / mirror.SNAPSHOT).read_text()
    assert run_main(monkeypatch, held_snapshot, swapped) == 2
    assert (held_snapshot / mirror.SNAPSHOT).read_text() == before
    err = capsys.readouterr().err
    assert "SPLIT-VIEW / ROLLBACK ALERT" in err
    assert "'pq_envelope'" in err


def test_mutation_refuses_the_snapshot(monkeypatch, held_snapshot):
    before = (held_snapshot / mirror.SNAPSHOT).read_text()
    assert run_main(monkeypatch, held_snapshot, [entry(1), entry(2, signer_key_id="key-2")]) == 2
    assert (held_snapshot / mirror.SNAPSHOT).read_text() == before
    assert not (held_snapshot / mirror.STATE).exists()
