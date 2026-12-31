# Artifact Dotlist

Package a build directory with all visible files and just the dotfiles
you name. Keep `.well-known/site.json` without adding its siblings.
Preview the selection, write a ZIP, then compare a downloaded copy to
the original output by name and bytes.

[GitHub's upload-artifact action](https://github.com/actions/upload-artifact#uploading-hidden-files)
skips dot paths by default. [Issue 614](https://github.com/actions/upload-artifact/issues/614)
describes the problem with opting in for a whole folder. Dotlist prepares
a single ordinary ZIP locally. It never uploads anything.

## Install and run

Download the source ZIP from Releases. Extract and copy `dotlist.py` to
your tools directory. Use Python 3.9+ with zlib. No pip packages required.
Run the example from the folder containing the script and a dedicated
build directory called `dist`. Suppose it contains these files

```text
dist/
  index.html
  assets/data.bin
  .nojekyll
  .env
  .well-known/site.json
  .well-known/.env
```

```sh
python -I dotlist.py plan dist --include .nojekyll --include .well-known/site.json
python -I dotlist.py pack dist site.zip --include .nojekyll --include .well-known/site.json
python -I dotlist.py verify dist site.zip --include .nojekyll --include .well-known/site.json
```

The plan prints this JSON list

```json
[".nojekyll", ".well-known/site.json", "assets/data.bin", "index.html"]
```

Both .env files stay out. Review all selected files before sharing.
Upload only `site.zip` from a successful run. If your CI service wraps
it in another archive, extract the outer wrapper before verifying.
Keep the same build directory available for comparison.

## Stop if the reviewed file list changes

A log generated after review can otherwise enter the archive and pass
verification against the updated directory. Save the plan outside the
build tree, review it, and keep that same file for both commands.

```sh
python -I dotlist.py plan dist --check-modes > reviewed.json
python -I dotlist.py pack dist site.zip --check-modes --expect-plan reviewed.json
python -I dotlist.py verify dist site.zip --check-modes --expect-plan reviewed.json
```

Repeat all selection and mode flags. A mismatch exits 1 before creating
the ZIP. Invalid plans exit 2. The JSON must fit in 16 MiB. Plain plans
compare the sorted list in order. Mode plans compare path and Unix mode
pairs regardless of key order. The formats are distinct. Duplicate paths
are rejected. Protect the reviewed plan from changes. It records no file
contents, so a replacement under the same name can still pass this check.
Keep the build tree quiet and review file contents separately.

## Enforce a size limit before uploading

For a [per-artifact budget](https://github.com/actions/upload-artifact/issues/357),
apply limits to the same selection you package. This example allows
50 MiB of input files and a 10 MiB ZIP.

```sh
python -I dotlist.py plan dist --max-input-bytes 52428800
python -I dotlist.py pack dist site.zip --max-input-bytes 52428800 --max-zip-bytes 10485760
python -I dotlist.py verify dist site.zip --max-zip-bytes 10485760
```

Both limits accept nonnegative decimal byte counts, including zero.
Equality passes. Exceeding either limit exits 1 with actual and allowed
sizes on stderr. The input limit sums selected file lengths in the local
tree before packaging or comparison. Skipped dotfiles and directory entries
do not count. The ZIP limit applies only to pack and verify. It includes
headers and directory entries. Pack writes the entire ZIP before measuring
it and removes its new output if oversized. Reserve enough temporary space.
Verify checks the supplied archive size without modifying it. Any outer
wrapper added by a hosting service is outside these limits.

## Preserve empty output directories

Some [artifact workflows](https://github.com/actions/upload-artifact/issues/392)
drop empty directories. If your build needs an empty `logs` or
`run/cache` directory after extraction, use the same flag throughout.

```sh
python -I dotlist.py plan dist --keep-empty
python -I dotlist.py pack dist tree.zip --keep-empty
python -I dotlist.py verify dist tree.zip --keep-empty
```

Only physically empty visible subdirectories are added, with trailing
slashes in the plan and mode 0755 in the ZIP. Parents are implicit.
A directory containing only excluded dotfiles is still nonempty and
is omitted. The input root itself is never an entry. An archive of
empty subdirectories alone is allowed. Pack and verify return separate
`files` and `empty_directories` counts with this flag. Combine it with
repeated `--include` options to add individual dot paths.

## Ship executable launchers from Windows

[Zipped Actions uploads can lose permissions](https://github.com/actions/upload-artifact#permission-loss).
When the intended Unix permissions are known, declare them on the inner
ZIP. For a build with a launcher at `dist/bin/start`, run

```sh
python -I dotlist.py plan dist --executable bin/start
python -I dotlist.py pack dist app.zip --executable bin/start
python -I dotlist.py verify dist app.zip --executable bin/start
```

Repeat `--executable` for each exact file path. It never selects files.
For a hidden launcher use both `--include .helper` and
`--executable .helper`. Only designate trusted programs.

With any executable specified, the plan becomes a JSON object mapping
paths to octal type and permission strings. Launchers get `100755`,
other files `100644` and explicit empty directories `040755`. Verify
checks **all** stored Unix modes, including unexpected executable bits
and missing Unix metadata. Use `--check-modes` for the same behavior
with zero launchers. Pack always checks modes on read-back.

Inspect with `tar -tvf app.zip` using bsdtar. Use a Unix extractor that
restores permissions and check the result on the deployment host.
Verifying the ZIP cannot guarantee the extracted file will run.

## Verify a byte-for-byte rebuild

```sh
python dotlist.py pack dist release.zip --include .nojekyll
python dotlist.py verify dist release.zip --include .nojekyll --exact
```

Normal verification accepts equivalent files with different ZIP metadata.
For repeatable releases, `--exact` also compares the entire ZIP with a
fresh local build, including entry order, compression, timestamps, modes,
comments and trailing bytes. This can catch a repack even when all
extracted files match. See [an example of timestamp-driven rebuilds](https://github.com/metalama/Metalama/issues/2061).

Use the same selection and executable flags. Dotlist sorts entries and
uses a fixed ZIP timestamp. Pin Dotlist, Python and zlib versions for
comparisons across machines. Different compressors may produce different
bytes from identical files. A mismatch returns 1.

Allow temporary disk space for one extra ZIP. The temporary file contains
the selected data and is closed after comparison. Neither the input ZIP
nor the source tree is modified. This check cannot identify who built a ZIP.

## Rules and exit codes

* Every visible regular file is included. A dot at the beginning of
  any path component makes a file hidden here. Windows hidden attributes
  alone do not count. Use a dedicated output directory, never a home
  directory or a whole source checkout. This is **not a secret scanner**.
* Each `--include` must match one existing dot path exactly, using
  forward slashes and matching case. No directory grants or patterns.
  A missing selection, empty result, .git component, selected link,
  reparse point, special file or ambiguous case-folded spelling fails.
  Some nonportable filenames are rejected even on Unix.
* `pack` requires a fresh path outside the input. It writes regular files
  with mode 0644 by default and fixed timestamps, then reads them back.
  Original permissions are never copied. Empty directories are omitted
  by default. Keep only successful output. A process interruption
  may leave a partial file.
* `verify` compares exact membership and uncompressed file bytes.
  Extra entries including unexpected directories, duplicate entries and Unix
  symlink entries fail. Except with --exact or the optional Unix mode checks,
  other metadata, archive comments and unrelated bytes
  outside members are not verified. This does not establish authenticity.
* Exit 0 indicates success. Pack and verify print the selected file count
  as JSON. Exit 1 indicates a size limit violation, plan or verification mismatch. Exit 2 indicates
  invalid input, a read/write failure or a usage error.
* Use trusted ZIPs and a quiet local tree with trusted parent directories.
  Hard links look like regular files. Concurrent changes are unsupported.
  Plan output and diagnostics can reveal filenames. Keep logs private.

## Development

Run `python -B -m unittest -v` in the extracted directory. The suite
uses temporary directories. MIT licensed.
