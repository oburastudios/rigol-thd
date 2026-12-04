#!/usr/bin/env bash
# Install rigol-thd on a Raspberry Pi in appliance mode.
#   sudo ./deploy/install_pi.sh
set -euo pipefail

PREFIX=/opt/rigol-thd
DATADIR=/var/lib/rigol-thd
SVCUSER=rigolthd
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

die(){ echo "error: $*" >&2; exit 1; }
say(){ printf '\n\033[1m==> %s\033[0m\n' "$*"; }

[ "$(id -u)" -eq 0 ] || die "run as root:  sudo $0"
[ -f "$SRC/rigol_thd/cli.py" ] || die "package not found: $SRC"
# The copy below starts by removing $PREFIX/rigol_thd: run from a clone in
# $PREFIX itself, that would delete the source before copying it.
[ "$SRC" != "$(realpath -m "$PREFIX")" ] || die "the source is $PREFIX itself, which this script replaces.
  Clone somewhere else and run it from there, e.g.:
    git clone https://github.com/oburastudios/rigol-thd.git ~/rigol-thd
    sudo bash ~/rigol-thd/deploy/install_pi.sh"

MODEL="$(tr -d '\0' < /proc/device-tree/model 2>/dev/null || echo unknown)"
say "Hardware: $MODEL"

say "Installing dependencies (numpy comes from apt; building it with pip on a Pi takes hours)"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y --no-install-recommends python3 python3-numpy

python3 -c 'import numpy' || die "numpy could not be imported"
echo "numpy $(python3 -c 'import numpy;print(numpy.__version__)') is ready"

say "Service user and directories"
id -u "$SVCUSER" >/dev/null 2>&1 || \
  useradd --system --no-create-home --shell /usr/sbin/nologin "$SVCUSER"
install -d -o "$SVCUSER" -g "$SVCUSER" -m 755 "$DATADIR"
# Extra languages are dropped in here; see README, "Adding a language"
install -d -o "$SVCUSER" -g "$SVCUSER" -m 755 "$DATADIR/locales"

say "Copying the application to $PREFIX"
install -d -m 755 "$PREFIX"
rm -rf "$PREFIX/rigol_thd"
cp -r "$SRC/rigol_thd" "$PREFIX/rigol_thd"
find "$PREFIX" -name '__pycache__' -type d -prune -exec rm -rf {} +
for f in README.md CHANGELOG.md LICENSE examples; do
  [ -e "$SRC/$f" ] && cp -r "$SRC/$f" "$PREFIX/" || true
done
chown -R root:root "$PREFIX"

say "Settings file /etc/default/rigol-thd"
if [ -f /etc/default/rigol-thd ]; then
  echo "already there, left alone (the new one: $SRC/deploy/rigol-thd.default)"
else
  install -m 644 "$SRC/deploy/rigol-thd.default" /etc/default/rigol-thd
  echo "created - set the port, the bind address and the language here"
fi

say "systemd service"
install -m 644 "$SRC/deploy/rigol-thd.service" /etc/systemd/system/rigol-thd.service
systemctl daemon-reload
systemctl enable rigol-thd.service
systemctl restart rigol-thd.service
sleep 2

PORT=$(. /etc/default/rigol-thd 2>/dev/null; echo "${PORT:-8080}")
IP=$(hostname -I 2>/dev/null | awk '{print $1}')
say "Installation finished"
systemctl --no-pager --lines=8 status rigol-thd.service || true
cat <<TXT

  Interface : http://${IP:-<pi-ip>}:${PORT}/
             (the oscilloscope's IP address goes in the box at the top)
  Settings  : sudo nano /etc/default/rigol-thd   (then: sudo systemctl restart rigol-thd)
  Log       : journalctl -u rigol-thd -f
  Languages : sudo -u $SVCUSER PYTHONPATH=$PREFIX python3 -m rigol_thd --list-languages
              extra ones go in $DATADIR/locales/
  Speed test: sudo -u $SVCUSER PYTHONPATH=$PREFIX python3 -m rigol_thd --benchmark 500000
  Removal   : sudo systemctl disable --now rigol-thd && sudo rm -rf $PREFIX \\
              /etc/systemd/system/rigol-thd.service /etc/default/rigol-thd

TXT
