# Mountaineers Activities Discord Publisher

## Context
This application was "vibe-coded" by Claude Code based on the specification in [spec.md](spec.md) and some human interaction.  The implementation is intended to scrape backcountry skiing activities from the [Mountaineers](https://www.mountaineers.org/) website and publish summaries to a Discord channel.

The rest of this README was authored by Claude.

---

## Overview

This application automatically:
1. Polls the Mountaineers website for backcountry ski activities
2. Extracts activity details (title, date, leader, location, difficulty)
3. Stores activities in Firestore
4. Publishes new activities to a Discord channel

Built with **Google Cloud Functions (2nd gen)**, Cloud Tasks, and Firestore.

> **Note:** This project uses Cloud Functions 2nd gen, which are built on Cloud Run. This affects deployment and IAM configuration. See [spec.md](spec.md) for details.

## Architecture

```
Cloud Scheduler (every 60 min)
    ↓
Searcher Function → Cloud Tasks → Publisher Function
    ↓                                  ↓
Firestore                         Discord Channel
```

The Mountaineers site is behind Cloudflare, and only an approved listing URL is
reachable (with a bypass header); per-activity detail pages are not. The Searcher
therefore runs **single-pass** — it builds each activity directly from the listing
and enqueues a publish task. The Scraper function / `scrape-queue` are retained but
**dormant** as a fallback. See [issue #31](https://github.com/prb/mounties-activity-publisher/issues/31).

## Quick Start

### Prerequisites

1. **Google Cloud SDK (gcloud)**
   ```bash
   # macOS
   brew install google-cloud-sdk

   # Or download from: https://cloud.google.com/sdk/docs/install

   # Authenticate
   gcloud auth login
   ```

2. **Discord Bot**
   - Create a Discord application at https://discord.com/developers/applications
   - Go to the "Bot" section and create a bot
   - Copy the bot token (you'll need this for Secret Manager)
   - Invite the bot to your server using OAuth2 URL Generator:
     - Go to "OAuth2" → "URL Generator"
     - Select scopes: `bot`
     - Select bot permissions: `Send Messages`, `View Channels`, `Embed Links`
     - Copy the generated URL and open it in your browser
     - Select your server and authorize the bot
   - Get your Discord channel ID:
     - Enable Developer Mode: User Settings → Advanced → Developer Mode
     - Right-click on the channel → "Copy Channel ID"

3. **Google Cloud Project**
   - Create a project at https://console.cloud.google.com/
   - Enable billing (the free tier covers expected usage; see [Cost](#cost))

## Deployment

This project uses **Pulumi** for Infrastructure as Code (IaC).

### Prerequisites
1.  [Install Pulumi](https://www.pulumi.com/docs/install/)
2.  [Install Google Cloud SDK](https://cloud.google.com/sdk/docs/install)
3.  Authenticate with Google Cloud: `gcloud auth application-default login`

### Deploying
1.  Navigate to the infrastructure directory:
    ```bash
    cd infrastructure
    ```
2.  Install dependencies:
    ```bash
    pip install -r requirements.txt
    ```
3.  Initialize the stack (if first time):
    ```bash
    pulumi stack init dev
    ```
4.  Set configuration (optional, defaults exist):
    ```bash
    export GCP_PROJECT=your-project-id
    export GCP_REGION=us-central1
    export DISCORD_CHANNEL_ID=your-channel-id
    # Ensure DISCORD_BOT_TOKEN_SECRET is set in Secret Manager
    ```
5.  Preview changes:
    ```bash
    pulumi preview
    ```
6.  Deploy:
    ```bash
    pulumi up
    ```

### Legacy Deployment
The `deploy.sh` script is deprecated but kept for reference. It uses imperative gcloud commands.

1. **Create Firestore database:**
   ```bash
   gcloud firestore databases create --location=us-central
   ```

2. **Store Discord bot token:**
   ```bash
   echo -n "your_discord_bot_token" | gcloud secrets create discord-bot-token --data-file=-
   ```

3. **Deploy:**
   ```bash
   ./deploy.sh
   ```

## Deployment Environments

For production use, it's recommended to set up separate environments (development, production).

See **[ENVIRONMENTS.md](ENVIRONMENTS.md)** for a complete guide on:
- Setting up dev and prod environments
- Using separate GCP projects for isolation
- Environment-specific configuration
- Testing workflow best practices

Quick example:
```bash
# Deploy to production
export DEPLOY_ENV=prod
export GCP_PROJECT=myproject-prod
export DISCORD_CHANNEL_ID=prod-channel-id
./deploy.sh
```

## Operations

See **[OPERATIONS.md](OPERATIONS.md)** for operational tasks including:
- Manual function invocation
- Monitoring and debugging
- Troubleshooting common issues
- Cloud Scheduler management

## Testing

The project includes a pytest suite:

```bash
# Install development dependencies
uv sync

# Run all tests
uv run pytest tests/ -v

# Run specific test suites
uv run pytest tests/test_search_parser.py -v      # Phase 1: Parsers
uv run pytest tests/test_functions.py -v          # Phase 3: Functions
uv run pytest tests/test_publisher.py -v          # Phase 4: Publisher

# With Firestore emulator (Phase 2)
firebase emulators:start --only firestore &
uv run pytest tests/test_firestore_operations.py -v
```

The Firestore tests are skipped automatically when the emulator is not reachable.

## Project Structure

```
mounties-activities-discord-publisher/
├── src/
│   ├── models.py              # Data models (Activity, Leader, Place)
│   ├── parsers/               # HTML parsing (search results, activity details)
│   ├── db/                    # Firestore operations
│   ├── tasks/                 # Cloud Tasks client
│   ├── functions/             # Cloud Function handlers
│   ├── http_client.py         # HTTP client with User-Agent
│   └── discord_client.py      # Discord API client
├── tests/                     # pytest test suite
├── main.py                    # Cloud Functions entry points
├── pyproject.toml             # Dependencies for development (managed with uv)
├── requirements.txt           # Production dependencies for Cloud Functions deploys
├── deploy.sh                  # Automated deployment script
└── queues.yaml                # Cloud Tasks configuration
```

## Documentation

- **[spec.md](spec.md)**: Specification and design
- **[ARCHITECTURE.txt](ARCHITECTURE.txt)**: Architecture diagram
- **[OPERATIONS.md](OPERATIONS.md)**: Operations and troubleshooting
- **[ENVIRONMENTS.md](ENVIRONMENTS.md)**: Deployment environments
- **[COST.md](COST.md)**: Cost expectations

The original per-phase build notes are kept for reference in
[docs/historical/](docs/historical/) and are out of date; they are slated for
eventual deletion.

## Manual Testing

After deployment, trigger the searcher function manually:

```bash
# Get the searcher function URL
SEARCHER_URL=$(gcloud functions describe searcher --region=us-central1 --gen2 --format="value(serviceConfig.uri)")

# Trigger it
curl -X POST "$SEARCHER_URL" \
    -H "Content-Type: application/json" \
    -d '{"start_index": 0, "activity_type": "Backcountry Skiing"}'
```

Check your Discord channel for new activity announcements!

## Monitoring

```bash
# View function logs
gcloud functions logs read searcher --region=us-central1 --limit=50
gcloud functions logs read scraper --region=us-central1 --limit=50
gcloud functions logs read publisher --region=us-central1 --limit=50

# View Cloud Tasks queues
gcloud tasks queues list --location=us-central1

# View Firestore data
# Use Firebase Console: https://console.firebase.google.com/
```

## Cost

Expected cost: **$0/month** (within Google Cloud free tier)

- Cloud Functions: ~20,000 invocations/month (free tier: 2M/month)
- Cloud Tasks: ~20,000 operations/month (free tier: 1M/month)
- Firestore: Minimal reads/writes (free tier: 50K reads, 20K writes/month)
- Cloud Scheduler: 1 job (free tier: 3 jobs)

## Configuration

Key configuration options (set via environment variables):

- `GCP_PROJECT`: Your Google Cloud project ID
- `GCP_REGION`: Deployment region (default: us-central1)
- `DISCORD_CHANNEL_ID`: Discord channel for announcements
- `DISCORD_BOT_TOKEN_SECRET`: Secret Manager secret name (default: discord-bot-token)
- `APP_VERSION`: Application version (auto-set to Git SHA)

## Troubleshooting

### Deployment fails with permission errors
```bash
# Grant necessary IAM roles
PROJECT_NUMBER=$(gcloud projects describe $GCP_PROJECT --format="value(projectNumber)")

gcloud projects add-iam-policy-binding $GCP_PROJECT \
    --member="serviceAccount:$PROJECT_NUMBER-compute@developer.gserviceaccount.com" \
    --role="roles/cloudbuild.builds.builder"
```

### Discord messages not appearing
1. Check Discord bot token in Secret Manager
2. Verify channel ID is correct
3. Check publisher function logs: `gcloud functions logs read publisher --region=us-central1`
4. Verify bot has "Send Messages" permission in Discord channel

### Activities not being published
1. Check searcher function logs (the searcher is single-pass — it builds activities from the approved listing and enqueues publish tasks directly; see issue #31)
2. Verify the search and publish queues are processing: `gcloud tasks queues describe search-queue --location=us-central1` and `gcloud tasks queues describe publish-queue --location=us-central1` (note: `scrape-queue` is dormant)
3. Confirm the approved listing is reachable — a Cloudflare `403` means the `mtn-approved-scraper` header/`MTN_SCRAPER_HEADER_VALUE` is missing or wrong
4. Check for Firestore permission errors

See [OPERATIONS.md](OPERATIONS.md#troubleshooting) for detailed troubleshooting.

## Development

Local development setup:

```bash
# Install uv (Python package manager)
curl -LsSf https://astral.sh/uv/install.sh | sh

# Install dependencies
uv sync

# Run tests
uv run pytest tests/ -v

# Format and lint
uv run ruff format
uv run ruff check

# Type checking
uv run mypy
```

## License

See [LICENSE](LICENSE) file.

## Contributing

This project was developed iteratively through 5 phases. Each phase built upon the previous:

1. **Phase 1**: HTML parsing and data extraction
2. **Phase 2**: Firestore integration
3. **Phase 3**: HTTP fetching and Cloud Functions
4. **Phase 4**: Discord integration
5. **Phase 5**: Deployment automation

For details on each phase, see the (outdated) notes in [docs/historical/](docs/historical/).
