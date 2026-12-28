# SPDX-License-Identifier: AGPL-3.0-or-later
"""The files GF stores the image from (TIN-8889).

image/export_publication.py runs here on small layouts it reads as it reads
the real one, links to the layers included. It refuses an image whose base or
number of added layers is not the pinned one, and the manifest it writes is
the layout's own, byte for byte. The pins that must agree are read from the
files that hold them.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).absolute().parents[1]
TOOL = ROOT / "image/export_publication.py"
BUILD = (ROOT / "image/BUILD.bazel").read_text()
AGENTS = (ROOT / "AGENTS.md").read_text()
RULE = (ROOT / "image/publication.bzl").read_text()
OCI = "application/vnd.oci.image."
BASE = [b"base 0", b"base 1", b"base 2"]
ADDED = [b"whiteouts", b"searx", b"xoxd_search", b"theme"]


def sha(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def layout(root: Path, layers: list[bytes]) -> Path:
    """An OCI layout whose layer blobs are links, as rules_oci writes them."""
    blobs = root / "blobs/sha256"
    blobs.mkdir(parents=True)

    def put(data: bytes, kind: str, link: bool = False) -> dict:
        path = blobs / sha(data)[7:]
        if link:
            source = root.parent / f"{root.name}-{sha(data)[7:]}.tar"
            source.write_bytes(data)
            path.symlink_to(f"../../../{source.name}")
        else:
            path.write_bytes(data)
        return {"mediaType": OCI + kind, "digest": sha(data), "size": len(data)}

    config = put(json.dumps({"rootfs": {"diff_ids": [sha(d) for d in layers]}}).encode(), "config.v1+json")
    manifest = {
        "schemaVersion": 2,
        "mediaType": OCI + "manifest.v1+json",
        "config": config,
        "layers": [put(d, "layer.v1.tar", link=True) for d in layers],
    }
    # Indented, as rules_oci writes it: a parse and a dump would change the digest.
    index = {"schemaVersion": 2, "manifests": [put(json.dumps(manifest, indent=2).encode(), "manifest.v1+json")]}
    (root / "index.json").write_text(json.dumps(index))
    return root


def digest(root: Path) -> str:
    return json.loads((root / "index.json").read_text())["manifests"][0]["digest"]


def export(out: Path, image: Path, base: Path, pin: str | None = None, added: int = 4):
    out.mkdir()
    layers = [out / f"layer-{i}.tar" for i in range(added)]
    args = ["--image", image, "--base", base, "--base-manifest", pin or digest(base)]
    args += ["--manifest", out / "manifest.json", "--config", out / "config.json"]
    for path in layers:
        args += ["--layer", path]
    return subprocess.run([sys.executable, "-I", TOOL, *args], capture_output=True, text=True, check=False)


@pytest.fixture
def base(tmp_path):
    return layout(tmp_path / "base", BASE)


def test_the_manifest_file_has_the_digest_of_the_image(tmp_path, base):
    image = layout(tmp_path / "image", BASE + ADDED)
    run = export(tmp_path / "out", image, base)
    assert run.returncode == 0, run.stderr
    manifest = (tmp_path / "out/manifest.json").read_bytes()
    assert sha(manifest) == digest(image)
    parsed = json.loads(manifest)
    assert sha((tmp_path / "out/config.json").read_bytes()) == parsed["config"]["digest"]
    files = [tmp_path / f"out/layer-{i}.tar" for i in range(4)]
    assert [f.read_bytes() for f in files] == ADDED
    assert not any(f.is_symlink() for f in (tmp_path / "out").iterdir())


def test_two_exports_write_the_same_files(tmp_path, base):
    image = layout(tmp_path / "image", BASE + ADDED)
    outs = [tmp_path / "one", tmp_path / "two"]
    for out in outs:
        assert export(out, image, base).returncode == 0
    one, two = ({f.name: f.read_bytes() for f in out.iterdir()} for out in outs)
    assert len(one) == 6
    assert one == two


@pytest.mark.parametrize("added", [3, 5])
def test_another_number_of_added_layers_fails(tmp_path, base, added):
    image = layout(tmp_path / "image", BASE + (ADDED + [b"fifth"])[:added])
    run = export(tmp_path / "out", image, base)
    assert run.returncode != 0
    assert f"the image adds {added} layers to the base and added_layers is 4" in run.stderr
    assert list((tmp_path / "out").iterdir()) == []


@pytest.mark.parametrize(
    ("layers", "wrong"),
    [
        ([BASE[0], BASE[2], BASE[1]] + ADDED, 1),
        ([BASE[0], BASE[1], b"another"] + ADDED, 2),
        ([b"first", *BASE] + ADDED, 0),
        (BASE[:2], 2),
    ],
    ids=["swapped", "replaced", "prepended", "cut"],
)
def test_an_image_that_does_not_start_with_the_base_fails(tmp_path, base, layers, wrong):
    image = layout(tmp_path / "image", layers)
    run = export(tmp_path / "out", image, base)
    assert run.returncode != 0
    assert f"layer {wrong} of the image is not layer {wrong} of the 3 base layers" in run.stderr


def test_a_base_other_than_the_pin_fails(tmp_path, base):
    image = layout(tmp_path / "image", BASE + ADDED)
    run = export(tmp_path / "out", image, base, pin=sha(b"old base"))
    assert run.returncode != 0
    assert f"the base manifest is {digest(base)} and base_manifest pins {sha(b'old base')}" in run.stderr


def test_a_blob_that_differs_from_its_descriptor_fails(tmp_path, base):
    image = layout(tmp_path / "image", BASE + ADDED)
    (tmp_path / f"image-{sha(ADDED[1])[7:]}.tar").write_bytes(b"SEARX")
    run = export(tmp_path / "out", image, base)
    assert run.returncode != 0
    assert f"blob {sha(ADDED[1])}" in run.stderr


def _rule(kind: str) -> str:
    return re.search(rf"^{kind}\(\n.*?^\)", BUILD, re.S | re.M).group(0)


def test_the_base_pins_agree():
    module = (ROOT / "MODULE.bazel").read_text()
    pull = re.search(r'oci\.pull\(\s*name = "searxng_base",.*?\n\)', module, re.S).group(0)
    (index,) = re.findall(r'digest = "(sha256:[0-9a-f]{64})"', pull)
    assert re.findall(r'"ai\.xoxd\.search\.base-digest": "([^"]*)"', BUILD) == [index]
    assert re.findall(r"^- Base index: `([^`]*)`$", AGENTS, re.M) == [index]
    (manifest,) = re.findall(r'base_manifest = "([^"]*)"', BUILD)
    assert re.findall(r"^- Base manifest, linux/amd64, \d+ layers: `([^`]*)`$", AGENTS, re.M) == [manifest]


def test_added_layers_is_the_number_of_layer_tars():
    tars = re.search(r"tars = \[(.*?)\]", _rule("oci_image"), re.S).group(1)
    assert f"added_layers = {len(re.findall(r'":', tars))}," in _rule("image_publication")


def test_the_row_exports_this_target_to_the_pushed_package():
    row = json.loads((ROOT / ".github/lanes.json").read_text())["actions"]["publish-xoxd-search"]
    assert row["targets"] == ["//image:xoxd_search_publication"]
    assert 'name = "xoxd_search_publication"' in _rule("image_publication")
    groups = re.search(r"OutputGroupInfo\((.*?)\n        \)", RULE, re.S).group(1)
    assert re.findall(r"^ +(\w+) = ", groups, re.M) == row["result"]["output_groups"]
    assert row["result"] == {
        "mode": "export-regular-files",
        "output_groups": ["image_manifest", "image_config", "image_layers"],
        "image_repository": re.search(r'repository = "([^"]*)"', _rule("oci_push")).group(1),
    }
