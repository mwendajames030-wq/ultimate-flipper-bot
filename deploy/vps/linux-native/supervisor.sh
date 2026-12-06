#!/usr/bin/env bash
# Restart monitor for the native VPS stack.  Run under setsid/nohup so it
# survives SSH logout.  The sandbox has no systemd, so a cold restart still
# needs this launched again from the Altare console or an SSH session.
while true; do
  bash /root/start-all.sh
  sleep 60
done
