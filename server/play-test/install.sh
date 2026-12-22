#!/usr/bin/env bash
# Install or update the sign-up service of the Google Play test. Run on the server, after deploy/pull.sh:
#
#   sudo /opt/daylo-web/server/play-test/install.sh
#
# The nginx part is in deploy/nginx; this only runs the service nginx forwards to.
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
[[ $EUID -eq 0 ]] || { echo "run with sudo" >&2; exit 1; }

id daylo-play-test &>/dev/null || useradd --system --no-create-home --shell /usr/sbin/nologin daylo-play-test
install -D -o root -g root -m 644 "$here/play_test.py" /opt/daylo-play-test/play_test.py
install -o root -g root -m 644 "$here/daylo-play-test.service" /etc/systemd/system/daylo-play-test.service
systemctl daemon-reload
systemctl enable --quiet daylo-play-test
systemctl restart daylo-play-test

# A GET is always refused, so an answer of 501 means it is up without adding anybody.
for _ in 1 2 3 4 5; do
  sleep 1
  code=$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8095/ || true)
  [[ $code == 501 ]] && { echo "play test sign-ups: running"; exit 0; }
done
echo "play test sign-ups: no answer; see journalctl -u daylo-play-test" >&2
exit 1
