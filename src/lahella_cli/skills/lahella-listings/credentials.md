# Credentials

Read when a command says that the login is missing or that the keychain cannot be used, and before touching `auth.yaml`.

## Where things are

- `auth.yaml` in the data folder holds the e-mail and the group ID. It normally has no secrets, but treat it as if it had: with `lahella login --insecure-storage` the session cookies are stored in it.
- The session cookies, and the password if the human chose to save it, are in the system keychain. All data folders with the same e-mail share one login.
- `--insecure-storage` exists for machines without a keychain (containers, CI, headless Linux). Any process that can read the folder can then use the session, so the human decides and runs it.
- `lahella init` adds `auth.yaml` to `.gitignore`. Nothing checks this later: before a commit, `git check-ignore -q auth.yaml` must succeed.

## When the login fails

An expired token is renewed without anyone noticing (`Auth token expired, attempting refresh...`, `Token refreshed successfully`). `lahella auth` tests the login and prints no secret.

| Message | Say to the human |
|---|---|
| ``You are not logged in. Run `lahella login`.``; `Token refresh failed: N`; ``Authentication failed (status N). Try `lahella login` again.`` | "The Lähellä.fi login has expired. Please run `lahella login` in FOLDER in your own terminal and tell me when it is done." |
| `this system has no keychain that lahella can use`; `could not read the system keychain` | "My shell cannot reach your keychain, so I cannot use your Lähellä.fi login from here. Please run COMMAND yourself, or allow my environment to use the keychain." A sandbox, container, SSH session or different user often has no access, while the login is fine in the human's own terminal. |
| `Login failed. Check the email and the password; it may also be that the website showed a CAPTCHA.` | The tool cannot get past a CAPTCHA. The human retries later. After a password change they run `lahella logout` first. |

`lahella logout` removes the login on this computer for every data folder with that e-mail. Run it only when asked.

## Rules

- The human logs in. Do not ask for the password, and do not put it into a command, a file or an environment variable.
- Do not print secrets. Do not `cat auth.yaml`; use `grep -E '^\s*(email|group_id|storage):' auth.yaml`. Do not read the keychain, and do not paste cookies into chat, logs, commits or bug reports.
- Do not commit, copy, upload or attach `auth.yaml`.
- Do not work around a keychain that your shell cannot reach.
