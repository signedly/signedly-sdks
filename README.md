# Signedly SDKs

Client libraries for the Signedly REST API (`/ap1/`) in **Python, Node/TypeScript,
PHP and Java**. Each is generated from the API's OpenAPI spec
(`openapi/signedly-ap1.json`) with [openapi-generator](https://openapi-generator.tech)
7.10.0, plus a few hand-written helpers:

- **Log in and stay logged in:** give the client ID and secret, and the access token is fetched
  on the first call and renewed (refresh token, then the keys again) before it
  expires. A refused refresh token (signed out, or replaced) makes the client log
  in again with the keys.
- **Wait out the per-minute limit:** a call refused with 429 and a `Retry-After`
  header (too many calls this minute) is sent again after that many seconds, at
  most 60, up to 3 times; then it fails with the last 429 as usual. A 429 without
  `Retry-After` (this month's test documents are used up) fails at once. A refused
  call did nothing, so sending it again is safe, uploads and sends included. Each
  helper takes a retry count (0 turns it off) and a longest wait; in PHP the retry
  comes with `$auth->client()` as the API's HTTP client.
- **Check webhook signatures:** `Signedly-Signature` against the endpoint's secret,
  refused when older than 5 minutes. A header with several `v1` values (one per
  secret while a secret is being rotated) verifies when any of them matches.
- **Sandbox:** test keys work exactly like live ones; what they make is a
  watermarked, unbilled test document.

The API itself (every endpoint, field and status) is documented at
`https://l0ads.signedly.com/swaggerap1/`. Each SDK's own README lists its classes
and methods.

| Folder | Package | Generator |
|---|---|---|
| `python/` | `signedly` (PyPI) | `python` |
| `node/` | `@signedly/sdk` (npm) | `typescript-axios` |
| `php/` | `signedly/sdk` (Packagist, from the root `composer.json`) | `php` |
| `java/` | `com.signedly:signedly-sdk` (Maven Central) | `java`, `native` library (Java 11+) |

## Install

| Language | Install |
|---|---|
| Python 3.8+ | `pip install signedly` |
| Node / TypeScript | `npm install @signedly/sdk` |
| PHP 7.4+ | `composer require signedly/sdk` (Guzzle 7 or 8) |
| Java 11+ | Maven `com.signedly:signedly-sdk` (Gradle: `implementation "com.signedly:signedly-sdk:0.1.3"`) |

Java with Maven:

```xml
<dependency>
  <groupId>com.signedly</groupId>
  <artifactId>signedly-sdk</artifactId>
  <version>0.1.3</version>
</dependency>
```

## Quick start

Generate a client ID and secret in Signedly under **Account & Settings → API**
(test keys for the sandbox, live keys for real documents).

**Python**

```python
from signedly.helpers import SignedlyClient
from signedly.api.documents_api import DocumentsApi

client = SignedlyClient(CLIENT_ID, CLIENT_SECRET)
for document in DocumentsApi(client.api_client).list_documents().results:
    print(document.id, document.status)
```

**Node / TypeScript**

```ts
import { DocumentsApi } from "@signedly/sdk";
import { signedlyConfiguration } from "@signedly/sdk/dist/helpers";

const config = signedlyConfiguration(CLIENT_ID, CLIENT_SECRET);
const { data } = await new DocumentsApi(config).listDocuments();
```

When Signedly refuses the client ID and secret, the call rejects with
`SignedlyAuthError` (from `@signedly/sdk/dist/helpers`): `status` is the HTTP
status (403) and the message gives the reason.

**PHP**

```php
$auth = new \Signedly\Helpers\SignedlyAuth($clientId, $clientSecret);
$documents = (new \Signedly\Api\DocumentsApi($auth->client(), $auth->config()))->listDocuments();
```

Call `$auth->config()` again in long-running jobs, so the token is renewed.

**Java**

```java
ApiClient client = SignedlyAuth.client(clientId, clientSecret);
DocumentPage page = new DocumentsApi(client).listDocuments(null, null, null, null, null);
```

When Signedly refuses the client ID and secret, the call throws `ApiException`
(`getCode()` 403, the reason in `getResponseBody()`), like any other refused request.

The usual flow is: upload, add signatories, place fields, send, then follow the
document by webhook or by polling. See "Sending a document for signing" in the
API docs. Every SDK has a method per endpoint, named after its operation, e.g.
`upload_document`, `create_signatory`, `create_document_fields`, `send_document`,
`get_download_link`, `create_bulk_send`, `create_webhook_endpoint`.

## Webhooks

Check every event before trusting it. Pass the **raw** request body:

| Language | Call |
|---|---|
| Python | `signedly.helpers.verify_webhook_signature(secret, header, raw_body)` |
| Node | `verifyWebhookSignature(secret, header, rawBody)` from `@signedly/sdk/dist/helpers` |
| PHP | `\Signedly\Helpers\Webhook::verifySignature($secret, $header, $rawBody)` |
| Java | `com.signedly.helpers.Webhook.verifySignature(secret, header, rawBody)` |

## Sandbox

Generate test keys in Account & Settings → API and pass them instead of the live
ones. Documents made with them carry "TEST – NOT LEGALLY BINDING" on every page,
their emails start with `[TEST]`, they aren't billed, and an organisation can make
50 a month.

## Changing the SDKs

- **Generated code is never edited by hand.** Change the API (its docs live in
  the backend repo, `backend/api/schema/`), then:
  ```bash
  scripts/spec-from-backend.sh ../backend      # a backend checkout's spec (no server), then regenerate
  scripts/update-spec.sh                       # production's spec, then regenerate
  scripts/update-spec.sh http://localhost:8000 # or a local backend's
  scripts/generate.sh                          # regenerate from the committed spec only
  ```
  The committed spec follows the backend's `integration` branch:
  `scripts/spec-from-backend.sh <checkout>` builds it with the backend's own
  generator and throwaway keys, no database or server (set `BACKEND_PYTHON` to a
  Python with the backend's requirements). `--check` only compares.
  The script downloads the pinned generator (checksum checked) into `.cache/`.
  It needs Java 11+.
- **Hand-written files** are listed in each SDK's `.openapi-generator-ignore`, so
  regenerating keeps them:
  - `python/signedly/helpers.py`
  - `node/helpers.ts`
  - `php/lib/Helpers/`
  - `java/src/main/java/com/signedly/helpers/`
  - their tests.
- **Generator settings** are in `config/<language>.yaml` (package names, versions,
  author, links and license).
- **Template overrides** are in `config/templates/<language>/`: every SDK's
  `README.md` (install from the registry, log in with the helper), Node's
  `package.json` (author, description, `files`), Java's `pom.xml` (the Maven
  Central publishing plugin), Java's `api.mustache` (multipart uploads skip
  optional fields left null, give the file's type from its name, and are sent with
  their length, not chunked), and PHP's `api.mustache` and `ObjectSerializer.mustache`
  (JSON bodies are encoded by `ObjectSerializer::jsonEncode`, not
  `GuzzleHttp\Utils::jsonEncode`, which Guzzle 8 removed, so the SDK runs on
  Guzzle 7 and 8). PHP's `api.mustache`, `model_generic.mustache` and
  `Configuration.mustache` also write optional typed parameters as explicitly
  nullable (`?array $data = null`), so PHP 8.4 and later print no deprecation
  lines. They are copies of openapi-generator 7.10.0's own
  templates, so re-copy them when the generator version changes.
- **Dev and build dependencies** are set in the template overrides too, because
  regenerating writes the manifests: `node/package.json` and `node/tsconfig.json`,
  `python/pyproject.toml` and `python/test-requirements.txt` (those need Python
  3.11+), `php/composer.json` and `java/pom.xml`. Change the template, then run
  `scripts/generate.sh`.
- **Runtime dependencies** keep the generator's wide ranges, so customers choose
  their own versions. `java/pom.xml` lists exact versions, as Maven does; customers
  can override them. Its Jackson version is in `pom.mustache`, with
  `jackson-annotations` separate because that artifact has no patch versions. The root `composer.json` `require` follows `php/composer.json`.
- **Kept back on purpose:**
  - openapi-generator stays on 7.10.0. Newer versions rewrite the generated code in
    every SDK and raise the runtime minimums (for example pydantic 2.11, axios 1.18,
    PHP 8.1).
  - TypeScript stays on 6: `tsc` 6 with `node/tsconfig.json` builds the same `dist/`
    as 5.9, and TypeScript 7 writes typings (`globalAxios.AxiosResponse`) that don't
    compile in customers' projects.
  - JUnit stays on 5, which still runs on Java 11; JUnit 6 needs Java 17.
- **Author and license:** `scripts/generate.sh` adds Signedly's contact
  (`support@signedly.com`) and the MIT license to a copy of the spec, so the committed
  spec stays exactly what production serves.
- **PHP on Packagist:** Packagist reads the root `composer.json`, which loads
  `php/lib/`. Its `require` must match `php/composer.json` (CI checks), and
  `.gitattributes` leaves the other languages out of PHP installs.

**CI** (`.github/workflows/`):
- `sdks.yml`, on every PR:
  - regenerating must change nothing (drift);
  - each SDK builds, and its helper tests run, on the oldest and the newest runtime
    (Python 3.8 and 3.14, Node 20 and 26, PHP 7.4 and 8.5, Java 11 and 25); PHP
    runs each of those on Guzzle 7 and on Guzzle 8 (`test/Helpers/JsonBodyTest.php`
    checks JSON request bodies), and no PHP file may give a deprecation line
    when loaded with every error shown;
  - each SDK logs in through its helper against a fake Signedly and must send the
    token and wait out a 429 (`scripts/fake_signedly.py --busy`; Java's `LoginTest`
    and `RetryTest`).
- `spec-integration.yml`, daily, by hand, or on a `backend-integration-updated` repository dispatch: fails when backend `integration` would serve a different spec than the committed one (an /ap1/ change merged there), so refresh the spec with `scripts/spec-from-backend.sh`. It reads the private backend repo with the secret `BACKEND_READ_TOKEN` (read access to signedly/backend contents); without it the job only says so.
- `spec-check.yml`, weekly and by hand: fails when production serves a different spec than the committed one. Between an /ap1/ change reaching integration and the backend release that is expected; after a release it must pass, and the new SDK versions are published.

A newer push to a PR cancels the `sdks.yml` run it replaces. Workflow jobs run on GitHub's runners, or on the self-hosted runner when the repo
variable `CI_RUNNER` names its label (signedly/bigga `deploy/ci-runner/README.md`).

## Publishing

Publishing needs Signedly's registry accounts and is done by a person. Every
registry keeps a published version for good (PyPI and Maven Central never take the
same version again), so publish only from an up-to-date `integration` with CI green.
Each SDK has its own version (`config/<language>.yaml`): release only the ones
that changed. Packagist takes the PHP version from the git tag `vX.Y.Z`; every
published version also gets a per-SDK tag (step 5).

### Accounts (once)

Use the username `signedly` on each, keep logins and recovery codes in the team
password manager, and add a second owner.

- **PyPI** (https://pypi.org): turn on two-factor authentication. For the first
  upload make an API token scoped to the entire account; afterwards replace it with
  one scoped to the `signedly` project.
- **npm** (https://www.npmjs.com): turn on two-factor authentication for
  authorization and writes, and create the free organisation `signedly`.
- **Packagist** (https://packagist.org): sign in with GitHub as an admin of the
  `signedly` org, **Submit** `https://github.com/signedly/signedly-sdks`. If the
  package page says it isn't updated automatically, add a GitHub webhook to
  `https://packagist.org/api/github?username=<packagist username>` (JSON, push
  events, secret = the Packagist API token).
- **Maven Central** (https://central.sonatype.com): sign up with email, add the
  namespace `com.signedly` and verify it with the TXT record it shows (signedly.com's
  DNS is at GoDaddy). Generate a user token and put it in `~/.m2/settings.xml`:
  ```xml
  <settings><servers><server>
    <id>central</id><username>TOKEN_USERNAME</username><password>TOKEN_PASSWORD</password>
  </server></servers></settings>
  ```
  Make a GPG key (`gpg --full-generate-key`, RSA 4096) and send its public half to
  `keyserver.ubuntu.com` and `keys.openpgp.org` (`gpg --keyserver <server> --send-keys <KEYID>`).

### Each release

1. Bump the version of each SDK that changed in its `config/<language>.yaml` (for
   Java, also in the install lines of this README), run `scripts/generate.sh`, and
   merge that PR.
2. From `integration`, for the SDKs you bumped:
   ```bash
   # PyPI
   cd python && python -m pip install --upgrade build twine && python -m build \
     && twine check dist/* && TWINE_USERNAME=__token__ twine upload dist/* && cd ..
   # npm (builds first, then asks for the two-factor code)
   cd node && npm install && npm publish --access public && cd ..
   # Packagist reads the tag
   git tag vX.Y.Z && git push origin vX.Y.Z
   # Maven Central: give GPG the passphrase in the terminal first, or signing
   # times out waiting for a pop-up
   export GPG_TTY=$(tty)
   echo test | gpg --pinentry-mode loopback --clearsign > /dev/null
   cd java && mvn -P sign-artifacts -DskipTests deploy && cd ..
   ```
3. Maven Central: in Deployments on central.sonatype.com, wait for "Validated" and
   click **Publish**.
4. Check each in a clean place: `pip install signedly`, `npm view @signedly/sdk`,
   `composer require signedly/sdk`, and the artifact page
   https://central.sonatype.com/artifact/com.signedly/signedly-sdk.
5. Tag the commit each SDK was published from, one annotated tag per SDK and version:
   `python-vX.Y.Z`, `node-vX.Y.Z`, `java-vX.Y.Z` and `php-vX.Y.Z`, as in
   ```bash
   git tag -a python-vX.Y.Z <commit> -m "Python SDK X.Y.Z (PyPI signedly)"
   git push origin python-vX.Y.Z
   ```
   The repo-wide `vX.Y.Z` tags are only Packagist's (step 2). Each SDK keeps its own
   version, so they can't name a Python, Node or Java release.

## License

MIT, see `LICENSE`.


## Supply chain

Workflow actions are pinned to a commit, with the version in a comment; Dependabot
proposes updates monthly (`.github/dependabot.yml`).
