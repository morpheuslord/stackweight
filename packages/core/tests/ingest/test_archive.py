import bz2
import gzip
import io
import stat
import struct
import tempfile
import zipfile
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from stackweight.errors import StackweightError
from stackweight.ingest.archive import (
    ALLOWED_SUFFIXES,
    ArchiveRejected,
    extract_archive,
)
from stackweight.ingest.limits import ArchiveLimits

# --- archive builders -----------------------------------------------------------------------


def _zip_bytes(entries: dict[str, bytes], compression: int = zipfile.ZIP_DEFLATED) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=compression) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _write(tmp: Path, data: bytes) -> Path:
    path = tmp / "upload.zip"
    path.write_bytes(data)
    return path


def _central_offset(data: bytes) -> int:
    eocd = data.rindex(b"PK\x05\x06")
    return struct.unpack_from("<I", data, eocd + 16)[0]


def _patch_single_entry(
    data: bytes, *, local_off: int, central_off: int, fmt: str, value: int
) -> bytes:
    """Patch one field of the only entry, in both the local and the central header."""
    out = bytearray(data)
    struct.pack_into(fmt, out, local_off, value)
    struct.pack_into(fmt, out, _central_offset(data) + central_off, value)
    return bytes(out)


def make_zip(tmp: Path, entries: dict[str, bytes], compression: int = zipfile.ZIP_DEFLATED) -> Path:
    return _write(tmp, _zip_bytes(entries, compression))


def make_zip_with_symlink(tmp: Path, name: str, mode: int = stat.S_IFLNK | 0o777) -> Path:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        info = zipfile.ZipInfo(name)
        info.create_system = 3
        info.external_attr = mode << 16
        zf.writestr(info, b"/etc/passwd")
    return _write(tmp, buf.getvalue())


def make_zip_with_forged_file_size(
    tmp: Path, name: str, *, real: int, header: int, fill: bytes = b"a"
) -> Path:
    data = _zip_bytes({name: fill * real})
    # file_size sits at offset 22 in the local header and offset 24 in the central header.
    return _write(
        tmp, _patch_single_entry(data, local_off=22, central_off=24, fmt="<I", value=header)
    )


def make_encrypted_zip(tmp: Path, name: str = "a.tf") -> Path:
    data = _zip_bytes({name: b"x"}, zipfile.ZIP_STORED)
    # general purpose flags sit at offset 6 (local) and 8 (central); bit 0 marks encryption.
    return _write(tmp, _patch_single_entry(data, local_off=6, central_off=8, fmt="<H", value=0x1))


def make_zip_with_raw_name(tmp: Path, raw: bytes, *, utf8_flag: bool = False) -> Path:
    placeholder = b"N" * len(raw)
    data = _zip_bytes({placeholder.decode(): b"x"}, zipfile.ZIP_STORED).replace(placeholder, raw)
    if utf8_flag:
        data = _patch_single_entry(data, local_off=6, central_off=8, fmt="<H", value=0x800)
    return _write(tmp, data)


def corrupt_crc(tmp: Path) -> Path:
    data = _zip_bytes({"a.tf": b"resource {}"}, zipfile.ZIP_STORED)
    return _write(tmp, _patch_single_entry(data, local_off=14, central_off=16, fmt="<I", value=0))


def rejection(archive: Path, dest: Path, limits: ArchiveLimits | None = None) -> str:
    with pytest.raises(ArchiveRejected) as info:
        if limits is None:
            extract_archive(archive, dest)
        else:
            extract_archive(archive, dest, limits)
    return info.value.reason


def skipped(archive: Path, dest: Path) -> dict[str, str]:
    return {s.name: s.reason for s in extract_archive(archive, dest).skipped}


# --- the rules ------------------------------------------------------------------------------


def test_rejects_parent_traversal(tmp_path: Path) -> None:
    assert rejection(make_zip(tmp_path, {"../evil.tf": b"x"}), tmp_path / "out") == "path_traversal"


