# SPDX-License-Identifier: AGPL-3.0-or-later
"""Write the manifest, the config and the added layers of an OCI layout as
regular files (TIN-8889). image/publication.bzl runs it.

Every blob is copied byte for byte and checked against its descriptor, so the
manifest file has the digest the layout's index names.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

MANIFEST = "application/vnd.oci.image.manifest.v1+json"


def blob(layout: Path, descriptor: dict) -> bytes:
    algorithm, _, value = descriptor["digest"].partition(":")
    data = (layout / "blobs" / algorithm / value).read_bytes()
    if algorithm != "sha256" or hashlib.sha256(data).hexdigest() != value or len(data) != descriptor["size"]:
        raise SystemExit(f"image publication: blob {descriptor['digest']} of {layout} differs from its descriptor")
    return data


def read_manifest(layout: Path) -> tuple[dict, bytes]:
    """The one image manifest of a layout: its descriptor and its bytes."""
    found = json.loads((layout / "index.json").read_bytes())["manifests"]
    if len(found) != 1 or found[0]["mediaType"] != MANIFEST:
        raise SystemExit(f"image publication: {layout} does not hold exactly one OCI image manifest")
    return found[0], blob(layout, found[0])


def identity(layer: dict) -> tuple:
    return layer["mediaType"], layer["digest"], layer["size"]


def export(image: Path, base: Path, base_manifest: str, manifest: Path, config: Path, layers: list[Path]) -> None:
    base_descriptor, base_raw = read_manifest(base)
    if base_descriptor["digest"] != base_manifest:
        raise SystemExit(
            f"image publication: the base manifest is {base_descriptor['digest']} and base_manifest pins"
            f" {base_manifest}. A new base also moves the layer pin on GF's side: see AGENTS.md, Image publication"
        )
    _, raw = read_manifest(image)
    parsed = json.loads(raw)
    base_layers = json.loads(base_raw)["layers"]
    count = len(base_layers)
    for i, layer in enumerate(base_layers):
        if i >= len(parsed["layers"]) or identity(parsed["layers"][i]) != identity(layer):
            raise SystemExit(f"image publication: layer {i} of the image is not layer {i} of the {count} base layers")
    added = parsed["layers"][count:]
    if len(added) != len(layers):
        raise SystemExit(
            f"image publication: the image adds {len(added)} layers to the base and added_layers is {len(layers)}"
        )
    manifest.write_bytes(raw)
    config.write_bytes(blob(image, parsed["config"]))
    for path, layer in zip(layers, added):
        path.write_bytes(blob(image, layer))


def main() -> None:
    parser = argparse.ArgumentParser()
    for name in ("--image", "--base", "--manifest", "--config"):
        parser.add_argument(name, type=Path, required=True)
    parser.add_argument("--base-manifest", required=True)
    parser.add_argument("--layer", type=Path, action="append", default=[], dest="layers")
    export(**vars(parser.parse_args()))


if __name__ == "__main__":
    main()
