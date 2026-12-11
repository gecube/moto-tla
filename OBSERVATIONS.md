# Observations

As of 11.12.2026, moto 5.2.7 / master 198484c. Nothing here is reported yet.

## Found, reproduced on moto

| # | What | Model | moto | Documented | AWS measured | Fix |
|---|---|---|---|---|---|---|
| 1 | A long poll on a FIFO queue returns a message of a group that is in flight | StaleGroups | 10/10 | yes (ReceiveMessage) | no | `fix-sqs-fifo-longpoll-group` 6cca6cc |
| 2 | Deduplication forgets a message once it is deleted | DedupPresent | 10/10 | yes (SendMessage) | no | `fix-sqs-fifo-dedup` 6e14d03 |
| 3 | `DeduplicationScope=messageGroup` is ignored; the second group's message is dropped | IgnoreScope | 10/10 | yes (SetQueueAttributes) | no | `fix-sqs-fifo-dedup` 6e14d03 |
| 4 | DeleteMessage with an old receipt handle deletes the message; on FIFO it frees the group while another consumer has the message | AnyHandle | 10/10 | DeleteMessage page | needed | none |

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

1. Measure 1-4 on AWS with `repro/sqs_fifo.py --aws` (it creates FIFO
   queues `tla-*.fifo` and deletes them).
2. If AWS keeps a message after a delete with an old handle: a fix for 4.
3. Issues to moto: decide which ones and when. The maintainer asks whether
   an issue comes from a real testing scenario.
4. Next models: S3 versioning (the null version, delete markers),
   idempotency tokens on Create calls under SDK retries (relevant to the
   ack-tla stand), pagination tokens while items are deleted.
