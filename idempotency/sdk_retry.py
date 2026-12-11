"""A lost response and the SDK's own retry, through the fault proxy of
ack-tla (repro/proxy.py), against a moto server.

  moto_server -p 15000 &
  python3 proxy.py 15100 http://127.0.0.1:15000 RULES &
  python -I sdk_retry.py http://127.0.0.1:15100 http://127.0.0.1:15000 RULES

For each call: the proxy passes the first attempt to moto and closes the
connection instead of answering; boto3 retries it (the idempotency token is
filled in once, by boto3 itself, and sent again), and the script counts the
resources on moto directly.
"""
import json, sys, time
import boto3
from botocore.config import Config

PROXY, MOTO, RULES = sys.argv[1:4]
CFG = Config(retries={"mode": "standard", "max_attempts": 3})
KW = dict(region_name="us-east-1", aws_access_key_id="x", aws_secret_access_key="x")


def via_proxy(svc):
    return boto3.client(svc, endpoint_url=PROXY, config=CFG, **KW)


def direct(svc):
    return boto3.client(svc, endpoint_url=MOTO, **KW)


def lose(action):
    with open(RULES, "w") as f:
        json.dump({"lose": [{"action": action, "times": 1}]}, f)
    time.sleep(1.2)  # the proxy reads the rules again when the file changes


def run(label, action, call, count):
    before = count()
    lose(action)
    try:
        call()
        seen = "the caller gets success"
    except Exception as e:  # noqa: BLE001
        seen = "the caller gets " + (getattr(e, "response", {}).get("Error", {}).get("Code") or type(e).__name__)
    lose("none")
    after = count()
    print(f"{label:<34} {seen:<55} created: {after - before}", flush=True)


ec2, ec2d = via_proxy("ec2"), direct("ec2")
vpc = ec2d.create_vpc(CidrBlock="10.0.0.0/16")["Vpc"]["VpcId"]
sub = ec2d.create_subnet(VpcId=vpc, CidrBlock="10.0.1.0/24")["Subnet"]["SubnetId"]
ami = ec2d.describe_images(Owners=["amazon"])["Images"][0]["ImageId"]
in_vpc = [{"Name": "vpc-id", "Values": [vpc]}]

run("ec2 RunInstances", "RunInstances",
    lambda: ec2.run_instances(ImageId=ami, MinCount=1, MaxCount=1),
    lambda: sum(len(r["Instances"]) for r in ec2d.describe_instances()["Reservations"]))
run("ec2 CreateRouteTable", "CreateRouteTable", lambda: ec2.create_route_table(VpcId=vpc),
    lambda: len(ec2d.describe_route_tables(Filters=in_vpc)["RouteTables"]))
run("ec2 CreateNetworkAcl", "CreateNetworkAcl", lambda: ec2.create_network_acl(VpcId=vpc),
    lambda: len(ec2d.describe_network_acls(Filters=in_vpc)["NetworkAcls"]))
run("ec2 CreateNetworkInterface", "CreateNetworkInterface", lambda: ec2.create_network_interface(SubnetId=sub),
    lambda: len(ec2d.describe_network_interfaces()["NetworkInterfaces"]))
run("ec2 CreateVolume", "CreateVolume", lambda: ec2.create_volume(AvailabilityZone="us-east-1a", Size=1),
    lambda: len(ec2d.describe_volumes()["Volumes"]))
run("ec2 CreateLaunchTemplate", "CreateLaunchTemplate",
    lambda: ec2.create_launch_template(LaunchTemplateName="tla-lt", LaunchTemplateData={"ImageId": ami}),
    lambda: len(ec2d.describe_launch_templates()["LaunchTemplates"]))
eip = ec2d.allocate_address(Domain="vpc")["AllocationId"]
run("ec2 CreateNatGateway", "CreateNatGateway", lambda: ec2.create_nat_gateway(SubnetId=sub, AllocationId=eip),
    lambda: len(ec2d.describe_nat_gateways()["NatGateways"]))

amp, ampd = via_proxy("amp"), direct("amp")
run("amp CreateWorkspace", "POST /workspaces", lambda: amp.create_workspace(alias="tla"),
    lambda: len(ampd.list_workspaces()["workspaces"]))

ssm, ssmd = via_proxy("ssm"), direct("ssm")
run("ssm CreatePatchBaseline", "CreatePatchBaseline", lambda: ssm.create_patch_baseline(Name="tla"),
    lambda: len([b for b in ssmd.describe_patch_baselines()["BaselineIdentities"] if b["BaselineName"] == "tla"]))
run("ssm CreateMaintenanceWindow", "CreateMaintenanceWindow", lambda: ssm.create_maintenance_window(
        Name="tla", Schedule="rate(1 day)", Duration=2, Cutoff=1, AllowUnassociatedTargets=True),
    lambda: len(ssmd.describe_maintenance_windows()["WindowIdentities"]))

athena, athenad = via_proxy("athena"), direct("athena")
run("athena CreateNamedQuery", "POST /named-queries",
    lambda: athena.create_named_query(Name="tla", Database="db", QueryString="select 1"),
    lambda: len(athenad.list_named_queries()["NamedQueryIds"]))

sd, sdd = via_proxy("servicediscovery"), direct("servicediscovery")
run("servicediscovery CreateHttpNamespace", "CreateHttpNamespace", lambda: sd.create_http_namespace(Name="tla"),
    lambda: len(sdd.list_namespaces()["Namespaces"]))

# route53 is left out: moto answers 404 to CreateHostedZone forwarded by the
# proxy; probe.py shows the same CallerReference sent twice in process.

eks, eksd = via_proxy("eks"), direct("eks")
run("eks CreateCluster", "POST /clusters", lambda: eks.create_cluster(
        name="tla", roleArn="arn:aws:iam::123456789012:role/eks", resourcesVpcConfig={"subnetIds": [sub]}),
    lambda: len(eksd.list_clusters()["clusters"]))

sch, schd = via_proxy("scheduler"), direct("scheduler")
run("scheduler CreateSchedule", "POST /schedules/tla", lambda: sch.create_schedule(
        Name="tla", ScheduleExpression="rate(1 day)", FlexibleTimeWindow={"Mode": "OFF"},
        Target={"Arn": "arn:aws:sqs:us-east-1:123456789012:q", "RoleArn": "arn:aws:iam::123456789012:role/s"}),
    lambda: len(schd.list_schedules()["Schedules"]))
