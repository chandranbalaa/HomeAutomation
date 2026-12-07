#!/bin/bash

APP=$(adb shell dumpsys window | grep mCurrentFocus)

if echo "$APP" | grep -q "com.google.android.youtube.tv"; then
    echo "YouTube is ACTIVE"
else
    echo "YouTube is NOT active"
fi
