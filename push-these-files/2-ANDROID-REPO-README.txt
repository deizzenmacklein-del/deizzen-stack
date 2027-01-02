WHAT THIS ZIP IS
================
Deizzen Stack Android app, version 1.1.1 (build 14) — the full Ember redesign.
The folder "2-ANDROID-REPO" holds the ENTIRE app repo content.

WHAT TO DO WITH IT
==================
Give the whole folder to the assistant with GitHub write access (Free Buff)
and tell it to copy everything inside "2-ANDROID-REPO" into the repo:

  Repo:   deizzenmacklein-del/deizzen-stack-android
  Branch: preview

Every existing file with the same path gets REPLACED. Nothing is deleted.

WHAT HAPPENS AFTER THE PUSH
===========================
1. Pushing to "preview" starts the Build APK workflow automatically.
   Watch: https://github.com/deizzenmacklein-del/deizzen-stack-android/actions
2. When the build is green, the OTA update publishes and the finished APK
   appears at:
   https://github.com/deizzenmacklein-del/deizzen-stack-android/releases/latest
3. On your phone: open the Deizzen Stack app, close it, open it again.
   The second open applies the update (version 1.1.1).
