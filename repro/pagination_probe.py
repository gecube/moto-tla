"""Paginate while items are deleted, against moto in-process.

  python -I pagination_probe.py [names]

For each list/delete pair: create N items, then
  own:  list a page, delete every item on it, ask for the next page with
        the token (the usual "empty the account" loop);
  head: list a page, then delete the item that a full listing shows first
        on the next page (another client deleting), and continue.
An item that exists for the whole listing must be returned exactly once,
and the listing must not end before it is returned.
"""
import io
import json
import sys
import zipfile

import boto3
from moto import mock_aws

R = "us-east-1"
ROLE_DOC = json.dumps({"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Principal": {"Service": "lambda.amazonaws.com"}, "Action": "sts:AssumeRole"}]})
POLICY_DOC = json.dumps({"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Action": "s3:GetObject", "Resource": "*"}]})


def c(svc):
    return boto3.client(svc, region_name=R)


def name(i):
    return f"pg-{i:02d}"


class A:
    n, size = 7, 2

    def setup(self):
        pass


class DynamoTables(A):
    api = "dynamodb ListTables / DeleteTable"

    def setup(self):
        self.c = c("dynamodb")

    def create(self, i):
        self.c.create_table(TableName=name(i), KeySchema=[{"AttributeName": "k", "KeyType": "HASH"}],
                            AttributeDefinitions=[{"AttributeName": "k", "AttributeType": "S"}],
                            BillingMode="PAY_PER_REQUEST")

    def page(self, tok, size):
        kw = {"Limit": size} | ({"ExclusiveStartTableName": tok} if tok else {})
        r = self.c.list_tables(**kw)
        return r["TableNames"], r.get("LastEvaluatedTableName")

    def delete(self, x):
        self.c.delete_table(TableName=x)


class SqsQueues(A):
    api = "sqs ListQueues / DeleteQueue"

    def setup(self):
        self.c = c("sqs")

    def create(self, i):
        self.c.create_queue(QueueName=name(i))

    def page(self, tok, size):
        r = self.c.list_queues(MaxResults=size, **({"NextToken": tok} if tok else {}))
        return [u.rsplit("/", 1)[1] for u in r.get("QueueUrls", [])], r.get("NextToken")

    def delete(self, x):
        self.c.delete_queue(QueueUrl=self.c.get_queue_url(QueueName=x)["QueueUrl"])


class IamRoles(A):
    api = "iam ListRoles / DeleteRole"

    def setup(self):
        self.c = c("iam")

    def create(self, i):
        self.c.create_role(RoleName=name(i), AssumeRolePolicyDocument=ROLE_DOC)

    def page(self, tok, size):
        r = self.c.list_roles(MaxItems=size, **({"Marker": tok} if tok else {}))
        return [x["RoleName"] for x in r["Roles"]], r.get("Marker") if r.get("IsTruncated") else None

    def delete(self, x):
        self.c.delete_role(RoleName=x)


class IamUsers(IamRoles):
    api = "iam ListUsers / DeleteUser"

    def create(self, i):
        self.c.create_user(UserName=name(i))

    def page(self, tok, size):
        r = self.c.list_users(MaxItems=size, **({"Marker": tok} if tok else {}))
        return [x["UserName"] for x in r["Users"]], r.get("Marker") if r.get("IsTruncated") else None

    def delete(self, x):
        self.c.delete_user(UserName=x)


class IamPolicies(IamRoles):
    api = "iam ListPolicies(Local) / DeletePolicy"

    def create(self, i):
        self.c.create_policy(PolicyName=name(i), PolicyDocument=POLICY_DOC)

    def page(self, tok, size):
        r = self.c.list_policies(Scope="Local", MaxItems=size, **({"Marker": tok} if tok else {}))
        return [x["PolicyName"] for x in r["Policies"]], r.get("Marker") if r.get("IsTruncated") else None

    def delete(self, x):
        acct = boto3.client("sts", region_name=R).get_caller_identity()["Account"]
        self.c.delete_policy(PolicyArn=f"arn:aws:iam::{acct}:policy/{x}")


