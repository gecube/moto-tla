"""Replay short S3 versioning sequences against moto and the oracle.

  uvx -q --with 'moto[s3]==5.2.7' --with boto3 python -I s3v_replay.py \
      [--depth 4] [--random N --rdepth 6] [--mask]

Every sequence runs on a fresh bucket in moto (in-process, mock_aws). After
each step the replayer compares the step's response (VersionId,
DeleteMarker) and then GET, GET of every version the oracle knows, and
ListObjectVersions for the key. Version ids are mapped to the oracle's
symbolic ids as moto hands them out. Mismatches are grouped by a signature
and the shortest sequence per signature is printed.

--mask leaves out what open upstream PRs already change, to see past it:
  #10427  PutObject/CopyObject in a suspended bucket (sequences skipped)
  #10705  DeleteObject without VersionId in a suspended bucket, and on a
          key with no versions in an enabled bucket (sequences skipped);
          ListObjectVersions order on equal timestamps
  #10428  GetObject on a delete marker: the x-amz-delete-marker header and
          405 for the marker's version (not compared)
"""
import argparse
import itertools
import os
import random
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import boto3  # noqa: E402
from botocore.exceptions import ClientError  # noqa: E402
from moto import mock_aws  # noqa: E402

from s3v_oracle import Oracle  # noqa: E402

KEY = "k"
OPS = ["Enable", "Suspend", "Put", "Del", "DelV:latest", "DelV:oldest", "DelV:null",
       "DelV:marker", "Copy:oldest"]


class Skip(Exception):
    pass


