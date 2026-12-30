#!/usr/bin/env bash
# Run from a built source tree with dpkg-dev installed.
set -euo pipefail
version="$1-1+$2"
work=$(mktemp -d)
stage="$work/package"
mkdir -p "$stage/DEBIAN" "$work/debian"
make install PREFIX=/usr DESTDIR="$stage"
strip --strip-unneeded "$stage/usr/bin/vrm-overlay"
# dpkg-shlibdeps needs a source stanza as well as the installed binary.
printf 'Source: domovushka\n' > "$work/debian/control"
shlibs=$(cd "$work" && dpkg-shlibdeps -O "$stage/usr/bin/vrm-overlay")
sed -e "s/@VERSION@/$version/" -e "s/@SHLIBS@/${shlibs#shlibs:Depends=}/" \
    packaging/deb/control.in > "$stage/DEBIAN/control"
dpkg-deb --root-owner-group --build "$stage" "$3/domovushka_${version}_amd64.deb"
