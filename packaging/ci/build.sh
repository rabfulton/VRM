#!/usr/bin/env bash
# Inside a disposable distro container. /source.tar.gz contains only committed sources.
set -euo pipefail
source /etc/os-release
version=${1:?expected package version}
export QT_QPA_PLATFORM=offscreen QT_QPA_PLATFORMTHEME=basic QT_QUICK_BACKEND=software
export TMPDIR=/tmp
mkdir /work
cd /work

case "$ID" in
    debian|ubuntu)
        export DEBIAN_FRONTEND=noninteractive
        apt-get update
        apt-get install -y --no-install-recommends build-essential pkg-config \
            libepoxy-dev libglfw3-dev libx11-dev libxext-dev libxrandr-dev libcairo2-dev \
            libwayland-dev libwayland-bin wayland-protocols libegl-dev desktop-file-utils \
            python3 python3-keyring python3-pyside6.qtquick \
            python3-pyside6.qtquickcontrols2 python3-pyside6.qttest fonts-dejavu-core \
            qt6-qpa-plugins qt6-wayland qml6-module-qtqml qml6-module-qtqml-models \
            qml6-module-qtqml-workerscript qml6-module-qtquick qml6-module-qtquick-controls \
            qml6-module-qtquick-dialogs qml6-module-qtquick-layouts qml6-module-qtquick-templates \
            qml6-module-qtquick-window ca-certificates
        tar -xzf /source.tar.gz
        cd domovushka
        make -j2
        make test
        desktop-file-validate packaging/domovushka.desktop
        bash packaging/deb/build.sh "$version" "$ID$VERSION_ID" /dist
        ;;
    fedora)
        dnf -y install rpm-build redhat-rpm-config dnf5-plugins tar gzip
        mkdir -p SOURCES SPECS
        cp /source.tar.gz SOURCES/domovushka.tar.gz
        tar -xOzf /source.tar.gz domovushka/packaging/rpm/domovushka.spec.in | \
            sed "s/@VERSION@/$version/g" > SPECS/domovushka.spec
        dnf -y builddep SPECS/domovushka.spec
        rpmbuild --define "_topdir $PWD" -bb SPECS/domovushka.spec
        cp RPMS/x86_64/domovushka-[0-9]*.x86_64.rpm /dist/
        ;;
    arch)
        pacman -Syu --noconfirm --needed base-devel git python ttf-dejavu
        useradd -m builder
        cp /source.tar.gz domovushka.tar.gz
        tar -xOzf domovushka.tar.gz domovushka/packaging/arch/PKGBUILD > PKGBUILD
        # Reuse build/check/package, replacing the AUR's moving Git source and version.
        cat >> PKGBUILD <<RECIPE
pkgname=domovushka
pkgver=${version/\~/}
provides=()
conflicts=('domovushka-git')
source=('domovushka.tar.gz')
sha256sums=('$(sha256sum domovushka.tar.gz | cut -d' ' -f1)')
unset -f pkgver
RECIPE
        chown -R builder:builder /work
        runuser -u builder -- makepkg --printsrcinfo > dependencies
        mapfile -t deps < <(awk '$1 ~ /^(make|check)?depends$/ { print $3 }' dependencies | sort -u)
        pacman -S --needed --noconfirm "${deps[@]}"
        runuser -u builder -- env PACKAGER='domovushka GitHub Actions' makepkg --cleanbuild --noconfirm
        cp domovushka-[0-9]*-x86_64.pkg.tar.zst /dist/
        ;;
    *) echo "Unsupported distribution: $ID" >&2; exit 1 ;;
esac
