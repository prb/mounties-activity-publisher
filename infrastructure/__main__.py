import os
import subprocess
from pathlib import Path

import pulumi
import pulumi_gcp as gcp

from source_archive import collect_source_files

# Configuration
config = pulumi.Config()
project = gcp.config.project
region = gcp.config.region or "us-central1"
deploy_env = os.environ.get("DEPLOY_ENV", "prod")


def _git_sha() -> str:
    """Short Git SHA of the checked-out commit, used as the application version
    (User-Agent). Falls back to "dev" outside a Git checkout."""
    try:
        return (
            subprocess.run(
                ["git", "rev-parse", "--short", "HEAD"],
                capture_output=True,
                text=True,
                check=True,
                cwd=os.path.dirname(__file__) or ".",
            ).stdout.strip()
            or "dev"
        )
    except (OSError, subprocess.CalledProcessError):
        return "dev"


app_version = os.environ.get("APP_VERSION") or _git_sha()
# Cloudflare bypass header value for the approved scraping URL (issue #31).
# Low-sensitivity config (published in the issue); overridable via env.
mtn_scraper_header_value = os.environ.get("MTN_SCRAPER_HEADER_VALUE", "MountaineersDevRequest")


# Load secrets from files
def read_secret_file(filename):
    try:
        with open(os.path.join("..", filename)) as f:
            return f.read().strip()
    except FileNotFoundError as err:
        raise ValueError(f"Required secret file '{filename}' not found in project root.") from err


discord_channel_id = read_secret_file("DISCORD_CHANNEL_ID.secret")
discord_bot_token = read_secret_file("DISCORD_BOT_TOKEN.secret")

# 1. Enable APIs (Optional - usually better to manage at org level, but including for parity)
apis = [
    "cloudfunctions.googleapis.com",
    "cloudbuild.googleapis.com",
    "cloudtasks.googleapis.com",
    "firestore.googleapis.com",
    "secretmanager.googleapis.com",
    "run.googleapis.com",
    "artifactregistry.googleapis.com",
    "cloudscheduler.googleapis.com",
    "monitoring.googleapis.com",
]

for api in apis:
    gcp.projects.Service(f"enable-{api}", service=api, disable_on_destroy=False)

# ... (rest of the file content is preserved by not selecting it for replacement) ...

# 8. Monitoring and Alerting

# Create an Email Notification Channel
email_channel = gcp.monitoring.NotificationChannel(
    "email-alert-channel",
    display_name="Email Alerts",
    type="email",
    labels={"email_address": "skioutings-errors@mult.ifario.us"},
    description="Email channel for application errors",
    enabled=True,
    project=project,
)

# Create an Alert Policy for Error Logs
error_log_policy = gcp.monitoring.AlertPolicy(
    "error-log-policy",
    display_name="Application Error Logs",
    combiner="OR",
    conditions=[
        gcp.monitoring.AlertPolicyConditionArgs(
            display_name="Error Log Condition",
            condition_matched_log=gcp.monitoring.AlertPolicyConditionConditionMatchedLogArgs(
                filter='resource.type="cloud_run_revision" AND severity>="ERROR"',
            ),
        )
    ],
    notification_channels=[email_channel.name],
    alert_strategy=gcp.monitoring.AlertPolicyAlertStrategyArgs(
        notification_rate_limit=gcp.monitoring.AlertPolicyAlertStrategyNotificationRateLimitArgs(
            period="300s"  # Limit notifications to once every 5 minutes
        )
    ),
    project=project,
)

