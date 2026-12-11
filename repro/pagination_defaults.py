"""The paginate-and-delete loop with boto3's own idioms and default page sizes.

  python -I pagination_defaults.py [names]

Each scenario creates more items than one default page holds, deletes them
page by page the usual way, and prints what is left.  On AWS nothing should
be left.
"""
import sys

import boto3
from moto import mock_aws

R = "us-east-1"


def err(e):
    return getattr(e, "response", {}).get("Error", {}).get("Code") or f"{type(e).__name__}: {e}"


@mock_aws
def s3_object_versions():
    """AWS's own example for deleting every version of an object
    (S3 User Guide, Deleting object versions): bucket.object_versions.filter(
    Prefix=key).delete().  ListObjectVersions returns 1000 per page."""
    s3 = boto3.resource("s3", region_name=R)
    bucket = s3.create_bucket(Bucket="versions")
    bucket.Versioning().enable()
    for i in range(1005):
        bucket.put_object(Key="report.csv", Body=str(i).encode())
    try:
        bucket.object_versions.filter(Prefix="report.csv").delete()
        how = "ok"
    except Exception as e:  # noqa: BLE001
        how = err(e)
    left = sum(1 for _ in bucket.object_versions.all())
    try:
        bucket.delete()
        gone = "DeleteBucket ok"
    except Exception as e:  # noqa: BLE001
        gone = f"DeleteBucket {err(e)}"
    return f"1005 versions, delete(): {how}; left {left}; {gone}"


@mock_aws
def ssm_parameters_by_path():
    """Delete every parameter under a path; GetParametersByPath returns at
    most 10 per page."""
    ssm = boto3.client("ssm", region_name=R)
    for i in range(25):
        ssm.put_parameter(Name=f"/app/param-{i:02d}", Value="x", Type="String")
    deleted = 0
    for page in ssm.get_paginator("get_parameters_by_path").paginate(Path="/app"):
        for p in page["Parameters"]:
            ssm.delete_parameter(Name=p["Name"])
            deleted += 1
    left = len(ssm.get_parameters_by_path(Path="/app", MaxResults=10)["Parameters"])
    return f"25 parameters, deleted {deleted}, left (first page) {left}"


@mock_aws
def secrets():
    """Delete every secret; ListSecrets returns 100 per page by default."""
    sm = boto3.client("secretsmanager", region_name=R)
    for i in range(150):
        sm.create_secret(Name=f"secret-{i:03d}", SecretString="x")
    deleted = 0
    for page in sm.get_paginator("list_secrets").paginate():
        for s in page["SecretList"]:
            sm.delete_secret(SecretId=s["ARN"], ForceDeleteWithoutRecovery=True)
            deleted += 1
    left = sum(len(p["SecretList"]) for p in sm.get_paginator("list_secrets").paginate())
    return f"150 secrets, deleted {deleted}, left {left}"


@mock_aws
def secrets_recovery_window():
    """The same with the default 30-day recovery window: a secret scheduled
    for deletion is no longer listed (IncludePlannedDeletion is false)."""
    sm = boto3.client("secretsmanager", region_name=R)
    for i in range(150):
        sm.create_secret(Name=f"secret-{i:03d}", SecretString="x")
    deleted = 0
    for page in sm.get_paginator("list_secrets").paginate():
        for s in page["SecretList"]:
            sm.delete_secret(SecretId=s["ARN"])
            deleted += 1
    left = sum(len(p["SecretList"]) for p in sm.get_paginator("list_secrets").paginate())
    return f"150 secrets, scheduled {deleted}, still listed {left}"


@mock_aws
def dynamodb_tables():
    """Delete every table; ListTables returns 100 per page."""
    ddb = boto3.client("dynamodb", region_name=R)
    for i in range(150):
        ddb.create_table(TableName=f"table-{i:03d}", KeySchema=[{"AttributeName": "k", "KeyType": "HASH"}],
                         AttributeDefinitions=[{"AttributeName": "k", "AttributeType": "S"}],
                         BillingMode="PAY_PER_REQUEST")
    deleted = 0
    for page in ddb.get_paginator("list_tables").paginate():
        for t in page["TableNames"]:
            ddb.delete_table(TableName=t)
            deleted += 1
    left = sum(len(p["TableNames"]) for p in ddb.get_paginator("list_tables").paginate())
    return f"150 tables, deleted {deleted}, left {left}"


@mock_aws
def launch_configurations():
    """Delete every launch configuration; 50 per page by default."""
    asg = boto3.client("autoscaling", region_name=R)
    for i in range(60):
        asg.create_launch_configuration(LaunchConfigurationName=f"lc-{i:02d}", ImageId="ami-12c6146b",
                                        InstanceType="t3.micro")
    deleted = 0
    try:
        for page in asg.get_paginator("describe_launch_configurations").paginate():
            for lc in page["LaunchConfigurations"]:
                asg.delete_launch_configuration(LaunchConfigurationName=lc["LaunchConfigurationName"])
                deleted += 1
        how = "ok"
    except Exception as e:  # noqa: BLE001
        how = err(e)
    left = len(asg.describe_launch_configurations(MaxRecords=100)["LaunchConfigurations"])
    return f"60 launch configurations, deleted {deleted}, then {how}; left {left}"


ALL = [s3_object_versions, ssm_parameters_by_path, secrets, secrets_recovery_window, dynamodb_tables,
       launch_configurations]

if __name__ == "__main__":
    import moto

    print(f"# moto {moto.__version__}")
    for f in ALL:
        if len(sys.argv) > 1 and f.__name__ not in sys.argv[1:]:
            continue
        print(f"{f.__name__:<26} {f()}", flush=True)
