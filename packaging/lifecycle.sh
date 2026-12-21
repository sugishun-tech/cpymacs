#!/bin/bash
# Only run in the dedicated, disposable runtime image.
set -euo pipefail
test "$0" = /lifecycle.sh
test -f /.cpymacs-test-image
cd /out
sha256sum --strict --check ./*.deb.sha256
files=(./*.deb)
test "${#files[@]}" = 1
deb=${files[0]}
version=$(dpkg-deb -f "$deb" Version)
test "$(dpkg-deb -f "$deb" Package)" = cpymacs
test "$(dpkg-deb -f "$deb" Architecture)" = amd64
test "$deb" = "./cpymacs_${version}_amd64.deb"
dpkg --compare-versions "$version" gt "${version%-*}"
dpkg --compare-versions "$version" lt "${version%-*}-2"
export HOME=/tmp/test-home
cd "$HOME"
if [[ $1 = upgrade ]]; then
    test "$(dpkg-deb -f /previous/old.deb Package)" = cpymacs
    test "$(dpkg-deb -f /previous/old.deb Architecture)" = amd64
    old=$(dpkg-query -W -f='${Version}' cpymacs)
    dpkg --compare-versions "$old" lt "$version"
    dpkg-query -L cpymacs >old-list
    dpkg -i /out/*.deb
fi
apt-get check
test "$(dpkg-query -W -f='${Version}' cpymacs)" = "$version"
test "$(dpkg-query -W -f='${db:Status-Abbrev}' cpymacs)" = 'ii '
dpkg --verify cpymacs >verify
test ! -s verify
data=/usr/share/cpymacs
doc=/usr/share/doc/cpymacs
test "$(stat -c '%u:%g:%a' /usr/bin/cpymacs)" = 0:0:755
test -z "$(find "$data" "$doc" \( ! -user root -o ! -group root -o -perm /6022 -o -type l \) -print)"
for file in "$doc"/{copyright,LICENSE,build-info.txt,docs/{UNICODE-LICENSE.txt,index.html,README.md}} \
            "$data"/{python/cpymacs.py,examples/{init,dotemacs}.py,tools/safety_ranges.json} \
            "$data"/python/{cpydiff/LICENSE,{cpydiff,dired}/__init__.py}; do
    test -s "$file"
done
test "$(cpymacs --version)" = "cpymacs ${version%-*}"
cpymacs --help | grep -F -- --safety
ldd /usr/bin/cpymacs
python3 "$data/tools/recover.py" --list >before.json
if [[ $1 = fresh ]]; then grep -Fx '[]' before.json; else cmp before.json after.json; fi
python3 "$data/tools/check_text_safety.py" "$data/examples/init.py"
for mode in fast safety; do
    cpymacs --batch --no-user-config --"$mode" --config "$data/examples/init.py" \
        >reply 2>errors <<'JSON'
{"op":"hello","rows":24,"cols":80}
{"op":"commands","no_snapshot":true}
{"op":"command","name":"insert-timestamp"}
JSON
    test ! -s errors
    python3 -c 'import json, sys
hello, commands, command = map(json.loads, sys.stdin)
assert commands["ok"] and {"dired", "ediff-files"} <= set(commands["result"])
assert hello["ok"] and hello["execution_mode"] == sys.argv[1] and command["ok"]' "$mode" <reply
done
# Safety-mode EOF must leave a verifiable user checkpoint through purge.
python3 "$data/tools/recover.py" --list >after.json
python3 -c 'import json
old = json.load(open("before.json"))
new = json.load(open("after.json"))
assert len(new) == len(old) + 1 and all(r["verified"] for r in new)'
sha256sum .local/state/cpymacs/recovery/*.cpr >drafts.sha256
dpkg-query -L cpymacs >installed-list
if [[ $1 = upgrade ]]; then
    comm -23 <(sort old-list) <(sort installed-list) >obsolete
    while IFS= read -r path; do test ! -f "$path" && test ! -L "$path" || exit 1; done <obsolete
fi
dpkg --remove cpymacs
test ! -e /usr/bin/cpymacs
dpkg --purge cpymacs
for path in "$data" "$doc"; do test ! -e "$path"; done
for list in *-list; do
    while IFS= read -r path; do test ! -f "$path" && test ! -L "$path" || exit 1; done <"$list"
done
test "$(cat .config/cpymacs/init.py)" = '# keep user settings'
sha256sum -c drafts.sha256
test "$(cat draft)" = 'unsaved work'
echo "Verified $1, offline startup, removal and purge"