class KmsAliases(A):
    api = "kms ListAliases / DeleteAlias"

    def setup(self):
        self.c = c("kms")
        self.key = self.c.create_key()["KeyMetadata"]["KeyId"]

    def create(self, i):
        self.c.create_alias(AliasName=f"alias/{name(i)}", TargetKeyId=self.key)

    def page(self, tok, size):
        r = self.c.list_aliases(KeyId=self.key, Limit=size, **({"Marker": tok} if tok else {}))
        return [a["AliasName"].split("/", 1)[1] for a in r["Aliases"]], r.get("NextMarker") if r.get("Truncated") else None

    def delete(self, x):
        self.c.delete_alias(AliasName=f"alias/{x}")


class S3ObjectsV1(A):
    api = "s3 ListObjects (Marker) / DeleteObject"

    def setup(self):
        self.c = c("s3")
        self.c.create_bucket(Bucket="pg-bucket")

    def create(self, i):
        self.c.put_object(Bucket="pg-bucket", Key=name(i), Body=b"x")

    def page(self, tok, size):
        r = self.c.list_objects(Bucket="pg-bucket", MaxKeys=size, **({"Marker": tok} if tok else {}))
        keys = [o["Key"] for o in r.get("Contents", [])]
        return keys, (r.get("NextMarker") or keys[-1]) if r.get("IsTruncated") else None

    def delete(self, x):
        self.c.delete_object(Bucket="pg-bucket", Key=x)


class S3ObjectsV2(S3ObjectsV1):
    api = "s3 ListObjectsV2 / DeleteObject"

    def page(self, tok, size):
        r = self.c.list_objects_v2(Bucket="pg-bucket", MaxKeys=size, **({"ContinuationToken": tok} if tok else {}))
        return [o["Key"] for o in r.get("Contents", [])], r.get("NextContinuationToken")


class S3Versions(A):
    api = "s3 ListObjectVersions / DeleteObject(VersionId)"

    def setup(self):
        self.c = c("s3")
        self.c.create_bucket(Bucket="pg-versions")
        self.c.put_bucket_versioning(Bucket="pg-versions", VersioningConfiguration={"Status": "Enabled"})

    def create(self, i):
        self.c.put_object(Bucket="pg-versions", Key=name(i), Body=b"x")

    def page(self, tok, size):
        kw = {"KeyMarker": tok[0], "VersionIdMarker": tok[1]} if tok else {}
        r = self.c.list_object_versions(Bucket="pg-versions", MaxKeys=size, **kw)
        items = [f"{v['Key']}@{v['VersionId']}" for v in r.get("Versions", [])]
        nxt = (r.get("NextKeyMarker"), r.get("NextVersionIdMarker")) if r.get("IsTruncated") else None
        return items, nxt

    def delete(self, x):
        k, v = x.split("@")
        self.c.delete_object(Bucket="pg-versions", Key=k, VersionId=v)


class LogGroups(A):
    api = "logs DescribeLogGroups / DeleteLogGroup"

    def setup(self):
        self.c = c("logs")

    def create(self, i):
        self.c.create_log_group(logGroupName=name(i))

    def page(self, tok, size):
        r = self.c.describe_log_groups(limit=size, **({"nextToken": tok} if tok else {}))
        return [g["logGroupName"] for g in r["logGroups"]], r.get("nextToken")

    def delete(self, x):
        self.c.delete_log_group(logGroupName=x)


class EventRules(A):
    api = "events ListRules / DeleteRule"

    def setup(self):
        self.c = c("events")

    def create(self, i):
        self.c.put_rule(Name=name(i), ScheduleExpression="rate(1 hour)")

    def page(self, tok, size):
        r = self.c.list_rules(Limit=size, **({"NextToken": tok} if tok else {}))
        return [x["Name"] for x in r["Rules"]], r.get("NextToken")

    def delete(self, x):
        self.c.delete_rule(Name=x)


