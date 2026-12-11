"""Measure paginate-while-deleting on AWS (or check this script on a moto server).

  python -I pagination_aws.py --endpoint http://127.0.0.1:15002 [names]
  AWS_PROFILE=... python -I pagination_aws.py --aws [names]

Every scenario creates 7 items named with a random tla-pg-XXXXXX prefix,
pages through them 2 at a time, and touches only its own items: listings
are narrowed by path or prefix where the API allows it, and otherwise only
our names are deleted or counted.  Whatever is left is deleted at the end.

own:  delete every item of a page before asking for the next one.
head: after the first page, delete the item that comes first on the next
      page (as another client would), then continue.
"""
import argparse
import json
import time
import uuid

import boto3

ap = argparse.ArgumentParser()
ap.add_argument("--endpoint")
ap.add_argument("--aws", action="store_true")
ap.add_argument("names", nargs="*")
args = ap.parse_args()
R = "us-east-1"
P = f"tla-pg-{uuid.uuid4().hex[:6]}"
N, SIZE = 7, 2


def c(svc):
    if args.aws:
        return boto3.client(svc, region_name=R)
    return boto3.client(svc, region_name=R, endpoint_url=args.endpoint,
                        aws_access_key_id="x", aws_secret_access_key="x")


def code(e):
    return getattr(e, "response", {}).get("Error", {}).get("Code") or type(e).__name__


def report(name, mine, seen, how):
    got = [x for x in seen if x in mine]
    missing = [x for x in mine if x not in got]
    dup = sorted({x for x in got if got.count(x) > 1})
    verdict = "as expected" if not missing and not dup and how == "end" else "DIFFERS"
    print(f"{name:<22} {verdict}: {how}; returned {len(got)} of {len(mine)}"
          + (f"; missing {missing}" if missing else "") + (f"; repeated {dup}" if dup else ""), flush=True)


def walk(page, on_page):
    seen, tok = [], None
    for _ in range(30):
        try:
            items, tok = page(tok)
        except Exception as e:  # noqa: BLE001
            return seen, f"error {code(e)}"
        seen += items
        on_page(items)
        if not tok:
            return seen, "end"
    return seen, "too many pages"


def ssm_by_path():
    ssm = c("ssm")
    path = f"/{P}"
    mine = [f"{path}/p-{i}" for i in range(N)]
    try:
        for n in mine:
            ssm.put_parameter(Name=n, Value="x", Type="String")

        def page(tok):
            r = ssm.get_parameters_by_path(Path=path, MaxResults=SIZE, **({"NextToken": tok} if tok else {}))
            return [p["Name"] for p in r["Parameters"]], r.get("NextToken")

        seen, how = walk(page, lambda items: [ssm.delete_parameter(Name=x) for x in items])
        report("ssm by path, own", mine, seen, how)
    finally:
        ssm.delete_parameters(Names=mine)


def s3_versions():
    s3 = c("s3")
    bucket = P
    s3.create_bucket(Bucket=bucket)
    try:
        s3.put_bucket_versioning(Bucket=bucket, VersioningConfiguration={"Status": "Enabled"})
        mine = [s3.put_object(Bucket=bucket, Key="k", Body=str(i).encode())["VersionId"] for i in range(N)]

        def page(tok):
            kw = {"KeyMarker": tok[0], "VersionIdMarker": tok[1]} if tok else {}
            r = s3.list_object_versions(Bucket=bucket, MaxKeys=SIZE, **kw)
            nxt = (r["NextKeyMarker"], r["NextVersionIdMarker"]) if r.get("IsTruncated") else None
            return [v["VersionId"] for v in r.get("Versions", [])], nxt

        seen, how = walk(page, lambda items: [s3.delete_object(Bucket=bucket, Key="k", VersionId=v) for v in items])
        report("s3 versions, own", mine, seen, how)
    finally:
        for p in s3.get_paginator("list_object_versions").paginate(Bucket=bucket):
            for v in p.get("Versions", []) + p.get("DeleteMarkers", []):
                s3.delete_object(Bucket=bucket, Key=v["Key"], VersionId=v["VersionId"])
        s3.delete_bucket(Bucket=bucket)


def secrets():
    sm = c("secretsmanager")
    mine = [f"{P}-s-{i}" for i in range(N)]
    try:
        for n in mine:
            sm.create_secret(Name=n, SecretString="x")

        def page(tok):
            r = sm.list_secrets(MaxResults=SIZE, Filters=[{"Key": "name", "Values": [P]}],
                                **({"NextToken": tok} if tok else {}))
            return [s["Name"] for s in r["SecretList"]], r.get("NextToken")

        seen, how = walk(page, lambda items: [sm.delete_secret(SecretId=x, ForceDeleteWithoutRecovery=True)
                                              for x in items])
        report("secrets, own", mine, seen, how)
    finally:
        for n in mine:
            try:
                sm.delete_secret(SecretId=n, ForceDeleteWithoutRecovery=True)
            except Exception:  # noqa: BLE001
                pass


