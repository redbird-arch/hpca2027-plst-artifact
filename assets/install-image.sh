#!/bin/sh
# Both Docker builders call this recipe inside the digest-pinned Jammy image.
set -eu
umask 022
cd /
echo '8ddd3b5d72fa144e53974d6a5782d25a0a9e1eec006118ecf2b76d53a7530f6a  /tmp/plst-build/ca.deb' | sha256sum -c -
dpkg-deb -x /tmp/plst-build/ca.deb /tmp/plst-build/roots
mkdir -p /etc/ssl/certs
cat /tmp/plst-build/roots/usr/share/ca-certificates/mozilla/*.crt > /etc/ssl/certs/ca-certificates.crt
snapshot=https://snapshot.ubuntu.com/ubuntu/20240316T070000Z/
mv /etc/apt/sources.list /etc/apt/sources.list.original
for suite in jammy jammy-updates jammy-security jammy-backports; do
    echo "deb [check-valid-until=no] $snapshot $suite main restricted universe multiverse"
done > /etc/apt/sources.list
apt-get -o Acquire::Retries=4 -o APT::Update::Error-Mode=any update
apt-get -o Acquire::Retries=4 -y --with-new-pkgs upgrade
apt-get -o Acquire::Retries=4 -y install \
    build-essential git m4 scons zlib1g zlib1g-dev libprotobuf-dev \
    protobuf-compiler libprotoc-dev libgoogle-perftools-dev python3-dev \
    doxygen libboost-all-dev libhdf5-serial-dev python3-pydot libpng-dev \
    libelf-dev pkg-config pip python3-venv black
mv /etc/apt/sources.list.original /etc/apt/sources.list
LC_ALL=C dpkg-query -W | LC_ALL=C sort > /tmp/plst-packages
echo '8fc8b8658f548b8b1d4a3e761ce77db4035b1e5bec4e357aaabc473f25a5d5c2  /tmp/plst-packages' | sha256sum -c -
rm /tmp/plst-packages
(
    cd /var/lib/apt/lists
    for entry in snapshot.ubuntu.com_ubuntu_20240316T070000Z_dists_*; do
        suffix=${entry#*_dists_}
        case "$suffix" in jammy-security_*) host=security;; *) host=archive;; esac
        mv "$entry" "${host}.ubuntu.com_ubuntu_dists_${suffix}"
    done
)
python3 -m pip download --no-deps --disable-pip-version-check --no-cache-dir \
    --only-binary=:all: --require-hashes -r /tmp/plst-build/docker-tool-requirements.txt \
    --dest /tmp/tool-wheels
python3 -m pip install --disable-pip-version-check --no-cache-dir \
    --no-index --find-links=/tmp/tool-wheels mypy pre-commit
rm -r /tmp/tool-wheels
printf '1.0\n' > /etc/myversion.txt
python3 -m venv --without-pip /opt/plst-plot
python3 -m pip install --disable-pip-version-check --no-cache-dir --no-compile \
    --only-binary=:all: --require-hashes \
    --target "$(/opt/plst-plot/bin/python -c 'import sysconfig; print(sysconfig.get_path("purelib"))')" \
    -r /tmp/plst-build/plot-requirements.txt
MPLCONFIGDIR=/tmp/plst-mpl /opt/plst-plot/bin/python -B -c 'import matplotlib.pyplot, numpy'
rm -r /tmp/plst-build /tmp/plst-mpl
