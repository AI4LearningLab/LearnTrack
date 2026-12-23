# LearnTrack RC3 local tester kit

This is the independent local tester edition of the existing RC3 Azure Pilot backend.
No source checkout, VM, administrator account, Python, Node.js, or special tester invitation is needed.
Local tester access is unlimited (public trial quota disabled); each person pays their own provider usage.
Use synthetic test conversations only; no shared learner database or formal participant consent process.

## Prerequisites
- Docker Desktop running with Linux containers (recommended 8 GiB Docker memory if available).
- Internet access for initial image downloads and model API.
- A working Gemini or Anthropic API key. ChatGPT/Claude web subscriptions are not API credentials.
- For private GHCR images, a GitHub account with package read access and an individual classic PAT with read:packages. Authorize SSO if required. Run `docker login ghcr.io -u YOUR_GITHUB_USERNAME` and paste the PAT at the password prompt. Never share your PAT. Public images do not require login; project owners must explicitly approve publication of all embedded research code/datasets before changing package visibility.
- Image architecture: Linux amd64; intended for x64 Windows/Linux. ARM hosts require amd64 emulation; not verified.

## First start
Extract the finished artifact into a private folder, not a public shared directory. Keep it together.
Windows PowerShell:
```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\start.ps1
```
This invocation changes execution policy only for that PowerShell process. Review the supplied script first.
macOS/Linux:
```bash
bash start.sh
```
Choose 1 (Gemini) or 2 (Claude), type your API key at the hidden prompt, then wait for startup.
The script generates random DB and auth secrets, saves .env locally, downloads all three images,
runs migrations and seed verification, and waits for the backend health check.
Open http://localhost:8081 and create your own student account. All tester accounts have unlimited local turns.
Default model IDs are gemini-3.5-flash-lite (used in RC3 development) and claude-sonnet-5-5 (documented).
If the model is unavailable to your API account, edit the relevant model line in .env; restart using the same script.
Claude's two temperature settings must be empty. Switching provider requires updating LLM_PROVIDER, key, model and temperature settings.

## Stop, restart, inspect
```
docker compose --env-file .env --env-file release.env down
docker compose --env-file .env --env-file release.env ps -a
docker compose --env-file .env --env-file release.env logs --tail=100 backend neo4j init
```
To restart, rerun the starter; it reuses .env and existing named volumes.
Never run down -v or regenerate the DB passwords unless you intentionally want a fresh installation and have backed up your data.
Only port 8081 is exposed on localhost, no database ports. Adjust LT_TEAM_PORT in .env if occupied.
Do not share .env, personal API keys, DB backups, or identifiable traces.
API keys and secrets are locally stored plaintext in .env and visible to local Docker administrators. Keep the folder private.

## Update
Stop the existing app. Copy the new approved kit's release.env into this same directory,
and replace compose.yaml / starter scripts / README if provided. Never overwrite existing .env.
Run the starter again. The release.env pins the application image by immutable digest.
For schema-changing updates back up before applying migrations. Keep a copy of the previous release.env.
Check Inspect turn and export only synthetic test traces, recording the image digest and exact provider/model.
Local access policy is deliberately different from cloud pilot. To test the 10-turn quota separately, set PILOT_ACCESS_ENABLED=true in .env and use a fresh standard account. The supplied local kit is not safe for public exposure.
