# Pravaig Secret Santa

A web app for the company Secret Santa. An organiser loads the list and locks the draw, then shares one link. Each person signs in with a 6-digit code sent to their pravaig.com email, clicks "Draw my person", and sees who they are gifting.

Organisers: giritharan.m@pravaig.com, sirisha.mv@pravaig.com and kavya.narayanan@pravaig.com. Nobody else sees or can use the organiser controls.

## How the draw works

All pairs are created at once when an organiser clicks "Lock and generate". Everyone is placed in one random loop (A gives to B, B to C, and the last person gives to A), so:

- nobody gets themselves
- nobody simply swaps with one other person
- there are no small closed groups, so the whole company is mixed
- optional exclusions (couples, same small team) are respected both ways

The button only reveals a pair that is already stored, so people clicking at the same time cannot clash and the last person never gets stuck. Revisiting the page, or signing in on another device, shows the same name. The organiser page shows who has drawn, never who got whom.

## Sign-in rules

- Only `@pravaig.com` addresses that are on the list (plus the two organisers) can request a code
- Codes are 6 digits, valid for 10 minutes, stored hashed, single use
- 5 wrong tries per code, 15 per hour per email, 1 code per minute and 5 per hour per email
- If someone asks for a second code, the first one still works until it expires (slow email does not lock people out)

## Deploy on Vercel

1. Import the GitHub repo in Vercel (New Project). Framework preset: FastAPI. No build settings needed.
2. In the project, open Storage, create a Neon Postgres database, and connect it to the project. This adds `DATABASE_URL` for you.
3. In Settings > Environment Variables add:

   | Name | Value |
   |---|---|
   | `SANTA_SECRET_KEY` | a long random string |
   | `SANTA_EMAIL_BACKEND` | `brevo` |
   | `BREVO_API_KEY` | your Brevo API key |
   | `SANTA_EMAIL_FROM_ADDRESS` | the sender you verified in Brevo |
   | `SANTA_SESSION_HTTPS_ONLY` | `true` |

4. Redeploy. Open the site and sign in as an organiser. Tables are created automatically on first request.

The share link on the organiser page uses Vercel's production domain automatically. Set `SANTA_PUBLIC_URL` if you add a custom domain.

## Rollout

1. Demo: paste the 5 lines from `demo-people.csv` on the organiser page, set budget and date, lock, and have the 5 people try it on their phones.
2. Real draw: open "Start over" on the organiser page, type WIPE, paste all 40 people as `Name, email` lines (straight from Excel works), add any exclusions, then lock.
3. Send the link through Outlook or the company group. Mention that the code email may land in Junk.

## Local development

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
echo "SANTA_SECRET_KEY=$(python -c 'import secrets;print(secrets.token_urlsafe(48))')" > .env
uvicorn app.asgi:app --reload
```

With the default console email backend, codes appear in the terminal log.

Tests run on SQLite, and on Postgres too when `TEST_POSTGRES_URL` is set:

```bash
pytest
TEST_POSTGRES_URL=postgresql+psycopg://user@localhost/santa_test pytest
```

## Project layout

```
app/
  asgi.py          Vercel and uvicorn entry point
  config.py        settings from environment
  draw.py          pairing algorithm
  services.py      sign-in codes, participants, draw logic
  routes/          participant and organiser routes
  templates/       pages
  static/          styles, snowfall and gift animation
tests/             120 tests: algorithm, auth, organiser, draw, concurrency, email
manage.py          load / status / wipe from the command line
```
