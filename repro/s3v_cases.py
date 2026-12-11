"""The S3Versioning counterexamples as boto3 steps, against moto or AWS.

  python -I s3v_cases.py --endpoint http://127.0.0.1:15002 [names]     # moto server
  python -I s3v_cases.py --inprocess [names]                           # moto mock_aws
  AWS_PROFILE=... python -I s3v_cases.py --aws [names]                 # AWS, needs permission

Each case creates its own bucket and empties and deletes it at the end.
"""
import argparse
import uuid

import boto3
from botocore.exceptions import ClientError

ap = argparse.ArgumentParser()
ap.add_argument("--endpoint")
ap.add_argument("--aws", action="store_true")
ap.add_argument("--inprocess", action="store_true")
ap.add_argument("names", nargs="*")
args = ap.parse_args()


def client():
    if args.aws:
        return boto3.client("s3", region_name="us-east-1")
    if args.inprocess:
        return boto3.client("s3", region_name="us-east-1")
    return boto3.client("s3", endpoint_url=args.endpoint, region_name="us-east-1",
                        aws_access_key_id="x", aws_secret_access_key="x")


def versions(s3, b):
    r = s3.list_object_versions(Bucket=b, Prefix="k")
    rows = [("obj", v["VersionId"], v["IsLatest"]) for v in r.get("Versions", [])]
    rows += [("marker", v["VersionId"], v["IsLatest"]) for v in r.get("DeleteMarkers", [])]
    return rows


def call(f, **kw):
    try:
        r = f(**kw)
        return {k: r[k] for k in ("VersionId", "DeleteMarker") if k in r} or "OK"
    except ClientError as e:
        return f"{e.response['ResponseMetadata']['HTTPStatusCode']} {e.response['Error']['Code']}"


def enable(s3, b, status="Enabled"):
    s3.put_bucket_versioning(Bucket=b, VersioningConfiguration={"Status": status})


def suspended_delete_version(s3, b):
    """Two versions, versioning suspended, delete the older one by id."""
    enable(s3, b)
    v1 = s3.put_object(Bucket=b, Key="k", Body=b"one")["VersionId"]
    v2 = s3.put_object(Bucket=b, Key="k", Body=b"two")["VersionId"]
    enable(s3, b, "Suspended")
    print("  delete v1:", call(s3.delete_object, Bucket=b, Key="k", VersionId=v1))
    left = versions(s3, b)
    print("  left:", [(k, "v2" if i == v2 else i, latest) for k, i, latest in left])
    return any(i == v2 for _, i, _ in left)


def suspended_delete_absent_null(s3, b):
    """One version, versioning suspended, delete VersionId=null (there is none)."""
    enable(s3, b)
    v1 = s3.put_object(Bucket=b, Key="k", Body=b"one")["VersionId"]
    enable(s3, b, "Suspended")
    print("  delete null:", call(s3.delete_object, Bucket=b, Key="k", VersionId="null"))
    left = versions(s3, b)
    print("  left:", [(k, "v1" if i == v1 else i, latest) for k, i, latest in left])
    return any(i == v1 for _, i, _ in left)


def suspended_delete_with_marker(s3, b):
    """A delete marker on the key, versioning suspended, then a simple delete."""
    enable(s3, b)
    s3.put_object(Bucket=b, Key="k", Body=b"one")
    s3.delete_object(Bucket=b, Key="k")
    enable(s3, b, "Suspended")
    r = call(s3.delete_object, Bucket=b, Key="k")
    print("  simple delete:", r)
    return r != "500 InternalError" and not str(r).startswith("500")


def suspended_delete_version_with_marker(s3, b):
    """A delete marker on the key, versioning suspended, delete the object version by id."""
    enable(s3, b)
    v1 = s3.put_object(Bucket=b, Key="k", Body=b"one")["VersionId"]
    s3.delete_object(Bucket=b, Key="k")
    enable(s3, b, "Suspended")
    r = call(s3.delete_object, Bucket=b, Key="k", VersionId=v1)
    print("  delete v1:", r)
    return not str(r).startswith("500")


def delete_marker_header(s3, b):
    """Delete the only delete marker (over an object) by its version id."""
    enable(s3, b)
    s3.put_object(Bucket=b, Key="k", Body=b"one")
    m = s3.delete_object(Bucket=b, Key="k")["VersionId"]
    r = call(s3.delete_object, Bucket=b, Key="k", VersionId=m)
    print("  delete the marker by id:", r)
    return isinstance(r, dict) and r.get("DeleteMarker") is True


def put_version_id_suspended(s3, b):
    """PutObject in a suspended bucket: the VersionId in the response."""
    enable(s3, b)
    enable(s3, b, "Suspended")
    r = call(s3.put_object, Bucket=b, Key="k", Body=b"one")
    print("  put:", r)
    return isinstance(r, dict) and r.get("VersionId") == "null"


def copy_version_id_suspended(s3, b):
    """CopyObject into a suspended bucket: the VersionId in the response."""
    enable(s3, b)
    enable(s3, b, "Suspended")
    s3.put_object(Bucket=b, Key="src", Body=b"one")
    r = call(s3.copy_object, Bucket=b, Key="k", CopySource={"Bucket": b, "Key": "src"})
    print("  copy:", r)
    return isinstance(r, dict) and r.get("VersionId") == "null"


ALL = [suspended_delete_version, suspended_delete_absent_null, suspended_delete_with_marker,
       suspended_delete_version_with_marker, delete_marker_header, put_version_id_suspended,
       copy_version_id_suspended]


def empty_and_delete(s3, b):
    try:
        for kind in ("Versions", "DeleteMarkers"):
            for v in s3.list_object_versions(Bucket=b).get(kind, []):  # all keys
                s3.delete_object(Bucket=b, Key=v["Key"], VersionId=v["VersionId"])
        s3.delete_bucket(Bucket=b)
    except Exception as e:  # noqa: BLE001
        print("  cleanup:", type(e).__name__, str(e)[:80])


def main():
    s3 = client()
    for f in ALL:
        if args.names and f.__name__ not in args.names:
            continue
        b = f"tla-s3v-{uuid.uuid4().hex[:12]}"
        s3.create_bucket(Bucket=b)
        print(f"{f.__name__}: {f.__doc__}")
        try:
            ok = f(s3, b)
            print(f"  -> {'as documented' if ok else 'DIFFERS from the documentation'}")
        except Exception as e:  # noqa: BLE001  moto in-process raises its own errors
            print(f"  -> moto raised {type(e).__name__}: {str(e)[:100]}")
        finally:
            empty_and_delete(s3, b)


if args.inprocess:
    from moto import mock_aws

    with mock_aws():
        main()
else:
    main()