class Secrets(A):
    api = "secretsmanager ListSecrets / DeleteSecret(force)"

    def setup(self):
        self.c = c("secretsmanager")

    def create(self, i):
        self.c.create_secret(Name=name(i), SecretString="x")

    def page(self, tok, size):
        r = self.c.list_secrets(MaxResults=size, **({"NextToken": tok} if tok else {}))
        return [x["Name"] for x in r["SecretList"]], r.get("NextToken")

    def delete(self, x):
        self.c.delete_secret(SecretId=x, ForceDeleteWithoutRecovery=True)


class SsmParameters(A):
    api = "ssm DescribeParameters / DeleteParameter"

    def setup(self):
        self.c = c("ssm")

    def create(self, i):
        self.c.put_parameter(Name=name(i), Value="x", Type="String")

    def page(self, tok, size):
        r = self.c.describe_parameters(MaxResults=size, **({"NextToken": tok} if tok else {}))
        return [x["Name"] for x in r["Parameters"]], r.get("NextToken")

    def delete(self, x):
        self.c.delete_parameter(Name=x)


class SsmByPath(SsmParameters):
    api = "ssm GetParametersByPath / DeleteParameter"

    def create(self, i):
        self.c.put_parameter(Name=f"/pg/{name(i)}", Value="x", Type="String")

    def page(self, tok, size):
        r = self.c.get_parameters_by_path(Path="/pg", MaxResults=size, **({"NextToken": tok} if tok else {}))
        return [x["Name"].rsplit("/", 1)[1] for x in r["Parameters"]], r.get("NextToken")

    def delete(self, x):
        self.c.delete_parameter(Name=f"/pg/{x}")


class EcrRepos(A):
    api = "ecr DescribeRepositories / DeleteRepository"

    def setup(self):
        self.c = c("ecr")

    def create(self, i):
        self.c.create_repository(repositoryName=name(i))

    def page(self, tok, size):
        r = self.c.describe_repositories(maxResults=size, **({"nextToken": tok} if tok else {}))
        return [x["repositoryName"] for x in r["repositories"]], r.get("nextToken")

    def delete(self, x):
        self.c.delete_repository(repositoryName=x)


class LaunchConfigs(A):
    api = "autoscaling DescribeLaunchConfigurations / Delete"

    def setup(self):
        self.c = c("autoscaling")

    def create(self, i):
        self.c.create_launch_configuration(LaunchConfigurationName=name(i), ImageId="ami-12c6146b", InstanceType="t3.micro")

    def page(self, tok, size):
        r = self.c.describe_launch_configurations(MaxRecords=size, **({"NextToken": tok} if tok else {}))
        return [x["LaunchConfigurationName"] for x in r["LaunchConfigurations"]], r.get("NextToken")

    def delete(self, x):
        self.c.delete_launch_configuration(LaunchConfigurationName=x)


class KinesisStreams(A):
    api = "kinesis ListStreams / DeleteStream"

    def setup(self):
        self.c = c("kinesis")

    def create(self, i):
        self.c.create_stream(StreamName=name(i), ShardCount=1)

    def page(self, tok, size):
        r = self.c.list_streams(Limit=size, **({"NextToken": tok} if tok else {}))
        return r["StreamNames"], r.get("NextToken") if r.get("HasMoreStreams") else None

    def delete(self, x):
        self.c.delete_stream(StreamName=x)


class GlueDatabases(A):
    api = "glue GetDatabases / DeleteDatabase"

    def setup(self):
        self.c = c("glue")

    def create(self, i):
        self.c.create_database(DatabaseInput={"Name": name(i)})

    def page(self, tok, size):
        r = self.c.get_databases(MaxResults=size, **({"NextToken": tok} if tok else {}))
        return [d["Name"] for d in r["DatabaseList"]], r.get("NextToken")

    def delete(self, x):
        self.c.delete_database(Name=x)


class Alarms(A):
    api = "cloudwatch DescribeAlarms / DeleteAlarms"

    def setup(self):
        self.c = c("cloudwatch")

    def create(self, i):
        self.c.put_metric_alarm(AlarmName=name(i), MetricName="m", Namespace="n", Statistic="Average", Period=60,
                                EvaluationPeriods=1, Threshold=1.0, ComparisonOperator="GreaterThanThreshold")

    def page(self, tok, size):
        r = self.c.describe_alarms(MaxRecords=size, **({"NextToken": tok} if tok else {}))
        return [a["AlarmName"] for a in r["MetricAlarms"]], r.get("NextToken")

    def delete(self, x):
        self.c.delete_alarms(AlarmNames=[x])