def dynamodb_tables():
    ddb = c("dynamodb")
    mine = [f"{P}-t-{i}" for i in range(N)]
    try:
        for n in mine:
            ddb.create_table(TableName=n, KeySchema=[{"AttributeName": "k", "KeyType": "HASH"}],
                             AttributeDefinitions=[{"AttributeName": "k", "AttributeType": "S"}],
                             BillingMode="PAY_PER_REQUEST")
        for n in mine:
            ddb.get_waiter("table_exists").wait(TableName=n)

        def page(tok):
            r = ddb.list_tables(Limit=SIZE, **({"ExclusiveStartTableName": tok} if tok else {}))
            return r["TableNames"], r.get("LastEvaluatedTableName")

        seen, how = walk(page, lambda items: [ddb.delete_table(TableName=x) for x in items if x in mine])
        report("dynamodb tables, own", mine, seen, how)
    finally:
        for n in mine:
            try:
                ddb.delete_table(TableName=n)
            except Exception:  # noqa: BLE001
                pass


def launch_configurations():
    asg = c("autoscaling")
    mine = [f"{P}-lc-{i}" for i in range(N)]
    if args.aws:
        image = c("ssm").get_parameter(
            Name="/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64")["Parameter"]["Value"]
    else:
        image = "ami-12c6146b"
    try:
        for n in mine:
            asg.create_launch_configuration(LaunchConfigurationName=n, ImageId=image, InstanceType="t3.micro")

        def page(tok):
            r = asg.describe_launch_configurations(MaxRecords=SIZE, **({"NextToken": tok} if tok else {}))
            return [x["LaunchConfigurationName"] for x in r["LaunchConfigurations"]], r.get("NextToken")

        seen, how = walk(page, lambda items: [asg.delete_launch_configuration(LaunchConfigurationName=x)
                                              for x in items if x in mine])
        report("launch configs, own", mine, seen, how)
    except Exception as e:  # noqa: BLE001
        print(f"{'launch configs, own':<22} not run: {code(e)}")
    finally:
        for n in mine:
            try:
                asg.delete_launch_configuration(LaunchConfigurationName=n)
            except Exception:  # noqa: BLE001
                pass


def head(name, create, page, delete, cleanup, mine):
    try:
        for n in mine:
            create(n)
        full, _ = walk(page, lambda items: None)
        full = [x for x in full if x in mine]
        first, tok = page(None)
        victim = full[len(first)]
        delete(victim)
        seen, how = list(first), "end"
        while tok:
            try:
                items, tok = page(tok)
            except Exception as e:  # noqa: BLE001
                how = f"error {code(e)}"
                break
            seen += items
        report(name, [x for x in mine if x != victim], seen, how)
    finally:
        cleanup()


def iam_roles_head():
    iam = c("iam")
    path = f"/{P}/"
    doc = json.dumps({"Version": "2012-10-17", "Statement": [
        {"Effect": "Allow", "Principal": {"Service": "ec2.amazonaws.com"}, "Action": "sts:AssumeRole"}]})
    mine = [f"{P}-r-{i}" for i in range(N)]

    def page(tok):
        r = iam.list_roles(PathPrefix=path, MaxItems=SIZE, **({"Marker": tok} if tok else {}))
        return [x["RoleName"] for x in r["Roles"]], r.get("Marker") if r.get("IsTruncated") else None

    def cleanup():
        for n in mine:
            try:
                iam.delete_role(RoleName=n)
            except Exception:  # noqa: BLE001
                pass

    head("iam roles, head", lambda n: iam.create_role(RoleName=n, Path=path, AssumeRolePolicyDocument=doc),
         page, lambda n: iam.delete_role(RoleName=n), cleanup, mine)


def log_groups_head():
    logs = c("logs")
    mine = [f"{P}/g-{i}" for i in range(N)]

    def page(tok):
        r = logs.describe_log_groups(logGroupNamePrefix=P, limit=SIZE, **({"nextToken": tok} if tok else {}))
        return [g["logGroupName"] for g in r["logGroups"]], r.get("nextToken")

    def cleanup():
        for n in mine:
            try:
                logs.delete_log_group(logGroupName=n)
            except Exception:  # noqa: BLE001
                pass

    head("log groups, head", lambda n: logs.create_log_group(logGroupName=n), page,
         lambda n: logs.delete_log_group(logGroupName=n), cleanup, mine)


ALL = [ssm_by_path, s3_versions, secrets, dynamodb_tables, launch_configurations, iam_roles_head, log_groups_head]
print(f"# prefix {P}, {'AWS ' + R if args.aws else args.endpoint}")
for f in ALL:
    if args.names and f.__name__ not in args.names:
        continue
    try:
        f()
    except Exception as e:  # noqa: BLE001
        print(f"{f.__name__:<22} harness error: {code(e)}: {str(e)[:150]}", flush=True)