def test_rejects_nested_parent_traversal(tmp_path: Path) -> None:
    archive = make_zip(tmp_path, {"a/b/../../../evil.tf": b"x"})
    assert rejection(archive, tmp_path / "out") == "path_traversal"


def test_rejects_absolute_path(tmp_path: Path) -> None:
    assert rejection(make_zip(tmp_path, {"/etc/x.tf": b"x"}), tmp_path / "out") == "path_traversal"


def test_rejects_windows_drive(tmp_path: Path) -> None:
    assert rejection(make_zip(tmp_path, {"C:\\x.tf": b"x"}), tmp_path / "out") == "path_traversal"


def test_rejects_drive_relative_path(tmp_path: Path) -> None:
    assert rejection(make_zip(tmp_path, {"c:x.tf": b"x"}), tmp_path / "out") == "path_traversal"


def test_rejects_unc_path(tmp_path: Path) -> None:
    archive = make_zip(tmp_path, {"\\\\server\\share\\x.tf": b"x"})
    assert rejection(archive, tmp_path / "out") == "path_traversal"


def test_rejects_backslash_traversal(tmp_path: Path) -> None:
    assert (
        rejection(make_zip(tmp_path, {"a\\..\\..\\x.tf": b"x"}), tmp_path / "out")
        == "path_traversal"
    )


def test_traversal_in_unwritten_entry_still_rejects(tmp_path: Path) -> None:
    assert rejection(make_zip(tmp_path, {"../run.sh": b"x"}), tmp_path / "out") == "path_traversal"


def test_normalises_backslashes(tmp_path: Path) -> None:
    r = extract_archive(make_zip(tmp_path, {"infra\\main.tf": b"x"}), tmp_path / "out")
    assert (tmp_path / "out/infra/main.tf").exists()
    assert r.written == [Path("infra/main.tf")]


def test_dot_segments_are_dropped(tmp_path: Path) -> None:
    r = extract_archive(make_zip(tmp_path, {"./a/./main.tf": b"x"}), tmp_path / "out")
    assert r.written == [Path("a/main.tf")]


def test_skips_symlink(tmp_path: Path) -> None:
    out = tmp_path / "out"
    assert skipped(make_zip_with_symlink(tmp_path, "link.tf"), out) == {"link.tf": "symlink"}
    assert not (out / "link.tf").exists()


def test_skips_special_file(tmp_path: Path) -> None:
    archive = make_zip_with_symlink(tmp_path, "pipe.tf", mode=stat.S_IFIFO | 0o644)
    assert skipped(archive, tmp_path / "out") == {"pipe.tf": "not_allowed"}


def test_regular_file_mode_is_written(tmp_path: Path) -> None:
    archive = make_zip_with_symlink(tmp_path, "main.tf", mode=stat.S_IFREG | 0o755)
    r = extract_archive(archive, tmp_path / "out")
    assert r.written == [Path("main.tf")]
    assert not (tmp_path / "out/main.tf").stat().st_mode & 0o111


def test_entry_count_limit(tmp_path: Path) -> None:
    archive = make_zip(tmp_path, {f"{i}.tf": b"" for i in range(11)})
    assert rejection(archive, tmp_path / "out", ArchiveLimits(max_entries=10)) == "too_many_entries"


def test_entry_count_at_limit_is_fine(tmp_path: Path) -> None:
    archive = make_zip(tmp_path, {f"{i}.tf": b"" for i in range(10)})
    assert (
        len(extract_archive(archive, tmp_path / "out", ArchiveLimits(max_entries=10)).written) == 10
    )


def test_streamed_size_limit(tmp_path: Path) -> None:
    archive = make_zip(tmp_path, {"a.tf": b"a" * 2048})
    assert (
        rejection(archive, tmp_path / "out", ArchiveLimits(max_extracted_bytes=1024)) == "too_large"
    )


