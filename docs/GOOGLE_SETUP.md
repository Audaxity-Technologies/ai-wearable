# Switching on Google (Calendar and Gmail)

The server code is ready. What is missing is a Google sign-in client, which
only the account owner can create, and its two keys on Render. About 15
minutes.

## 1. Google Cloud: a project and the APIs

1. Open console.cloud.google.com and create a project, e.g. "Audaxity".
2. APIs & Services → Library: enable **Google Calendar API** and **Gmail API**.

## 2. The consent screen

APIs & Services → OAuth consent screen (Google Auth Platform → Branding):

- App name: Audaxity. Support email: yours.
- Audience: **External**, left in **Testing**.
- Test users: add every Google account that will connect, yours first.
  In Testing, only these accounts can connect, which is what you want
  until Google has reviewed the app.
- Data access (scopes): add `.../auth/calendar.events` and, for Gmail,
  `.../auth/gmail.compose`. The app asks only for what is switched on.

## 3. The client

APIs & Services → Credentials → Create credentials → **OAuth client ID**:

- Application type: **Web application**
- Authorised redirect URI, exactly:
  `https://audaxity-api-0z5y.onrender.com/v1/integrations/google/callback`

Google then shows a **Client ID** and a **Client secret**. Keep the page open.

## 4. Render

Dashboard → audaxity-api → Environment → add:

| Key | Value |
|---|---|
| `GOOGLE_CLIENT_ID` | the Client ID |
| `GOOGLE_CLIENT_SECRET` | the Client secret |
| `GOOGLE_REDIRECT_URI` | `https://audaxity-api-0z5y.onrender.com/v1/integrations/google/callback` |
| `GOOGLE_ENABLE_GMAIL` | `true` (leave out for Calendar only) |

Save; Render restarts the server with them.

## 5. Connect

In the app: Settings → Google → Connect. Sign in with a test user from
step 2. Google warns that the app is unverified; that is expected in
Testing. Choose Continue.

## Before other people use it

Gmail's `gmail.compose` is a restricted scope. Publishing the app beyond
100 test users needs Google's verification and a security assessment.
Calendar alone needs only the lighter verification.