# Alert Policy for a stalled pipeline. A paused scheduler produces no errors, so
# the error-log policy above stays silent. The hourly search-scheduler calls the
# searcher every hour (even when processing is disabled, the call is still a
# request), so no searcher requests for three hours means the scheduler is
# paused or broken. This also fires during an intentional seasonal pause; see
# OPERATIONS.md. To silence it for the off-season, set the Pulumi config
# `searcherStalledAlertEnabled` to false (a change made only in the console is
# reverted by the next `pulumi up`).
searcher_stalled_alert_enabled = config.get_bool("searcherStalledAlertEnabled") is not False
searcher_stalled_policy = gcp.monitoring.AlertPolicy(
    "searcher-stalled-policy",
    display_name="Searcher not invoked",
    enabled=searcher_stalled_alert_enabled,
    combiner="OR",
    conditions=[
        gcp.monitoring.AlertPolicyConditionArgs(
            display_name="No searcher requests for 3 hours",
            condition_absent=gcp.monitoring.AlertPolicyConditionConditionAbsentArgs(
                filter=(
                    'resource.type="cloud_run_revision" '
                    'AND resource.labels.service_name="searcher" '
                    'AND metric.type="run.googleapis.com/request_count"'
                ),
                duration="10800s",
                aggregations=[
                    gcp.monitoring.AlertPolicyConditionConditionAbsentAggregationArgs(
                        alignment_period="3600s",
                        per_series_aligner="ALIGN_SUM",
                        cross_series_reducer="REDUCE_SUM",
                    )
                ],
            ),
        )
    ],
    notification_channels=[email_channel.name],
    alert_strategy=gcp.monitoring.AlertPolicyAlertStrategyArgs(auto_close="86400s"),
    documentation=gcp.monitoring.AlertPolicyDocumentationArgs(
        mime_type="text/markdown",
        content=(
            "The searcher has not been invoked for 3 hours. Check "
            f"`gcloud scheduler jobs list --location={region} --project={project}` "
            "for a PAUSED `search-scheduler`. If the pause is intentional "
            "(off-season), this alert is expected."
        ),
    ),
    project=project,
)

# 2. Firestore Database
# Note: App Engine apps (and thus Firestore) are often created manually or once per project.
# We'll assume it exists or try to create it if it doesn't conflict.
# In many existing projects, this might fail if already created, so we might skip or import.
# For this script, we'll define it but user might need to import.
# firestore_db = gcp.firestore.Database("default",
#     location_id=region,
#     type="FIRESTORE_NATIVE",
#     opts=pulumi.ResourceOptions(protect=True)) # Protect database from deletion

# Activity retention: a Firestore TTL policy deletes activity documents once
# their `expire_at` timestamp passes (set to activity_date + retention days when
# the activity is written; see src/db/activities.py). Deletion is not immediate
# (typically within about a day of expiry). Leaders and places are kept.
activities_ttl = gcp.firestore.Field(
    "activities-expire-at-ttl",
    project=project,
    database="(default)",
    collection="activities",
    field="expire_at",
    ttl_config=gcp.firestore.FieldTtlConfigArgs(),
)

# Initialize system configuration document
# This ensures the processing_enabled flag exists with a default value
# Note: Firestore documents are created via the Firestore API, not Pulumi resources
# This would typically be done via a deployment script or the first time the functions run
# The config.py module has fail-open behavior (defaults to True if not set)

# 3. Service Accounts
scheduler_sa = gcp.serviceaccount.Account(
    "scheduler-invoker",
    account_id="scheduler-invoker",
    display_name="Cloud Scheduler Invoker",
    description="Service account for Cloud Scheduler to invoke Cloud Functions with OIDC",
)

# 4. Cloud Tasks Queues
queues = [
    {
        "name": "search-queue",
        "rate_limits": {"max_dispatches_per_second": 0.17, "max_concurrent_dispatches": 1},
        "retry_config": {
            "max_attempts": 3,
            "min_backoff": "10s",
            "max_backoff": "60s",
            "max_doublings": 3,
        },
    },
    {
        "name": "scrape-queue",
        "rate_limits": {"max_dispatches_per_second": 0.5, "max_concurrent_dispatches": 5},
        "retry_config": {
            "max_attempts": 3,
            "min_backoff": "10s",
            "max_backoff": "120s",
            "max_doublings": 3,
        },
    },
    {
        "name": "publish-queue",
        "rate_limits": {"max_dispatches_per_second": 0.08, "max_concurrent_dispatches": 1},
        "retry_config": {
            "max_attempts": 3,
            "min_backoff": "2s",
            "max_backoff": "60s",
            "max_doublings": 3,
        },
    },
]

for q in queues:
    gcp.cloudtasks.Queue(
        q["name"],
        location=region,
        name=q["name"],
        rate_limits=gcp.cloudtasks.QueueRateLimitsArgs(
            max_dispatches_per_second=q["rate_limits"]["max_dispatches_per_second"],
            max_concurrent_dispatches=q["rate_limits"]["max_concurrent_dispatches"],
        ),
        retry_config=gcp.cloudtasks.QueueRetryConfigArgs(
            max_attempts=q["retry_config"]["max_attempts"],
            min_backoff=q["retry_config"]["min_backoff"],
            max_backoff=q["retry_config"]["max_backoff"],
            max_doublings=q["retry_config"]["max_doublings"],
        ),
    )