def test_size_limit_counts_all_entries(tmp_path: Path) -> None:
    archive = make_zip(tmp_path, {"a.tf": b"a" * 600, "b.tf": b"b" * 600})
    assert (
        rejection(archive, tmp_path / "out", ArchiveLimits(max_extracted_bytes=1024)) == "too_large"
    )


def test_ratio_limit(tmp_path: Path) -> None:
    assert rejection(make_zip(tmp_path, {"a.tf": b"\0" * 10_000_000}), tmp_path / "out") == "ratio"


def test_ratio_limit_ignores_unwritten_entries(tmp_path: Path) -> None:
    r = extract_archive(make_zip(tmp_path, {"zeros.bin": b"\0" * 1_000_000}), tmp_path / "out")
    assert r.written == []


def test_header_lies_about_size(tmp_path: Path) -> None:
    archive = make_zip_with_forged_file_size(tmp_path, "a.tf", real=4096, header=10)
    assert (
        rejection(archive, tmp_path / "out", ArchiveLimits(max_extracted_bytes=1024)) == "too_large"
    )


def test_header_lies_about_ratio(tmp_path: Path) -> None:
    archive = make_zip_with_forged_file_size(
        tmp_path, "a.tf", real=5_000_000, header=10, fill=b"\0"
    )
    assert rejection(archive, tmp_path / "out") == "ratio"


def test_header_size_mismatch_under_limits_is_corrupt(tmp_path: Path) -> None:
    archive = make_zip_with_forged_file_size(tmp_path, "a.tf", real=40, header=10)
    assert rejection(archive, tmp_path / "out") == "not_a_zip"


def test_bad_crc_is_corrupt(tmp_path: Path) -> None:
    assert rejection(corrupt_crc(tmp_path), tmp_path / "out") == "not_a_zip"


def test_skips_disallowed_suffix(tmp_path: Path) -> None:
    assert skipped(make_zip(tmp_path, {"run.sh": b"x"}), tmp_path / "out") == {
        "run.sh": "not_allowed"
    }


def test_skips_nested_archive(tmp_path: Path) -> None:
    assert skipped(make_zip(tmp_path, {"inner.zip": b"PK.."}), tmp_path / "out") == {
        "inner.zip": "nested_archive"
    }


@pytest.mark.parametrize("name", ["a.tar.gz", "b.tgz", "c.7z", "d.JAR", "e.whl"])
def test_skips_nested_archive_suffixes(tmp_path: Path, name: str) -> None:
    assert skipped(make_zip(tmp_path, {name: b"x"}), tmp_path / "out") == {name: "nested_archive"}


@pytest.mark.parametrize(
    "payload",
    [
        gzip.compress(b"x"),
        bz2.compress(b"x"),
        _zip_bytes({"x.tf": b"x"}),
        b"\0" * 257 + b"ustar\x0000" + b"\0" * 10,
        b"\xfd7zXZ\x00rest",
    ],
)
def test_skips_renamed_nested_archive(tmp_path: Path, payload: bytes) -> None:
    out = tmp_path / "out"
    assert skipped(make_zip(tmp_path, {"vars.json": payload}), out) == {
        "vars.json": "nested_archive"
    }
    assert not (out / "vars.json").exists()


def test_rejects_encrypted(tmp_path: Path) -> None:
    assert rejection(make_encrypted_zip(tmp_path), tmp_path / "out") == "encrypted"


def test_rejects_encrypted_even_when_unwritten(tmp_path: Path) -> None:
    assert rejection(make_encrypted_zip(tmp_path, "notes.bin"), tmp_path / "out") == "encrypted"


def test_undecodable_name_skipped(tmp_path: Path) -> None:
    assert skipped(make_zip_with_raw_name(tmp_path, b"\xff\xfe.tf"), tmp_path / "out") == {
        "\ufffd\ufffd.tf": "undecodable_name"
    }


