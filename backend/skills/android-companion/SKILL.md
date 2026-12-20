---
name: android-companion
description: Plan safe Android phone tasks using the paired device's registered capabilities and observable UI state.
category: device
keywords: [android, phone, mobile, screen, tap, app, notification, device]
---
# Android companion

1. Confirm that the target phone is paired to the same user account and currently reachable.
2. Use only the Android capabilities reported by that paired device. Do not assume accessibility, notification, call, or screen permissions are enabled.
3. Prefer fresh screen snapshots and semantic UI labels over guessed coordinates.
4. Do not interact with password fields, payment confirmations, security settings, or other consequential UI without the explicit approval flow.
5. Verify each important action from a fresh device state or execution receipt.
6. Never claim a phone action occurred if the device was offline, unpaired, permission-blocked, or returned an error.
