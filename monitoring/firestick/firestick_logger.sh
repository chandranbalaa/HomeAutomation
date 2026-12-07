#!/bin/bash

DATE=$(date "+%Y-%m-%d %H:%M:%S")

APP=$(adb shell dumpsys window 2>/dev/null | grep mCurrentFocus)

# Extract package name
PACKAGE=$(echo "$APP" | sed -n 's/.* \([a-zA-Z0-9._]*\)\/.*/\1/p')

if [ -n "$PACKAGE" ]; then
    echo "$DATE,$PACKAGE" >> /home/bala/firestick_usage.log
fi