# 5. Secrets
# Manage the Discord Bot Token secret version
# The secret container "discord-bot-token" already exists (managed manually or by legacy scripts)
bot_token_secret = gcp.secretmanager.get_secret(secret_id="discord-bot-token")

bot_token_secret_version = gcp.secretmanager.SecretVersion(
    "discord-bot-token-version", secret=bot_token_secret.id, secret_data=discord_bot_token
)

# 6. Cloud Functions (Gen 2)

# Archive only the explicit allowlist of runtime and buildpack files (main.py,
# pyproject.toml, uv.lock, and src/**/*.py). FileArchive("..") would ignore
# .gitignore/.gcloudignore and upload *.secret files, .venv, .git, and tests.
repo_root = Path(__file__).resolve().parent.parent

# The Python buildpack installs dependencies from pyproject.toml and uv.lock
# with `uv sync`. Even though the allowlist below excludes requirements.txt,
# fail fast if one exists so deploy.sh and local tooling stay consistent.
if (repo_root / "requirements.txt").exists():
    raise ValueError(
        "requirements.txt found in the project root. Dependencies come from uv.lock; "
        "delete the file before deploying."
    )

# Build-time settings for the buildpack's `uv sync`: leave out the dev group
# (pytest, mypy, ...) and fail the build if uv.lock is out of date.
uv_build_env = {"UV_NO_DEV": "1", "UV_LOCKED": "1"}

code_archive = pulumi.AssetArchive(
    {
        rel_path: pulumi.FileAsset(str(abs_path))
        for rel_path, abs_path in collect_source_files(repo_root).items()
    }
)

# Upload source to a bucket
source_bucket = gcp.storage.Bucket("source-bucket", location=region)
source_object = gcp.storage.BucketObject(
    "source-zip", bucket=source_bucket.name, source=code_archive
)

# Common Function Args
common_args = {
    "location": region,
    "build_config": gcp.cloudfunctionsv2.FunctionBuildConfigArgs(
        runtime="python314",
        environment_variables=uv_build_env,
        entry_point="PLACEHOLDER",
        source=gcp.cloudfunctionsv2.FunctionBuildConfigSourceArgs(
            storage_source=gcp.cloudfunctionsv2.FunctionBuildConfigSourceStorageSourceArgs(
                bucket=source_bucket.name,
                object=source_object.name,
            )
        ),
    ),
    "service_config": gcp.cloudfunctionsv2.FunctionServiceConfigArgs(
        max_instance_count=1,
        available_memory="512M",  # Default
        timeout_seconds=540,
        environment_variables={
            "GCP_PROJECT": project,
            "GCP_LOCATION": region,
            "DEPLOY_ENV": deploy_env,
        },
    ),
}

# Searcher Function
searcher = gcp.cloudfunctionsv2.Function(
    "searcher",
    location=region,
    name="searcher",
    build_config=gcp.cloudfunctionsv2.FunctionBuildConfigArgs(
        runtime="python314",
        environment_variables=uv_build_env,
        entry_point="searcher",
        source=gcp.cloudfunctionsv2.FunctionBuildConfigSourceArgs(
            storage_source=gcp.cloudfunctionsv2.FunctionBuildConfigSourceStorageSourceArgs(
                bucket=source_bucket.name,
                object=source_object.name,
            )
        ),
    ),
    service_config=gcp.cloudfunctionsv2.FunctionServiceConfigArgs(
        max_instance_count=1,
        available_memory="512M",
        timeout_seconds=540,
        environment_variables={
            "GCP_PROJECT": project,
            "GCP_LOCATION": region,
            "DEPLOY_ENV": deploy_env,
            "APP_VERSION": app_version,
            # Searcher fetches the approved listing and needs the bypass header.
            "MTN_SCRAPER_HEADER_VALUE": mtn_scraper_header_value,
        },
    ),
)

# Scraper Function
scraper = gcp.cloudfunctionsv2.Function(
    "scraper",
    location=region,
    name="scraper",
    build_config=gcp.cloudfunctionsv2.FunctionBuildConfigArgs(
        runtime="python314",
        environment_variables=uv_build_env,
        entry_point="scraper",
        source=gcp.cloudfunctionsv2.FunctionBuildConfigSourceArgs(
            storage_source=gcp.cloudfunctionsv2.FunctionBuildConfigSourceStorageSourceArgs(
                bucket=source_bucket.name,
                object=source_object.name,
            )
        ),
    ),
    service_config=gcp.cloudfunctionsv2.FunctionServiceConfigArgs(
        max_instance_count=1,
        available_memory="512M",
        timeout_seconds=540,
        environment_variables={
            "GCP_PROJECT": project,
            "GCP_LOCATION": region,
            "DEPLOY_ENV": deploy_env,
            "APP_VERSION": app_version,
        },
    ),
)

