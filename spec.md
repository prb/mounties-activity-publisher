# Mountaineers Activity to Discord Publisher
This [Discord App](https://discord.com/developers/docs/quick-start/overview-of-apps) is designed to publish short summaries of activities from the Mountaineers.org website to a Discord channel.  The initial scope of the project is just backcountry ski activities and a single destination Discord channel, but the app could eventually be expanded to include other activity types, finer-grained selection of activities, and multiple destination Discord channels.

The design of the system is straightforward:

- Poll the Mountaineers website for activities on a configurable schedule.
- Scrape activity data out of the search results (the listing page).
- For each search result that hasn't already been processed, store it in a persistent cache and publish a message to Discord.

(The original design also crawled each activity's detail page. Cloudflare protection now blocks those pages, so the pipeline is single-pass; see the Cloudflare note under *Mountaineers Website Search API, Polling, and Scraping*. The detail-scraping code is retained but dormant.)

## High-level Architecture
This project will use Google Firebase features and functionality, specifically:

- A scheduled Cloud Function to trigger an initial search on a regular interval.
- A scheduled Cloud Function to trigger publishing catch-up code on a regular interval.
- Cloud Function to host the searching code.  This will be called by Cloud Scheduler (first page) and Cloud Tasks (subsequent pages).  The searching code builds each activity from the listing, stores new ones, enqueues a publish task for each, and enqueues a search task for the next page when there is one.
- Cloud Function to host the (dormant) detail scraping code.  This will be called by Cloud Tasks if it is ever re-enabled.
- Cloud Function to host the Discord publishing code.  This will be called by Cloud Tasks.
- Cloud Functions for queue management (pause processing, resume processing, drain queues). These are manually invoked for operational control.
- Cloud Firestore to host the persistent cache(s) in the form of document collection(s).
- Cloud Firestore to store system configuration (processing control flags).
- Google Cloud Tasks configured with one queue for searching tasks, one for scraping tasks, and one for publishing tasks.
- Configuration is supplied as function environment variables set by the Pulumi program, plus the `system/config` Firestore document for runtime operational flags. (Firebase Remote Config was considered and is not used.)
- Google Cloud Secrets to manage secrets.

Up to date architecture diagrams should be generated using PlantUML (see [architecture.puml](architecture.puml)) and stored in [ARCHITECTURE.txt](ARCHITECTURE.txt).

The total traffic is intended to fit within the confines and capabiltiies of the free "Spark" tier on Firebase and other Google Cloud functionality.  Infrastructure, including the Cloud Tasks queues, is managed with Pulumi (see `infrastructure/` and [OPERATIONS.md](OPERATIONS.md)). [queues.yaml](queues.yaml) is retained as a reference for the queue settings but is not used for deployment.

### Cloud Functions Generation

**IMPORTANT:** This project uses **Google Cloud Functions (2nd gen)**, not 1st gen.

Key implications:
- 2nd gen functions are built on Cloud Run and Eventarc
- Runtime: Python 3.14 (`python314`; or latest available Python 3.x)
- Deployment is performed with Pulumi (`cloudfunctionsv2`); the legacy `deploy.sh` uses the `--gen2` flag
- IAM permissions must be granted via `gcloud run services` commands, not `gcloud functions` commands
- Functions are deployed with `--no-allow-unauthenticated` for IAM authentication
- OIDC token authentication is used for Cloud Scheduler invocations
- Supports longer timeouts (up to 60 minutes vs 9 minutes for gen1)
- Better scalability and integration with Cloud Run ecosystem
- **Predictable URLs**: Gen2 functions have URLs in the format `https://{region}-{project-id}.cloudfunctions.net/{function-name}`, which can be constructed without querying

Reference: [Cloud Functions 2nd gen documentation](https://cloud.google.com/functions/docs/2nd-gen/overview)

#### Function URL Construction

Cloud Tasks needs to know the URLs of target functions for task enqueueing. Rather than querying deployed functions and redeploying with URLs as environment variables, the code constructs URLs using the predictable Gen2 naming pattern:

```python
# Format: https://{region}-{project-id}.cloudfunctions.net/{function-name}
url = f"https://{LOCATION}-{get_project_id()}.cloudfunctions.net/publisher"
```

The project ID comes from the required `GCP_PROJECT` environment variable; `get_project_id()` raises an error when it is not set. Each URL can be overridden with an environment variable (for example `PUBLISH_FUNCTION_URL`).

This eliminates the need for double deployment and reduces deployment time.

### Development and Testing

Functions will be written in a manner that allows their core logic — extraction of URLs from search data or extraction of metadata from detail pagers, or generation of Discord message content — to be tested locally.  Supplied sample files can be used to create test fixtures.

There is a `bookkeeping` collection in the persistent cache where functions should record the status of their execution.

All project code will be written in modern, idiomatic Python3 with doctests where appropriate and `pytest` tests for general purpose testing.  Logging should use the Cloud Functions logging SDK.  We will use `uv` to manage project dependencies.

@todo add logging levels and expectations.

**Free Tier Usage**: This project is designed to fit within free tier limits across Google Cloud Platform services. Note that while Firebase offers a free "Spark" tier for Cloud Functions and Firestore, some GCP services used by this project (Secret Manager, Cloud Tasks, Cloud Scheduler) are separate GCP products with their own free usage allowances:
- **Cloud Functions (2nd gen)**: 2M invocations/month, 400K GB-seconds, 200K GHz-seconds ([pricing](https://cloud.google.com/functions/pricing))
- **Firestore**: 1 GiB storage, 50K reads/day, 20K writes/day, 20K deletes/day ([pricing](https://cloud.google.com/firestore/pricing))
- **Secret Manager**: 6 active secret versions free, $0.06/version/month thereafter ([pricing](https://cloud.google.com/secret-manager/pricing))
- **Cloud Tasks**: 1M tasks/month free ([pricing](https://cloud.google.com/tasks/pricing))
- **Cloud Scheduler**: 3 jobs free ([pricing](https://cloud.google.com/scheduler/pricing))

The expected monthly usage (a few thousand function invocations, ~420 activities, 2 scheduler jobs, a few thousand tasks) fits comfortably within these limits. The dormant scraper no longer contributes invocations or tasks.

### Security

All Cloud Functions should be deployed with **IAM authentication required** (no unauthenticated access).

#### Cloud Scheduler Authentication

The search and publishing catchup functions will be invoked via Cloud Scheduler using **OIDC (OpenID Connect) token authentication**. Cloud Scheduler will be configured with a dedicated service account (`scheduler-invoker@{project}.iam.gserviceaccount.com`) that has the `Cloud Run Invoker` role. While these functions will have HTTP endpoints, they will reject unauthenticated requests.

#### Cloud Tasks Authentication

The searcher (pagination), publisher and (dormant) scraper functions (invoked via Cloud Tasks) **must also use OIDC token authentication**. Cloud Tasks will use the App Engine default service account (`{project-id}@appspot.gserviceaccount.com`) to generate OIDC tokens for invoking Gen2 Cloud Functions.

**Critical requirement**: All Cloud Tasks must include OIDC token configuration:
```python
'oidc_token': {
    'service_account_email': '{project-id}@appspot.gserviceaccount.com',
    'audience': 'https://{region}-{project}.cloudfunctions.net/{function-name}',
}
```

The App Engine default service account must have the `Cloud Run Invoker` role for all functions invoked by Cloud Tasks (searcher, scraper, publisher).

### Deployment Environments

The system supports multiple deployment environments (e.g., development, production) to allow safe testing before production deployment.

Environment separation is achieved through:
- **Separate GCP projects** (recommended) OR **resource name prefixes** within the same project
- **Environment-specific configuration**: Different Discord channels, secrets, and Firestore databases per environment
- **Environment variable**: `DEPLOY_ENV` (defaults to `prod`, can be set to `dev`, `staging`, etc.)

Deployments are performed with Pulumi (see [OPERATIONS.md](OPERATIONS.md)); the production stack is `prod`. The legacy `deploy.sh` workflow is shown below for reference:
```bash
# Deploy to development
export DEPLOY_ENV=dev
export GCP_PROJECT=myproject-dev
export DISCORD_CHANNEL_ID=dev-channel-id
./deploy.sh

# Deploy to production
export DEPLOY_ENV=prod
export GCP_PROJECT=myproject-prod
export DISCORD_CHANNEL_ID=prod-channel-id
./deploy.sh
```

When using resource name prefixes (same project), resources should be named: `{env}-searcher`, `{env}-search-queue`, etc.

### Configuration Information

The following configuration information will be stored:

- A *Discord Bot Token* will be stored in Google Cloud Secrets.  The Discord Publisher function should trim any additional whitespace on the bot token secret.
  - Secret name format: `discord-bot-token` (or `{env}-discord-bot-token` for multi-env in same project)
- The *Discord Channel ID* will be passed as an environment variable to the publisher function.
  - Different channels should be used for different environments (dev vs prod)
- The *Mountaineers scraper bypass header value* will be passed to the searcher function as the `MTN_SCRAPER_HEADER_VALUE` environment variable (issue #31). It is low-sensitivity config (published in the issue) with a sensible default; it must never be logged.

### Scheduling, Retries, Backoff, and Catchup

The default schedule for search execution should be every hour on the hour.  The default schedule for publishing cleanup should be every hour on the half hour.

Functions that call external services should respond gracefully to `429` response codes, log an informative message, and record `Yellow: Backing off.` in the bookkeeping status:

- **Publisher (Discord):** Honor the `Retry-After` value that Discord returns and retry in-line, with at most three attempts and at most 30 seconds of total waiting. If the limit is still in effect after that, stop, record `Yellow: Backing off.`, and return an error result; the publishing catchup function retries later. (The function still returns a normal HTTP response, so Cloud Tasks does not retry it.)
- **Searcher (Mountaineers):** No in-line retry. Record `Yellow: Backing off.` and return an error result; the next scheduled search is the retry.
- The dormant scraper has no special `429` handling.

When the publisher has posted to Discord but cannot record the message ID in Firestore, it retries the write up to three times (1 second apart). If every attempt fails, it logs the message ID at error level and records `Red`. The next catchup will then post the activity again, so the logged ID is what allows the duplicate to be found and removed.

The next successful execution of a function records `Green` again.

Rate limits, concurrency, and backoff should be as follows:

- Search queue: 10rpm, concurrency one, three retries, 10s initial backoff, doubling up to 60s
- Scrape queue: 30rpm, concurrency five, three retries, 10s initial backoff, doubling up to 120s
- Publish queue: 5rpm, concurrency one, three retries, 2s initial backoff, doubling up to 60s

The publish queue configuration is intended to align with Discord API usage expectations. See [Discord API Rate Limits](https://discord.com/developers/docs/topics/rate-limits) for details on Discord's rate limiting behavior.

## Persistent Cache Architecture

**Field Storage Semantics**: When storing documents in Firestore, fields with `None`/`null` values are **omitted entirely** from the document rather than being stored as null. This reduces storage size and makes queries more efficient. For example, if an activity doesn't have an `activity_type` or `discord_message_id`, those fields will not exist in the Firestore document. This is implemented in all create/update operations via dictionary comprehension: `{k: v for k, v in data.items() if v is not None}`. When reading documents, missing fields are treated as `None` in the Python models.

### Activities Collection
The persistent cache will contain an `activities` collection.  Each `activity` document in the collection will have the following fields:

- `activity_permalink` (text string): A URI for the activity detail page.
- `activity_type` (text string): The type of the activity, e.g., `Backcountry Skiing`.
- `title` (text string): The title of the activity.
- `description` (text string): A brief description of the activity.
- `difficulty_rating` (array): The difficulty rating of the activity.
- `activity_date` (date and time): The date of the activity, stored in UTC.
- `place_ref` (reference, optional): A reference to a document in the `places` collection. Only present for detail-page (dormant scraper) activities; single-pass listing activities omit it (see `place_name`).
- `place_name` (text string, optional): The plain-text route/place name recovered from the title, used by single-pass listing activities that have no linkable `place_ref`.
- `url` (text string): The URL of the activity detail page.
- `branch` (text string): The sponsoring branch for the activity.
- `leader_ref` (reference): A reference to a document in the `leaders` collection.
- `discord_message_id` (text string): The ID of the Discord message associated with the activity, once published.
- `expire_at` (date and time): When the document becomes eligible for automatic deletion: the `activity_date` plus the retention period (365 days by default; the `ACTIVITY_RETENTION_DAYS` environment variable overrides it). A Firestore TTL policy on this field, declared in the Pulumi program, performs the deletion.

The document ID should be final path segment of the `activity_permalink`, e.g.,

```
https://www.mountaineers.org/activities/activities/death-gully-72
```

would have a document ID of `death-gully-72`.  Activities remain in the cache until the retention period (365 days by default) after the `activity_date` has passed, at which point the Firestore TTL policy on `expire_at` deletes them. Deletion is not immediate; it typically happens within about a day of expiry. Activities that predate the `expire_at` field are updated once with `scripts/backfill_expire_at.py` (see [OPERATIONS.md](OPERATIONS.md)). The retention period must outlast the time an activity stays on the Mountaineers listing, because the searcher treats a missing document as a new activity and would publish it again.

### Leaders Collection
The persistent cache will contain a `leaders` collection.  Each `leader` document in the collection will have the following fields:

- `leader_permalink` (text string): A URI for the leader detail page.
- `name` (text string): The name of the leader.

The document ID should be the final path segment of the `leader_permalink`, e.g.,

```
https://www.mountaineers.org/members/bob-dobelina
```

would have a document ID of `bob-dobelina`.

Leaders should remain in the cache until deleted.

### Places Collection
The persistent cache will contain a `places` collection.  Each `place` document in the collection will have the following fields:

- `place_permalink` (text string): A URI for the place detail page.
- `name` (text string): The name of the place.

The document ID should be the final two path segments of the `place_permalink` with a `/` replaced by a `_`, e.g.,

```
https://www.mountaineers.org/activities/routes-places/ski-resorts-nordic-centers/snoqualmie-summit-ski-areas
```

would have the document ID `ski-resorts-nordic-centers_snoqualmie-summit-ski-areas`.

Places should remain in the cache until deleted.

### Bookkeeping Collection
The `bookkeeping` collection contains a single document with the ID `status` and the following fields:

- `last_search_success` (date and time): completion date and time for the last successful search function completion.
- `search_status` (text string): status of the last search function execution.
- `last_scrape_success` (date and time): completion date and time of the last successful scrape function execution.
- `scrape_status` (text string): status of the last search function execution.
- `last_publish_success` (date and time): completion date and time of the last successful publish function execution but only if the publish was actually performed; this field should not be updated when the publication is skipped due to an existing `discord_message_id`.
- `publish_status` (text string): status of the last publish function execution.

The status message should be one of:

- `Green` if the function completed successfully.
- `Yellow: Backing off.` if the function is in backoff due to a `429` (publisher and searcher only; see *Scheduling, Retries, Backoff, and Catchup*)
- `Yellow: {n} step(s) failed; the next search or publishing catchup will retry.` if the searcher parsed the listing but failed to store or enqueue some activities, or failed to enqueue the next page. `last_search_success` is not advanced. An activity that failed to store is not in Firestore, so the next hourly search retries it. An activity that was stored but whose publish task could not be enqueued is retried by the publishing catchup (it is already in Firestore, so the search skips it). A missed next page is picked up by the next search.
- `Red: {message}` if the function failed, and `{message}` is a descriptive message.

### System Configuration Collection
The `system` collection contains configuration documents for operational control:

#### Config Document (`system/config`)
- `processing_enabled` (boolean): Controls whether searcher and scraper functions process tasks. When `false`, these functions return early without processing. Defaults to `true` if not set.
- `updated_at` (timestamp): Last update time for the configuration.

This flag is used by the queue management functions (`pause_processing`, `resume_processing`) to control processing flow during operational scenarios like data cleanup.

## Discord Publishing

### Publisher Function: Publish Messages for Activties

The *Publisher Function* is responsible for publishing an `activity` record (based on ID) to Discord using the [Create Message Endpoint](https://discord.com/developers/docs/resources/message#create-message) on the [Discord API](https://discord.com/developers/docs/reference).

Among other things:

- If the `activity` record already contains a `discord_message_id`, the function should not republish and can exit cleanly.
- The system should authenticate to Discord using a bot token stored in the Firebase secrets.
- The system should provide a `User Agent` header with the value `mounties-activities-discord-publisher/<version>` where `<version>` is the version of the publisher running in the form of the Git SHA (`git rev-parse --short HEAD`)from which it was built and deployed.
- The system should send a JSON request provide a `Content-Type` header with the value `application/json`.

The `content` of the request should be based on the `activity`, `leader`, and `place` data, using the following multi-line format:

```
📆 {{activity.activity_date in YYYY-MM-DD format in Pacific timezone}} {{emoji for activity.activity_type}} [{{activity.title}}]({{activity.activity_permalink}})
Leader: [{{activity.leader.name}}](<{{activity.leader.leader_permalink}}>){{place clause}}
Difficulty Ratings: {{comma-concatenated activity.difficulty_rating with optional emojis}}
```

The **place clause** depends on what place data the activity has (see the single-pass note below):

- A linkable `place` (from a detail-page scrape): ` at [{{activity.place.name}}](<{{activity.place.place_permalink}}>)`
- Only a `place_name` (single-pass listing activity): ` at {{activity.place_name}}` (plain text, no link)
- Neither: the clause is omitted entirely.

(Note that the syntax `[anchor text](<url>)` is used to create a hyperlink that does not render a preview in the channel.)

The emoji for the `Backcountry Skiing` activity type should be "⛷️".

The optional emojis for difficulty ratings are:

- "🟥" for a difficulty that starts with `M3`
- "◆" for a difficulty that starts with `M2`
- "🟦" for a difficulty that starts with `M1-M2`
- "🟢" for a difficulty that starts with `M1`
- "🧊" for a difficulty that contains "Glacier"

The optional emoji or emojis plus a space should be placed before the difficulty rating, e.g., "◆🧊 M2G Advanced Glacier Ski" or "🟢 M1 Intermediate Ski".

Upon successful publication, the `activity` should be updated with the `discord_message_id` field set.

### Cleanup Function: Re-Attempt Publication

This cloud function should query the `activities` collection for documents without the `discord_message_id` set and enqueue a publishing operation for each of them.

## Mountaineers Website Search API, Polling, and Scraping

> **Cloudflare scraper protection (issue #31).** The Mountaineers implemented
> Cloudflare protection and provided a single **approved** listing URL that can be
> accessed with a custom bypass header. Only the approved listing path (and its
> `@@faceted_query` child) is bypassed — **per-activity detail pages remain
> protected and are no longer reachable**. The pipeline is therefore
> **single-pass**: the *Searcher Function* builds each `activity` directly from the
> listing's `result-item` markup and dispatches a *Publisher* task itself. The
> *Detail Scraper Function* is retained but **dormant** (fallback / manual
> reprocessing).

### Search API
The approved listing page is a JS shell whose results load via an AJAX
`@@faceted_query` endpoint:

```
https://www.mountaineers.org/volunteer/volunteer-with-us/find-all-volunteer-activities/@@faceted_query?c4[]=[type]&b_start:int=[start_index]
```

Requirements for every request to this URL (and its paginated variants):

- Send the header `mtn-approved-scraper: <value>`, where `<value>` comes from the
  `MTN_SCRAPER_HEADER_VALUE` environment variable (low-sensitivity config with a
  sensible default; never logged).
  Without it, Cloudflare returns a `403 "Just a moment…"` challenge.
- Send `Cache-Control: no-cache` **and** append a unique cache-buster query param
  (e.g. `&_cb=<uuid>`). Responses are served through Varnish and a stale, often
  empty, page is otherwise returned after a new activity is listed.
- The retained `User-Agent` header is still sent.

The activity-type facet on this page is `c4` (note: **not** `c8`, which the old
global-search endpoint used) and its value uses spaces (e.g.
`c4[]=Backcountry Skiing`). The `[start_index]` parameter is a zero-based record
number; pages hold up to 20 records, and a `//nav[@class='pagination']//li[@class='next']/a/@href`
link (already a `@@faceted_query` URL) or a page of fewer than 20 records indicates
the end of results. The `[type]` parameter is one of the following activity types:

- `Backcountry Skiing`

### Searcher Function: Single-Pass Listing Extraction
The *Searcher Function* performs a search against the approved endpoint, builds a
full `activity` (plus `leader`) from each `result-item`, stores new ones, and
dispatches a *Publisher* task for each. Detail pages are not fetched.

The endpoint returns an HTML document containing a list of activities. The
documents [sample_faceted_query_response.html](tests/fixtures/sample_faceted_query_response.html),
[sample_activity_search_response.html](tests/fixtures/sample_activity_search_response.html),
and [sample_activity_search_response_1.html](tests/fixtures/sample_activity_search_response_1.html)
contain example responses. Using XPath, each `//div[contains(@class,'result-item')]`
element is a result; only rows whose permalink is under `/activities/activities/`
are activities (the folder can also contain routes/places), and the following are
extracted **relative to the item**:

- `.//h3[@class='result-title']/a/@href` — `activity_permalink` (the `document_id` is its final path segment).
- `.//h3[@class='result-title']/a/text()` — `title`.
- `.//div[@class='result-type']/text()` — `activity_type`; a trailing ` Trip` is stripped (e.g. "Backcountry Skiing Trip" → "Backcountry Skiing").
- `.//div[@class='result-summary']/text()` — `description`.
- `.//div[@class='result-difficulty']/text()` — `difficulty_rating` (strip the "Difficulty:" prefix; split on commas; normalize whitespace).
- `.//div[@class='result-date']/text()` — `activity_date` (`%a, %b %d, %Y`; collapse internal whitespace first, since single-digit days render with a double space; for multi-day ranges use the start date; Pacific → UTC).
- `.//div[@class='result-branch']/text()` — `branch`.
- `.//div[@class='result-leader']//a/text()` and `.../@href` — `leader.name` and `leader.leader_permalink` (a direct `/members/<slug>`).

The route/place **permalink** is only on the (unreachable) detail page, so `place`
is left unset; the place **name** is recovered from the title (text after the first
` - `) and stored as `place_name` (plain text). Rows missing a leader or a parseable
date are skipped defensively.

**Difficulty vocabulary (observed live, issue #31).** `result-difficulty` is a
single comma-separated string holding whatever rating the leader set on the
activity — it can be the ski **M-scale** (e.g. `M3 Expert Ski`, which the Discord
emoji map recognizes) or a generic **Strenuous/Technical** rating (e.g.
`Strenuous 5, Technical 3`, which gets no emoji), and possibly both. The M-scale
*is* available in the listing (it is not detail-page-only). Filtering to
ski-relevant ratings only (drop Strenuous/Technical, and omit the line when
nothing ski-relevant remains) is a **pending decision** — deferred until more
in-season activities provide additional difficulty samples. Current behavior
publishes whatever `result-difficulty` contains.

(*Pro Tip:* For validation of XPath expressions at the commandline, `xmllint --xpath` is super useful.)

The Searcher Function checks the `activities` collection for each `document_id` and,
for each new activity, creates the `leader` and `activity` documents and enqueues a
*Publisher* task. If the response contains a next-page link, it enqueues a Searcher
task for `start_index + 20`.

### Detail Scraper Function: Data Binding and Extraction from Detail Pages (dormant)
> **Dormant (issue #31).** Detail pages are Cloudflare-protected, so nothing
> enqueues *Detail Scraper* tasks. The function and `scrape-queue` are retained as
> a fallback / manual-reprocessing path and still produce a fully linkable `place`
> if detail pages ever become reachable again.

The *Detail Scraper Function* is responsible for extracting data from the activity detail page and binding it to the `activity` document, `leader` document, and `place` document, as necessary.  The URL passed into the function is the `activity_permalink`.

The activity detail endpoint returns an HTML document with details of the activity.  The document [sample_activity_detail.html](tests/fixtures/sample_activity_detail.html) contains an example response.  Using XPath notation:

- `//*[@class='documentFirstHeading']/text()` is the `title` of the `activity`.
- `//li[label[contains(text(),'Activity Type')]]/text()` is the `activity_type` of the `activity`; it should be white-space trimmed prior to use.
- `//p[@class='documentDescription']/text()` is the `description` of the `activity`.
- `//div[@class='program-core']/ul[@class='details'][1]/li[1]/text()` is the `activity_date` to be parsed from `%a, %b %d, %Y` according to Python's `strftime` format.  The activity date will be in Pacific time and should be converted to UTC for storage.  (This ordering-dependent reference is a bit brittle, but it's the best we can do based on the page content.)
- `//div[@class='program-core']/ul[@class='details'][2]/li[1]//text()` returns the `difficulty_rating` of the activity as a comma-delimited list. The extracted text will include a "Difficulty:" label prefix and whitespace that should be stripped. The items in the list should be white-space trimmed and normalized (e.g., collapse strings of whitespace characters to a single space) prior to storage, and any blank items should be omitted.

The leader information can be extracted as follows:

- `//div[@class='leaders']/div[@class='roster-contact']/div[not(@class)]/text()` is the name of the leader.
- `//div[@class='leaders']/div[@class='roster-contact']/img/@src` is the URL of the leader's profile image, and the portion of that URL before the `@@` is the URL for the leader's profile page.

The `place` information can be extracted as follows:

- `//div[@class='tab-title' and contains(string(.),'Route/Place')]/following-sibling::div[@class='tab-content']/h3/text()` contains the name of the route/place.
- `//div[@class='tab-title' and contains(string(.),'Route/Place')]/following-sibling::div[@class='tab-content']//a[contains(.,'See full')]/@href` contains the URL of the route/place.

The Detail Scraper should the proceed as follows:

- If a document already exists in the `activities` collection with the same `permalink`, perform no further processing.
- If an `activity` document does not already exist, create a new `leader` document and/or a new `place` document, if necessary, and then create a new `activity` document.  Use the field mappings above.
- For a newly created `activity`, dispatch a *Publisher Function* task.
