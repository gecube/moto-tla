# Pagination while items are deleted

11.12.2026, moto 5.2.7 and master 198484c. Nothing reported. Measured on
AWS the same day (below): AWS returns every item in each loop that moto
cuts short.

The loop people write to empty an account or a path is to list a page,
delete what is on it, and ask for the next page with the token. boto3's
batch actions do the same: `bucket.object_versions.delete()` deletes each
page before it fetches the next. Whether this works depends on what the
server's token points at. `Paginator.tla` models four kinds of token, and
`repro/pagination_probe.py` runs the loop against 25 list/delete pairs in
moto.

## Findings, ranked

| # | API | Loop | moto 5.2.7 and master | What AWS says | Trigger with default page sizes |
|---|---|---|---|---|---|
| 1 | S3 ListObjectVersions + DeleteObject(VersionId) | own | the next page after the deleted `VersionIdMarker` is empty, so the loop stops; 1005 versions → 5 left, DeleteBucket `BucketNotEmpty` | the S3 User Guide's own example for deleting every version of an object is `bucket.object_versions.filter(Prefix=object_key).delete()` ([Deleting object versions](https://docs.aws.amazon.com/AmazonS3/latest/userguide/DeletingObjectVersions.html)), which pages and deletes like this | more than 1000 versions in the listing (one page) |
| 2 | SSM GetParametersByPath + DeleteParameter | own | the token is an offset ([models.py L1938-L1950](https://github.com/getmoto/moto/blob/198484ca2a995963ff7cc0f5e3d3d1cac2fdd87b/moto/ssm/models.py#L1938-L1950)), so every page skips as many items as were deleted; 25 parameters → 10 left | NextToken: "You can specify the NextToken in a subsequent call to get the next set of results." MaxResults: "Maximum value of 10." ([GetParametersByPath](https://docs.aws.amazon.com/systems-manager/latest/APIReference/API_GetParametersByPath.html)) | more than 10 parameters under the path |
| 3 | Secrets Manager ListSecrets + DeleteSecret | own | offset token ([models.py L1258-L1269](https://github.com/getmoto/moto/blob/198484ca2a995963ff7cc0f5e3d3d1cac2fdd87b/moto/secretsmanager/models.py#L1258-L1269)); 150 secrets → 50 left, with or without a recovery window (a scheduled secret leaves the listing) | NextToken "indicates where the output should continue from"; "By default, secrets scheduled for deletion aren't included" ([ListSecrets](https://docs.aws.amazon.com/secretsmanager/latest/apireference/API_ListSecrets.html)) | more than 100 secrets |
| 4 | DynamoDB ListTables + DeleteTable | own | `ExclusiveStartTableName` that no longer exists → an empty page without a token ([models/\_\_init\_\_.py L137-L159](https://github.com/getmoto/moto/blob/198484ca2a995963ff7cc0f5e3d3d1cac2fdd87b/moto/dynamodb/models/__init__.py#L137-L159)); 150 tables → 50 left | "After a DeleteTable request, the specified table is in the DELETING state until DynamoDB completes the deletion" ([DeleteTable](https://docs.aws.amazon.com/amazondynamodb/latest/APIReference/API_DeleteTable.html)): on AWS the table named in the token is still there; moto removes it at once | more than 100 tables |
| 5 | Auto Scaling DescribeLaunchConfigurations + Delete | own | 5.2.7: `ValueError` in `all_names.index(marker)` (HTTP 500 in server mode, `ResponseParserError` in boto3); master (#10688 moved it to the marker strategy): `InvalidToken`; 60 → 10 left | NextToken: "The token for the next set of items to return. (You received this token from a previous call.)" ([DescribeLaunchConfigurations](https://docs.aws.amazon.com/autoscaling/ec2/APIReference/API_DescribeLaunchConfigurations.html)) | more than 50 launch configurations |
| 6 | the token's item deleted by someone else: SQS ListQueues, IAM ListRoles/ListUsers/ListPolicies, Step Functions, Route 53 ListHostedZones → `InvalidToken`; KMS ListAliases → `InvalidMarkerException`; CloudWatch Logs DescribeLogGroups, EventBridge ListRules, Kinesis ListStreams → the listing silently stops | head | moto's opaque token names the first item of the next page ([paginator.py](https://github.com/getmoto/moto/blob/198484ca2a995963ff7cc0f5e3d3d1cac2fdd87b/moto/utilities/paginator.py)); if that item is gone the next call fails, or with `fail_on_invalid_token: False` returns `[]` without a token | e.g. ListRoles Marker: "Set it to the value of the Marker element in the response that you received to indicate where the next call should start." ([ListRoles](https://docs.aws.amazon.com/IAM/latest/APIReference/API_ListRoles.html)); nothing says a delete invalidates a token | another client deletes exactly the item at the page boundary between two calls |

All of these are deterministic: they do not depend on timing, and every run
gives the same result (`repro/transcripts/pagination-*.txt`).

How strong the triggers are:

- **1 is the strongest.** It is AWS's own documented recipe, run through
  boto3. It needs a listing of more than 1000 versions: one key rewritten
  often, or a bucket being emptied. A test that empties a bucket with a
  few thousand objects, or that sets `page_size`, gets `BucketNotEmpty` on
  moto.
- **2** needs only 11 parameters under one path. "Delete everything under
  /app/" is a common cleanup.
- **3, 4 and 5** need more than 100, 100 and 50 items, which is rare in a
  test but normal in a cleanup tool tested against moto.
- **6** needs a concurrent client and a delete at exactly the page
  boundary: weak. It is worth a line only because for Logs, EventBridge
  and Kinesis the listing stops silently instead of failing.
- 1-5 are not documented as working on AWS, except 1 through the AWS
  example and 4 through `DELETING`. Measured on AWS (below): 1-4 and 6
  (IAM, Logs) return every item there. 5 could not be measured.

## Model

`Paginator.tla`: the server holds items in order; a client pages with
`Size` 2 through the items {1, 3, 5, 7, 9}. Between pages it deletes its
page (`own`), or another client deletes one item (`other`), or adds item 2
(`insert`). Invariants:

- `NoError`: the listing finishes without an error;
- `Complete`: every item is returned unless it was deleted before the
  client reached it;
- `NoRepeat`: no item is returned twice.

`python3 pagination/matrix.py && ./pagination/run.sh && python3 pagination/summary.py`
gives the table below (`pagination/results.md`; `python3 pagination/trace.py
pagination/out/NAME.txt` prints a counterexample):

| strategy | own | other | insert |
|---|---|---|---|
| position (S3 ListObjects Marker) | ok | ok | ok |
| next_item, error (moto opaque, `fail_on_invalid_token` True) | ok | NoError | ok |
| next_item, end (`fail_on_invalid_token` False) | ok | Complete | ok |
| last_item, error (autoscaling on master) | NoError | NoError | ok |
| last_item, end (DynamoDB ListTables, S3 ListObjectVersions) | Complete | Complete | ok |
| offset (SSM GetParametersByPath, ListSecrets) | Complete | Complete | NoRepeat |

The traces are the shortest possible:

- **offset, own.** Page [1, 3], token 2. The client deletes 1 and 3; the
  next page starts at index 3 of [5, 7, 9] and returns [9]. 5 and 7 are
  never returned.
- **last_item, own.** The token is 3, which the client deleted; the next
  page is empty and the listing ends.
- **next_item, other.** Token 5; another client deletes 5; the listing
  ends (or fails).
- **offset, insert.** Item 2 is added before the cursor, so 3 is
  returned twice.

The `position` token, which is what moto does for S3 ListObjects v1/v2
(and what S3 documents for `Marker`: "Marker can be any key in the
bucket", aligned in moto by #7537), survives all three.

## Not a bug, or out of scope

- S3 ListObjects (v1, Marker) and ListObjectsV2: the loop works on moto.
- The opaque token survives the `own` loop: it names the next page's first
  item, which the loop does not delete. IAM, SQS, KMS, Logs and the other
  services in 6 work for the usual loop.
- 8 APIs ignore the page size and return everything in one page: SSM
  DescribeParameters, ECR DescribeRepositories, Glue GetDatabases,
  CloudWatch DescribeAlarms, ECS ListClusters, ELBv2 DescribeTargetGroups,
  EC2 DescribeSecurityGroups and Lambda ListFunctions (checked with 7
  items, page size 2, or 5 for EC2). This is a different gap ("fewer
  than MaxResults" is promised, not met), and the loop works on them.
- On AWS, a just-deleted DynamoDB table or Auto Scaling group may still be
  listed (`DELETING`, `Delete in progress`). moto removes them at once.
  That is part of finding 4, not a separate one.

## Upstream (searched 11.12.2026)

No issue or PR covers 1-6. Related:

- [#10671](https://github.com/getmoto/moto/issues/10671) (closed
  08.12.2026): S3 ListParts treated PartNumberMarker as an offset and
  dropped parts. Same class as 2 and 3. It is the issue where bpandola
  asked whether "an AI agent pointed at Moto uncovered" it.
- [#7537](https://github.com/getmoto/moto/pull/7537): "list_objects()
  Marker can be any keyname" (the `position` behaviour for S3 v1).
- [#10705](https://github.com/getmoto/moto/pull/10705) (open, opened
  11.12.2026): changes ListObjectVersions with `KeyMarker` alone to be
  exclusive. From reading its diff (not run), the `KeyMarker` +
  `VersionIdMarker` branch still needs that exact version to exist, so 1
  stays.
- [#10688](https://github.com/getmoto/moto/pull/10688): moved Auto Scaling
  to the marker strategy (5 changes from `ValueError` to `InvalidToken`).
- [#1864](https://github.com/getmoto/moto/issues/1864) (2019): NextToken
  for GetParametersByPath was added then, as an offset.

## AWS measurement

Run 11.12.2026, us-east-1, the sandbox account
(`repro/transcripts/pagination-aws.txt`); everything it created was gone
afterwards (checked by listing each service). 7 items, page size 2:

| Scenario | AWS | moto 5.2.7 (`pagination-aws-script-on-moto-server.txt`) |
|---|---|---|
| 2 SSM GetParametersByPath, own | 7 of 7 | 4 of 7 |
| 1 S3 ListObjectVersions, own | 7 of 7 | 2 of 7 |
| 3 Secrets Manager ListSecrets, own | 7 of 7 | 4 of 7 |
| 4 DynamoDB ListTables, own | 7 of 7 | 2 of 7 |
| 5 Auto Scaling launch configurations, own | not run: CreateLaunchConfiguration answers `UnsupportedOperation` in this account | `ResponseParserError` after 2 |
| 6 IAM ListRoles, head | 6 of 6 | `InvalidToken` after 2 |
| 6 Logs DescribeLogGroups, head | 6 of 6 | stops silently after 2 |

How it was run (the script and what it creates):

`repro/pagination_aws.py` runs 1-5 (`own`) and 6 for IAM roles and log
groups (`head`). It uses 7 items each, page size 2, names with a random
`tla-pg-XXXXXX` prefix, and narrows listings by path or prefix where the
API allows it. It deletes only its own items, and deletes whatever is left
in `finally`. It was checked against moto_server
(`repro/transcripts/pagination-aws-script-on-moto-server.txt`, every
scenario DIFFERS there as expected).

```sh
AWS_PROFILE=... uvx -q --with boto3 python -I repro/pagination_aws.py --aws
```

What it creates in us-east-1:

- 7 SSM standard parameters;
- 1 bucket with 7 versions of one object;
- 7 secrets (force-deleted);
- 7 on-demand DynamoDB tables (it waits for them to become ACTIVE);
- 7 launch configurations (accounts created after October 2024 cannot
  create them; the script then prints "not run");
- 7 IAM roles under their own path;
- 7 log groups.

Cost: a few cents at most. DynamoDB ListTables and DescribeLaunchConfigurations
cannot be narrowed, so they also list the account's other tables and launch
configurations; the script counts and deletes only its own.