# Publisher Function
publisher = gcp.cloudfunctionsv2.Function(
    "publisher",
    location=region,
    name="publisher",
    build_config=gcp.cloudfunctionsv2.FunctionBuildConfigArgs(
        runtime="python314",
        environment_variables=uv_build_env,
        entry_point="publisher",
        source=gcp.cloudfunctionsv2.FunctionBuildConfigSourceArgs(
            storage_source=gcp.cloudfunctionsv2.FunctionBuildConfigSourceStorageSourceArgs(
                bucket=source_bucket.name,
                object=source_object.name,
            )
        ),
    ),
    service_config=gcp.cloudfunctionsv2.FunctionServiceConfigArgs(
        max_instance_count=1,
        available_memory="256M",
        timeout_seconds=540,
        environment_variables={
            "GCP_PROJECT": project,
            "GCP_LOCATION": region,
            "APP_VERSION": app_version,
            "DISCORD_CHANNEL_ID": discord_channel_id,
        },
        secret_environment_variables=[
            gcp.cloudfunctionsv2.FunctionServiceConfigSecretEnvironmentVariableArgs(
                key="DISCORD_BOT_TOKEN",
                project_id=project,
                secret=bot_token_secret.secret_id,
                version="latest",
            )
        ],
    ),
)

# Publishing Catchup Function
publishing_catchup = gcp.cloudfunctionsv2.Function(
    "publishing-catchup",
    location=region,
    name="publishing-catchup",
    build_config=gcp.cloudfunctionsv2.FunctionBuildConfigArgs(
        runtime="python314",
        environment_variables=uv_build_env,
        entry_point="publishing_catchup",
        source=gcp.cloudfunctionsv2.FunctionBuildConfigSourceArgs(
            storage_source=gcp.cloudfunctionsv2.FunctionBuildConfigSourceStorageSourceArgs(
                bucket=source_bucket.name,
                object=source_object.name,
            )
        ),
    ),
    service_config=gcp.cloudfunctionsv2.FunctionServiceConfigArgs(
        max_instance_count=1,
        available_memory="256M",
        timeout_seconds=540,
        environment_variables={
            "GCP_PROJECT": project,
            "GCP_LOCATION": region,
            "DEPLOY_ENV": deploy_env,
        },
    ),
)

# Pause Processing Function
pause_processing = gcp.cloudfunctionsv2.Function(
    "pause-processing",
    location=region,
    name="pause-processing",
    build_config=gcp.cloudfunctionsv2.FunctionBuildConfigArgs(
        runtime="python314",
        environment_variables=uv_build_env,
        entry_point="pause_processing",
        source=gcp.cloudfunctionsv2.FunctionBuildConfigSourceArgs(
            storage_source=gcp.cloudfunctionsv2.FunctionBuildConfigSourceStorageSourceArgs(
                bucket=source_bucket.name,
                object=source_object.name,
            )
        ),
    ),
    service_config=gcp.cloudfunctionsv2.FunctionServiceConfigArgs(
        max_instance_count=1,
        available_memory="256M",
        timeout_seconds=60,
        environment_variables={
            "GCP_PROJECT": project,
            "GCP_LOCATION": region,
            "DEPLOY_ENV": deploy_env,
        },
    ),
)

# Resume Processing Function
resume_processing = gcp.cloudfunctionsv2.Function(
    "resume-processing",
    location=region,
    name="resume-processing",
    build_config=gcp.cloudfunctionsv2.FunctionBuildConfigArgs(
        runtime="python314",
        environment_variables=uv_build_env,
        entry_point="resume_processing",
        source=gcp.cloudfunctionsv2.FunctionBuildConfigSourceArgs(
            storage_source=gcp.cloudfunctionsv2.FunctionBuildConfigSourceStorageSourceArgs(
                bucket=source_bucket.name,
                object=source_object.name,
            )
        ),
    ),
    service_config=gcp.cloudfunctionsv2.FunctionServiceConfigArgs(
        max_instance_count=1,
        available_memory="256M",
        timeout_seconds=60,
        environment_variables={
            "GCP_PROJECT": project,
            "GCP_LOCATION": region,
            "DEPLOY_ENV": deploy_env,
        },
    ),
)

