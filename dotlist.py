"""Package visible build output plus explicitly named dotfiles."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile
import unicodedata
import zipfile
import zlib


DEVICE = re.compile(r"con|prn|aux|nul|conin\$|conout\$|(?:com|lpt)[1-9¹²³]", re.I)


def validate(part):
    if (not part or part.endswith((" ", ".")) or any(ord(c) < 32 or c in '<>:"/\\|?*' for c in part)
            or part.casefold() == ".git" or DEVICE.fullmatch(part.split(".")[0].rstrip())):
        raise ValueError("Unsafe or nonportable path component")
    part.encode("utf8")


def checked_mode(path):
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 1024:
        raise ValueError("Link or reparse point in selection")
    return info.st_mode


def select(root, names, keep_empty=False):
    if not stat.S_ISDIR(checked_mode(root)):
        raise ValueError("Expected a build directory")
    required = set(names)
    ancestors = set()
    for name in required:
        parts = name.split("/")
        for part in parts:
            validate(part)
        if not any(part.startswith(".") for part in parts):
            raise ValueError("--include must name a file with a dot-prefixed component")
        ancestors.update("/".join(parts[:i]) for i in range(1, len(parts)))
    files = {}
    pending = [(root, "")]
    while pending:
        folder, prefix = pending.pop()
        aliases = set()
        empty = True
        for child in folder.iterdir():
            empty = False
            name = prefix + child.name
            if (prefix.startswith(".") or "/." in prefix or child.name.startswith(".")):
                if name not in required and name not in ancestors:
                    continue
            validate(child.name)
            key = unicodedata.normalize("NFC", child.name).casefold()
            if key in aliases:
                raise ValueError("Ambiguous path spellings")
            aliases.add(key)
            mode = checked_mode(child)
            if stat.S_ISDIR(mode):
                if name in required:
                    raise ValueError("Include individual files, not directories")
                pending.append((child, name + "/"))
            elif stat.S_ISREG(mode):
                files[name] = child
                required.discard(name)
            else:
                raise ValueError("Special file in selection")
        if keep_empty and prefix and empty:
            files[prefix] = folder
    if required:
        raise ValueError("Requested file missing or spelled differently")
    if not files:
        raise ValueError("No files selected")
    return dict(sorted(files.items()))


def unix_mode(name, executables):
    if name.endswith("/"):
        return 0o40755
    return 0o100755 if name in executables else 0o100644


def matches(archive, files, executables=None):
    with zipfile.ZipFile(archive) as source:
        entries = source.infolist()
        if len(entries) != len(files) or {e.orig_filename for e in entries} != set(files):
            return False
        for entry in entries:
            mode = entry.external_attr >> 16 if entry.create_system == 3 else 0
            if executables is not None and mode != unix_mode(entry.orig_filename, executables):
                return False
            path = files[entry.orig_filename]
            if entry.orig_filename.endswith("/"):
                if (entry.filename != entry.orig_filename or entry.file_size
                        or stat.S_IFMT(mode) not in (0, stat.S_IFDIR)):
                    return False
                with source.open(entry) as packed:
                    if packed.read(1):
                        return False
                continue
            if (entry.filename != entry.orig_filename or entry.external_attr & 16
                    or stat.S_IFMT(mode) not in (0, stat.S_IFREG)
                    or path.stat().st_size != entry.file_size):
                return False
            with source.open(entry) as packed, path.open("rb") as original:
                while True:
                    chunk = original.read(131072)
                    if not chunk:
                        if packed.read(1):
                            return False
                        break
                    if chunk != packed.read(len(chunk)):
                        return False
    return True


def write_zip(stream, files, executables):
    with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, path in files.items():
            info = zipfile.ZipInfo(name)
            info.create_system = 3
            info.external_attr = unix_mode(name, executables) << 16
            if name.endswith("/"):
                info.external_attr |= 0x10
                archive.writestr(info, b"")
                continue
            info.compress_type = zipfile.ZIP_DEFLATED
            info.file_size = path.stat().st_size
            with path.open("rb") as src, archive.open(info, "w") as dest:
                shutil.copyfileobj(src, dest)


def identical(archive, files, executables):
    """Compare with a fresh archive without holding either ZIP in memory."""
    with tempfile.TemporaryFile() as rebuilt, archive.open("rb") as original:
        write_zip(rebuilt, files, executables)
        rebuilt.seek(0)
        while True:
            block = rebuilt.read(131072)
            if original.read(len(block) or 1) != block:
                return False
            if not block:
                return True


class BudgetExceeded(Exception):
    pass


def byte_limit(value):
    if not re.fullmatch("[0-9]+", value):
        raise argparse.ArgumentTypeError("expected a nonnegative byte count")
    return int(value)


def enforce(label, size, limit):
    if limit is not None and size > limit:
        raise BudgetExceeded(f"{label} exceeds limit ({size} > {limit} bytes)")


def pack(output, files, executables=frozenset(), max_zip_bytes=None):
    with output.open("xb") as stream:
        try:
            write_zip(stream, files, executables)
            stream.close()
            if max_zip_bytes is not None:
                enforce("ZIP", output.stat().st_size, max_zip_bytes)
            if not matches(output, files, executables):
                raise ValueError("ZIP failed read-back")
        except BaseException:
            stream.close()
            output.unlink(missing_ok=True)
            raise


def selection_plan(files, executables, strict):
    if strict:
        return {name: format(unix_mode(name, executables), "06o") for name in files}
    return list(files)


def read_plan(path):
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("Duplicate plan key")
        return result

    with path.open("rb") as stream:
        data = stream.read(16 * 1024 * 1024 + 1)
    if len(data) > 16 * 1024 * 1024:
        raise ValueError("Plan exceeds 16 MiB")
    try:
        plan = json.loads(data, object_pairs_hook=unique)
    except (ValueError, RecursionError) as exc:
        raise ValueError("Invalid plan JSON or duplicate key") from exc
    if isinstance(plan, list) and all(isinstance(name, str) for name in plan):
        if len(plan) == len(set(plan)):
            return plan
    if isinstance(plan, dict) and all(isinstance(mode, str) and re.fullmatch("[0-7]{6}", mode)
                                      for mode in plan.values()):
        return plan
    raise ValueError("Expected a path list or mode map without duplicates")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("action", choices=("plan", "pack", "verify"))
    parser.add_argument("root", type=Path)
    parser.add_argument("archive", nargs="?", type=Path)
    parser.add_argument("--keep-empty", action="store_true",
                        help="include genuinely empty visible subdirectories")
    parser.add_argument("--executable", action="append", default=[], metavar="FILE",
                        help="assign 0755 to an already selected file and check all modes (repeatable)")
    parser.add_argument("--check-modes", action="store_true",
                        help="show or verify exact Unix modes even without executables")
    parser.add_argument("--include", action="append", default=[], metavar="FILE",
                        help="exact relative dot path, repeat for each file")
    parser.add_argument("--max-input-bytes", type=byte_limit, metavar="N",
                        help="reject a selected file total above N uncompressed bytes")
    parser.add_argument("--max-zip-bytes", type=byte_limit, metavar="N",
                        help="reject an archive larger than N bytes, including ZIP overhead")
    parser.add_argument("--expect-plan", type=Path, metavar="JSON",
                        help="compare selection with reviewed plan before pack or verify")
    parser.add_argument("--exact", action="store_true",
                        help="verify all ZIP bytes against a temporary local rebuild")
    args = parser.parse_args()
    if args.max_zip_bytes is not None and args.action == "plan":
        parser.error("--max-zip-bytes requires pack or verify")
    if args.expect_plan and args.action == "plan":
        parser.error("--expect-plan requires pack or verify")
    if args.exact and args.action != "verify":
        parser.error("--exact requires verify")
    if (args.action == "plan") != (args.archive is None):
        parser.error("Supply a ZIP path only for pack and verify")
    try:
        files = select(args.root, args.include, args.keep_empty)
        executables = set(args.executable)
        if any(name not in files or name.endswith("/") for name in executables):
            raise ValueError("--executable requires an exact selected file path")
        strict = args.check_modes or bool(executables)
        if args.archive and args.archive.resolve().is_relative_to(args.root.resolve()):
            raise ValueError("Keep archives outside the build directory")
        if args.expect_plan:
            if args.expect_plan.resolve().is_relative_to(args.root.resolve()):
                raise ValueError("Keep the reviewed plan outside the build directory")
            if read_plan(args.expect_plan) != selection_plan(files, executables, strict):
                print("Selection differs from reviewed plan", file=sys.stderr)
                return 1
        if args.max_input_bytes is not None:
            size = sum(path.stat().st_size for name, path in files.items() if not name.endswith("/"))
            enforce("Selected input", size, args.max_input_bytes)
        if args.action == "verify" and args.max_zip_bytes is not None:
            enforce("ZIP", args.archive.stat().st_size, args.max_zip_bytes)
        if args.action == "pack":
            pack(args.archive, files, executables, args.max_zip_bytes)
        elif args.action == "verify" and not matches(args.archive, files, executables if strict else None):
            print("ZIP membership, file types, requested modes or contents differ", file=sys.stderr)
            return 1
        if args.exact and not identical(args.archive, files, executables):
            print("ZIP bytes differ from local rebuild", file=sys.stderr)
            return 1
        directories = sum(name.endswith("/") for name in files)
        counts = {"files": len(files) - directories}
        if args.keep_empty:
            counts["empty_directories"] = directories
        if args.action == "plan":
            print(json.dumps(selection_plan(files, executables, strict)))
        else:
            print(json.dumps(counts))
        return 0
    except BudgetExceeded as exc:
        print(exc, file=sys.stderr)
        return 1
    except (OSError, ValueError, RuntimeError, OverflowError, zipfile.BadZipFile,
            zipfile.LargeZipFile, EOFError, zlib.error) as exc:
        print("Cannot process artifact:", ascii(str(exc)), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
