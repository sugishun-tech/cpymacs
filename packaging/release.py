"""Prepare a manifest-only build context for the Debian release."""
import argparse
import hashlib
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
NUMBER = r"(0|[1-9][0-9]*)"
TAG = re.compile(r"\.".join([NUMBER] * 3))


def validate(tag, cmake):
    if not TAG.fullmatch(tag):
        raise ValueError("expected X.Y.Z with no prefix, suffix or leading zeros")
    versions = re.findall(r"^project\(cpymacs\s+VERSION\s+(\S+)\s", cmake, re.M)
    if versions != [tag]:
        raise ValueError(f"tag {tag} does not match the CMake project version {versions}")


def previous(tag, releases):
    """Select the highest earlier upstream version, then its highest revision."""
    current = tuple(map(int, tag.split(".")))
    candidates = {}
    for line in releases.splitlines():
        old, *assets = line.split("\t")
        if not TAG.fullmatch(old):
            continue
        version = tuple(map(int, old.split(".")))
        if version >= current:
            continue
        for name in assets:
            match = re.fullmatch(r"cpymacs_" + re.escape(old) + r"-([1-9][0-9]*)_amd64\.deb", name)
            if match:
                candidates[version, int(match[1])] = old, name
    return candidates[max(candidates)] if candidates else None


def fetch_previous(tag, directory):
    releases = subprocess.check_output([
        "gh", "api", "--paginate", "repos/{owner}/{repo}/releases",
        "--jq", ".[] | select(.draft == false and .prerelease == false) | "
                "[.tag_name, .assets[].name] | @tsv",
    ], text=True)
    candidate = previous(tag, releases)
    if not candidate:
        print("No earlier Debian release found. Testing fresh install only.", flush=True)
        return
    old, name = candidate
    checksum = name + ".sha256"
    subprocess.run(["gh", "release", "download", old, "--dir", directory,
                    "--pattern", name, "--pattern", checksum], check=True)
    digest = hashlib.sha256((directory / name).read_bytes()).hexdigest()
    if (directory / checksum).read_text().split() != [digest, name]:
        raise ValueError(f"checksum mismatch for {name}")
    (directory / name).rename(directory / "old.deb")


def copy_source(directory):
    manifest = ROOT / "MANIFEST.sha256"
    directory.mkdir()
    shutil.copyfile(manifest, directory / manifest.name)
    for line in manifest.read_text().splitlines():
        digest, name = line.split("  ", 1)
        src = ROOT / name
        if not src.resolve().is_relative_to(ROOT) or Path(name).is_absolute() or ".." in Path(name).parts:
            raise ValueError(f"unexpected source path {name}")
        if hashlib.sha256(src.read_bytes()).hexdigest() != digest:
            raise ValueError(f"source checksum mismatch for {name}")
        dest = directory / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(src, dest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tag")
    parser.add_argument("--check-only", action="store_true", help="validate just the tag and source version")
    parser.add_argument("--output", type=Path, default=Path("build-deb"))
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--previous", type=Path, help="trusted previous cpymacs amd64 .deb")
    group.add_argument("--github-previous", action="store_true", help="download from this repository")
    args = parser.parse_args()
    try:
        validate(args.tag, (ROOT / "CMakeLists.txt").read_text())
    except ValueError as error:
        parser.error(str(error))
    if args.check_only:
        return
    if args.output.exists():
        parser.error("use a new output directory")
    with tempfile.TemporaryDirectory(prefix="cpymacs-deb-") as directory:
        context = Path(directory)
        copy_source(context / "source")
        old = context / "previous"
        old.mkdir()
        if args.previous:
            shutil.copyfile(args.previous, old / "old.deb")
        elif args.github_previous:
            fetch_previous(args.tag, old)
        subprocess.run([
            "docker", "buildx", "build", "--pull", "--no-cache", "--platform=linux/amd64",
            "--progress=plain", "--build-arg", "TAG=" + args.tag,
            "--output", "type=local,dest=" + str(args.output.resolve()),
            "-f", context / "source/packaging/Dockerfile", context,
        ], check=True)


if __name__ == "__main__":
    main()
