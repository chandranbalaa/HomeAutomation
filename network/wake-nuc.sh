#!/bin/bash

NUC_MAC="1c:69:7a:62:3d:6d"
NUC_IP="192.168.1.15"

# Is the NUC reachable?
if ping -c 1 -W 1 "$NUC_IP" >/dev/null 2>&1; then
    echo "NUC is already awake."
    exit 0
fi

echo "NUC appears to be asleep. Sending Wake-on-LAN..."
wakeonlan "$NUC_MAC"

echo "Wake-on-LAN packet sent."
exit 0
