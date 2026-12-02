# Community and moderation

Community shares Content’s PostgreSQL database and private process, **not** its editorial permissions or publication tables. Fresh install: use the normal database bootstrap and dbmate migration jobs before starting Content/IAM/BFF. `006_community.sql` creates empty tables. No seed, import, Valkey, additional ports, command keys, or volumes are required. Compose's existing Content Kafka settings must be enabled for submissions and private reads. Build/deploy the matching Content, IAM and BFF revisions together.

The BFF sends the `community` payload of `ContentCommand` through the persistent intent journal. The consumer verifies the existing topic/key/header/payload HMAC before decoding the actor. It rechecks current subject/session/action with IAM over mTLS before applying a mutation. Registered patients, editors and admins may submit or flag. Only the current IAM admin may read the queue or decide; editorial permissions do not imply moderation. `ReadCommunity` serves public data or reauthenticates private requests using the browser credential and BFF certificate. Only the initiating subject can poll their operation. Browser credentials never go on Kafka.

Submission is not publication. Messages receive a separate random public alias per author; subject IDs are never used as aliases. Each open case is version 1 and allows one decision. Message visibility, reason, deciding subject, decision time and command outcome commit atomically. Hidden parents suppress replies. Redelivery of an already committed command has no further effect. A single transaction-level write lock serializes moderation across partitions; page reads use read-only snapshots and don't acquire the lock. Revisit write concurrency if measured traffic warrants it.

Focused integration test (Go installed locally, Docker available, service-runtime Python environment):

```
packages/service-runtime/.venv/bin/python services/content/tests/run_delivery.py --community
```

This uses temporary credentials, disposable PostgreSQL/Kafka containers and isolated loopback ports. No running stack or production account is required.
