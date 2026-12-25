#!/bin/sh

. ./ci_packages.sh

update_index
# shellcheck disable=SC2086
sudo apt-get install -y ${PREREQ_PACKAGES}
