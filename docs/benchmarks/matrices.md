# Every combination of the test matrices

The 406 named combinations behind the [benchmarks](index.md), each with its result before the accuracy work of 1.0.2
and on 27 December 2026. "Right" means that every check of the combination holds; one that is off in a single check is
**off**. The 19 combinations of matrix 5 that need a database were last played on 26 December. What the checks allow is
under [the rules](index.md#the-rules).

In version 1.0.2, "pods under a spike, room enough" is off by 25.9% where 25% is allowed. It is fixed for the next
version.

## 1. Loads over time

Twelve ways in which a load changes, each with its busiest moment at none, 50, 80, 90, 100 and 300% of what the
system carries. The system is always the same: two machines with one CPU that refuse the 101st request at once.

| Combination | Expected value from | Before | Now | What was off before |
| --- | --- | --- | --- | --- |
| steady, no load | by hand | right | right |  |
| steady, 50% | simulator, by hand | right | right |  |
| steady, 80% | simulator, by hand | right | right |  |
| steady, 90% | simulator, by hand | **off** | right | ten-minute measurements inside the range: 0% of 48, expected 80% or more |
| steady, 100% | simulator, by hand | **off** | right | ten-minute measurements inside the range: 0% of 48, expected 80% or more |
| steady, 300% | simulator, by hand | right | right |  |
| day, no load | by hand | right | right |  |
| day, 50% | simulator, by hand | right | right |  |
| day, 80% | simulator, by hand | right | right |  |
| day, 90% | simulator, by hand | right | right |  |
| day, 100% | simulator, by hand | right | right |  |
| day, 300% | simulator, by hand | right | right |  |
| week, no load | by hand | right | right |  |
| week, 50% | simulator, by hand | right | right |  |
| week, 80% | simulator, by hand | right | right |  |
| week, 90% | simulator, by hand | **off** | right | ten-minute measurements inside the range: 65% of 80, expected 80% or more |
| week, 100% | simulator, by hand | **off** | right | ten-minute measurements inside the range: 64% of 160, expected 80% or more |
| week, 300% | simulator, by hand | right | right |  |
| launch, no load | by hand | right | right |  |
| launch, 50% | simulator, by hand | right | right |  |
| launch, 80% | simulator, by hand | right | right |  |
| launch, 90% | simulator, by hand | right | right |  |
| launch, 100% | simulator, by hand | right | right |  |
| launch, 300% | simulator, by hand | right | right |  |
| spike, no load | by hand | right | right |  |
| spike, 50% | simulator, by hand | right | right |  |
| spike, 80% | simulator, by hand | right | right |  |
| spike, 90% | simulator, by hand | right | right |  |
| spike, 100% | simulator, by hand | right | right |  |
| spike, 300% | simulator, by hand | right | right |  |
| ramp, no load | by hand | right | right |  |
| ramp, 50% | simulator, by hand | right | right |  |
| ramp, 80% | simulator, by hand | right | right |  |
| ramp, 90% | simulator, by hand | right | right |  |
| ramp, 100% | simulator, by hand | right | right |  |
| ramp, 300% | simulator, by hand | right | right |  |
| points, no load | by hand | right | right |  |
| points, 50% | simulator, by hand | right | right |  |
| points, 80% | simulator, by hand | right | right |  |
| points, 90% | simulator, by hand | right | right |  |
| points, 100% | simulator, by hand | right | right |  |
| points, 300% | simulator, by hand | right | right |  |
| imported traffic, no load | by hand | **off** | right | ScenarioError: the profile gives requests per second, but the definitions have no requests to share them among |
| imported traffic, 50% | simulator, by hand | right | right |  |
| imported traffic, 80% | simulator, by hand | right | right |  |
| imported traffic, 90% | simulator, by hand | right | right |  |
| imported traffic, 100% | simulator, by hand | right | right |  |
| imported traffic, 300% | simulator, by hand | right | right |  |
| job at night, no load | by hand | right | right |  |
| job at night, 50% | simulator, by hand | right | right |  |
| job at night, 80% | simulator, by hand | right | right |  |
| job at night, 90% | simulator, by hand | right | right |  |
| job at night, 100% | simulator, by hand | right | right |  |
| job at night, 300% | simulator, by hand | right | right |  |
| spike on a day, no load | by hand | right | right |  |
| spike on a day, 50% | simulator, by hand | right | right |  |
| spike on a day, 80% | simulator, by hand | right | right |  |
| spike on a day, 90% | simulator, by hand | right | right |  |
| spike on a day, 100% | simulator, by hand | right | right |  |
| spike on a day, 300% | simulator, by hand | right | right |  |
| emptied cache, no load | by hand | right | right |  |
| emptied cache, 50% | simulator, by hand | **off** | right | share that fails: 0, expected 0.04382 ± 0.02 |
| emptied cache, 80% | simulator, by hand | **off** | right | share that fails: 0.01854, expected 0.1172 ± 0.02 |
| emptied cache, 90% | simulator, by hand | **off** | right | share that fails: 0.03727, expected 0.1392 ± 0.02 |
| emptied cache, 100% | simulator, by hand | **off** | right | share that fails: 0.07834, expected 0.1776 ± 0.02 |
| emptied cache, 300% | simulator, by hand | **off** | right | share that fails: 0.717, expected 0.5308 ± 0.02654; worst average: 745.2 (-62.8%), expected 2001 ± 15%; back to normal, s: 2400, expected 2912 ± 348.5 |
| half the group gone, no load | by hand | right | right |  |
| half the group gone, 50% | simulator, by hand | right | right |  |
| half the group gone, 80% | simulator, by hand | **off** | right | worst average: 48.94 (-49.2%), expected 96.37 ± 15% |
| half the group gone, 90% | simulator, by hand | **off** | right | worst average: 55.06 (-47.8%), expected 105.5 ± 15% |
| half the group gone, 100% | simulator, by hand | **off** | right | worst average: 61.2 (-50.8%), expected 124.5 ± 15% |
| half the group gone, 300% | simulator, by hand | **off** | right | worst average: 183.5 (-47.4%), expected 349.1 ± 15% |

## 2. Shapes of systems

Each shape at a load that tests it. Where a shape has many settings, the case takes the first random system that fits its
name.

| Combination | Expected value from | Before | Now | What was off before |
| --- | --- | --- | --- | --- |
| one server, half full | simulator, by hand | right | right |  |
| one server, 80% full | simulator, by hand | right | right |  |
| one server, 90% full | simulator, by hand | right | right |  |
| one server with four CPUs, 85% full | simulator, by hand | right | right |  |
| one event loop, 80% full | by hand (Pollaczek-Khinchine) | right | right |  |
| one event loop with steady work, 60% full | by hand | right | right |  |
| one event loop with steady work, 85% full | by hand | right | right |  |
| servers with rare heavy requests, 70% full | simulator | right | right |  |
| event loops with rare heavy requests, 60% full | simulator | **off** | right | quick: average: +19.9%, expected within 16%; quick: 95th percentile: +48.3%, expected within 16% |
| scaled group, room enough | simulator | right | right |  |
| scaled group, maximum too low | simulator | right | right |  |
| scaled group, late metric | simulator | right | right |  |
| scaled group, slow start | simulator | right | right |  |
| scaled group, quick metric | simulator | **off** | right | most instances: 3, expected 0 ± 1 |
| queue, single messages, 60% | simulator | right | right |  |
| queue, single messages, 85% | simulator | right | right |  |
| queue, batches of 5, 70% | simulator | right | right |  |
| queue, batches of 10, 50% | simulator | right | right |  |
| queue, batches of 10, 85% | simulator | **off** | right | go: 95th percentile: -29.4%, expected within 20% |
| queue, 2% poison messages, 70% | simulator | right | right |  |
| queue, 1% of messages slow, 70% | simulator | right | right |  |
| queue, batches, poison and slow messages, 80% | simulator | right | right |  |
| queue, workers follow its length | simulator | **off** | right | worst average: -61.2%, expected within 60% |
| queue, too few workers allowed | simulator | right | right |  |
| cache before a database, warm, 60% | simulator | right | right |  |
| cache before a database, warm, 85% | simulator | right | right |  |
| cache emptied, database with room | simulator | right | right |  |
| cache emptied, few keys | simulator | right | right |  |
| cache emptied, many keys | simulator | **off** | right | requests fail or not: not as played, expected as played; worst average: -22.1%, expected within 18%; back to normal, s: -165, expected 0 ± 90 |
| cache emptied, small connection pool | simulator | right | right |  |
| functions, 40% of the limit | simulator | right | right |  |
| functions, 80% of the limit | simulator | right | right |  |
| functions, small limit, 90% | simulator | right | right |  |
| functions, long cold starts, 60% | simulator | right | right |  |
| ECS tasks of half a CPU, 60% | simulator, by hand | right | right |  |
| ECS tasks of a quarter CPU, long requests, 70% | simulator, by hand | right | right |  |
| ECS tasks of two CPUs, 85% | simulator, by hand | right | right |  |
| pods of a quarter CPU, short requests, 70% | simulator | **off** | right | go: 95th percentile: +30.1%, expected within 19% |
| pods of a quarter CPU, long requests, 70% | simulator | right | right |  |
| pods of half a CPU, long requests, 50% | simulator | right | right |  |
| pods of two CPUs, 90% | simulator | right | right |  |
| pods on EKS, autoscaler and nodes, a day | by hand | right | right |  |
| pods on GKE, autoscaler and nodes, a day | by hand | right | right |  |
| pods on AKS, autoscaler and nodes, a day | by hand | right | right |  |
| pods on machines of one's own, autoscaler and nodes, a day | by hand | right | right |  |
| pods under a spike, room enough | simulator | **off** | right | worst average: +29.5%, expected within 28% |
| pods under a spike, maximum too low | simulator | right | right |  |
| connection pool, database full first, 80% | simulator | right | right |  |
| connection pool, servers full first, 80% | simulator | right | right |  |
| connection pool, pool full first, 80% | simulator | right | right |  |
| connection pool, one machine, 60% | simulator | right | right |  |
| chain of three services, 80% | simulator, by hand | right | right |  |
| chain of four services on three clouds, 70% | simulator, by hand | right | right |  |
| chain of five services, 90% | simulator, by hand | right | right |  |
| two or three calls side by side, 70% | simulator | right | right |  |
| eight calls side by side, 80% | simulator | right | right |  |
| one job for each upload, 70% | simulator, by hand | right | right |  |
| ten jobs for each upload, 70% | simulator, by hand | **off** | right | average: 0.06742 (-72.4%), expected 0.2438 ± 15%; 95th percentile: 0.1865 (-72.6%), expected 0.6804 ± 15% |
| a hundred jobs for each upload, 50% | simulator, by hand | **off** | right | average: 0.05426 (-95.5%), expected 1.201 ± 15%; 95th percentile: 0.1573 (-94.7%), expected 2.996 ± 15% |
| a circle of 1 in the flow | refused | right | right |  |
| a circle of 3 in the flow | refused | right | right |  |
| one read copy, 70% | simulator | right | right |  |
| two read copies, many writes, 80% | simulator | right | right |  |
| four read copies, 85% | simulator | right | right |  |
| rate limit, no retries, 80% | simulator | right | right |  |
| rate limit, four retries, 80% | simulator | right | right |  |
| three clouds in one request, 80% | simulator, by hand | right | right |  |
| a test copy beside the live system | by hand | right | right |  |

## 3. Formats and clouds

The same small systems written in every format that each cloud has, against one bill and one limit worked out by hand.

| Combination | What must come out | From | Before | Now |
| --- | --- | --- | --- | --- |
| a system (aws-terraform) | cost at rest and with 200 requests/s by hand from the price list; full at 2.0x from the cores; mean time from the queue with two channels | price list, Erlang | right | right |
| a system (aws-ansible) | cost at rest and with 200 requests/s by hand from the price list; full at 2.0x from the cores; mean time from the queue with two channels | price list, Erlang | right | right |
| a system (aws-cloudformation) | cost at rest and with 200 requests/s by hand from the price list; full at 2.0x from the cores; mean time from the queue with two channels | price list, Erlang | right | right |
| a system (aws-cloudformation-json) | cost at rest and with 200 requests/s by hand from the price list; full at 2.0x from the cores; mean time from the queue with two channels | price list, Erlang | right | right |
| a system (aws-sam) | cost at rest and with 200 requests/s by hand from the price list; full at 2.0x from the cores; mean time from the queue with two channels | price list, Erlang | right | right |
| a system (aws-cdk) | cost at rest and with 200 requests/s by hand from the price list; full at 2.0x from the cores; mean time from the queue with two channels | price list, Erlang | right | right |
| a system (azure-terraform) | cost at rest and with 200 requests/s by hand from the price list; full at 2.0x from the cores; mean time from the queue with two channels | price list, Erlang | right | right |
| a system (azure-ansible) | cost at rest and with 200 requests/s by hand from the price list; full at 2.0x from the cores; mean time from the queue with two channels | price list, Erlang | **off** | right |
| a system (azure-arm) | cost at rest and with 200 requests/s by hand from the price list; full at 2.0x from the cores; mean time from the queue with two channels | price list, Erlang | right | right |
| a system (azure-bicep) | cost at rest and with 200 requests/s by hand from the price list; full at 2.0x from the cores; mean time from the queue with two channels | price list, Erlang | right | right |
| a system (gcp-terraform) | cost at rest and with 200 requests/s by hand from the price list; full at 2.0x from the cores; mean time from the queue with two channels | price list, Erlang | **off** | right |
| a system (gcp-ansible) | cost at rest and with 200 requests/s by hand from the price list; full at 2.0x from the cores; mean time from the queue with two channels | price list, Erlang | **off** | right |
| a real system holds the same in each format (shop-in-four-formats) | same limits and mean times in every format | rule: one system | right | right |
| a real system holds the same in each format (site-in-three-formats) | same limits and mean times in every format | rule: one system | right | right |
| separate servers answer like a group | same slowest 5% for four servers written one by one or with count | hand: 22 ms x ln 20 = 66 ms at least | **off** | right |
| a service on a cluster (eks-manifests) | nodes, disks and control plane by hand; two pods of one core are full at 200/s | price list, hand | right | right |
| a service on a cluster (eks-kustomize) | nodes, disks and control plane by hand; two pods of one core are full at 200/s | price list, hand | right | right |
| a service on a cluster (eks-helm) | nodes, disks and control plane by hand; two pods of one core are full at 200/s | price list, hand | right | right |
| a service on a cluster (aks-manifests) | nodes, disks and control plane by hand; two pods of one core are full at 200/s | price list, hand | right | right |
| a service on a cluster (aks-kustomize) | nodes, disks and control plane by hand; two pods of one core are full at 200/s | price list, hand | right | right |
| a service on a cluster (aks-helm) | nodes, disks and control plane by hand; two pods of one core are full at 200/s | price list, hand | right | right |
| a service on a cluster (gke-manifests) | nodes, disks and control plane by hand; two pods of one core are full at 200/s | price list, hand | right | right |
| a service on a cluster (gke-kustomize) | nodes, disks and control plane by hand; two pods of one core are full at 200/s | price list, hand | right | right |
| a service on a cluster (gke-helm) | nodes, disks and control plane by hand; two pods of one core are full at 200/s | price list, hand | right | right |
| a service on a cluster (self-managed-manifests) | nodes, disks and control plane by hand; two pods of one core are full at 200/s | price list, hand | right | right |
| a service on a cluster (self-managed-kustomize) | nodes, disks and control plane by hand; two pods of one core are full at 200/s | price list, hand | right | right |
| a service on a cluster (self-managed-helm) | nodes, disks and control plane by hand; two pods of one core are full at 200/s | price list, hand | right | right |
| a service on a cluster (eks-cloudformation-manifests) | nodes, disks and control plane by hand; two pods of one core are full at 200/s | price list, hand | right | right |
| a service on a cluster (eks-cdk-manifests) | nodes, disks and control plane by hand; two pods of one core are full at 200/s | price list, hand | right | right |
| a service on a cluster (eks-ansible-manifests) | nodes, disks and control plane by hand; two pods of one core are full at 200/s | price list, hand | **off** | right |
| a service on a cluster (aks-bicep-manifests) | nodes, disks and control plane by hand; two pods of one core are full at 200/s | price list, hand | right | right |
| a service on a cluster (aks-arm-manifests) | nodes, disks and control plane by hand; two pods of one core are full at 200/s | price list, hand | right | right |
| a service on a cluster (gke-ansible-manifests) | nodes, disks and control plane by hand; two pods of one core are full at 200/s | price list, hand | right | right |
| platforms (cloudflare) | bill by hand from the published pages | price pages | right | right |
| platforms (vercel) | bill by hand from the published pages | price pages | right | right |
| platforms (cloudflare+vercel) | bill by hand from the published pages | price pages | right | right |
| deployments together cost the sum (two-of-one-format) | total is the sum of the hand totals of the parts | hand | right | right |
| deployments together cost the sum (two-formats-one-cloud) | total is the sum of the hand totals of the parts | hand | right | right |
| deployments together cost the sum (two-clouds-two-formats) | total is the sum of the hand totals of the parts | hand | right | right |
| deployments together cost the sum (four) | total is the sum of the hand totals of the parts | hand | right | right |
| deployments together cost the sum (eight) | total is the sum of the hand totals of the parts | hand | right | right |
| each cloud answers as if alone (aws+azure) | sum of the hand totals; each mean time as alone | hand, Erlang | right | right |
| each cloud answers as if alone (aws+gcp) | sum of the hand totals; each mean time as alone | hand, Erlang | **off** | right |
| each cloud answers as if alone (azure+gcp) | sum of the hand totals; each mean time as alone | hand, Erlang | **off** | right |
| each cloud answers as if alone (aws+azure+gcp) | sum of the hand totals; each mean time as alone | hand, Erlang | **off** | right |
| a base and stages on other clouds (base-aws+azure) | sum of the hand totals | hand | right | right |
| a base and stages on other clouds (base-aws+gcp) | sum of the hand totals | hand | **off** | right |
| a base and stages on other clouds (base-aws+azure+gcp) | sum of the hand totals | hand | **off** | right |
| what two declare counts once (aws-terraform-cloudformation) | one bucket, database and queue; servers with names once | hand | right | right |
| what two declare counts once (aws-terraform-ansible) | one bucket, database and queue; servers with names once | hand | right | right |
| what two declare counts once (aws-cdk-cloudformation) | one bucket, database and queue; servers with names once | hand | right | right |
| what two declare counts once (azure-arm-bicep) | one bucket, database and queue; servers with names once | hand | right | right |
| what two declare counts once (azure-terraform-ansible) | one bucket, database and queue; servers with names once | hand | right | right |
| a test copy (same-format) | live total and limits as without it; the copy has its own | rule, hand | right | right |
| a test copy (other-format) | live total and limits as without it; the copy has its own | rule, hand | right | right |
| a test copy (azure) | live total and limits as without it; the copy has its own | rule, hand | right | right |
| a region may be written as its name (azure-terraform--) | the hand total of the region | price list | **off** | right |
| a region may be written as its name (azure-ansible--) | the hand total of the region | price list | **off** | right |
| a region may be written as its name (azure-arm-eastus-) | the hand total of the region | price list | right | right |
| a region may be written as its name (azure-bicep-eastus-) | the hand total of the region | price list | right | right |
| a region may be written as its name (gcp-terraform--) | the hand total of the region | price list | right | right |
| a region may be written as its name (gcp-ansible--) | the hand total of the region | price list | right | right |
| tags set for all resources are tags (aws-default_tags) | the servers are found; full at 2.0x | hand | **off** | right |
| tags set for all resources are tags (gcp-default_labels) | the servers are found; full at 2.0x | hand | **off** | right |
| a group with tag blocks is found by its tags | the group is found; full at 2.0x | hand | **off** | right |
| one folder is the same as its parts | same totals and limits | rule: one system | right | right |

## 4. When things go wrong

Retries, time limits, servers and zones that are lost, credits that run out, pools that are too small, and code or
definitions with something missing or wrong.

| Combination | What must come out | From | Before | Now |
| --- | --- | --- | --- | --- |
| retries add attempts and save nothing (1.2-0) | failed = 1 - full/rate; attempts = (1 - p^(r+1))/(1 - p) | hand | right | right |
| retries add attempts and save nothing (1.2-1) | failed = 1 - full/rate; attempts = (1 - p^(r+1))/(1 - p) | hand | right | right |
| retries add attempts and save nothing (1.2-2) | failed = 1 - full/rate; attempts = (1 - p^(r+1))/(1 - p) | hand | right | right |
| retries add attempts and save nothing (1.2-5) | failed = 1 - full/rate; attempts = (1 - p^(r+1))/(1 - p) | hand | right | right |
| retries add attempts and save nothing (1.5-0) | failed = 1 - full/rate; attempts = (1 - p^(r+1))/(1 - p) | hand | right | right |
| retries add attempts and save nothing (1.5-1) | failed = 1 - full/rate; attempts = (1 - p^(r+1))/(1 - p) | hand | right | right |
| retries add attempts and save nothing (1.5-2) | failed = 1 - full/rate; attempts = (1 - p^(r+1))/(1 - p) | hand | right | right |
| retries add attempts and save nothing (1.5-5) | failed = 1 - full/rate; attempts = (1 - p^(r+1))/(1 - p) | hand | right | right |
| retries add attempts and save nothing (3.0-0) | failed = 1 - full/rate; attempts = (1 - p^(r+1))/(1 - p) | hand | right | right |
| retries add attempts and save nothing (3.0-1) | failed = 1 - full/rate; attempts = (1 - p^(r+1))/(1 - p) | hand | right | right |
| retries add attempts and save nothing (3.0-2) | failed = 1 - full/rate; attempts = (1 - p^(r+1))/(1 - p) | hand | right | right |
| retries add attempts and save nothing (3.0-5) | failed = 1 - full/rate; attempts = (1 - p^(r+1))/(1 - p) | hand | right | right |
| a long timeout costs nothing | nothing fails | rule | right | right |
| a slow outside service with a timeout | 5 of 20 minutes fail: 25% | hand | right | right |
| half the servers gone and enough left | nothing fails; mean of a queue at 80% | Erlang | right | right |
| half the servers gone and too few left | 12,000 to 24,000 requests fail | hand: queue that grows 40/s | right | right |
| the message says how much is needed of what is left | message says 120% | hand | **off** | right |
| nothing is answered while a part is gone (aws_instance) | 5 of 20 minutes fail: 25% | hand | right | right |
| nothing is answered while a part is gone (aws_db_instance) | 5 of 20 minutes fail: 25% | hand | **off** | right |
| nothing is answered while a part is gone (aws_s3_bucket) | 5 of 20 minutes fail: 25% | hand | right | right |
| nothing is answered while a part is gone (aws_sqs_queue) | 5 of 20 minutes fail: 25% | hand | **off** | right |
| a service ten times slower | +45 ms while it lasts | hand | right | right |
| an event that changes nothing (on-nothing) | nothing fails; the missing target is named | message | right | right |
| an event that changes nothing (after-the-end) | nothing fails; the missing target is named | message | right | right |
| cpu above the baseline is charged (10%) | (use - 20%) x 4 vCPU x 730 h x $0.05 | AWS price list, EC2 guide | right | right |
| cpu above the baseline is charged (at-baseline) | (use - 20%) x 4 vCPU x 730 h x $0.05 | AWS price list, EC2 guide | right | right |
| cpu above the baseline is charged (50%) | (use - 20%) x 4 vCPU x 730 h x $0.05 | AWS price list, EC2 guide | **off** | right |
| cpu above the baseline is charged (75%) | (use - 20%) x 4 vCPU x 730 h x $0.05 | AWS price list, EC2 guide | **off** | right |
| cpu above the baseline is charged (200%) | (use - 20%) x 4 vCPU x 730 h x $0.05 | AWS price list, EC2 guide | **off** | right |
| a quiet night pays for a busy evening | $0: the day's average is the baseline | EC2 guide | right | right |
| the month and the day charge the same credits | evaluate and load give one monthly cost | rule | **off** | right |
| a group of burstable machines pays too | $43.80 | hand | **off** | right |
| standard credits run out | 20% lasts: 60% fail, full at 0.4x | EC2 guide | right | right |
| saved credits last as long as they should | 576 credits at 72 an hour: 8 h | EC2 guide | right | right |
| a small disk uses up its burst | 5.4 million / 400 = 13,500 s | EBS guide | right | right |
| a pool is the first limit (1-20) | full at 2 x size / wait | hand | right | right |
| a pool is the first limit (2-50) | full at 2 x size / wait | hand | right | right |
| a pool is the first limit (5-100) | full at 2 x size / wait | hand | right | right |
| a pool is the first limit (10-400) | full at 2 x size / wait | hand | right | right |
| a pool of one waits as the textbook says | 47.4 ms | Pollaczek-Khinchine | right | right |
| a full pool fails what is too much | a third fails | hand | right | right |
| a spike and a group (room) | 8 servers at a target of 50%; never above the maximum | hand | **off** | right |
| a spike and a group (too-few) | 8 servers at a target of 50%; never above the maximum | hand | **off** | right |
| a spike and a group (no-scaling) | 8 servers at a target of 50%; never above the maximum | hand | **off** | right |
| a broken definition says what is wrong (empty) | the message a person needs, no crash, no hang | message | right | right |
| a broken definition says what is wrong (a-list) | the message a person needs, no crash, no hang | message | right | right |
| a broken definition says what is wrong (tab) | the message a person needs, no crash, no hang | message | right | right |
| a broken definition says what is wrong (unclosed) | the message a person needs, no crash, no hang | message | right | right |
| a broken definition says what is wrong (no-version) | the message a person needs, no crash, no hang | message | right | right |
| a broken definition says what is wrong (version-2) | the message a person needs, no crash, no hang | message | right | right |
| a broken definition says what is wrong (unknown-key) | the message a person needs, no crash, no hang | message | right | right |
| a broken definition says what is wrong (unknown-driver) | the message a person needs, no crash, no hang | message | right | right |
| a broken definition says what is wrong (half-an-expression) | the message a person needs, no crash, no hang | message | right | right |
| a broken definition says what is wrong (division-by-zero) | the message a person needs, no crash, no hang | message | right | right |
| a broken definition says what is wrong (not-a-number) | the message a person needs, no crash, no hang | message | right | right |
| a broken definition says what is wrong (infinite) | the message a person needs, no crash, no hang | message | right | right |
| a broken definition says what is wrong (negative) | the message a person needs, no crash, no hang | message | right | right |
| a broken definition says what is wrong (a-word) | the message a person needs, no crash, no hang | message | right | right |
| a broken definition says what is wrong (a-switch) | the message a person needs, no crash, no hang | message | **off** | right |
| a broken definition says what is wrong (impossible-rate) | the message a person needs, no crash, no hang | message | **off** | right |
| a broken definition says what is wrong (circle) | the message a person needs, no crash, no hang | message | right | right |
| a broken definition says what is wrong (wrong-unit) | the message a person needs, no crash, no hang | message | right | right |
| a broken definition says what is wrong (negative-time) | the message a person needs, no crash, no hang | message | right | right |
| a broken definition says what is wrong (min-over-max) | the message a person needs, no crash, no hang | message | right | right |
| a broken definition says what is wrong (alias-bomb) | the message a person needs, no crash, no hang | message | right | right |
| a broken definition says what is wrong (too-deep) | the message a person needs, no crash, no hang | message | right | right |
| an action given twice is said | a warning with the key and its line | message | **off** | right |
| no load costs what is there | the total at rest | hand | right | right |
| a request a year costs next to nothing | under $0.000001 more | hand | right | right |
| a trillion requests a second | full at 4e-10x, all fail, no NaN | hand | right | right |
| without prices nothing is free | every charge has no price, none is $0 | rule | right | right |
| a size nobody knows has no price and no limit | no price and no CPU limit, with the reason | message | right | right |
| a size from a variable without a value | the total without the servers | hand, message | right | right |
| a provider without a region | no price; the reason names the region | message | right | right |
| half of the code cannot be read | the rest is priced; file and line named | hand, message | right | right |
| a folder without code | says that there is no code | message | right | right |
| a count nobody knows | one placeholder counted, count can be filled in | guide | right | right |
| a request that starts at nothing | no traffic billed; the target is named | rule, message | **off** | right |
| eight times the actions take eight times as long | under 14 times the time | rule | **off** | right |

## 5. Versions and comparisons

Pairs of versions, branches, copies and merges: the differences have to add up exactly, forwards and backwards.

| Combination | What must come out | From | Before | Now |
| --- | --- | --- | --- | --- |
| a pair (nothing) | totals and limits of a plain evaluation; steps add up exactly; backwards is the reverse | rule; cost by hand where simple | right | right |
| a pair (a-larger-server) | totals and limits of a plain evaluation; steps add up exactly; backwards is the reverse | rule; cost by hand where simple | right | right |
| a pair (a-smaller-server) | totals and limits of a plain evaluation; steps add up exactly; backwards is the reverse | rule; cost by hand where simple | right | right |
| a pair (a-server-nobody-knows) | totals and limits of a plain evaluation; steps add up exactly; backwards is the reverse | rule; cost by hand where simple | right | right |
| a pair (two-servers-more) | totals and limits of a plain evaluation; steps add up exactly; backwards is the reverse | rule; cost by hand where simple | right | right |
| a pair (one-server-less) | totals and limits of a plain evaluation; steps add up exactly; backwards is the reverse | rule; cost by hand where simple | right | right |
| a pair (a-larger-disk) | totals and limits of a plain evaluation; steps add up exactly; backwards is the reverse | rule; cost by hand where simple | right | right |
| a pair (another-kind-of-disk) | totals and limits of a plain evaluation; steps add up exactly; backwards is the reverse | rule; cost by hand where simple | right | right |
| a pair (a-larger-database) | totals and limits of a plain evaluation; steps add up exactly; backwards is the reverse | rule; cost by hand where simple | right | right |
| a pair (a-second-zone) | totals and limits of a plain evaluation; steps add up exactly; backwards is the reverse | rule; cost by hand where simple | right | right |
| a pair (a-bucket-more) | totals and limits of a plain evaluation; steps add up exactly; backwards is the reverse | rule; cost by hand where simple | right | right |
| a pair (a-queue-less) | totals and limits of a plain evaluation; steps add up exactly; backwards is the reverse | rule; cost by hand where simple | right | right |
| a pair (a-renamed-server) | totals and limits of a plain evaluation; steps add up exactly; backwards is the reverse | rule; cost by hand where simple | **off** | right |
| a pair (another-tag) | totals and limits of a plain evaluation; steps add up exactly; backwards is the reverse | rule; cost by hand where simple | right | right |
| a pair (into-a-module) | totals and limits of a plain evaluation; steps add up exactly; backwards is the reverse | rule; cost by hand where simple | right | right |
| a pair (more-users) | totals and limits of a plain evaluation; steps add up exactly; backwards is the reverse | rule; cost by hand where simple | right | right |
| a pair (too-many-users) | totals and limits of a plain evaluation; steps add up exactly; backwards is the reverse | rule; cost by hand where simple | right | right |
| a pair (slower-code) | totals and limits of a plain evaluation; steps add up exactly; backwards is the reverse | rule; cost by hand where simple | right | right |
| a pair (the-first-load) | totals and limits of a plain evaluation; steps add up exactly; backwards is the reverse | rule; cost by hand where simple | right | right |
| a pair (the-load-gone) | totals and limits of a plain evaluation; steps add up exactly; backwards is the reverse | rule; cost by hand where simple | right | right |
| a pair (terraform-to-cloudformation) | totals and limits of a plain evaluation; steps add up exactly; backwards is the reverse | rule; cost by hand where simple | **off** | right |
| a pair (ansible-to-cdk) | totals and limits of a plain evaluation; steps add up exactly; backwards is the reverse | rule; cost by hand where simple | right | right |
| a pair (arm-to-bicep) | totals and limits of a plain evaluation; steps add up exactly; backwards is the reverse | rule; cost by hand where simple | right | right |
| a pair (terraform-to-ansible-on-google-cloud) | totals and limits of a plain evaluation; steps add up exactly; backwards is the reverse | rule; cost by hand where simple | right | right |
| a pair (servers-to-a-cluster) | totals and limits of a plain evaluation; steps add up exactly; backwards is the reverse | rule; cost by hand where simple | right | right |
| a pair (a-deployment-more-on-azure) | totals and limits of a plain evaluation; steps add up exactly; backwards is the reverse | rule; cost by hand where simple | right | right |
| a pair (a-deployment-less-on-google-cloud) | totals and limits of a plain evaluation; steps add up exactly; backwards is the reverse | rule; cost by hand where simple | right | right |
| a pair (a-deployment-with-another-name) | totals and limits of a plain evaluation; steps add up exactly; backwards is the reverse | rule; cost by hand where simple | right | right |
| a pair (a-deployment-becomes-a-copy) | totals and limits of a plain evaluation; steps add up exactly; backwards is the reverse | rule; cost by hand where simple | right | right |
| a pair (other-prices) | totals and limits of a plain evaluation; steps add up exactly; backwards is the reverse | rule; cost by hand where simple | right | right |
| a pair (a-discount) | totals and limits of a plain evaluation; steps add up exactly; backwards is the reverse | rule; cost by hand where simple | right | right |
| a pair (everything-at-once) | totals and limits of a plain evaluation; steps add up exactly; backwards is the reverse | rule; cost by hand where simple | right | right |
| a merge is what both sides made | total, limits and times of the same content put together | rule | right | right |
| a merge of a removed deployment | as above | rule | right | right |
| two steps are one | 1 to 3 = 1 to 2 + 2 to 3, to the last digit | rule | right | right |
| each push has the total of its own code and load | each of 10 pushes = evaluate of the same files | rule | right | right |
| a branch and back | two servers more, by hand | hand | right | right |
| a merge on the command line | evaluate of the merged files | rule | right | right |
| going back (undo) | the first total, with its load | rule | right | right |
| going back (restore) | the first total, with its load | rule | right | right |
| a deployment leaves and comes back | less by the hand total; then as before | hand | right | right |
| another framework on a branch | the same total | rule | right | right |
| server: a worker that keeps up (2) | total and users held of its own code and load, by hand | hand | right | right |
| server: a worker that keeps up (5) | total and users held of its own code and load, by hand | hand | right | right |
| server: a worker that keeps up (10) | total and users held of its own code and load, by hand | hand | right | right |
| server: a worker that comes late (2) | total and users held of its own code and load, by hand | hand | **off** | right |
| server: a worker that comes late (5) | total and users held of its own code and load, by hand | hand | **off** | right |
| server: a worker that comes late (10) | total and users held of its own code and load, by hand | hand | **off** | right |
| server: the same load again later | total and users held of its own code and load, by hand | hand | **off** | right |
| server: pushes on three branches at once | total and users held of its own code and load, by hand | hand | **off** | right |
| server: six pushes that arrive together | total and users held of its own code and load, by hand | hand | **off** | right |
| server: any two versions (1-2) | total and users held of its own code and load, by hand | hand | right | right |
| server: any two versions (1-5) | total and users held of its own code and load, by hand | hand | right | right |
| server: any two versions (2-4) | total and users held of its own code and load, by hand | hand | right | right |
| server: any two versions (5-1) | total and users held of its own code and load, by hand | hand | right | right |
| server: any two versions (3-3) | total and users held of its own code and load, by hand | hand | right | right |
| server: an old version brought back has its load too | total and users held of its own code and load, by hand | hand | **off** | right |
| server: prices that change between pushes | total and users held of its own code and load, by hand | hand | right | right |
| server: deployments come, go and change their name | total and users held of its own code and load, by hand | hand | right | right |
| server: a merge under load | total and users held of its own code and load, by hand | hand | right | right |
| server: a copy under load | total and users held of its own code and load, by hand | hand | right | right |

## 6. Stacks that scale and share their load

Sixty stacks as people write them, with the value files of their environments, against simulators of every autoscaler and
every balancer. Each has 10 to 20 checks: instances over time, failed requests, response times, what fails first and the
cost.

| Combination | What must come out | Before | Now |
| --- | --- | --- | --- |
| ASG, CPU target, Terraform with prod.tfvars | 7 instances at the top, 2 again at the end | **off** | right |
| ASG, CPU target, CloudFormation with parameters | 7 instances at the top, 2 again at the end | **off** | right |
| ASG, CPU target, CDK | 7 instances at the top, 2 again at the end | **off** | right |
| ASG, CPU target, Ansible with group_vars | 7 instances at the top, 2 again at the end | **off** | right |
| ASG, requests per target | 240 a minute each: 7 instances | **off** | right |
| ASG, network in, CloudFormation | 1 MB a request, 240 MB a minute each: 7 | **off** | right |
| ASG, two targets at once | CPU at 70% asks for 5, requests at 180 a minute for 9 | **off** | right |
| ASG, maximum too low, tfvars | 3 instances do 24 of 32 a second | **off** | right |
| ASG, minimum too low for a spike | 2 instances do 16 of 38 a second until more serve | right | right |
| ASG, scale in while the load falls | from 7 to 2, not before 15 minutes under target | **off** | right |
| ASG, three steps | by the step the CPU is in, until it is under 60% | **off** | right |
| ASG, steps that flap | 60% on two, 40% on three: it goes back and forth | **off** | right |
| ASG, simple scaling with a cooldown | 2 at a time, 5 minutes apart | **off** | right |
| ASG, schedule before the morning peak | 7 from 7:30 to 9:30, 2 otherwise, no failure | **off** | right |
| ASG, schedule and tracking, CloudFormation | 4 from 7:30, 6 once the peak needs them | **off** | right |
| ASG, warm pool of running instances | 4 of the 5 more join at once | right | right |
| ASG, predictive scaling | 5 serve before 8:00, when the load comes | **off** | right |
| ASG, one of four instances dies | a quarter fails until three checks did, then none | **off** | right |
| ASG, a zone is gone | half fails until three checks did, then two are full until two more serve | **off** | right |
| ASG, spot instances taken back | 2 of the 4 spot instances of 6 go and come back | **off** | right |
| ECS on Fargate, CPU target | 7 tasks at the top | **off** | right |
| ECS on Fargate, schedule and CPU target | 4 tasks from 7:30, 6 at the peak | **off** | right |
| MIG, CPU target | 7 instances, 2 again ten minutes after the peak | **off** | right |
| MIG, CPU target, Ansible | the same as in Terraform | **off** | right |
| MIG, use of the balancer's rate | half of 8 a second each: 7 instances | right | right |
| MIG, schedule and CPU target | 4 from 7:30 to 9:30, 6 at the peak | **off** | right |
| Scale set, one profile, Terraform | 2 more every 5 minutes over 70% | **off** | right |
| Scale set, one profile, ARM with parameters | the same as in Terraform | **off** | right |
| Scale set, a profile for the morning, Bicep | 6 from 7:30 to 9:30 | **off** | right |
| Scale set, two metrics, Bicep | out when CPU or network says so, in when both do | **off** | right |
| Scale set, stopped from flapping, ARM | 3 are 47% busy; 2 would be 70%, over the rule to add, so 3 stay | **off** | right |
| HPA, CPU, YAML | 8 pods at the top, 2 again five minutes after | **off** | right |
| HPA, CPU, Helm with values-prod.yaml | 8 pods at the top, 2 again five minutes after | **off** | right |
| HPA, CPU, Kustomize overlay | 8 pods at the top, 2 again five minutes after | **off** | right |
| HPA, CPU, Terraform with prod.tfvars | 8 pods at the top, 2 again five minutes after | **off** | right |
| HPA, memory, Helm | 2.05 s x 32 MiB a request: 24 a second hold 1,570 MiB, 6 pods at 307 each | **off** | right |
| HPA, CPU and memory, Kustomize | CPU at 80% asks for 6, and so does memory | **off** | right |
| HPA, requests a second per pod | 3 a second each: 8 pods | **off** | right |
| HPA, length of an outside queue | one pod for ten waiting messages | **off** | right |
| KEDA, length of a queue, Helm | one pod for ten messages, those in work included | **off** | right |
| KEDA, from and to zero | none until a message comes, none five minutes after the last | **off** | right |
| HPA behavior, one pod a minute down, Helm | 8 to 2 in six steps of a minute | **off** | right |
| HPA behavior, two pods a minute up, Kustomize | 2, 4, 6 and 8, a minute apart | **off** | right |
| HPA behavior, never down | 8 pods until the end | **off** | right |
| KEDA, cron and CPU | 6 pods from 7:30 to 9:30, 2 otherwise | right | right |
| HPA with nodes that grow | 8 pods need 3 nodes; the new ones wait two minutes | **off** | right |
| HPA with too few nodes | 2 nodes hold 6 pods; 2 wait for ever, and 6 are enough | **off** | right |
| Pods spread over two zones | 4 + 3 pods fit with a skew of one, of the 8 wanted | **off** | right |
| ALB, weights 90 and 10 | 5.76 and 0.64 a second: 6 and 2 instances at four times it | right | right |
| ALB, a path for another group | a quarter asks for /api/: 5 and 2 instances | right | right |
| Gateway API, weights 80 and 20 | 19.2 and 4.8 a second: 7 and 2 pods | **off** | right |
| ALB, round_robin | four instances, 85% busy | right | right |
| ALB, least_outstanding_requests | four instances, 85% busy | right | right |
| Service, any pod at random | four pods, 80% busy | right | right |
| ALB, clients that stay with their instance | a client stays as long as its session lasts, so new instances fill up slowly | **off** | right |
| ALB, slow start of five minutes | a new instance's share grows from nothing | **off** | right |
| ALB, a health check every five minutes | one good check lets a new instance in, two and a half minutes later on average | **off** | right |
| ALB, requests longer than the drain time | scaling in cuts requests of a minute after 30 s | **off** | right |
| NLB without cross-zone, three instances in two zones | one instance gets half: 81% busy, the others 41% | right | right |
| Two environments of the same code | prod has 3 to 10 instances, dev 1 or 2 | **off** | right |

---

*Work to make Stackweight more accurate is going on; new combinations are added with every fault that is found.*
