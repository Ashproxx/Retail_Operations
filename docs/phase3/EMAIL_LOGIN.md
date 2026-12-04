# HR email sign-in (local testing)

## Current live dataset: dedicated sender

Run `powershell -NoProfile -File .\scripts\start-retail-email.ps1` from the repository.
This uses the shared active dataset and planning database, sends from
`projectmini2005@gmail.com`, and opens an optional separate server at
http://127.0.0.1:8004/login. It does not stop the normal website or daily worker.
Use `-Port` to choose another free port. No email is sent until an approved user
requests a token in the login page.

First change any exposed account password, enable Google 2-Step Verification,
then create a dedicated Gmail App Password. Enter that app password only at the
masked local prompt; do not paste it into chat. It is passed to the server through
process environment variables, not written to a file or logged. The launcher
restores previous environment values on exit. A local administrator can still
inspect process memory; this is local development, not hosted secret storage.

The sender mailbox is not automatically an authorized login. Existing approved
addresses and HR_ADMIN permissions below remain unchanged. Broader user/role
administration is separate work. Actual Gmail delivery requires a valid app
credential and network access. Sessions remain single-process/in-memory.

Direct launch with preconfigured SMTP settings is also supported:
`.venv\Scripts\python.exe -m app.live_demo launch --database <active-database> --port 8004 --email-login`.
This mode fails before server startup if SMTP settings are incomplete and creates
no fallback terminal admin token. Terminal-token launch remains the default.

## Original imported-dataset launcher

Start `.venv\Scripts\python.exe -m app.enterprise.launch --port 8000 --email-login`, then open http://127.0.0.1:8000/login.

Approved addresses:
- aditya.jais2005@gmail.com
- omerovias@gmail.com
- ashwinkm.2005@gmail.com

Each account receives HR_ADMIN access (employee records; retail data remains subject to the existing role restrictions). Other addresses see an access-denied page. Tokens are emailed only to the approved address entered, expire after 10 minutes, and work once. Five failed verification attempts require a new token. Resending is limited to once per minute per approved address. New sign-in revokes that account's previous session. Sessions last 8 hours; restarting the server signs everyone out.

## Configure the sender once

Use a Gmail account you own. Enable 2-Step Verification and create an App Password named RetailOps AI: https://support.google.com/accounts/answer/185833 . Some managed or protected accounts do not offer App Passwords. Do not use your normal Gmail password.

Add these settings to the repository's local `.env` file (preserve any existing settings):

```dotenv
RETAILOPS_SMTP_HOST=smtp.gmail.com
RETAILOPS_SMTP_PORT=587
RETAILOPS_SMTP_USERNAME=your-sender@gmail.com
RETAILOPS_SMTP_SENDER=your-sender@gmail.com
RETAILOPS_SMTP_PASSWORD=your-app-password-without-spaces
```

Keep `.env` local, do not commit it or paste the password in chat. Restart the server after configuring it. Enter an approved email and press Send access token; check inbox/spam, paste the emailed token, then sign in. No tokens are sent automatically at startup. Missing or failed SMTP delivery blocks sign-in with an explanatory message.

For a different provider, use its authenticated STARTTLS SMTP host and port. HTTPS is required if deploying beyond localhost. This testing implementation uses one server process and in-memory sessions.

Normal startup uses terminal-generated access tokens. Email sign-in is paused until a sender is configured; enable it explicitly with `--email-login`. The optional `--token-login` flag also selects the default terminal-token mode. If using uvicorn directly instead of the launcher, set `RETAILOPS_EMAIL_LOGIN=true`.
