#!/bin/bash

if [ "${GITHUB_ACTIONS}" != "true" ] ; then
  echo "Run this script only under Github Actions"
  exit 1
fi

set -eo pipefail

# The parts the tests can be split into, to be run in parallel on separate
# machines: each TestCase of test_dosemu.py, and "others", all the rest.
case "${RUNTYPE}" in
  "full")
    TESTCASES="PPDOSGITTestCase MSDOS622TestCase FRDOS130TestCase DRDOS701TestCase"
    PARTS="${TESTCASES} others"
    ;;
  "normal")
    TESTCASES="PPDOSGITTestCase MSDOS622TestCase"
    PARTS="${TESTCASES} others"
    ;;
  "simple")
    # Too short to be worth another build
    TESTCASES="PPDOSGITTestCase"
    PARTS="all"
    ;;
  *)
    echo "Unknown RUNTYPE '${RUNTYPE}'" >&2
    exit 1
    ;;
esac

# Usage: ci_test.sh [--list-parts | PART], no argument runs everything
PART="${1:-all}"
if [ "${PART}" = "--list-parts" ] ; then
  # As a JSON array
  echo "[\"${PARTS// /\", \"}\"]"
  exit 0
fi

if [ "${PART}" != "all" ] && [[ " ${PARTS} " != *" ${PART} "* ]] ; then
  echo "No part '${PART}' in RUNTYPE '${RUNTYPE}'" >&2
  exit 1
fi

# Is this part of the tests wanted?
want() {
  [ "${PART}" = "all" ] || [ "${PART}" = "$1" ]
}

export PYTHONUNBUFFERED=1
export TEST_DOSEMU=/usr/local/bin/dosemu
export TEST_CMDDIR=/usr/local/share/dosemu/commands

if [ "${BLDTYPE}" = "packaged" ] ; then
  export TEST_DOSEMU=/usr/bin/dosemu
  export TEST_CMDDIR=/usr/share/dosemu/dosemu2-cmds-0.3
elif [ "${BLDTYPE}" = "asan" ] ; then
  export DEFAULT_TIMEOUT=45
fi

if [ "${RUNTYPE}" = "simple" ] ; then
  export SKIP_EXPENSIVE=1
elif [ "${RUNTYPE}" = "full" ] ; then
  export NO_FAILFAST=1
fi

set +e

# Run a test script and remember if it failed. The exit status also tells of a
# failure that left no logfile, like one in setUpClass() or in an import.
FAILED=0
run() {
  "$@" || FAILED=1
}

test_processor() {
cat >&2 << EOF
=====================================================
=      Tests run on emulated CPU, KVM and VM86      =
=====================================================
EOF
run env NO_FAILFAST=1 python3 test/test_processor.py
}

test_dosemu() {
cat >&2 << EOF2
=====================================================
=        Tests run on various flavours of DOS       =
=====================================================
EOF2

for i in ${TESTCASES} ; do
  want "${i}" && run python3 test/test_dosemu.py "${i}"
done
}

test_others() {
cat >&2 << EOFDBG
=====================================================
=               Tests run on dosdebug               =
=====================================================
EOFDBG

case "${RUNTYPE}" in
  "full"|"normal")
    run python3 test/test_dosdebug.py PPDOSGITTestCase FRDOS130TestCase
    ;;
  "simple")
    run python3 test/test_dosdebug.py PPDOSGITTestCase
    ;;
esac

cat >&2 << EOF6
=====================================================
=      Tests run on the terminal rendering          =
=====================================================
EOF6
run python3 test/test_term.py

cat >&2 << EOF7
=====================================================
=            Tests run on the video code            =
=====================================================
EOF7
run python3 test/test_video.py

# This section here only runs for proving out test_comcom changes in PRs etc, the tests are
# run for real in the Comcom64 repository
if [ "${COMCOM_CHANGED}" = "true" ] ; then
    VERSION=32
    cat >&2 << EOF3
=====================================================
=              Tests run on Comcom${VERSION}                =
=====================================================
EOF3
    run env NO_FAILFAST=1 COPY_COMMAND_COM=/usr/share/comcom${VERSION}/comcom${VERSION}.exe test/test_comcom.py TestCase${VERSION}

    VERSION=64
    cat >&2 << EOF4
=====================================================
=              Tests run on Comcom${VERSION}                =
=====================================================
EOF4
    run env NO_FAILFAST=1 COPY_COMMAND_COM=/usr/share/comcom${VERSION}/comcom${VERSION}.exe test/test_comcom.py TestCase${VERSION}
fi
}

want others && test_processor
[ "${PART}" = "others" ] || test_dosemu
want others && test_others

for i in test_*.*.*.log ; do
  test -f $i && FAILED=1
done

[ "${FAILED}" = "0" ] && exit 0

# If we get here, then we've failed so copy various system logs, give them
# a name that is picked up by the artefact uploaded.
sudo -- journalctl -b -k > test_dmesg.log
sudo -- journalctl -b -o short-precise > test_syslog.log
sudo -- journalctl -b -o short-precise _TRANSPORT=audit > test_audit.log
sudo -- journalctl -b -o short-precise SYSLOG_FACILITY=4 SYSLOG_FACILITY=10 > test_auth.log

exit 1
