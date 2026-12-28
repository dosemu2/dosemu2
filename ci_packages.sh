#!/bin/sh
# The packages the CI needs, and how to get them.
#
# The first job of a run calls "ci_packages.sh fetch", which only downloads
# them, and the other jobs "ci_packages.sh unpack", after which apt has all it
# needs on the disk. Launchpad then has to answer once per run. The other
# ci_*.sh scripts source this file and work without a bundle too.

BUNDLE="ci-packages.tar"
# Tells that a bundle was unpacked
BUNDLE_MARK="/etc/apt/ci-packages"

PREREQ_PACKAGES="devscripts equivs git bash"

DOSEMU_PACKAGES="dosemu2 dosemu2-dbgsym fdpp fdpp-dbgsym"

TEST_PACKAGES="
  libaa-bin
  acl
  comcom32
  comcom64
  cpu-checker
  nasm
  python3-cpuinfo
  python3-pexpect
  python3-pyte
  mtools
  ncurses-term
  xvfb
  gcc-djgpp
  djgpp-dev
  qemu-system-common
  gdb
  valgrind
  gcc-ia16-elf
  libi86-ia16-elf
  libi86-testsuite-ia16-elf
  gcc-multilib
  dos2unix
  genisoimage
  bridge-utils
  libvirt-daemon
  libvirt-daemon-system
  dj64-dbgsym
  djdev64-dbgsym
"

# Launchpad fails often enough to lose a run over it
retry() {
  for delay in 15 30 60 0 ; do
    "$@" && return 0
    [ "${delay}" = "0" ] && break
    echo "'$*' failed, trying again in ${delay}s" >&2
    sleep "${delay}"
  done
  echo "'$*' failed, giving up" >&2
  return 1
}

# apt-get exits with 0 when it could not fetch an index, and carries on
# without it
update_once() {
  out="$(sudo apt-get update -q 2>&1)" || { echo "${out}" ; return 1 ; }
  echo "${out}"
  ! echo "${out}" | grep -q '^Err:.*launchpad'
}

# add_ppa [add-apt-repository options] ppa:owner/name
add_ppa() {
  [ -f "${BUNDLE_MARK}" ] || retry sudo add-apt-repository -y -n "$@"
}

update_index() {
  [ -f "${BUNDLE_MARK}" ] || retry update_once
}

# When a download fails nothing has been unpacked yet, and what did arrive is
# kept, so trying again is safe
download() {
  retry sudo apt-get -y --download-only "$@"
}

fetch() {
  add_ppa ppa:stsp-0/thunk-gen
  add_ppa -c main -c main/debug ppa:dosemu2/ppa
  add_ppa ppa:jwt27/djgpp-toolchain
  add_ppa ppa:stsp-0/gcc-ia16
  update_index

  sudo rm -f /var/cache/apt/archives/*.deb
  # shellcheck disable=SC2086
  download install ${PREREQ_PACKAGES}
  if [ "${BLDTYPE}" = "packaged" ] ; then
    # shellcheck disable=SC2086
    download install ${DOSEMU_PACKAGES}
  else
    work="$(mktemp -d)"
    git clone --depth 1 https://github.com/dosemu2/fdpp.git "${work}/fdpp"
    download build-dep "${work}/fdpp"
    download build-dep "$(pwd)"
    rm -rf "${work}"
  fi
  # shellcheck disable=SC2086
  download install ${TEST_PACKAGES}

  sudo touch "${BUNDLE_MARK}"
  sudo tar -cf "${BUNDLE}" -C / \
    etc/apt/ci-packages \
    etc/apt/sources.list.d \
    var/lib/apt/lists \
    var/cache/apt/archives
}

case "$(basename "$0")" in
  ci_packages.sh)
    set -e
    case "$1" in
      fetch) fetch ;;
      unpack) sudo tar -xpf "${BUNDLE}" -C / && rm -f "${BUNDLE}" ;;
      *) echo "Usage: $0 fetch | unpack" >&2 ; exit 1 ;;
    esac
    ;;
esac