class EcsClusters(A):
    api = "ecs ListClusters / DeleteCluster"

    def setup(self):
        self.c = c("ecs")

    def create(self, i):
        self.c.create_cluster(clusterName=name(i))

    def page(self, tok, size):
        r = self.c.list_clusters(maxResults=size, **({"nextToken": tok} if tok else {}))
        return [a.rsplit("/", 1)[1] for a in r["clusterArns"]], r.get("nextToken")

    def delete(self, x):
        self.c.delete_cluster(cluster=x)


class SfnMachines(A):
    api = "stepfunctions ListStateMachines / Delete"

    def setup(self):
        self.c = c("stepfunctions")
        self.arns = {}

    def create(self, i):
        r = self.c.create_state_machine(name=name(i), roleArn="arn:aws:iam::123456789012:role/r",
                                        definition=json.dumps({"StartAt": "S", "States": {"S": {"Type": "Pass", "End": True}}}))
        self.arns[name(i)] = r["stateMachineArn"]

    def page(self, tok, size):
        r = self.c.list_state_machines(maxResults=size, **({"nextToken": tok} if tok else {}))
        return [m["name"] for m in r["stateMachines"]], r.get("nextToken")

    def delete(self, x):
        self.c.delete_state_machine(stateMachineArn=self.arns[x])


class TargetGroups(A):
    api = "elbv2 DescribeTargetGroups / Delete"

    def setup(self):
        self.c = c("elbv2")
        self.vpc = c("ec2").create_vpc(CidrBlock="10.9.0.0/16")["Vpc"]["VpcId"]
        self.arns = {}

    def create(self, i):
        r = self.c.create_target_group(Name=name(i), Protocol="HTTP", Port=80, VpcId=self.vpc)
        self.arns[name(i)] = r["TargetGroups"][0]["TargetGroupArn"]

    def page(self, tok, size):
        r = self.c.describe_target_groups(PageSize=size, **({"Marker": tok} if tok else {}))
        return [t["TargetGroupName"] for t in r["TargetGroups"]], r.get("NextMarker")

    def delete(self, x):
        self.c.delete_target_group(TargetGroupArn=self.arns[x])


class Route53Zones(A):
    api = "route53 ListHostedZones / DeleteHostedZone"

    def setup(self):
        self.c = c("route53")
        self.ids = {}

    def create(self, i):
        r = self.c.create_hosted_zone(Name=f"{name(i)}.example.com", CallerReference=name(i))
        self.ids[name(i)] = r["HostedZone"]["Id"]

    def page(self, tok, size):
        r = self.c.list_hosted_zones(MaxItems=str(size), **({"Marker": tok} if tok else {}))
        return [z["Name"].split(".")[0] for z in r["HostedZones"]], r.get("NextMarker") if r.get("IsTruncated") else None

    def delete(self, x):
        self.c.delete_hosted_zone(Id=self.ids[x])


class Ec2SecurityGroups(A):
    api = "ec2 DescribeSecurityGroups / Delete"
    n, size = 12, 5

    def setup(self):
        self.c = c("ec2")
        self.ids = {}

    def create(self, i):
        r = self.c.create_security_group(GroupName=name(i), Description="d")
        self.ids[name(i)] = r["GroupId"]

    def page(self, tok, size):
        r = self.c.describe_security_groups(MaxResults=size, **({"NextToken": tok} if tok else {}))
        return [g["GroupName"] for g in r["SecurityGroups"]], r.get("NextToken")

    def delete(self, x):
        if x in self.ids:
            self.c.delete_security_group(GroupId=self.ids[x])


