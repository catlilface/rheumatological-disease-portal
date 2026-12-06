# Community and moderation

Community shares Content’s PostgreSQL database and private process, **not** its editorial permissions or publication tables. Fresh install: use the normal database bootstrap and dbmate migration jobs before starting Content/IAM/BFF. `006_community.sql` creates empty tables; `009_optional_decision_reason.sql` allows decisions without a reason, and `010_community_moderation_actions.sql` adds the append-only deletion audit. Apply IAM `010_publication_restrictions.sql` as well before deploying matching IAM/Content/BFF revisions. No seed, import, Valkey, additional ports, command keys, or volumes are required. Compose's existing Content Kafka settings must be enabled for submissions and private reads.

The BFF sends the `community` payload of `ContentCommand` through the persistent intent journal. The consumer verifies the existing topic/key/header/payload HMAC before decoding the actor. It rechecks current subject/session/action with IAM over mTLS before applying a mutation. Registered patients, editors and admins may submit or flag. Only the current IAM admin may read the queue or decide; editorial permissions do not imply moderation. `ReadCommunity` serves public data or reauthenticates private requests using the browser credential and BFF certificate. Only the initiating subject can poll their operation. Browser credentials never go on Kafka.

New topics require approval: successful submission returns `topic` and `case` resources and does not publish the topic. New replies to published topics publish immediately after successful execution, return only `post`, and create no approval case. Existing pending replies remain reviewable; deployment does not publish them automatically. Complaints remain available for published topics and replies.

Messages receive a separate random public alias per author; subject IDs are never used as aliases. Only the private admin moderation queue returns `author_id`. Each open case is version 1 and allows one decision. Message visibility, reason, deciding subject, decision time and command outcome commit atomically. Hidden parents suppress replies. Redelivery of an already committed command has no further effect. A single transaction-level write lock serializes moderation across partitions; page reads use read-only snapshots and don't acquire the lock. Revisit write concurrency if measured traffic warrants it.

Admins may directly `DELETE /api/v1/community/topics/{topic_id}` or `/api/v1/community/topics/{topic_id}/posts/{post_id}` with `{reason: "..."}` (1–500 characters) and the existing browser/idempotency headers. These operations need no complaint, return `202`, and use community operation polling. Deletion sets `hidden=true`, retains the text and audit, and is successful again for an already hidden message. A reply must belong to the supplied topic. Pending topics/replies can be deleted; a later approval cannot restore them. Deleting a topic suppresses all descendants without deleting their rows.

IAM's publication restriction preserves sessions, reading, screening, cabinet, PDF and complaints. It denies new topics/replies and editorial create/update/submit actions, independently of `blocked_at`. BFF returns HTTP `403` with `code=PUBLICATION_BANNED` for a new banned submission; Content rechecks the restriction when consuming the command and preserves that code in `operation.error.code`. Exact command retries keep their original receipt and outcome, including after unban. Already issued IAM decisions retain their existing maximum five-second validity; banning is not a distributed transaction with a Content write already authorized. Existing publications are not automatically deleted by a ban.

UI work is separate: [frontend handoff](../../docs/frontend-community-moderation.md). The server exposes the status but does not add the warning or admin controls to the browser.

Focused integration test (Go installed locally, Docker available, service-runtime Python environment):

```
packages/service-runtime/.venv/bin/python services/content/tests/run_delivery.py --community
```

This uses temporary credentials, disposable PostgreSQL/Kafka containers and isolated loopback ports. No running stack or production account is required.
