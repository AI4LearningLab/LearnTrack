# LearnTrack RC3 — Azure research pilot

Deployment layer, **not RC4**. RC3 learner-state, concept graph, evidence/strategy policies, live prompt composer, research datasets and experiment logic are unchanged. This package adds a public research landing page, trial/tester access and a deployment workflow. Intended for a small, supervised functional-testing pilot, not unrestricted public production or formal participant research.

## Architecture

~~~
Browser (public HTTPS)
       |
Azure static public IP + DNS label
       | 80/443 only
Caddy reverse proxy (automatic TLS)
       |
FastAPI + public landing page + private tutor/trace workspace
       |                       |
PostgreSQL (accounts,         Neo4j (concept graph)
quota, codes, learner state)   [no public ports]
       |
Configured LLM APIs (Gemini by default)

GitHub private repo -> CI tests -> approved commit -> VM release.sh
  -> build image -> stop consumers -> backup -> migration/init
  -> healthy backend -> TLS proxy -> public smoke checks
~~~

PostgreSQL is authoritative for learner state and access accounting; Neo4j is seeded from versioned domain files. Databases and backend ports are not published. One VM/one app instance for this pilot. Docker project learntrack-pilot is separate from local RC3. Start with clean data; the research worker is off by default.

## 1. Choose the Azure VM

In Azure Portal: **Virtual machines → Create → Azure virtual machine**. Use your student/free-credit subscription, dedicated resource group e.g. learntrack-pilot-rg.

- Ubuntu Server 24.04 LTS, x64 architecture.
- Start with a burstable 2 vCPU / 8 GiB RAM VM if affordable/available. 4 GiB is a constrained alternative; measure memory and startup. No GPU, Kubernetes, managed database or load balancer is needed.
- Standard SSD OS disk (32–64 GiB as appropriate). Confirm the portal estimate and offer before creating resources.
- SSH public key authentication only; user e.g. azureuser. Secure your private key. Allow TCP 22 only from your own trusted public IP/CIDR.
- Standard static public IPv4. In its Configuration, set an available DNS name label and copy the **actual FQDN** Azure returns, e.g. your-label.region.cloudapp.azure.com (example only).
- In VM Networking/NSG, allow TCP 80 and 443 from the internet, restrict 22 to your administration IP, and do not open 8080, 5432, 7474 or 7687.
- Team members use student/tester accounts, not SSH or admin credentials.

Set Cost Management budget alerts and check remaining credit. Alerts alone do not stop resources. Deallocation stops VM compute charges but retained disks/public IP can still cost money; check the exact offer/region. Azure credits do not automatically pay Gemini/OpenAI API bills. Configure provider-side quotas/billing separately. The pilot's shared usage cap is not a USD budget guarantee.

## 2. Connect and install Docker

From PowerShell:

~~~powershell
ssh -i "$HOME\Downloads\YOUR_KEY.pem" azureuser@YOUR_VM_FQDN
~~~

On the new Ubuntu VM, use Docker's official apt-repository installation (do not run blindly on an existing server with conflicting Docker packages):

~~~bash
sudo apt-get update
sudo apt-get install -y ca-certificates curl git python3 unzip
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc
sudo tee /etc/apt/sources.list.d/docker.sources >/dev/null <<EOF
Types: deb
URIs: https://download.docker.com/linux/ubuntu
Suites: $(. /etc/os-release && echo "$VERSION_CODENAME")
Components: stable
Architectures: $(dpkg --print-architecture)
Signed-By: /etc/apt/keyrings/docker.asc
EOF
sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo systemctl enable --now docker
sudo usermod -aG docker "$USER"
~~~

Log out and SSH back in. Docker group is root-equivalent; only the operator should belong to it. Verify:

~~~bash
docker version
docker compose version
~~~

## 3. Put source on the VM

Recommended: create a private GitHub repository and use the extracted learntrack directory as its root. The ignore files exclude secrets, backups and code CSV. Old RC3 Git bundle and historical database exports are omitted in this deployment archive; preserve original RC3 privately.

On the development computer, inside extracted project root:

~~~powershell
git init -b main
git add .
git commit -m "LearnTrack RC3 Azure pilot"
git remote add origin https://github.com/YOUR_ORG/YOUR_PRIVATE_REPO.git
git push -u origin main
~~~

Enable GitHub Actions; require passing LearnTrack CI before merging. Configure a read-only repo deploy key (public key added to GitHub, private key stays on VM) or an approved private-repo authentication method. On VM:

