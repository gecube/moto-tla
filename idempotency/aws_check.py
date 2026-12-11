"""The same Create sent twice with the same idempotency token, on AWS.
Cheap resources only; everything created is deleted at the end.

  AWS_PROFILE=... python -I aws_check.py
"""
import time, uuid
import boto3

R = "us-east-1"
tok = "tla-" + uuid.uuid4().hex[:20]
cleanup = []


def twice(name, call, ident):
    res = []
    for _ in range(2):
        try:
            res.append(ident(call()))
        except Exception as e:  # noqa: BLE001
            res.append("error " + (getattr(e, "response", {}).get("Error", {}).get("Code") or type(e).__name__))
    a, b = res
    print(f"{name:<34} first={a} second={b} -> {'same' if a == b else 'DIFFERENT'}", flush=True)
    return [x for x in res if not str(x).startswith("error")]


ec2 = boto3.client("ec2", region_name=R)
vpc = ec2.describe_vpcs(Filters=[{"Name": "is-default", "Values": ["true"]}])["Vpcs"][0]["VpcId"]
ami = ec2.describe_images(Owners=["amazon"], Filters=[{"Name": "name", "Values": ["al2023-ami-2023*-x86_64"]}])["Images"][0]["ImageId"]
athena = boto3.client("athena", region_name=R)
ssm = boto3.client("ssm", region_name=R)
sd = boto3.client("servicediscovery", region_name=R)
amp = boto3.client("amp", region_name=R)
try:
    for i in twice("ec2 CreateRouteTable", lambda: ec2.create_route_table(VpcId=vpc, ClientToken=tok + "rt"),
                   lambda r: r["RouteTable"]["RouteTableId"]):
        cleanup.append(lambda i=i: ec2.delete_route_table(RouteTableId=i))
    for i in twice("ec2 CreateNetworkAcl", lambda: ec2.create_network_acl(VpcId=vpc, ClientToken=tok + "acl"),
                   lambda r: r["NetworkAcl"]["NetworkAclId"]):
        cleanup.append(lambda i=i: ec2.delete_network_acl(NetworkAclId=i))
    for i in twice("ec2 CreateLaunchTemplate", lambda: ec2.create_launch_template(
            LaunchTemplateName=tok, LaunchTemplateData={"ImageId": ami}, ClientToken=tok + "lt"),
            lambda r: r["LaunchTemplate"]["LaunchTemplateId"]):
        cleanup.append(lambda i=i: ec2.delete_launch_template(LaunchTemplateId=i))
    for i in twice("athena CreateNamedQuery", lambda: athena.create_named_query(
            Name=tok, Database="default", QueryString="select 1", ClientRequestToken=tok + "x" * 8),
            lambda r: r["NamedQueryId"]):
        cleanup.append(lambda i=i: athena.delete_named_query(NamedQueryId=i))
    for i in twice("ssm CreateMaintenanceWindow", lambda: ssm.create_maintenance_window(
            Name=tok, Schedule="rate(7 days)", Duration=1, Cutoff=0, AllowUnassociatedTargets=False, ClientToken=tok),
            lambda r: r["WindowId"]):
        cleanup.append(lambda i=i: ssm.delete_maintenance_window(WindowId=i))
    for i in twice("ssm CreatePatchBaseline", lambda: ssm.create_patch_baseline(Name=tok, ClientToken=tok),
                   lambda r: r["BaselineId"]):
        cleanup.append(lambda i=i: ssm.delete_patch_baseline(BaselineId=i))
    ops = twice("servicediscovery CreateHttpNamespace", lambda: sd.create_http_namespace(Name=tok, CreatorRequestId=tok),
                lambda r: r["OperationId"])
    for i in twice("amp CreateWorkspace", lambda: amp.create_workspace(alias=tok, clientToken=tok),
                   lambda r: r["workspaceId"]):
        cleanup.append(lambda i=i: amp.delete_workspace(workspaceId=i))
    time.sleep(10)
    for ns in sd.list_namespaces()["Namespaces"]:
        if ns["Name"] == tok:
            cleanup.append(lambda i=ns["Id"]: sd.delete_namespace(Id=i))
finally:
    for c in cleanup:
        try:
            c()
        except Exception as e:  # noqa: BLE001
            print("cleanup:", e)
    print("cleanup done:", len(cleanup), "deletes")
