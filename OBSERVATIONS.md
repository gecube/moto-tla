# Observations

As of 11.12.2026, moto 5.2.7 / master 198484c.

Reported 11.12.2026, each issue says how it was found (a TLA+ model of the
docs, measured on AWS, not from a failing test of ours):
[moto#10708](https://github.com/getmoto/moto/issues/10708) (1),
[moto#10709](https://github.com/getmoto/moto/issues/10709) (4),
[moto#10710](https://github.com/getmoto/moto/issues/10710) (2 and 3,
pointing to PR #10497). No PRs from us.
All four findings are measured on AWS.

## Found, reproduced on moto

| # | What | Model | moto 5.2.7 | Documented | AWS (3 runs) | Fix |
|---|---|---|---|---|---|---|
| 1 | A long poll on a FIFO queue returns a message of a group that is in flight | StaleGroups | 10/10 | yes (ReceiveMessage, FIFO delivery logic) | 0/3: one consumer gets m1, the other nothing | `fix-sqs-fifo-longpoll-group` 6cca6cc |
| 2 | Deduplication forgets a message once it is deleted | DedupPresent | 10/10 | yes (SendMessage) | 0/3: the resend is not delivered | `fix-sqs-fifo-dedup` 6e14d03 |
| 3 | `DeduplicationScope=messageGroup` is ignored; the second group's message is dropped | IgnoreScope | 10/10 | yes (SetQueueAttributes) | 0/3: both delivered | `fix-sqs-fifo-dedup` 6e14d03 |
| 4 | DeleteMessage with the handle of an earlier receive deletes the message; on FIFO it frees the group while another consumer has the message | AnyHandle | 10/10 | DeleteMessage page ("succeeds, but the message will not be deleted") | 0/3: `InvalidParameterValue` "The receipt handle has expired.", the message stays with the new holder | `fix-sqs-fifo-stale-handle` 9251236 |

AWS: us-east-1, the sandbox account, `repro/transcripts/sqs-fifo-aws.txt`.
For 4, AWS answers with an error rather than the documented silent
success; either way the message is kept. Measured on FIFO queues only:
what a standard queue does with an earlier handle is not measured. With
all four fixes (`tla-all-fixes` c3c90f5) moto prints the same as AWS in
every scenario (`sqs-fifo-fixed.txt`, 0/10).

Real triggers (what makes these happen outside a test written for them):

1. Several workers long poll one FIFO queue (`WaitTimeSeconds` > 0, the
   usual consumer setup), and messages of one group arrive while they wait.
   Every waiting worker can get the next message of the group. A test
   that checks per-group order with two workers fails on moto. On AWS it
   passes.
2. The producer sends again with the same deduplication id after the first
   copy was consumed. This happens when the SDK retries after a timeout or
   a lost response, or when an outbox relay publishes again a message it
   has no acknowledgement for. That is the case FIFO deduplication exists
   for. On moto the consumer processes the message twice.
3. A high-throughput FIFO queue (`FifoThroughputLimit=perMessageGroupId`,
   `DeduplicationScope=messageGroup`) where two groups carry the same
   deduplication id: content-based deduplication of equal bodies, or an id
   derived from an event that fans out to several groups. moto drops every
   message after the first.
4. A worker runs past the visibility timeout, another worker gets the
   message, and the first deletes it. This is the hazard the ReceiveMessage
   page warns about.

All four are deterministic on moto. None needs a race: 1 needs two calls
to be open at once, which a long poll provides.

## Upstream (checked 11.12.2026)

- 2 and 3: open PR [moto#10497](https://github.com/getmoto/moto/pull/10497)
  (29.10.2026, outside contributor, no review, no issue) makes the same
  change as `fix-sqs-fifo-dedup`: deduplication ids in their own dict,
  keyed by group with scope messageGroup, expired after 5 minutes. Known
  upstream; no issue needed.
- 4: moto accepts old handles on purpose since
  [moto#4655](https://github.com/getmoto/moto/pull/4655) (2021, closes
  #3435): "Old receipt handles should be kept, as it is possible to change
  message visibility or delete a message using them", verified on AWS with
  a standard queue (`test_delete_message_using_old_receipt_handle`). On a
  FIFO queue AWS answers `InvalidParameterValue` (measured here), so the
  finding is FIFO only, and `fix-sqs-fifo-stale-handle` changes only FIFO
  queues. No issue or PR covers it. Open PR
  [moto#10352](https://github.com/getmoto/moto/pull/10352) (performance)
  keeps the current behaviour.
- 1: no issue or PR found.

## Checked, not a bug

- ChangeMessageVisibility on a message that is visible again: moto accepts
  it, and so does AWS ([moto#3435](https://github.com/getmoto/moto/issues/3435),
  measured there).
- The FIFO group lock with short polls works (`group_shortpoll`, 0/10).
- Within one ReceiveMessage call moto returns several messages of one
  group, and so does AWS: "You may receive multiple messages from the same
  message group ID in one batch ... However, you can't receive additional
  messages from the same message group ID in subsequent requests until: The
  currently received messages are deleted, or They become visible again"
  ([FIFO delivery logic](https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/FIFO-queues-understanding-logic.html)).
  The second half of that sentence is what finding 1 breaks.

## Not implemented in moto

- `ReceiveRequestAttemptId` is ignored. On AWS, a retried ReceiveMessage
  with the same id returns the same messages and handles. In moto the retry
  returns the next messages, and the first ones stay in flight until their
  visibility timeout ends. This is a feature gap, not a defect in what moto
  implements.

## Model notes

- The model leaves out one thing moto does: when a long poll meets a
  message that is visible again, it re-reads the groups in flight
  (L1018). No counterexample above depends on that.
- `Timeout` may end a call early. That over-approximates a long poll and
  is harmless for safety invariants.
- moto server is threaded (`run_simple(..., threaded=True)`), and
  `receive_message` takes no lock. Two short polls can therefore also
  overlap, but the window is the GIL switch interval. The long poll makes
  the overlap seconds long.

## Earlier moto reports (other work)

- [moto#10600](https://github.com/getmoto/moto/issues/10600) IAM
  delete_policy: fixed in 5.2.7 by commit 1a4d4ecb4b.
- [moto#10695](https://github.com/getmoto/moto/issues/10695) S3 default
  encryption, [moto#10696](https://github.com/getmoto/moto/issues/10696)
  ListBuckets continuation token: open (ack-tla).

## Open

1. Watch moto#10708-10710 and PR #10497 for replies; answer only on command. The maintainer asks whether
   an issue comes from a real testing scenario. PRs: no (see the
   maintainer's habit of fixing issues himself).
2. Not measured: 4 when the handle is the latest one but its visibility
   timeout ended and nobody received the message again; 4 on a standard
   queue; the DeleteMessageBatch entry error for 4 (the fix reports
   `InvalidParameterValue` per entry by analogy).
3. Next models: S3 versioning (the null version, delete markers),
   idempotency tokens on Create calls under SDK retries (relevant to the
   ack-tla stand), pagination tokens while items are deleted.
