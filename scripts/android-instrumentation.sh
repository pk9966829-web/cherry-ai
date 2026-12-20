#!/usr/bin/env bash
set -euo pipefail

wait_for_android_services() {
  adb wait-for-device
  for attempt in $(seq 1 60); do
    boot_completed="$(adb shell getprop sys.boot_completed 2>/dev/null | tr -d '\r')"
    activity_service="$(adb shell service check activity 2>&1 || true)"
    package_service="$(adb shell service check package 2>&1 || true)"
    if [[ "$boot_completed" == "1" ]] && grep -q "found" <<<"$activity_service" && grep -q "found" <<<"$package_service"; then
      return 0
    fi
    sleep 2
  done
  echo "Android activity/package services did not become ready." >&2
  adb shell service check activity || true
  adb shell service check package || true
  return 1
}

wait_for_android_services
if gradle -p android --no-daemon :app:connectedDebugAndroidTest > /tmp/cherry-android-instrumentation.log 2>&1; then
  gradle_status=0
else
  gradle_status=$?
fi
cat /tmp/cherry-android-instrumentation.log

if [[ "$gradle_status" -ne 0 ]] && grep -Eqi "Broken pipe|Failed to install split APK|Can't find service: (activity|package)" /tmp/cherry-android-instrumentation.log; then
  echo "Detected an emulator package-service failure; rebooting once and retrying instrumentation."
  adb reboot || true
  wait_for_android_services
  gradle -p android --no-daemon :app:connectedDebugAndroidTest
else
  exit "$gradle_status"
fi
