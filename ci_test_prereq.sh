#!/bin/sh

set -e

. ./ci_packages.sh

# Ensure the test-binaries link points to ~/cache
[ -h "test-binaries" ] || ln -s "${HOME}"/cache "test-binaries"

echo "Configuring PPAs..."
add_ppa ppa:jwt27/djgpp-toolchain
add_ppa ppa:stsp-0/gcc-ia16
update_index

# shellcheck disable=SC2086
sudo apt-get install -y ${TEST_PACKAGES}

# The terminal tests read blink and the bright colours off pyte's cells,
# which pyte only reports from 0.8.2 on, and 24.04 packages 0.8.0.  Step in
# with pip only while the distribution is behind it, so a later runner that
# packages 0.8.2 or newer is left alone rather than downgraded.
if ! python3 - <<'EOF'
import sys
from importlib.metadata import version

try:
    have = tuple(int(n) for n in version("pyte").split(".")[:3])
except Exception:
    sys.exit(1)
sys.exit(0 if have >= (0, 8, 2) else 1)
EOF
then
  sudo pip install --break-system-packages pyte==0.8.2
fi

# Install the FAT mount helper
sudo cp test/dosemu_fat_mount.sh /bin/.
sudo chown root:root /bin/dosemu_fat_mount.sh
sudo chmod 755 /bin/dosemu_fat_mount.sh

# Install the TAP helper
sudo cp test/dosemu_tap_interface.sh /bin/.
sudo chown root:root /bin/dosemu_tap_interface.sh
sudo chmod 755 /bin/dosemu_tap_interface.sh
