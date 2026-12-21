#!/bin/bash
# Run as the unprivileged builder inside the Debian stage.
set -euo pipefail
umask 022
tag=${1:?missing tag}
test "$PWD" = /work
test "$(id -u)" != 0
export PYTHONDONTWRITEBYTECODE=1
(cd /src && sha256sum --quiet --check --strict MANIFEST.sha256)
python3 /src/packaging/test_release.py
cmake -S /src -B build -G Ninja -DCMAKE_BUILD_TYPE=Release \
    -DPython3_EXECUTABLE=/usr/bin/python3 -DCMAKE_INSTALL_PREFIX=/usr
version=$(sed -n 's/^CMAKE_PROJECT_VERSION:STATIC=//p' build/CMakeCache.txt)
test "$version" = "$tag"
cmake --build build -j 2
for mode in fast safety; do
    CPYMACS_MODE=$mode ctest --test-dir build --output-on-failure -j 2
done
python3 /src/tests/check_installation.py --build build --stage stage --relocated moved --report smoke.json
DESTDIR="$PWD/pkg" cmake --install build --strip
bin=$PWD/pkg/usr/bin/cpymacs
test "$("$bin" --version)" = "cpymacs $version"
(cd /src/plugins/cpydiff && CPYMACS="$bin" python3 -m unittest discover -s tests -v)

# dpkg-shlibdeps reads the installed Debian symbols and shlibs metadata.
mkdir debian pkg/DEBIAN
cat >debian/control <<'CONTROL'
Source: cpymacs
Maintainer: sugishun-tech <sugishun-tech@users.noreply.github.com>

Package: cpymacs
Architecture: amd64
Description: terminal text editor with embedded Python
CONTROL
depends=$(dpkg-shlibdeps -O "$bin")
[[ $depends = shlibs:Depends=?* ]]
depends=${depends#shlibs:Depends=}
for lib in libc6 libjson-c libpython3 libssl; do [[ "$depends" = *"$lib"* ]]; done
readelf -d "$bin" >dynamic.txt
cat dynamic.txt
if grep -E 'RPATH|RUNPATH' dynamic.txt; then exit 1; fi
# The tools and embedded interpreter both use the system Python minor version.
python_dep=$(python3 -c 'import sys; m=sys.version_info.minor; print(f"python3 (>= 3.{m}), python3 (<< 3.{m+1})")')
revision=1
doc=pkg/usr/share/doc/cpymacs
cmp /src/LICENSE "$doc/LICENSE"
cmp /src/docs/UNICODE-LICENSE.txt "$doc/docs/UNICODE-LICENSE.txt"
cmp /src/plugins/cpydiff/LICENSE pkg/usr/share/cpymacs/python/cpydiff/LICENSE
{
    cat /src/LICENSE
    printf '\nBundled cpydiff plugin\n\n'
    cat /src/plugins/cpydiff/LICENSE
    printf '\n'
    cat /src/docs/UNICODE-LICENSE.txt
} >"$doc/copyright"
{
    cat /etc/os-release
    dpkg-query -W gcc binutils cmake ninja-build dpkg-dev libjson-c-dev libssl-dev python3-dev
    read -ra runtime <<<"$(sed -E 's/ \([^)]+\)//g; s/,//g' <<<"$depends")"
    dpkg-query -W "${runtime[@]}" python3
} | tee "$doc/build-info.txt"
(cd pkg && find usr -type f -print0 | sort -z | xargs -0 md5sum >DEBIAN/md5sums)
cat >pkg/DEBIAN/control <<CONTROL
Package: cpymacs
Version: $version-$revision
Architecture: amd64
Section: editors
Priority: optional
Maintainer: sugishun-tech <sugishun-tech@users.noreply.github.com>
Homepage: https://github.com/sugishun-tech/cpymacs
Installed-Size: $(du -sk pkg/usr | cut -f1)
Depends: $depends, $python_dep
Description: terminal text editor with embedded Python
 Emacs-style editing, terminal mouse selection, optional recovery and
 Python customization for UTF-8 text files.
CONTROL
deb="cpymacs_${version}-${revision}_amd64.deb"
dpkg-deb --root-owner-group --build pkg "/out/$deb"
cd /out
dpkg-deb --info "$deb"
dpkg-deb --contents "$deb"
sha256sum "$deb" >"$deb.sha256"
