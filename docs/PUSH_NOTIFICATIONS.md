# Push notifications

The server sends a Firebase message that only says "wake"; the phone then reads
`GET /notifications` with its own sign-in. Nothing about the shop passes through Google.

Switching it on:

1. In the Firebase console, make a project and add an Android app with package name
   `studio.vriksha.vriksha_capture`.
2. Put the `google-services.json` it gives into the phone repository at `android/app/`.
3. Project settings, Service accounts, "Generate new private key". This file is a secret:
   never commit it. Give it to the server as `FCM_SERVICE_ACCOUNT` (the file, base64).
4. Restart the API, then release a new phone app.

Until then nothing is sent and phones keep checking every 15 minutes.
