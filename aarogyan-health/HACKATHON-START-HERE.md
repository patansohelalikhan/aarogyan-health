# Aarogyan Health — GitHub + Render hackathon edition

Use this project with dummy users and synthetic reports only. No Firebase, paid hosting, or Play Store required for the demonstration. The package contains the existing web application, a native Android WebView companion with Health Connect import source, and a GitHub Actions debug APK workflow. Android compilation/device testing and real external API calls have not been verified. No live deployment has been made. Render free SQLite is ephemeral: accounts, imports and records may be lost on restart. The application is not production-ready or medically validated.

## 1. GitHub (one-time)

Install Git for Windows from https://git-scm.com/download/win if needed. Create a new PRIVATE repository at https://github.com/new named `aarogyan-health` (no README). Do not use the existing CypherX repo. Extract this archive, open CMD in the folder containing `render.yaml`, and run:

```cmd
git init
git branch -M main
git add .
git commit -m "Aarogyan hackathon demo"
git remote add origin https://github.com/YOUR_GITHUB_USERNAME/aarogyan-health.git
git push -u origin main
```

Replace YOUR_GITHUB_USERNAME with your real account name. Sign in when Git Credential Manager asks. If Git asks for name/email, set them with `git config user.name "Your Name"` and `git config user.email "your-github-email"` in this folder, then commit again. Confirm `.github/workflows/android-demo.yml`, `android/`, `backend/` and `render.yaml` are visible. Never upload `.env`, `.secret`, local databases, tokens, patient data, Android keystores or service-account files.

## 2. Render (one free web service)

Open https://dashboard.render.com/ and sign in. New > Web Service > GitHub > aarogyan-health. Authorize repository access. Set:

- Name: aarogyan-health (or a unique name if taken)
- Runtime: Python
- Branch: main
- Root Directory: backend
- Build Command: pip install -r requirements.txt
- Start Command: uvicorn main:app --host 0.0.0.0 --port $PORT
- Instance Type: Free
- Health Check Path: /healthz

In Environment Variables add `DEMO_MODE=1`, `COOKIE_SECURE=1`, `AI_PROVIDER=gemini`, `AI_MODEL=gemini-3.8-flash` (or the supported text+image Gemini model listed in your account), and `SECRET_KEY`. Generate SECRET_KEY in CMD with `py -c "import base64,secrets;print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"` and paste only in Render. It must be a valid Fernet key, not an arbitrary password. Add `AI_API_KEY` and `GOOGLE_MAPS_API_KEY` as described below. Deploy and copy the actual HTTPS onrender.com URL from Render; open `/healthz` and confirm `{"ok":true}`. The supplied render.yaml is also available for a Blueprint deployment, but use the manual settings above for simplicity. The blueprint has not been validated with the Render CLI.

## 3. API keys (enter only in Render's Environment tab)

Gemini: https://aistudio.google.com/apikey > sign in > Create API key > select/create project > copy the key to `AI_API_KEY`. Choose a currently available multimodal model in AI Studio and set its exact model ID in `AI_MODEL`. Use `gemini` as `AI_PROVIDER`. Review rate limits and pricing. Test with a dummy prompt and dummy report.

Places: https://console.cloud.google.com/ > create/select project > APIs & Services > Library > enable **Places API (New)** (the code uses the new REST text-search API). Credentials > Create credentials > API key. Restrict key to Places API (New), configure quotas, set `GOOGLE_MAPS_API_KEY` in Render. Standard usage may require billing. Do not approve charges if you do not want them. Test the Find Hospital / Find Pharmacy screens. Don't guess clinical specialties; contact provider.

WhatsApp (simplest): no API key required. Create an appointment/medicine request, enter a verified international WhatsApp number, approve, and open the prefilled `wa.me` link. User taps Send in WhatsApp. Mark booked only after actual provider confirmation. Never use a random hospital or emergency number for a test.

WhatsApp Cloud API (optional): https://developers.facebook.com/apps/ > create business app/add WhatsApp > API Setup > use Meta test sender and add your own verified test recipient. Set `WHATSAPP_TOKEN`, `WHATSAPP_PHONE_ID` and `WHATSAPP_TEST_RECIPIENTS` (comma-separated country-code numbers, digits only, no spaces). For signed callbacks set `WHATSAPP_VERIFY_TOKEN` (your own random value), `WHATSAPP_APP_SECRET` (Meta app secret), webhook URL https://YOUR-RENDER-HOST/api/webhook, and subscribe to messages. The app only associates explicit replies to the original WhatsApp message ID; unmatched replies are ignored. Template approval, opt-in, the 24-hour messaging window and current Meta API rules still apply. In demo mode, automatic emergency messages are disabled, and cloud sends are restricted to the configured test recipients. Regular manual click-to-chat is available without cloud credentials. Meta may charge for some usage.

Optional Google sign-in: create an OAuth Web client in Google Cloud, add the exact Render origin, set `GOOGLE_CLIENT_ID`. Email/password is sufficient for demo. Google OAuth is not supported inside the companion WebView; use email/password in Android.

## 4. Build/install Android APK for real Health Connect imports

1. In GitHub repository choose Actions > Build Android demo APK > Run workflow (enable Actions if requested).
2. Enter your actual HTTPS `https://...onrender.com` URL with no path. Run workflow. When successful, download the `aarogyan-demo-apk` artifact and extract its `app-debug.apk`. A successful build is required; there is no precompiled APK in this ZIP. If build fails, inspect the action log rather than assuming the APK works.
3. Transfer APK to your own Android test phone. Allow installation from the chosen source if prompted. Install the test build. On Android 9–13 install/update Health Connect via Play Store; Android 14+ has Health Connect in Settings. Use your watch's official companion app and turn on Health Connect data sharing, if the model supports it.
4. Open Aarogyan, sign in with the test account (email/password), select your profile, tap **Sync Android Health Connect**, grant desired read permissions, and review the import confirmation. Imported heart rate, oxygen and blood pressure populate existing vitals graphs; steps, calories and last sleep duration appear in the Health Connect card on Home and Devices. Recent measurements are not real-time. Only data actually written into Health Connect appears. For missing data, check companion app permissions. Android WebView does not expose Web Bluetooth; for direct BLE use the HTTPS website in supported Chrome/Edge instead. This build does not provide background sync or native push notifications. File chooser support is included; camera launch and device file selection must be tested. No Android Health Connect API key is needed.
5. Test with two separate test accounts on two phones. Confirm records stay separate. Free Render service may sleep and lose data. The debug APK is for sideloading only, not a signed production release.

## 5. Before judging

- Warm up the public URL and test AI and provider lookup with synthetic data.
- Test WhatsApp manually with your own number; no real booking is promised.
- Confirm APK build and real device Health Connect permissions; verify imported source timestamps.
- Test report upload and compare AI extraction against the dummy source. User confirmation is required before medicine reminders; generated analysis is not a clinical diagnosis.
- Keep screenshots/demo data available as backup. Never use actual medical records.

## Verification and limitations

Backend Python syntax, browser JavaScript syntax, two-account authentication/import isolation, duplicate-reading prevention, admin lock and HTTP health endpoint have been locally tested. Android source is an uncompiled prototype (no Android SDK or Gradle available here), not a guaranteed-working universal smartwatch app. API calls need your real credentials; actual Render deploy and GitHub APK workflow are pending. No cloud database migration, persistent storage, native camera capture or background monitoring has been completed. The web application still uses temporary SQLite.
