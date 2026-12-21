# Debian stable amd64

## Install or upgrade

Download both assets from the [matching release](https://github.com/sugishun-tech/cpymacs/releases).
Run these commands in the download directory. The same APT command upgrades
an earlier package and resolves runtime dependencies.

```sh
sha256sum --check --strict cpymacs_0.2.12-1_amd64.deb.sha256
dpkg-deb --info cpymacs_0.2.12-1_amd64.deb
sudo apt-get update
sudo apt-get install ./cpymacs_0.2.12-1_amd64.deb
/usr/bin/cpymacs --version
/usr/bin/cpymacs --safety
```

Use a package built for the installed Debian suite. The 0.2.11 verification
target was Debian 13 (trixie). Check `type -a cpymacs` for a previous manual
install under `/usr/local` that takes precedence in the shell. Back up a
manually installed tree under `/usr` before giving those paths to dpkg.
The package ships the editor, Python modules, examples, recovery tools,
documentation and [notices](provenance.md). See `/usr/share/doc/cpymacs/build-info.txt`
for the actual build environment. Minimal containers may filter documentation
with dpkg's `path-exclude` settings.

The optional cpydiff plugin is independently versioned. From the matching
source root, copy its package to the user configuration directory and follow
`plugins/cpydiff/README.md` to load it from your existing `init.py`.

```sh
install -Dm644 plugins/cpydiff/cpydiff/__init__.py \
  "${XDG_CONFIG_HOME:-$HOME/.config}/cpymacs/cpydiff/__init__.py"
install -Dm644 plugins/cpydiff/LICENSE \
  "${XDG_CONFIG_HOME:-$HOME/.config}/cpymacs/cpydiff/LICENSE"
```

To uninstall, run `sudo apt-get remove cpymacs` or
`sudo apt-get purge cpymacs`. Both leave user settings, optional plugins,
edited files and recovery snapshots in place.

## Build and check locally

Use Python 3.10+ and Docker with Buildx on amd64. Run at the source root
with a new output directory. The helper reads the CMake version and checks
the SHA-256 manifest before sending only the listed files to Docker.
It runs without a Git checkout.

```sh
python3 packaging/test_release.py
python3 packaging/release.py 0.2.12
(cd build-deb && sha256sum --check --strict *.sha256 && dpkg-deb --info ./*.deb)
```

To exercise an upgrade, supply a trusted previous package. The scripts under
`packaging/` that install and purge software run inside disposable images.

```sh
python3 packaging/release.py 0.2.12 --output build-upgrade --previous /path/to/previous.deb
```

A fresh `debian:stable-slim` image provides both stages. The build checks the
architecture and suite against APT's signed stable metadata. A non-root user
builds with CMake, Ninja and system Python, tests both editor modes, verifies
a relocated installation and runs cpydiff against the staged binary.
CMake installs into a clean `DESTDIR` with prefix `/usr`. Debian's
`dpkg-shlibdeps` reads actual ELF dependencies. The package also requires
the matching Python 3 minor for the embedded interpreter and tools.
The first packaging revision is `-1` and the Git tag omits the revision.

A separate image exercises APT installation, offline startup, a Python
callback, recovery, file integrity, permissions, removal and purge.
If an earlier package is supplied, it checks the Debian version ordering,
upgrades and repeats those checks. Only verified packages and their
checksums leave the final stage. No build libraries are copied from Ubuntu.

## Publish a release

Update the CMake version and [changelog](../CHANGELOG.md), stage the intended
source tree, then regenerate the manifest from tracked paths. Check the diff
and run the local package checks above before committing.

```sh
git ls-files -z -- . ':!MANIFEST.sha256' | LC_ALL=C sort -z | xargs -0 sha256sum >MANIFEST.sha256
git add MANIFEST.sha256
git diff --cached --check
sha256sum --check --strict --quiet MANIFEST.sha256
```

After the reviewed commit is on the intended branch, tag that commit once.

```sh
git tag -a 0.2.12 -m 'cpymacs 0.2.12'
git push origin refs/tags/0.2.12
```

The tag workflow accepts only exact numeric `X.Y.Z` names with no leading
zeros and a matching CMake version. The read-only job selects the highest
earlier numeric release with a matching amd64 package and verifies its
checksum before the upgrade test. The first release has no previous package.
After the build, only the release job can write repository contents.
It rechecks the tag target and checksum and runs `gh release create --verify-tag`.
An existing release, including a partial draft, requires owner review.
The workflow never overwrites published assets. For a corrected published
build, use a new source version and tag.
