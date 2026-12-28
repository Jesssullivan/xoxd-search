# xoxd-search: the one command is `just test` (TIN-8889, TIN-8469).

set shell := ["bash", "--noprofile", "--norc", "-eu", "-o", "pipefail", "-c"]

default:
    @just --list

# Nothing builds on this host. GF's head work runs the same rows for every pushed head, so whichever
# asks second gets the stored result. Pass labels a row names to ask for some of them. gf-test and
# gf-reapi-credhelper come from GloriousFlywheel's services/gf-reapi-cell/cmd/gf-test. -cell names the
# cell, because .bazelrc sets no build:gf --remote_executor and gf-test refuses without one.
# Ask the GF cell for the rows of .github/lanes.json over the work tree as it is.
[positional-arguments]
test *args:
    @command -v gf-test >/dev/null || { echo "The installed GF package must include gf-test and gf-reapi-credhelper." >&2; exit 2; }
    @exec gf-test -rows-only -include-builds -cell gf.xoxd.ai -root {{quote(justfile_directory())}} -from {{quote(invocation_directory())}} "$@"

# One batch call for the test rows and one for the build rows, from the repository cache only. The image
# build needs its base in that cache. //tests:lanes_test holds //tests:all to exactly the tests the rows
# name, so a new test joins the suite and a row and this recipe stays as it is.
# The targets of the rows with Bazel on this host. Local and non-qualifying.
test-local:
    @echo "test-local: local, non-qualifying (not GF execution)" >&2
    cd {{quote(justfile_directory())}} && bazel --batch test --config=offline //tests:all
    cd {{quote(justfile_directory())}} && bazel --batch build --config=offline //image:image //image:xoxd_search_publication
