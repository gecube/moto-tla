# moto-tla

A TLA+ model of the semantics that AWS documents for a service, with flags
that switch pieces of it to what [moto](https://github.com/getmoto/moto)
does. TLC finds the shortest behaviour that breaks a documented promise for
each flag. Each such behaviour is then run against a real moto server, and
later against AWS. Same approach as flux-tla, ack-tla and kubedock-tla.

The first model is an SQS FIFO queue (`SqsFifo.tla`). moto is
5.2.7 / master [198484c](https://github.com/getmoto/moto/tree/198484ca2a995963ff7cc0f5e3d3d1cac2fdd87b).

## SqsFifo

One producer, one or two consumers. The producer sends messages that each
carry a group and a deduplication id, and may send one again after a lost
acknowledgement. Each consumer receives one message per call, may long poll,
deletes with the receipt handle it got, and may stall past the visibility
timeout.

Invariants, from the SQS API reference:

| Invariant | Documentation |
|---|---|
| `GroupExclusive`: two consumers never process one group at once | [SendMessage](https://docs.aws.amazon.com/AWSSimpleQueueService/latest/APIReference/API_SendMessage.html), MessageGroupId: "no two messages from the same group are processed simultaneously" |
| `GroupOrder`: a message is handed out only after every earlier message of its group is deleted | [ReceiveMessage](https://docs.aws.amazon.com/AWSSimpleQueueService/latest/APIReference/API_ReceiveMessage.html): "While messages with a particular MessageGroupId are invisible, no more messages belonging to the same MessageGroupId are returned until the visibility timeout expires." |
| `NoDuplicate`: a message sent again within 5 minutes is stored once | SendMessage, MessageDeduplicationId: "Amazon SQS continues to keep track of the message deduplication ID even after the message is received and deleted." |
| `NoLoss`: with `DeduplicationScope` `messageGroup`, the same id in two groups is two messages | [SetQueueAttributes](https://docs.aws.amazon.com/AWSSimpleQueueService/latest/APIReference/API_SetQueueAttributes.html): "Specifies whether message deduplication occurs at the message group or queue level." |
| `DeleteCurrent`: a message is deleted only with its most recent receipt handle | [DeleteMessage](https://docs.aws.amazon.com/AWSSimpleQueueService/latest/APIReference/API_DeleteMessage.html): "otherwise, the request succeeds, but the message will not be deleted" |

Flags (moto/sqs/models.py at 198484c):

- `StaleGroups`: `receive_message` reads the groups in flight once, when
  the call starts ([L1001](https://github.com/getmoto/moto/blob/198484ca2a995963ff7cc0f5e3d3d1cac2fdd87b/moto/sqs/models.py#L1001)).
  A long poll keeps using that set while other calls receive messages.
- `DedupPresent`: `add_message` compares the deduplication id only with
  the messages still in the queue ([L556-L571](https://github.com/getmoto/moto/blob/198484ca2a995963ff7cc0f5e3d3d1cac2fdd87b/moto/sqs/models.py#L556-L571)).
- `IgnoreScope`: the deduplication key is the id alone, whatever the
  `DeduplicationScope` is (same lines).
- `AnyHandle`: `delete_message` deletes a message that ever had the
  handle ([L613-L631](https://github.com/getmoto/moto/blob/198484ca2a995963ff7cc0f5e3d3d1cac2fdd87b/moto/sqs/models.py#L613-L631)).

`python3 matrix.py && ./run-matrix.sh` runs TLC in docker over 3 scenarios
× 6 variants × 5 invariants (`out/`; `python3 trace.py out/NAME.txt` prints
a counterexample). Result:

| Scenario | aws | StaleGroups | DedupPresent | IgnoreScope | AnyHandle | moto (all) |
|---|---|---|---|---|---|---|
| group: m1, m2 in one group, two consumers | ok | GroupExclusive, GroupOrder | ok | ok | GroupExclusive, DeleteCurrent | GroupExclusive, GroupOrder, DeleteCurrent |
| resend: m1 sent again after a lost acknowledgement | ok | ok | NoDuplicate | ok | ok | NoDuplicate |
| scope: one id in groups G1 and G2, scope messageGroup | ok | ok | ok | NoLoss | ok | NoLoss |

The traces:

- **StaleGroups.** B and C call ReceiveMessage. B gets m1, then C gets
  m2 of the same group. On moto this needs both calls to be in progress
  at once, which a long poll gives.
- **AnyHandle.** Reading the code did not show this one; TLC found it.
  1. B gets m1 and stalls past the visibility timeout.
  2. C gets m1.
  3. B finishes and deletes with its old handle. moto deletes m1 and frees
     the group.
  4. B gets m2 while C still processes m1.
- **DedupPresent.** B gets m1 and deletes it. The producer sends m1 again,
  and it is stored a second time.
- **IgnoreScope.** The message for G2 is dropped.

## Runs on moto and AWS

`repro/sqs_fifo.py` runs each trace with boto3 against a moto server
(`moto_server -p 15000`) or against AWS (`--aws`). Transcripts are in
`repro/transcripts`, 10 runs each:

| Scenario | moto 5.2.7 (10 runs) | AWS (3 runs) | moto with the fixes below (10 runs) |
|---|---|---|---|
| `group_longpoll`: B and C long poll an empty FIFO queue, m1 and m2 of one group arrive | 10/10 both get one | 0/3: one gets m1, the other nothing | 0/10 |
| `group_shortpoll` (control): the same two receives one after the other | 0/10 | 0/3 | 0/10 |
| `resend_after_delete`: m1 received and deleted, sent again with the same deduplication id | 10/10 delivered again | 0/3: not delivered | 0/10 |
| `scope_group`: scope messageGroup, the same id in G1 and G2 | 10/10 only G1 | 0/3: both | 0/10 |
| `stale_delete`: B stalls, C gets m1, B deletes with the old handle, C times out | 10/10: the delete succeeds, m1 is gone | 0/3: `InvalidParameterValue` "The receipt handle has expired.", m1 comes back | 0/10, the same error |
| `stale_delete_group`: the same, then B receives again | 10/10: B gets m2 while C has m1 | 0/3: the same error, B gets nothing | 0/10 |

## Fixes (local branches, not pushed; the diffs for 1 and 4 are in the issues)

- `fix-sqs-fifo-longpoll-group` 6cca6cc: read the groups in flight on
  every pass of the long poll. Test
  `test_long_poll_does_not_receive_from_a_message_group_in_flight` fails
  without the fix.
- `fix-sqs-fifo-dedup` 6e14d03: keep the deduplication ids of the interval
  in the queue, keyed by group when the scope is `messageGroup`. Tests
  `test_fifo_queue_send_duplicate_message_after_the_first_is_deleted` and
  `test_fifo_queue_deduplication_scope_message_group` fail without the fix.
- `fix-sqs-fifo-stale-handle` 9251236: on a FIFO queue, DeleteMessage with
  a handle that is not the message's latest answers like AWS
  (`InvalidParameterValue`, "The receipt handle has expired.") and keeps
  the message; DeleteMessageBatch reports it per entry. Test
  `test_fifo_delete_message_with_the_handle_of_an_earlier_receive` fails
  without the fix. The DeleteMessage page says such a request "succeeds,
  but the message will not be deleted"; AWS measured here answers with an
  error instead, so the fix follows AWS, not the page.
- All four together: `tla-all-fixes` c3c90f5 (cfd7f7f merged them; c3c90f5
  puts back a `@mock_aws` lost in the merge). `tests/test_sqs` and
  `tests/test_sns` pass. The Lambda event source mapping tests pass when
  run serially, 13 of 13, as on master. Under `-n 8` two or three of them
  fail, different ones each run, including DynamoDB ones that do not touch
  SQS.

## Run

```sh
python3 matrix.py && ./run-matrix.sh          # TLC in docker, needs ~/.cache/tla-tools/tla2tools.jar
uvx --from 'moto[server]==5.2.7' moto_server -p 15000 &
uvx --with boto3 python -I repro/sqs_fifo.py --endpoint http://127.0.0.1:15000 --runs 10
```

## Other models (local, not reported)

- `Idempotency.tla`, [idempotency/NOTES.md](idempotency/NOTES.md): moto ignores the idempotency token of many Create calls; an SDK retry after a lost response makes a second resource, or fails on a unique name. Measured on AWS: the same token returns the same resource.
- `Paginator.tla`, [pagination/NOTES.md](pagination/NOTES.md): the paginate-and-delete loop loses items on moto (S3 ListObjectVersions, SSM GetParametersByPath, Secrets Manager ListSecrets, DynamoDB ListTables, autoscaling). Measured on AWS: the same loops return every item.
- `S3Versioning.tla`, [s3v/NOTES.md](s3v/NOTES.md): DeleteObject in a suspended bucket on a key with a delete marker crashes moto (AWS adds a null marker); deleting a lone delete marker by id lacks `DeleteMarker: true`, and CopyObject into a suspended bucket lacks `VersionId: null` (both measured on AWS); most other versioning differences are in open PRs #10427, #10428, #10705.

## Reported

- [moto#10708](https://github.com/getmoto/moto/issues/10708): a long poll returns a message from a group in flight (`StaleGroups`).
- [moto#10709](https://github.com/getmoto/moto/issues/10709): on a FIFO queue, DeleteMessage with the handle of an earlier receive deletes the message (`AnyHandle`).
- [moto#10710](https://github.com/getmoto/moto/issues/10710): deduplication forgets deleted messages and ignores `DeduplicationScope` (`DedupPresent`, `IgnoreScope`); open PR [moto#10497](https://github.com/getmoto/moto/pull/10497) fixes both.

The ledger of what was found, checked and reported: [OBSERVATIONS.md](OBSERVATIONS.md).
