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
  with mode 0644 and fixed timestamps, then reads them back. It omits
  empty directories by default and always drops original permissions
  and executable bits. Use another format
  if those matter. Keep only successful output. A process interruption
  may leave a partial file.
* `verify` compares exact membership and uncompressed file bytes.
  Extra entries including unexpected directories, duplicate entries and Unix
  symlink entries fail. Metadata, archive comments and unrelated bytes
  outside members are not verified. This does not establish authenticity.
* Exit 0 indicates success. Pack and verify print the selected file count
  as JSON. Exit 1 indicates a verification mismatch. Exit 2 indicates
  invalid input, a read/write failure or a usage error.
* Use trusted ZIPs and a quiet local tree with trusted parent directories.
  Hard links look like regular files. Concurrent changes are unsupported.
  Plan output and diagnostics can reveal filenames. Keep logs private.

## Development

Run `python -B -m unittest -v` in the extracted directory. The suite
uses temporary directories. MIT licensed.
