"""image_publication: the regular files GloriousFlywheel stores an image from.

GF takes an image as three output groups of regular files and refuses the
layout directory that rules_oci writes. One action of this target writes them
all: GF joins each file to the action that made it, so a forwarded file of
another target is refused.
"""

def _image_publication_impl(ctx):
    def out(name):
        return ctx.actions.declare_file(ctx.label.name + "/" + name)

    manifest = out("manifest.json")
    config = out("config.json")
    layers = [out("layer-%d.tar" % i) for i in range(ctx.attr.added_layers)]

    args = ctx.actions.args()
    args.add("--image", ctx.file.image.path)
    args.add("--base", ctx.file.base.path)
    args.add("--base-manifest", ctx.attr.base_manifest)
    args.add("--manifest", manifest)
    args.add("--config", config)
    args.add_all(layers, before_each = "--layer")

    ctx.actions.run(
        executable = ctx.executable._export,
        # The layout links to the layer tars and to the base's blobs, so
        # both are inputs beside it.
        inputs = depset(
            [ctx.file.image, ctx.file.base],
            transitive = [ctx.attr.image[DefaultInfo].default_runfiles.files],
        ),
        outputs = [manifest, config] + layers,
        arguments = [args],
        mnemonic = "ExportImagePublication",
        progress_message = "Export image publication %{label}",
    )
    return [
        DefaultInfo(files = depset([manifest, config] + layers)),
        OutputGroupInfo(
            image_manifest = depset([manifest]),
            image_config = depset([config]),
            image_layers = depset(layers),
        ),
    ]

image_publication = rule(
    implementation = _image_publication_impl,
    attrs = {
        "image": attr.label(
            mandatory = True,
            allow_single_file = True,
            doc = "The oci_image whose layout is read.",
        ),
        "base": attr.label(
            mandatory = True,
            allow_single_file = True,
            doc = "The base layout the image was built on.",
        ),
        "base_manifest": attr.string(
            mandatory = True,
            doc = "The digest of the base's platform manifest. GF pins the layers of the same manifest.",
        ),
        "added_layers": attr.int(
            mandatory = True,
            doc = "How many layers the image adds to the base. The build fails when it adds another number.",
        ),
        "_export": attr.label(
            default = "//image:export_publication",
            executable = True,
            cfg = "exec",
        ),
    },
)