def run(seq, s3, bucket, gap, mask):
    """Run seq; return the first mismatch as (signature, detail) or None."""
    o = Oracle()
    idmap = {"null": "null"}       # moto id -> symbolic
    rev = {"null": "null"}         # symbolic -> moto id

    def sym(mid):
        if mid is None:
            return None
        return idmap.get(mid, f"?{mid[:6]}")

    def learn(mid, symbolic):
        if symbolic not in (None, "null") and mid is not None:
            idmap[mid] = symbolic
            rev[symbolic] = mid

    for i, op in enumerate(seq):
        name = op if op not in ("Put",) else f"Put(b{i})"
        if op in ("Enable", "Suspend"):
            status = "Enabled" if op == "Enable" else "Suspended"
            if o.state == "Unversioned" and op == "Suspend":
                raise Skip
            s3.put_bucket_versioning(Bucket=bucket, VersioningConfiguration={"Status": status})
            o.set_versioning(status)
            continue
        if op in ("Put", "Copy:oldest"):
            if mask and o.state == "Suspended":
                raise Skip
            body = f"b{i}"
            if op == "Put":
                r = s3.put_object(Bucket=bucket, Key=KEY, Body=body.encode())
            else:
                # restore an earlier version by copying it onto the key; in an
                # unversioned bucket that is a copy onto itself, which S3 refuses
                vs = o.versions.get(KEY, [])
                src = [v for v in vs if not v["marker"]]
                if o.state == "Unversioned" or not src:
                    raise Skip
                body = src[0]["body"]
                cur = "the current version" if vs[-1] is src[0] else "an older version"
                try:
                    r = s3.copy_object(Bucket=bucket, Key=KEY, CopySource={
                        "Bucket": bucket, "Key": KEY, "VersionId": rev.get(src[0]["id"], src[0]["id"])})
                except ClientError as e:
                    return (f"Copy of {cur} onto its key in {o.state}",
                            f"moto {e.response['Error']['Code']}: {e.response['Error']['Message'][:90]}")
            exp = o.put(KEY, body)
            got = r.get("VersionId")
            learn(got, exp["VersionId"])
            if exp["VersionId"] is not None and sym(got) != exp["VersionId"]:
                return (f"{op} VersionId in {o.state}", f"moto {got!r}, oracle {exp['VersionId']!r}")
        elif op == "Del":
            if mask and (o.state == "Suspended" or (o.state == "Enabled" and not o.known_ids(KEY))):
                raise Skip
            r = s3.delete_object(Bucket=bucket, Key=KEY)
            exp = o.delete(KEY)
            got_vid, got_dm = r.get("VersionId"), r.get("DeleteMarker")
            learn(got_vid, exp["VersionId"])
            if (sym(got_vid), got_dm) != (exp["VersionId"], exp["DeleteMarker"]):
                return (f"Del response in {o.state}",
                        f"moto VersionId={sym(got_vid)!r} DeleteMarker={got_dm!r}, "
                        f"oracle VersionId={exp['VersionId']!r} DeleteMarker={exp['DeleteMarker']!r}")
        else:  # DelV:which
            which = op.split(":")[1]
            vs = o.versions.get(KEY, [])
            if which == "null":
                target = "null"
            elif which == "marker":
                ms = [v["id"] for v in vs if v["marker"]]
                if not ms:
                    raise Skip
                target = ms[-1]
            elif not vs:
                raise Skip
            else:
                target = vs[-1]["id"] if which == "latest" else vs[0]["id"]
            was = [v for v in vs if v["id"] == target]
            kind = ("a delete marker" if was[0]["marker"] else "an object version") if was else "a missing version"
            below = ""
            if was and was[0]["marker"]:
                idx = vs.index(was[0])
                below = " over a marker" if idx > 0 and vs[idx - 1]["marker"] else (
                    " over an object" if idx > 0 else " alone")
            r = s3.delete_object(Bucket=bucket, Key=KEY, VersionId=rev.get(target, target))
            exp = o.delete_version(KEY, target)
            got_dm = r.get("DeleteMarker")
            if got_dm != exp["DeleteMarker"]:
                return (f"DelV of {kind}{below} in {o.state}: DeleteMarker",
                        f"moto {got_dm!r}, oracle {exp['DeleteMarker']!r}")
        time.sleep(gap)

        # observations
        exp = o.get(KEY)
        try:
            g = s3.get_object(Bucket=bucket, Key=KEY)
            got = {"status": 200, "body": g["Body"].read().decode()}
        except ClientError as e:
            h = e.response["ResponseMetadata"]["HTTPHeaders"]
            got = {"status": e.response["ResponseMetadata"]["HTTPStatusCode"],
                   "delete_marker": True if h.get("x-amz-delete-marker") == "true" else None}
            if mask:
                got.pop("delete_marker")
                exp = {k: v for k, v in exp.items() if k != "delete_marker"}
        if got != exp:
            return (f"GET after {name} in {o.state}", f"moto {got}, oracle {exp}")

        for vid in o.known_ids(KEY):
            exp = o.get_version(KEY, vid)
            if mask and exp["status"] == 405:
                continue
            try:
                g = s3.get_object(Bucket=bucket, Key=KEY, VersionId=rev.get(vid, vid))
                got = {"status": 200, "body": g["Body"].read().decode()}
            except ClientError as e:
                h = e.response["ResponseMetadata"]["HTTPHeaders"]
                got = {"status": e.response["ResponseMetadata"]["HTTPStatusCode"]}
                if exp["status"] == 405:
                    got["delete_marker"] = True if h.get("x-amz-delete-marker") == "true" else None
            if got != exp:
                kind = "marker" if exp.get("status") == 405 else "version"
                return (f"GET ?versionId of a {kind} after {name} in {o.state}",
                        f"{vid}: moto {got}, oracle {exp}")

        lv = s3.list_object_versions(Bucket=bucket, Prefix=KEY)
        rows = [(v["VersionId"], False, v["IsLatest"]) for v in lv.get("Versions", [])]
        rows += [(v["VersionId"], True, v["IsLatest"]) for v in lv.get("DeleteMarkers", [])]
        got_set = sorted((sym(a), b, c) for a, b, c in rows)
        exp_list = o.list_versions(KEY)
        if got_set != sorted(exp_list):
            return (f"ListObjectVersions after {name} in {o.state}",
                    f"moto {got_set}, oracle {exp_list}")
        got_vorder = [sym(v["VersionId"]) for v in lv.get("Versions", [])]
        exp_vorder = [a for a, b, _ in exp_list if not b]
        if got_vorder != exp_vorder:
            return (f"ListObjectVersions order after {name} in {o.state}",
                    f"moto {got_vorder}, oracle {exp_vorder}")
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--depth", type=int, default=4)
    ap.add_argument("--random", type=int, default=0)
    ap.add_argument("--rdepth", type=int, default=6)
    ap.add_argument("--gap", type=float, default=0.002,
                    help="sleep between steps (moto orders versions by millisecond timestamps)")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--mask", action="store_true")
    args = ap.parse_args()

    seqs = []
    for d in range(1, args.depth + 1):
        seqs += list(itertools.product(OPS, repeat=d))
    rnd = random.Random(args.seed)
    seqs += [tuple(rnd.choice(OPS) for _ in range(args.rdepth)) for _ in range(args.random)]

    found, ran, skipped = {}, 0, 0
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        for n, seq in enumerate(seqs):
            bucket = f"tla-bucket-{n}"
            s3.create_bucket(Bucket=bucket)
            try:
                res = run(seq, s3, bucket, args.gap, args.mask)
                ran += 1
            except Skip:
                skipped += 1
                continue
            except ClientError:
                raise
            except Exception as e:  # noqa: BLE001  moto itself raised
                ran += 1
                tb = e.__traceback__
                while tb.tb_next:
                    tb = tb.tb_next
                where = f"{os.path.basename(tb.tb_frame.f_code.co_filename)}:{tb.tb_lineno}"
                res = (f"moto raises {type(e).__name__} at {where}", str(e)[:120])
            if res:
                sig, detail = res
                if sig not in found or len(seq) < len(found[sig][0]):
                    found[sig] = (seq, detail)
    print(f"{len(seqs)} sequences ({ran} run, {skipped} skipped), {len(found)} mismatch signatures"
          f"{' (masked)' if args.mask else ''}")
    for sig, (seq, detail) in sorted(found.items(), key=lambda x: (len(x[1][0]), x[0])):
        print(f"\n[{sig}]\n  seq: {' -> '.join(seq)}\n  {detail}")


main()
