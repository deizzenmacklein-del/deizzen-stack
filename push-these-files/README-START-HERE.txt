WHAT THIS FOLDER IS
====================
Everything you need to push to GitHub. Nothing else in the project changed.

HOW TO GET THESE FILES ONTO YOUR COMPUTER
==========================================
1. In Bolt, click your project title (top left), then "Download".
2. Unzip the downloaded file.
3. Open the folder called "push-these-files".

FOLDER 1 — SERVER REPO (deizzen-stack, branch: main)
=====================================================
Contains: lib/stack/app_features.py  (REPLACE the existing file)
          lib/stack/test_api/test_app_pulse.py  (NEW file)

Go to: https://github.com/deizzenmacklein-del/deizzen-stack

Easy way (no git needed):
  a. Open lib/stack/app_features.py in this folder in a text editor
     (Notepad works), select all, copy.
  b. On GitHub, open the file lib/stack/app_features.py, click the
     pencil icon (Edit), select all in the editor, delete, paste,
     click "Commit changes".
  c. For the test file: on GitHub click "Add file" > "Create new file",
     type the path lib/stack/test_api/test_app_pulse.py, paste the file
     contents, commit.

FOLDER 2 — ANDROID REPO (deizzen-stack-android, branch: preview)
=================================================================
Contains: the ENTIRE app (app.json, App.tsx, src/, assets/, .github/, ...)

Go to: https://github.com/deizzenmacklein-del/deizzen-stack-android
Switch to the "preview" branch, then go to "Add file" > "Upload files".

IMPORTANT: the .github folder (with the two workflow files) is hidden in
some file browsers. Turn on "show hidden files" before dragging, and make
sure .github/workflows/ ends up at the TOP LEVEL of the repo, not nested
inside another folder. If the workflows are missing or misplaced, the APK
build will NOT start.

Dragging folders with many files can be flaky on GitHub's upload page.
If the drag-and-drop misses files, create the folders one at a time
("Add file" > "Create new file", type the folder name + "/" to create it)
and upload each folder's files separately.

WHAT HAPPENS AFTER THE PUSH
============================
1. Uploading to "preview" starts the Build APK workflow automatically.
   Watch it at:
   https://github.com/deizzenmacklein-del/deizzen-stack-android/actions
2. On your VPS, run the update script (from RELEASE-1.1.0.md in this folder):
   sudo bash vps-update-stage2.sh --check    (dry run, changes nothing)
   sudo bash vps-update-stage2.sh            (real deploy, makes a backup)
3. Run the server tests:
   cd /opt/deizzen-stack && PYTHONPATH=lib python3 -m unittest \
     stack.test_api.test_app_pulse stack.test_api.test_app_features \
     stack.test_api.test_app_chat_admin stack.test_api.test_app_push
   Expected: "Ran 29 tests ... OK"
4. The finished APK appears at:
   https://github.com/deizzenmacklein-del/deizzen-stack-android/releases/latest