~~~bash
git clone git@github.com:YOUR_ORG/YOUR_PRIVATE_REPO.git ~/learntrack
cd ~/learntrack
~~~

Alternatively SCP the ZIP for the initial pilot if Git is not yet configured:

~~~powershell
scp -i "$HOME\Downloads\YOUR_KEY.pem" .\LearnTrack_RC3_Azure_Pilot.zip azureuser@YOUR_VM_FQDN:~/
~~~

~~~bash
unzip ~/LearnTrack_RC3_Azure_Pilot.zip -d ~/lt-release
cd ~/lt-release/learntrack
~~~

All subsequent commands execute on the Linux VM in the project root.

## 4. Create private configuration

~~~bash
bash deploy/bootstrap-config.sh
nano ~/.config/learntrack/pilot.env
~~~

Generator creates random distinct hex secrets for Postgres, Neo4j and app authentication. It refuses to overwrite credentials. Set SITE_HOST to the real Azure FQDN (no https://); set Gemini key/model. Never send keys to GitHub/chat, commit the config, or regenerate DB credentials when existing volumes are present.

Relevant settings (replace placeholders in generated file, preserve generated secrets):

~~~dotenv
SITE_HOST=YOUR_ACTUAL_AZURE_FQDN
LLM_PROVIDER=gemini
GEMINI_MODEL=gemini-3.5-flash-lite
GEMINI_API_KEY=YOUR_OWN_KEY
PILOT_PUBLIC_LIMIT=10
PILOT_DAILY_TURN_LIMIT=300
PILOT_MAX_RETRIES=2
PILOT_INVITE_ONLY=false
~~~

Default model is the one observed in RC3 live testing; confirm availability in your API project. Switch provider using LLM_PROVIDER=openai, OPENAI_API_KEY and an available OPENAI_MODEL; leave component overrides blank to inherit. See docs/LLM_PROVIDER_GUIDE.md for provider-specific parameters. Credentials stay outside repository.

**Cost controls:** standard accounts have ten admitted tutoring messages total (questions AND answers, across all sessions), no reset. Database-only progress reports and dashboards are free. An admitted turn counts once even if the provider fails; duplicate request IDs do not consume another question. At most 2 explicit retries per admitted question, each increments shared daily attempt count but not the account question count. Standard and tester accounts share UTC-day cap (300 provider-bound admitted attempts by default); each turn can make two model calls and SDK retries. This is not a precise token or dollar limit. Testers have no individual lifetime cap; service limits apply. Set PILOT_INVITE_ONLY=true for a closed pilot, false for public standard sign-ups. ALLOW_STUDENT_REGISTRATION=false blocks all new sign-up.

## 5. Deploy and verify

~~~bash
bash deploy/release.sh
bash deploy/compose.sh ps -a
bash deploy/compose.sh logs --tail=100 backend caddy
~~~

Script validates config, builds commit-tagged image, waits for private databases, stops consumers, creates and verifies a private PostgreSQL backup, runs migration + seed verification, starts backend+Caddy, checks HTTPS and readiness. Same persistent project name every update. No volume deletion. It fails if migrations or smoke checks fail. Caddy needs public DNS resolving to the VM and ports 80/443 publicly reachable for certificates. Inspect Caddy logs on failure; do not disable secure cookies or expose HTTP login.

From a separate browser confirm:
- Public landing and privacy notice display; mobile layout usable.
- https://YOUR_VM_FQDN/api/v1/health/ready returns status ok for both DBs.
- HTTP redirects to HTTPS.
- Register/sign in and one controlled live tutor turn works.
- Port 8080 and database ports cannot be reached externally.
- Account ownership, trace inspector and access panel operate correctly.

Docker and Azure TLS have not been executed in the authoring environment; verify on VM before sharing.

## 6. Administrator and exactly 25 tester codes

First administrator (interactive password not in shell history):

~~~bash
bash deploy/compose.sh exec backend python -m app.product.admin
~~~

One-time issuance on successfully deployed server:

~~~bash
bash deploy/issue-testers.sh
~~~

Creates ~/.config/learntrack/tester-codes.csv (private permission 0600) with 25 random codes and invite IDs. Each 128-bit code is stored in PostgreSQL only as SHA-256 hash. Row lock during redemption prevents concurrent reuse; a failed registration does not consume the code. The atomic batch refuses a second issuance. Codes are not embedded in ZIP, Git, HTML or API output.

Give one code individually to each selected tester; never post the whole CSV. Operator can use private SSH/SCP to view it. Admin → Accounts shows redeemed/available/revoked counts and invite IDs (not plaintext); revoke unused codes using ID from CSV or change individual tester access. Tester stays STUDENT role, no researcher/admin access. If CSV is lost, hashes aren't reversible; revoke unused codes and use admin-granted access for verified students. Do not delete invite rows to regenerate.

Standard accounts leave tester code blank and receive ten tutoring messages. Invalid/reused codes reject registration. Server enforces allowance. Remaining allowance appears in Tutor workspace. Reading learner profile/state after quota is exhausted is allowed.

## 7. Repeatable change and release workflow

1. Create branch, edit and run local tests.
2. Commit/push, open PR; inspect CI. Workflow builds image and runs isolated PostgreSQL application regressions plus DOM checks, no API keys or real student data.
3. Merge only after review and green CI; record exact approved commit SHA.
4. On VM fetch and checkout that commit, not arbitrary untested main.
5. Run release script (explicit operator deployment gate).
6. Verify HTTPS, DB health, one live tutor interaction, quota. Share URL only after success.

~~~bash
cd ~/learntrack
git status --short # stop if uncommitted changes
git fetch origin
git switch --detach APPROVED_GREEN_COMMIT_SHA
bash deploy/release.sh
~~~

CI automated, deployment operator-triggered. No SSH key/Azure service principal in repo. Not an already provisioned GitHub Actions CD connection. Keep secrets/volumes for updates.

Private backups under ~/.local/state/learntrack/backups may contain student data. Define access, retention and encrypted off-VM backups per approved research policy. PostgreSQL backup is authoritative; graph rebuilt from versioned seed. Test restore into isolated DB before relying on backup.

If release fails inspect compose logs; keep offline if access controls/TLS fail. Roll back only to previous CI-green pilot commit compatible with current schema, rerun release. Do not publicly serve unrestricted RC3 as rollback. Do not downgrade schema or restore backup destructively without a separate approved, tested recovery plan.

## 8. Monitor and test

~~~bash
bash deploy/compose.sh ps -a
bash deploy/compose.sh logs -f backend
bash deploy/compose.sh logs -f caddy
docker stats --no-stream
df -h
~~~

Inspect turn/Pipeline inspector shows evidence, before/after state, prerequisites, strategy, prompts and calls. Admission denial occurs before a tutoring turn exists, so no trace is generated; UI displays the quota error. Export synthetic traces only.

Local isolated test (not production DB):

~~~bash
docker compose -f compose.test.yaml up --build --abort-on-container-exit --exit-code-from tests
docker compose -f compose.test.yaml down
~~~

Testers: register separately, verify code one-use, original recursion lifecycle, array-to-stack continuity, prerequisite remediation. Confirm 11th standard request 429 and tester >10 across sessions, invalid/reused code rejected, no cross-account access/research access, restart persistence. Test functional behavior before actual participants.

Optional research worker, only after approval of provider costs:

~~~bash
bash deploy/compose.sh --profile research up -d worker
~~~

Research worker is not subject to the student daily allowance. Existing research cost gate and protocols apply. Held-out experiments must use original approved freeze checkout, not modified product deployment.

## 9. Limitations and release gates

Controlled pilot: no verified-email flow, CAPTCHA, password reset, automatic dollar-budget cutoff, managed backup service, or HA. Multiple accounts can circumvent a per-account allowance; shared cap and auth throttling reduce API abuse but do not replace email verification/production abuse controls. Use invite-only if abuse appears. Obtain approved participant information/consent, retention and deletion process, responsible contact and provider data terms before real participant recruitment. Until then use synthetic test input. The operational acknowledgment is not research consent.

The previous RC3 analyzer/assessment limitations remain unchanged by design. Formal educational effectiveness needs separate evaluation. Azure account has not been provisioned; no real deployment URL or live tester codes are included.

## Deployment references

- Azure VM quickstart: https://learn.microsoft.com/en-us/azure/virtual-machines/linux/quick-create-portal
- Azure public IP and DNS: https://learn.microsoft.com/en-us/azure/virtual-network/ip-services/virtual-network-public-ip-address
- Azure Cost Management budgets: https://learn.microsoft.com/en-us/azure/cost-management-billing/costs/tutorial-acm-create-budgets
- Docker Engine Ubuntu: https://docs.docker.com/engine/install/ubuntu/
- Caddy automatic HTTPS: https://caddyserver.com/docs/automatic-https and https://caddyserver.com/docs/quick-starts/https
- Landing inspiration: TutorLM product-oriented tutor/research framing (https://devpost.com/software/tutorlm), not a visual copy. Exact landing URL was not supplied.
