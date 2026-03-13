# Security — Making this repo public

## Never commit secrets

- **`.env`** is gitignored. It must never be committed. It can contain:
  - `OPENAI_API_KEY` (OpenAI API key)
  - Optional: `EDGE_USER_DATA_DIR`, `BROWSER_CDP_URL`, etc.
- Use **`.env.example`** as a template with placeholders only. Clone the repo, copy `.env.example` to `.env`, and fill in your own values locally.

## Before pushing to a public repo

1. **Confirm `.env` is not tracked**
   - Run: `git status` and ensure `.env` does not appear.
   - If it was ever committed: remove it from history (`git filter-branch` or BFG) and rotate any keys that were in it.

2. **No API keys or passwords in code**
   - All secrets are read via `os.getenv(...)` from the environment. No keys are hardcoded.

3. **No personal paths or profiles in code**
   - User-specific paths (e.g. `C:\Users\YourName\...`) belong only in your local `.env`, not in committed files.
   - No real LinkedIn or other profile URLs in the codebase; use placeholders or CLI args.

4. **Database and local data**
   - `jobs.db`, `data/resumes/`, `edge_bot_user_data/` are gitignored. They stay local.

## If you accidentally committed a key

1. Rotate the key immediately (e.g. create a new key at platform.openai.com and revoke the old one).
2. Remove the key from git history and force-push, or use a new repo and never push the old one again.
