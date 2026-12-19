/** MOCK FIXTURE. The "Dating app" definition set, version 3. */
import type { DefinitionSet } from "../api/types";

export const mockDefinitionYaml = `# dating app, v3
version: 1
drivers:
  users: {kind: count, value: 1000}
  messages_per_user: {kind: rate, value: 1, per: users, every: second}
  images_per_user: {kind: rate, value: 1, per: users, every: second}
  peak_factor: {kind: count, value: 2}
actions:
  send_message:
    rate: "drivers.messages_per_user * drivers.users"
    latency_ms: 120
    ops: {api_request: 1, db_write: 2, bytes_in: 2KiB, bytes_stored: 2KiB, push_notification: 1}
  upload_image:
    rate: "drivers.images_per_user * drivers.users * 0.5"
    ops: {api_request: 1, object_put: 1, bytes_in: 500KiB, db_write: 1, cpu_ms: 40}
  view_image:
    rate: "drivers.images_per_user * drivers.users * 0.5"
    ops: {object_get: 1, bytes_out: 500KiB}
relations:
  - {op: api_request, to: aws_lb.public, then: {to: "aws_instance.api[*]", split: even}}
  - {op: db_write, to: aws_db_instance.main, replicate_to: "#standby"}
  - {op: object_put, to: aws_s3_bucket.media}
  - {op: object_get, to: aws_cloudfront_distribution.media, miss_ratio: 0.05, miss_to: aws_s3_bucket.media}
  - {op: push_notification, via: aws_nat_gateway.main, bytes_each: 4KiB}
  - {op: bytes_stored, to: aws_db_instance.main}
  # sessions cache is planned; not in the stack yet
  - {op: cache_read, to: aws_elasticache_cluster.sessions}
`;

export const mockDefinitionSet: DefinitionSet = {
  id: "ds_dating",
  name: "Dating app",
  description:
    "What your business does, what each action costs the infrastructure, and which resource handles it. The form and the script edit the same file.",
  versions: [
    { id: "dsv_3", version: 3, created_at: "2026-12-19T09:00:00Z", created_by: "CJ" },
    { id: "dsv_2", version: 2, created_at: "2026-12-14T09:00:00Z", created_by: "Asha R" },
    { id: "dsv_1", version: 1, created_at: "2026-12-09T09:00:00Z", created_by: "CJ" },
  ],
  source_yaml: mockDefinitionYaml,
};
