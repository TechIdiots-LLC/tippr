#!/bin/bash
# The contents of this file are subject to the Common Public Attribution
# License Version 1.0. (the "License"); you may not use this file except in
# compliance with the License. You may obtain a copy of the License at
# http://code.reddit.com/LICENSE. The License is based on the Mozilla Public
# License Version 1.1, but Sections 14 and 15 have been added to cover use of
# software over a computer network and provide for limited attribution for the
# Original Developer. In addition, Exhibit A has been modified to be consistent
# with Exhibit B.
#
# Software distributed under the License is distributed on an "AS IS" basis,
# WITHOUT WARRANTY OF ANY KIND, either express or implied. See the License for
# the specific language governing rights and limitations under the License.
#
# The Original Code is reddit.
#
# The Original Developer is the Initial Developer.  The Initial Developer of
# the Original Code is reddit Inc.
#
# All portions of the code written by reddit are Copyright (c) 2006-2015 reddit
# Inc. All Rights Reserved.
# 
# Portions created by TechIdiots LLC (Tippr) are Copyright (c) 2026
# TechIdiots LLC. All Rights Reserved.
###############################################################################

# load configuration
RUNDIR=$(dirname $0)
source $RUNDIR/install.cfg

# run an aptitude update to make sure dependencies are found
apt-get update

# Check Ubuntu version and install appropriate packages
source /etc/lsb-release

if [ "$DISTRIB_RELEASE" == "24.04" ]; then
    ###########################################################################
    # Ubuntu 24.04 (Noble) with Python 3.12
    ###########################################################################

    # the site's Python packages go in the venv (install/requirements.txt);
    # python3-cassandra is for setup_cassandra.sh, which makes the keyspace
    # with the system Python before the venv exists
    cat <<PACKAGES | xargs apt-get install $APTITUDE_OPTIONS
netcat-openbsd
git
wget

python3-dev
python3-pip
python3-setuptools
python3-venv
python3-cassandra

tzdata

geoip-bin
geoip-database
python3-geoip

nodejs
npm
gettext
make
optipng
jpegoptim

ccache

libpcre3-dev
libpq-dev
build-essential
libssl-dev
libmemcached-dev
libsnappy-dev
libgeoip-dev
thrift-compiler

memcached
PACKAGES

else
    echo "tippr installs on Ubuntu 24.04 (this is $DISTRIB_DESCRIPTION)." >&2
    exit 1
fi
