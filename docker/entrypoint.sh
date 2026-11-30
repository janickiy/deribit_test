#!/bin/sh
set -eu

python -m deribit_service.migrate
exec supervisord -c /etc/deribit-supervisord.conf