def test_control_character_name_skipped(tmp_path: Path) -> None:
    assert skipped(make_zip(tmp_path, {"a\x01.tf": b"x"}), tmp_path / "out") == {
        "a\\x01.tf": "undecodable_name"
    }


def test_utf8_name_without_flag_is_decoded(tmp_path: Path) -> None:
    r = extract_archive(make_zip_with_raw_name(tmp_path, "réseau.tf".encode()), tmp_path / "out")
    assert r.written == [Path("réseau.tf")]


def test_invalid_utf8_name_with_utf8_flag_rejects(tmp_path: Path) -> None:
    archive = make_zip_with_raw_name(tmp_path, b"\xff\xfe.tf", utf8_flag=True)
    assert rejection(archive, tmp_path / "out") == "not_a_zip"


def test_not_a_zip(tmp_path: Path) -> None:
    assert rejection(_write(tmp_path, b"not an archive at all"), tmp_path / "out") == "not_a_zip"


def test_unsupported_compression_rejects_written_entry(tmp_path: Path) -> None:
    archive = make_zip(tmp_path, {"a.tf": b"x" * 100}, zipfile.ZIP_BZIP2)
    assert rejection(archive, tmp_path / "out") == "not_a_zip"


def test_unsupported_compression_ignored_for_unwritten_entry(tmp_path: Path) -> None:
    archive = make_zip(tmp_path, {"a.bin": b"x" * 100}, zipfile.ZIP_BZIP2)
    assert extract_archive(archive, tmp_path / "out").written == []


def test_duplicate_entry_skipped(tmp_path: Path) -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("main.tf", b"first")
        with pytest.warns(UserWarning):
            zf.writestr("main.tf", b"second")
    r = extract_archive(_write(tmp_path, buf.getvalue()), tmp_path / "out")
    assert [s.reason for s in r.skipped] == ["duplicate"]
    assert (tmp_path / "out/main.tf").read_bytes() == b"first"


def test_file_and_directory_conflict_skipped(tmp_path: Path) -> None:
    archive = make_zip(tmp_path, {"inventory/hosts": b"[web]", "inventory/hosts/x.yml": b"a: 1"})
    r = extract_archive(archive, tmp_path / "out")
    assert r.written == [Path("inventory/hosts")]
    assert {s.name: s.reason for s in r.skipped} == {"inventory/hosts/x.yml": "duplicate"}


def test_directory_then_file_conflict_skipped(tmp_path: Path) -> None:
    archive = make_zip(tmp_path, {"inventory/hosts/x.yml": b"a: 1", "inventory/hosts": b"[web]"})
    r = extract_archive(archive, tmp_path / "out")
    assert r.written == [Path("inventory/hosts/x.yml")]
    assert {s.name: s.reason for s in r.skipped} == {"inventory/hosts": "duplicate"}


def test_case_only_difference_skipped(tmp_path: Path) -> None:
    r = extract_archive(make_zip(tmp_path, {"Main.tf": b"a", "main.tf": b"b"}), tmp_path / "out")
    assert r.written == [Path("Main.tf")]
    assert [s.reason for s in r.skipped] == ["duplicate"]


def test_unicode_normalisation_difference_skipped(tmp_path: Path) -> None:
    nfc, nfd = "caf\u00e9.tf", "cafe\u0301.tf"
    r = extract_archive(make_zip(tmp_path, {nfc: b"a", nfd: b"b"}), tmp_path / "out")
    assert r.written == [Path(nfc)]
    assert [s.reason for s in r.skipped] == ["duplicate"]


def test_name_too_long_for_filesystem_skipped(tmp_path: Path) -> None:
    name = "a" * 300 + ".tf"
    r = extract_archive(make_zip(tmp_path, {name: b"x", "ok.tf": b"x"}), tmp_path / "out")
    assert r.written == [Path("ok.tf")]
    assert {s.name: s.reason for s in r.skipped} == {name: "not_allowed"}


