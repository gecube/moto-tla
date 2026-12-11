"""Send a Create twice with the same idempotency token and parameters, as
an SDK retry after a lost response does, and report what moto does.

uvx -q --with 'moto[all]==5.2.7' --with boto3 python -I probe.py
"""
import json
import boto3
from moto import mock_aws

R = "us-east-1"
TOK = "tla-retry-token-0001"
rows = []


def twice(name, call, ident, count=None):
    out = []
    for _ in range(2):
        try:
            out.append(("ok", ident(call())))
        except Exception as e:  # noqa: BLE001
            code = getattr(e, "response", {}).get("Error", {}).get("Code") or type(e).__name__
            out.append(("err", code))
    n = count() if count else None
    (a, x), (b, y) = out
    if a == b == "ok":
        verdict = "same resource" if x == y else "DUPLICATE"
    elif a == "ok":
        verdict = f"retry fails: {y}"
    else:
        verdict = f"first fails: {x}"
    rows.append((name, verdict, n))


@mock_aws
def main():
    ec2 = boto3.client("ec2", region_name=R)
    vpc = ec2.create_vpc(CidrBlock="10.0.0.0/16")["Vpc"]["VpcId"]
    sub = ec2.create_subnet(VpcId=vpc, CidrBlock="10.0.1.0/24")["Subnet"]["SubnetId"]
    eip = ec2.allocate_address(Domain="vpc")["AllocationId"]
    ami = ec2.describe_images(Owners=["amazon"])["Images"][0]["ImageId"]

    twice("ec2 RunInstances", lambda: ec2.run_instances(ImageId=ami, MinCount=1, MaxCount=1, ClientToken=TOK),
          lambda r: r["Instances"][0]["InstanceId"],
          lambda: sum(len(r["Instances"]) for r in ec2.describe_instances()["Reservations"]))
    twice("ec2 CreateNatGateway", lambda: ec2.create_nat_gateway(SubnetId=sub, AllocationId=eip, ClientToken=TOK),
          lambda r: r["NatGateway"]["NatGatewayId"], lambda: len(ec2.describe_nat_gateways()["NatGateways"]))
    twice("ec2 CreateRouteTable", lambda: ec2.create_route_table(VpcId=vpc, ClientToken=TOK + "rt"),
          lambda r: r["RouteTable"]["RouteTableId"],
          lambda: len(ec2.describe_route_tables(Filters=[{"Name": "vpc-id", "Values": [vpc]}])["RouteTables"]))
    twice("ec2 CreateNetworkAcl", lambda: ec2.create_network_acl(VpcId=vpc, ClientToken=TOK + "acl"),
          lambda r: r["NetworkAcl"]["NetworkAclId"],
          lambda: len(ec2.describe_network_acls(Filters=[{"Name": "vpc-id", "Values": [vpc]}])["NetworkAcls"]))
    twice("ec2 CreateLaunchTemplate", lambda: ec2.create_launch_template(
              LaunchTemplateName="tla-lt", LaunchTemplateData={"ImageId": ami}, ClientToken=TOK + "lt"),
          lambda r: r["LaunchTemplate"]["LaunchTemplateId"],
          lambda: len(ec2.describe_launch_templates()["LaunchTemplates"]))
    twice("ec2 CreateManagedPrefixList", lambda: ec2.create_managed_prefix_list(
              PrefixListName="tla-pl", MaxEntries=5, AddressFamily="IPv4", ClientToken=TOK + "pl"),
          lambda r: r["PrefixList"]["PrefixListId"],
          lambda: len([p for p in ec2.describe_managed_prefix_lists()["PrefixLists"] if p["PrefixListName"] == "tla-pl"]))
    twice("ec2 CreateVolume", lambda: ec2.create_volume(AvailabilityZone=R + "a", Size=1, ClientToken=TOK + "vol"),
          lambda r: r["VolumeId"], lambda: len(ec2.describe_volumes()["Volumes"]))
    twice("ec2 CreateNetworkInterface", lambda: ec2.create_network_interface(SubnetId=sub, ClientToken=TOK + "eni"),
          lambda r: r["NetworkInterface"]["NetworkInterfaceId"],
          lambda: len(ec2.describe_network_interfaces(Filters=[{"Name": "subnet-id", "Values": [sub]}])["NetworkInterfaces"]))

    efs = boto3.client("efs", region_name=R)
    twice("efs CreateFileSystem", lambda: efs.create_file_system(CreationToken=TOK),
          lambda r: r["FileSystemId"], lambda: len(efs.describe_file_systems()["FileSystems"]))
    fs = efs.describe_file_systems()["FileSystems"][0]["FileSystemId"]
    twice("efs CreateAccessPoint", lambda: efs.create_access_point(FileSystemId=fs, ClientToken=TOK),
          lambda r: r["AccessPointId"], lambda: len(efs.describe_access_points()["AccessPoints"]))

    amp = boto3.client("amp", region_name=R)
    twice("amp CreateWorkspace", lambda: amp.create_workspace(alias="tla", clientToken=TOK),
          lambda r: r["workspaceId"], lambda: len(amp.list_workspaces()["workspaces"]))

    emrc = boto3.client("emr-containers", region_name=R)
    twice("emr-containers CreateVirtualCluster", lambda: emrc.create_virtual_cluster(
              name="tla", containerProvider={"type": "EKS", "id": "c", "info": {"eksInfo": {"namespace": "n"}}},
              clientToken=TOK),
          lambda r: r["id"], lambda: len(emrc.list_virtual_clusters()["virtualClusters"]))

    eks = boto3.client("eks", region_name=R)
    role = "arn:aws:iam::123456789012:role/eks"
    twice("eks CreateCluster", lambda: eks.create_cluster(
              name="tla", roleArn=role, resourcesVpcConfig={"subnetIds": [sub]}, clientRequestToken=TOK),
          lambda r: r["cluster"]["arn"], lambda: len(eks.list_clusters()["clusters"]))
    twice("eks CreateNodegroup", lambda: eks.create_nodegroup(
              clusterName="tla", nodegroupName="ng", subnets=[sub], nodeRole=role, clientRequestToken=TOK),
          lambda r: r["nodegroup"]["nodegroupArn"], lambda: len(eks.list_nodegroups(clusterName="tla")["nodegroups"]))

    sm = boto3.client("secretsmanager", region_name=R)
    tok32 = "a" * 32
    twice("secretsmanager CreateSecret", lambda: sm.create_secret(Name="tla", SecretString="v", ClientRequestToken=tok32),
          lambda r: (r["ARN"], r["VersionId"]), lambda: len(sm.list_secrets()["SecretList"]))

    mq = boto3.client("mq", region_name=R)
    twice("mq CreateBroker", lambda: mq.create_broker(
              BrokerName="tla", EngineType="ACTIVEMQ", EngineVersion="5.17.6", HostInstanceType="mq.t3.micro",
              DeploymentMode="SINGLE_INSTANCE", PubliclyAccessible=False, AutoMinorVersionUpgrade=True,
              Users=[{"Username": "u", "Password": "passwordpassword"}], CreatorRequestId=TOK),
          lambda r: r["BrokerId"], lambda: len(mq.list_brokers()["BrokerSummaries"]))

    ssm = boto3.client("ssm", region_name=R)
    twice("ssm CreatePatchBaseline", lambda: ssm.create_patch_baseline(Name="tla", ClientToken=TOK),
          lambda r: r["BaselineId"], lambda: len([b for b in ssm.describe_patch_baselines()["BaselineIdentities"] if b["BaselineName"] == "tla"]))
    twice("ssm CreateMaintenanceWindow", lambda: ssm.create_maintenance_window(
              Name="tla", Schedule="rate(1 day)", Duration=2, Cutoff=1, AllowUnassociatedTargets=True, ClientToken=TOK),
          lambda r: r["WindowId"], lambda: len(ssm.describe_maintenance_windows()["WindowIdentities"]))

    athena = boto3.client("athena", region_name=R)
    twice("athena CreateNamedQuery", lambda: athena.create_named_query(
              Name="tla", Database="db", QueryString="select 1", ClientRequestToken=tok32),
          lambda r: r["NamedQueryId"], lambda: len(athena.list_named_queries()["NamedQueryIds"]))

    osl = boto3.client("opensearchserverless", region_name=R)
    twice("opensearchserverless CreateCollection", lambda: osl.create_collection(name="tla", clientToken=TOK),
          lambda r: r["createCollectionDetail"]["id"], lambda: len(osl.list_collections()["collectionSummaries"]))

    sched = boto3.client("scheduler", region_name=R)
    twice("scheduler CreateSchedule", lambda: sched.create_schedule(
              Name="tla", ScheduleExpression="rate(1 day)", FlexibleTimeWindow={"Mode": "OFF"},
              Target={"Arn": "arn:aws:sqs:us-east-1:123456789012:q", "RoleArn": role}, ClientToken=TOK),
          lambda r: r["ScheduleArn"], lambda: len(sched.list_schedules()["Schedules"]))

    sd = boto3.client("servicediscovery", region_name=R)
    twice("servicediscovery CreateHttpNamespace", lambda: sd.create_http_namespace(Name="tla", CreatorRequestId=TOK),
          lambda r: r["OperationId"], lambda: len(sd.list_namespaces()["Namespaces"]))

    route53 = boto3.client("route53", region_name=R)
    twice("route53 CreateHostedZone", lambda: route53.create_hosted_zone(Name="tla.example.com", CallerReference=TOK),
          lambda r: r["HostedZone"]["Id"], lambda: len(route53.list_hosted_zones()["HostedZones"]))

    acm = boto3.client("acm", region_name=R)
    twice("acm RequestCertificate", lambda: acm.request_certificate(DomainName="tla.example.com", IdempotencyToken="tlatok"),
          lambda r: r["CertificateArn"], lambda: len(acm.list_certificates()["CertificateSummaryList"]))

    cf = boto3.client("cloudfront", region_name=R)
    dist = {"CallerReference": TOK, "Comment": "", "Enabled": False,
            "Origins": {"Quantity": 1, "Items": [{"Id": "o", "DomainName": "example.com",
                                                   "CustomOriginConfig": {"HTTPPort": 80, "HTTPSPort": 443, "OriginProtocolPolicy": "https-only"}}]},
            "DefaultCacheBehavior": {"TargetOriginId": "o", "ViewerProtocolPolicy": "allow-all", "MinTTL": 0,
                                     "ForwardedValues": {"QueryString": False, "Cookies": {"Forward": "none"}}}}
    twice("cloudfront CreateDistribution", lambda: cf.create_distribution(DistributionConfig=dist),
          lambda r: r["Distribution"]["Id"], lambda: cf.list_distributions()["DistributionList"].get("Quantity"))


main()
w = max(len(r[0]) for r in rows)
for name, verdict, n in rows:
    print(f"{name:<{w}}  {verdict:<45} resources after: {n}")
