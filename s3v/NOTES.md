# S3 versioning in moto 5.2.7

Written 11.12.2026. moto 5.2.7 / master
[198484c](https://github.com/getmoto/moto/tree/198484ca2a995963ff7cc0f5e3d3d1cac2fdd87b).
Nothing here is reported or measured on AWS yet.

- **Model:** `S3Versioning.tla` covers one key, the bucket's versioning
  state, and Put, Delete, Delete by version, Enable and Suspend. The flags
  are moto's behaviours. Run it with `python3 s3v/matrix.py &&
  s3v/run.sh && python3 s3v/summary.py`, and print a counterexample with
  `python3 s3v/trace.py s3v/out/NAME.txt`.
- **Oracle and replay:** `repro/s3v_oracle.py` is the documented
  behaviour. `repro/s3v_replay.py` runs every sequence up to depth 5 on a
  fresh moto bucket and compares the responses, GET, GET by version and
  ListObjectVersions after each step. `--mask` leaves out what open PRs
  already change, so the search goes past it.
- **Directed cases:** `repro/s3v_cases.py` runs against moto in-process,
  moto_server, or `--aws` (run 11.12.2026, below).
- **Transcripts:** `repro/transcripts/s3v-*.txt`.

## TLC

| Variant | NullUnique | NoLostVersion | MarkerHeader | NoCrash |
|---|---|---|---|---|
| aws | ok | ok | ok | ok |
| PutWipes | ok | violated | ok | ok |
| DelWipes | ok | violated | ok | ok |
| DelVWipes | ok | violated | ok | ok |
| MarkerHdr | ok | ok | violated | ok |
| PopCrash alone | ok | ok | ok | ok (needs a pop path) |
| moto (all) | ok | violated | violated | violated |

Each run explores about 1,700-1,900 states, with `MaxSteps = 6`. The
shortest traces are 4-5 steps, for example `moto-NoCrash`: Enable, Del,
Suspend, Del, crash.

## Findings

Ranked by how much they matter and how new they are.

| # | Sequence | moto 5.2.7 | Documented AWS | Code | Upstream | Status |
|---|---|---|---|---|---|---|
| 1 | Enable, Put, Delete (marker), Suspend, then any DeleteObject on the key (simple or by version) | in-process `AttributeError: 'FakeDeleteMarker' object has no attribute 'dispose'`; moto_server **HTTP 500**. The key can no longer be deleted, so the bucket cannot be emptied (cleanup gets 500 too) | Suspended simple delete "removes the object that has a null versionId, if there is one, and inserts a delete marker" ([DeleteObject](https://docs.aws.amazon.com/AmazonS3/latest/API/API_DeleteObject.html)); delete by version "permanently deletes the version" | suspended buckets take the unversioned branch and pop the key ([models.py#L2975-L2976](https://github.com/getmoto/moto/blob/198484ca2a995963ff7cc0f5e3d3d1cac2fdd87b/moto/s3/models.py#L2975-L2976)); `pop` calls `dispose()` on every version, and a delete marker has none ([utils.py#L130-L133](https://github.com/getmoto/moto/blob/198484ca2a995963ff7cc0f5e3d3d1cac2fdd87b/moto/s3/utils.py#L130-L133)) | No issue. Open PR #10705 removes this branch for suspended buckets, so by reading its diff the crash goes away. Its text and tests do not mention a key that already has a marker. | crash, no doc needed |
| 2 | Enable, Put v1, Put v2, Suspend, DeleteObject(VersionId=v1) or (VersionId=null when there is none) | every version of the key is gone | "Even in a versioning-suspended bucket, the bucket owner can permanently delete a specified version by including the version ID in the DELETE request" ([Deleting objects from versioning-suspended buckets](https://docs.aws.amazon.com/AmazonS3/latest/userguide/DeletingObjectsfromVersioningSuspendedBuckets.html)) | same branch, L2975-L2976 | Covered: #10705, test `test_delete_object_with_version_id_in_suspended_bucket_removes_only_that_version` | documented, covered |
| 3 | Enable, Put v1, Suspend, Put | v1 is gone | "Version 111111 is not overwritten" ([Adding objects to versioning-suspended buckets](https://docs.aws.amazon.com/AmazonS3/latest/userguide/AddingObjectstoVersionSuspendedBuckets.html)) | `keys = [new_key]` when not "Enabled" ([L2373-L2378](https://github.com/getmoto/moto/blob/198484ca2a995963ff7cc0f5e3d3d1cac2fdd87b/moto/s3/models.py#L2373-L2378)) | Covered: #10427 | documented, covered |
| 4 | Enable, Put, Suspend, Delete | every version gone, no marker | removes the null version, inserts a null marker (DeleteObject) | L2975-L2976 | Covered: #10705 | documented, covered |
| 5 | Enable, Delete on a key with no versions | no marker, no VersionId | "If bucket versioning is enabled, the operation inserts a delete marker" | `_set_delete_marker` needs an existing key | Covered: #10705 | covered |
| 6 | Enable, Put, Delete, then GET; GET ?versionId=marker | 404 without `x-amz-delete-marker`; 404 instead of 405 | 404 + `x-amz-delete-marker: true`; 405 for the marker's version ([GetObject](https://docs.aws.amazon.com/AmazonS3/latest/API/API_GetObject.html), [Working with delete markers](https://docs.aws.amazon.com/AmazonS3/latest/userguide/DeleteMarker.html)) | | Covered: #10428 | documented, covered |
| 7 | Enable, Put, Delete, DeleteObject(VersionId=marker) | no `DeleteMarker` in the response | "If the object deleted is a delete marker, Amazon S3 sets the response header x-amz-delete-marker to true." (DeleteObject) | moto sets it only when the marker points at another marker; the code comment says "In this scenario, AWS does not return the `delete-marker` header" ([L2999-L3009](https://github.com/getmoto/moto/blob/198484ca2a995963ff7cc0f5e3d3d1cac2fdd87b/moto/s3/models.py#L2999-L3009)). The AWS-verified `test_delete_versioned_bucket_returns_metadata` checks only a marker over a marker (true). | none | **measured on AWS: `DeleteMarker: true`**, as the docs say; moto's comment is wrong |
| 8 | Enable, Suspend, CopyObject (or PutObject) | no `VersionId` in the response | CopyObject: "If you do not enable versioning or suspend it on the destination bucket, the version ID that Amazon S3 generates in the x-amz-version-id response header is always null." ([CopyObject](https://docs.aws.amazon.com/AmazonS3/latest/API/API_CopyObject.html)). PutObject's page says nothing for suspended | | none | **measured on AWS:** CopyObject returns `VersionId: null` (moto differs); PutObject returns no `VersionId`, as moto does |
| 9 | ListObjectVersions with versions written in the same millisecond | order and IsLatest follow ms timestamps (stable sort keeps the older first) | "returns object versions in the order in which they were stored, with the most recently stored returned first" | sort key `-unix_time_millis(last_modified)` | Covered: #10705 (`..._with_frozen_clock` tests) | covered |

The replay saw nothing else up to depth 5 (2,818 sequences run with the
masks, 6 signatures, all listed above). It checked:

- restoring by copying an older version in an enabled bucket;
- the pre-versioning null object after Enable, and deleting it by
  `VersionId=null`;
- several markers on a key, deleted in either order;
- GET by version for every version.

## Real triggers

- **1:** a bucket whose versioning was enabled and later suspended, for
  example to stop paying for versions, with a deleted object in it. Any
  cleanup or teardown then fails with 500 on that key: a test fixture that
  empties the bucket, a lifecycle-style script deleting old versions,
  Terraform/CDK destroy against moto_server. The same code against AWS
  works. Deterministic.
- **2-4:** backup or restore tools and Terraform state buckets that
  suspend versioning. moto loses versions that AWS keeps, so a test of a
  restore from an old version fails on moto. Covered by #10427 and #10705.
- **7, 8:** clients that read `DeleteMarker` or `VersionId` from responses
  to decide what they deleted or created, for example sync tools that
  record version ids.

## Not bugs (checked)

- Copying an older version onto its key in an enabled bucket works and
  makes it current. moto#7303 allowed in-place copies.
- In an unversioned bucket, moto refuses a copy onto itself with
  `InvalidRequest`. The CopyObject page does not spell this out, and it
  was not compared further.
- GET after deleting the latest version by id returns the previous
  version (enabled bucket).

## Upstream (gh search, 11.12.2026)

- Open: #10427 (put while suspended), #10705 (delete while suspended, a
  marker for a missing key, list order, list pagination, Object Lock),
  #10428 (GET on a delete marker).
- Nothing found for the crash ("FakeDeleteMarker dispose", "dispose
  AttributeError", "delete marker 500"), for 7, or for 8.
- Older, closed: #9503 (IsLatest across pages), #6076 (DeleteMarker in the
  delete_object response), #1820 (several markers on one key).

Code from these PRs was not run, only read (`gh pr diff`).

## AWS measurement

Run 11.12.2026, us-east-1, the sandbox account, all seven cases
(`repro/transcripts/s3v-aws.txt`); every bucket was emptied and deleted.
Against moto 5.2.7 (`s3v-cases-moto-5.2.7.txt`):

| Case | AWS | moto 5.2.7 |
|---|---|---|
| `suspended_delete_version` (2) | deletes v1, v2 stays latest | every version gone |
| `suspended_delete_absent_null` (2) | `VersionId: null`, v1 stays | v1 gone |
| `suspended_delete_with_marker` (1) | `VersionId: null`, `DeleteMarker: true` | HTTP 500, `AttributeError` |
| `suspended_delete_version_with_marker` (1) | deletes v1 | HTTP 500, `AttributeError` |
| `delete_marker_header` (7) | `DeleteMarker: true` | no `DeleteMarker` |
| `put_version_id_suspended` (8) | no `VersionId` in the response | the same: **not a bug** |
| `copy_version_id_suspended` (8) | `VersionId: null`, as the CopyObject page says | no `VersionId` |

So 7 and the CopyObject half of 8 are moto differences measured on AWS;
the PutObject half of 8 matches AWS.

The command:

```sh
cd ~/src/moto-tla/repro
AWS_PROFILE=<sandbox> uvx -q --with boto3 python -I s3v_cases.py --aws \
  delete_marker_header put_version_id_suspended copy_version_id_suspended \
  suspended_delete_with_marker suspended_delete_version
```

Each case creates a bucket `tla-s3v-<random>` in us-east-1, empties it and
deletes it. Costs a few dozen requests. What each case answers:

- **7:** does deleting a lone delete marker by id return
  `DeleteMarker: true`?
- **8:** is `VersionId` "null" for PutObject and CopyObject in a suspended
  bucket?
- **1 and 2:** the documented behaviour, for the issue text.