def test_other_write_errors_propagate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*_args: object, **_kwargs: object) -> None:
        raise PermissionError(13, "denied")

    archive = make_zip(tmp_path, {"a/a.tf": b"x"})
    (tmp_path / "out").mkdir()
    monkeypatch.setattr(Path, "mkdir", fail)
    with pytest.raises(PermissionError):
        extract_archive(archive, tmp_path / "out")


# --- what gets written ----------------------------------------------------------------------


def test_allowed_suffixes_match_spec() -> None:
    assert (
        frozenset(
            {".tf", ".tf.json", ".tfvars", ".tfvars.json", ".yml", ".yaml", ".json", ".ini", ".cfg"}
            | {".template", ".bicep", ".bicepparam", ".tpl", ".toml", ".hcl", ".gotmpl"}
        )
        == ALLOWED_SUFFIXES
    )


def test_files_known_by_their_name(tmp_path: Path) -> None:
    names = ["over/Kustomization", "chart/.helmignore"]
    archive = make_zip(tmp_path, dict.fromkeys([*names, "chart/.env", "LICENSE"], b"x"))
    extract_archive(archive, tmp_path / "out")
    assert sorted(p.name for p in (tmp_path / "out").rglob("*") if p.is_file()) == [
        ".helmignore",
        "Kustomization",
    ]


def test_writes_allowed_files_and_counts_everything(tmp_path: Path) -> None:
    entries = {
        "main.tf": b"",
        "vars.tf.json": b"{}",
        "prod.tfvars": b"",
        "prod.tfvars.json": b"{}",
        "site.yml": b"",
        "roles/web/tasks/main.yaml": b"",
        "ansible.cfg": b"",
        "hosts.ini": b"",
        ".terraform/modules/modules.json": b"{}",
        ".terraform/modules/vpc/main.tf": b"",
        "inventory/hosts": b"",
        "inventory/prod/group_vars/all": b"",
        "group_vars/web": b"",
        "host_vars/db1": b"",
        "README.md": b"",
        "Makefile": b"",
        "terraform.tfstate": b"{}",
        ".terraform/providers/aws/terraform-provider-aws": b"\x7fELF",
    }
    archive = make_zip(tmp_path, entries)
    r = extract_archive(archive, tmp_path / "out")
    assert r.files_total == len(entries)
    assert {p.as_posix() for p in r.written} == set(list(entries)[:14])
    assert {s.name for s in r.skipped} == set(list(entries)[14:])
    assert r.root == (tmp_path / "out").resolve()


def test_directory_entries_are_not_files(tmp_path: Path) -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.mkdir("infra")
        zf.writestr("infra/main.tf", b"x")
    r = extract_archive(_write(tmp_path, buf.getvalue()), tmp_path / "out")
    assert r.files_total == 1
    assert r.written == [Path("infra/main.tf")]
    assert r.skipped == []


def test_empty_file_written(tmp_path: Path) -> None:
    r = extract_archive(make_zip(tmp_path, {"empty.tf": b""}), tmp_path / "out")
    assert (tmp_path / "out/empty.tf").read_bytes() == b""
    assert r.written == [Path("empty.tf")]


def test_large_file_streams_intact(tmp_path: Path) -> None:
    body = bytes(range(256)) * 2000
    extract_archive(make_zip(tmp_path, {"big.json": body}, zipfile.ZIP_STORED), tmp_path / "out")
    assert (tmp_path / "out/big.json").read_bytes() == body


# --- destination handling -------------------------------------------------------------------


def test_existing_empty_destination_is_used(tmp_path: Path) -> None:
    (tmp_path / "out").mkdir()
    assert extract_archive(make_zip(tmp_path, {"a.tf": b""}), tmp_path / "out").written