# Drain Queues Function
drain_queues = gcp.cloudfunctionsv2.Function(
    "drain-queues",
    location=region,
    name="drain-queues",
    build_config=gcp.cloudfunctionsv2.FunctionBuildConfigArgs(
        runtime="python314",
        environment_variables=uv_build_env,
        entry_point="drain_queues",
        source=gcp.cloudfunctionsv2.FunctionBuildConfigSourceArgs(
            storage_source=gcp.cloudfunctionsv2.FunctionBuildConfigSourceStorageSourceArgs(
                bucket=source_bucket.name,
                object=source_object.name,
            )
        ),
    ),
    service_config=gcp.cloudfunctionsv2.FunctionServiceConfigArgs(
        max_instance_count=1,
        available_memory="256M",
        timeout_seconds=60,
        environment_variables={
            "GCP_PROJECT": project,
            "GCP_LOCATION": region,
            "DEPLOY_ENV": deploy_env,
        },
    ),
)

# 7. IAM Bindings

# Grant Cloud Run Invoker to Scheduler SA for each function
functions = [
    searcher,
    scraper,
    publisher,
    publishing_catchup,
    pause_processing,
    resume_processing,
    drain_queues,
]
for func in functions:
    gcp.cloudrun.IamMember(
        f"invoker-{func._name}",
        service=func.name,
        location=region,
        role="roles/run.invoker",
        member=pulumi.Output.concat("serviceAccount:", scheduler_sa.email),
    )

# Grant Cloud Run Invoker to App Engine SA (for Cloud Tasks)
# We need to get the App Engine SA email. It's usually project_id@appspot.gserviceaccount.com
app_engine_sa = f"{project}@appspot.gserviceaccount.com"

for func in [searcher, scraper, publisher]:
    gcp.cloudrun.IamMember(
        f"tasks-invoker-{func._name}",
        service=func.name,
        location=region,
        role="roles/run.invoker",
        member=f"serviceAccount:{app_engine_sa}",
    )

# Grant Secret Accessor to Compute SA (for Publisher)
# Compute SA is usually project_number-compute@developer.gserviceaccount.com
# We can get project number from project data source
project_data = gcp.organizations.get_project(project_id=project)
compute_sa = f"{project_data.number}-compute@developer.gserviceaccount.com"

gcp.secretmanager.SecretIamMember(
    "secret-accessor",
    secret_id=bot_token_secret.id,
    role="roles/secretmanager.secretAccessor",
    member=f"serviceAccount:{compute_sa}",
)


# 7. Cloud Scheduler Jobs

# Search Scheduler
search_job = gcp.cloudscheduler.Job(
    "search-scheduler",
    region=region,
    name="search-scheduler",
    description="Trigger search for new activities every hour",
    schedule="0 * * * *",
    time_zone="America/Los_Angeles",
    http_target=gcp.cloudscheduler.JobHttpTargetArgs(
        http_method="POST",
        uri=searcher.service_config.uri,
        # Base64 of {"start_index": 0, "activity_type": "Backcountry Skiing"}
        body="eyJzdGFydF9pbmRleCI6IDAsICJhY3Rpdml0eV90eXBlIjogIkJhY2tjb3VudHJ5IFNraWluZyJ9",
        oidc_token=gcp.cloudscheduler.JobHttpTargetOidcTokenArgs(
            service_account_email=scheduler_sa.email,
            audience=searcher.service_config.uri,
        ),
    ),
)

# Catchup Scheduler
catchup_job = gcp.cloudscheduler.Job(
    "publishing-catchup-scheduler",
    region=region,
    name="publishing-catchup-scheduler",
    description="Retry failed publications every hour on the half hour",
    schedule="30 * * * *",
    time_zone="America/Los_Angeles",
    http_target=gcp.cloudscheduler.JobHttpTargetArgs(
        http_method="POST",
        uri=publishing_catchup.service_config.uri,
        body="e30=",  # Base64 encoded {}
        oidc_token=gcp.cloudscheduler.JobHttpTargetOidcTokenArgs(
            service_account_email=scheduler_sa.email,
            audience=publishing_catchup.service_config.uri,
        ),
    ),
)

# Exports
pulumi.export("searcher_url", searcher.service_config.uri)
pulumi.export("scraper_url", scraper.service_config.uri)
pulumi.export("publisher_url", publisher.service_config.uri)
pulumi.export("pause_processing_url", pause_processing.service_config.uri)
pulumi.export("resume_processing_url", resume_processing.service_config.uri)
pulumi.export("drain_queues_url", drain_queues.service_config.uri)