class Lambdas(A):
    api = "lambda ListFunctions / DeleteFunction"

    def setup(self):
        self.c = c("lambda")
        self.role = c("iam").create_role(RoleName="pg-lambda", AssumeRolePolicyDocument=ROLE_DOC)["Role"]["Arn"]
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("f.py", "def h(e, c):\n    return 1\n")
        self.zip = buf.getvalue()

    def create(self, i):
        self.c.create_function(FunctionName=name(i), Runtime="python3.12", Role=self.role, Handler="f.h",
                               Code={"ZipFile": self.zip})

    def page(self, tok, size):
        r = self.c.list_functions(MaxItems=size, **({"Marker": tok} if tok else {}))
        return [f["FunctionName"] for f in r["Functions"]], r.get("NextMarker")

    def delete(self, x):
        self.c.delete_function(FunctionName=x)


ALL = [DynamoTables, SqsQueues, IamRoles, IamUsers, IamPolicies, KmsAliases, S3ObjectsV1, S3ObjectsV2,
       S3Versions, LogGroups, EventRules, Secrets, SsmParameters, SsmByPath, EcrRepos, LaunchConfigs,
       KinesisStreams, GlueDatabases, Alarms, EcsClusters, SfnMachines, TargetGroups, Route53Zones,
       Ec2SecurityGroups, Lambdas]


def ours(items, mine):
    return [x for x in items if x in mine]


def walk(a, mine, on_page):
    seen, tok, pages = [], None, 0
    while True:
        try:
            items, tok = a.page(tok, a.size)
        except Exception as e:  # noqa: BLE001
            code = getattr(e, "response", {}).get("Error", {}).get("Code", type(e).__name__)
            return seen, f"error {code}"
        pages += 1
        seen += items
        on_page(items, tok)
        if not tok or pages > 50:
            return seen, "end"


def verdict(seen, expected, how):
    s = ours(seen, expected)
    missing = [x for x in expected if x not in s]
    dup = sorted({x for x in s if s.count(x) > 1})
    if how != "end":
        return f"{how}; missing {missing}" if missing else how
    if missing:
        return f"ends early, missing {missing}"
    if dup:
        return f"repeats {dup}"
    return "ok"


@mock_aws
def run(cls):
    a = cls()
    a.setup()
    for i in range(a.n):
        a.create(i)
    mine = {f"{name(i)}" for i in range(a.n)}
    full, _ = walk(a, None, lambda *_: None)
    full_mine = ours(full, mine) if cls is not S3Versions else [x for x in full if x.split("@")[0] in mine]
    exp_own = list(full_mine)

    def own(items, tok):
        for x in items:
            if (x.split("@")[0] if "@" in x else x) in mine:
                a.delete(x)

    seen, how = walk(a, None, own)
    r_own = verdict(seen, exp_own, how) if cls is not S3Versions else verdict(seen, exp_own, how)
    return full_mine, r_own


@mock_aws
def run_head(cls):
    a = cls()
    a.setup()
    for i in range(a.n):
        a.create(i)
    mine = {name(i) for i in range(a.n)}
    full, _ = walk(a, None, lambda *_: None)
    full_mine = [x for x in full if (x.split("@")[0] if "@" in x else x) in mine]
    first, tok = a.page(None, a.size)
    if not tok:
        return "single page"
    head = full[len(first)]
    a.delete(head)
    seen = list(first)
    tok2 = tok
    how = "end"
    while tok2:
        try:
            items, tok2 = a.page(tok2, a.size)
        except Exception as e:  # noqa: BLE001
            how = f"error {getattr(e, 'response', {}).get('Error', {}).get('Code', type(e).__name__)}"
            break
        seen += items
    expected = [x for x in full_mine if x != head]
    return verdict(seen, expected, how) + f" (deleted {head})"


if __name__ == "__main__":
    names = sys.argv[1:]
    for cls in ALL:
        if names and cls.__name__ not in names:
            continue
        try:
            order, r_own = run(cls)
            r_head = run_head(cls)
            print(f"{cls.api:<50} own: {r_own:<40} head: {r_head}", flush=True)
        except Exception as e:  # noqa: BLE001
            print(f"{cls.api:<50} harness error: {type(e).__name__}: {str(e)[:120]}", flush=True)