def test_non_empty_destination_refused(tmp_path: Path) -> None:
    (tmp_path / "out").mkdir()
    (tmp_path / "out/old").write_text("x")
    with pytest.raises(FileExistsError):
        extract_archive(make_zip(tmp_path, {"a.tf": b""}), tmp_path / "out")


def test_rejection_leaves_new_destination_absent(tmp_path: Path) -> None:
    archive = make_zip(tmp_path, {"a.tf": b"ok", "b.tf": b"\0" * 10_000_000})
    rejection(archive, tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_rejection_empties_existing_destination(tmp_path: Path) -> None:
    (tmp_path / "out").mkdir()
    entries = {"c.tf": b"ok", "a/a.tf": b"ok", "b.tf": b"original-content"}
    data = _zip_bytes(entries, zipfile.ZIP_STORED).replace(b"original-content", b"tampered-content")
    assert rejection(_write(tmp_path, data), tmp_path / "out") == "not_a_zip"
    assert list((tmp_path / "out").iterdir()) == []


def test_archive_rejected_is_stackweight_error(tmp_path: Path) -> None:
    with pytest.raises(StackweightError, match="ratio"):
        extract_archive(make_zip(tmp_path, {"a.tf": b"\0" * 10_000_000}), tmp_path / "out")


@pytest.mark.parametrize("field", ["max_entries", "max_extracted_bytes", "max_compression_ratio"])
def test_limits_must_be_positive(field: str) -> None:
    with pytest.raises(ValueError, match=field):
        ArchiveLimits(**{field: 0})


def test_default_limits_match_spec() -> None:
    assert ArchiveLimits() == ArchiveLimits(
        max_entries=20000, max_extracted_bytes=1073741824, max_compression_ratio=200
    )


# --- properties -----------------------------------------------------------------------------

_name_chars = st.sampled_from([*"ab./\\:C", "..", "\x00", "é", " "])
_names = st.lists(_name_chars, min_size=1, max_size=12).map("".join).map(lambda s: s + ".tf")


@pytest.mark.filterwarnings("ignore:Duplicate name:UserWarning")
@settings(max_examples=150, deadline=None)
@given(names=st.lists(_names, min_size=1, max_size=4, unique=True))
def test_never_writes_outside_destination(names: list[str]) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        (base / "in").mkdir()
        archive = make_zip(base / "in", dict.fromkeys(names, b"x"))
        out = base / "work" / "out"
        out.parent.mkdir()
        try:
            result = extract_archive(archive, out)
        except ArchiveRejected as exc:
            assert exc.reason in {"path_traversal", "not_a_zip"}
            assert not out.exists()
        else:
            for rel in result.written:
                assert not rel.is_absolute()
                assert (out / rel).resolve().is_relative_to(out.resolve())
        outside = {p for p in base.rglob("*") if not p.is_relative_to(out)}
        assert outside == {base / "in", base / "in" / "upload.zip", base / "work"}


_SEED_ARCHIVE = _zip_bytes(
    {"main.tf": b'resource "x" "y" {}\n' * 20, "site.yml": b"- hosts: all\n"}
)


@settings(max_examples=300, deadline=None)
@given(
    flips=st.lists(
        st.tuples(st.integers(0, len(_SEED_ARCHIVE) - 1), st.integers(0, 255)),
        min_size=1,
        max_size=8,
    )
)
def test_corrupted_archives_only_raise_archive_rejected(flips: list[tuple[int, int]]) -> None:
    data = bytearray(_SEED_ARCHIVE)
    for offset, value in flips:
        data[offset] = value
    with tempfile.TemporaryDirectory() as tmp:
        archive = _write(Path(tmp), bytes(data))
        out = Path(tmp) / "out"
        try:
            result = extract_archive(archive, out)
        except ArchiveRejected:
            assert not out.exists()
        else:
            for rel in result.written:
                assert (out / rel).resolve().is_relative_to(out.resolve())
