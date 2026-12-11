# Idempotency tokens on Create, moto 5.2.7

Model: `../Idempotency.tla` (a Create, a lost response, the SDK's retry
with the same token). TLC (`cfg/`, MaxAttempts 3): `aws` passes both
invariants; `IgnoreToken` breaks `NoDuplicate`; `UniqueName` breaks
`RetrySucceeds` (the call made the resource, the caller gets an error).

The SDKs fill in a member marked `idempotencyToken` themselves when the
caller leaves it empty, and send the same value on every retry. So a lost
response (timeout, connection reset) is retried with the same token.

## On moto

`sdk_retry.py`: boto3 with standard retries, through ack-tla's
`repro/proxy.py`, which passes the first attempt to moto and closes the
connection instead of answering. The token is boto3's own.
`sdk-retry-moto-5.2.7.txt`:

| Call | The caller sees | moto made |
|---|---|---|
| ec2 RunInstances, CreateRouteTable, CreateNetworkAcl, CreateNetworkInterface, CreateVolume | success | 2 |
| amp CreateWorkspace | success | 2 |
| ssm CreatePatchBaseline, CreateMaintenanceWindow | success | 2 |
| athena CreateNamedQuery | success | 2 |
| servicediscovery CreateHttpNamespace | success | 2 |
| ec2 CreateLaunchTemplate | InvalidLaunchTemplateName.AlreadyExistsException | 1 |
| ec2 CreateNatGateway | Resource.AlreadyAssociated | 1 |
| eks CreateCluster | ResourceInUseException | 1 |
| scheduler CreateSchedule | ConflictException | 1 |

`probe.py` (in process, the same token twice; `probe-moto-5.2.7.txt`)
adds: ec2 CreateManagedPrefixList, efs CreateAccessPoint, mq CreateBroker
(two brokers with the same name), route53 CreateHostedZone (the same
CallerReference twice gives two zones) make a second resource; eks
CreateNodegroup, emr-containers CreateVirtualCluster fail on the second.
Same as AWS: secretsmanager CreateSecret, acm RequestCertificate (same
resource), efs CreateFileSystem (`FileSystemAlreadyExists`, documented),
cloudfront CreateDistribution (`DistributionAlreadyExists`, documented).
route53 through the proxy: moto answers 404 to a forwarded
CreateHostedZone, so it is only in `probe.py`.

## What AWS documents

- EC2 ([Ensuring idempotency](https://docs.aws.amazon.com/ec2/latest/devguide/ec2-api-idempotency.html)):
  "If you retry a request that completed successfully using the same client
  token and the same parameters, the retry succeeds without performing any
  further actions." All eight EC2 calls above are in its list of calls
  idempotent with a client token.
- Athena [CreateNamedQuery](https://docs.aws.amazon.com/athena/latest/APIReference/API_CreateNamedQuery.html):
  "If another CreateNamedQuery request is received, the same response is
  returned and another query is not created."
- Route 53 [CreateHostedZone](https://docs.aws.amazon.com/Route53/latest/APIReference/API_CreateHostedZone.html):
  CallerReference "allows failed CreateHostedZone requests to be retried
  without the risk of executing the operation twice"; HostedZoneAlreadyExists
  "when a hosted zone has already been created with the specified
  CallerReference".
- Cloud Map [CreateHttpNamespace](https://docs.aws.amazon.com/cloud-map/latest/api/API_CreateHttpNamespace.html):
  CreatorRequestId "allows failed CreateHttpNamespace requests to be
  retried without the risk of running the operation twice".
- SSM [CreatePatchBaseline](https://docs.aws.amazon.com/systems-manager/latest/APIReference/API_CreatePatchBaseline.html),
  [CreateMaintenanceWindow](https://docs.aws.amazon.com/systems-manager/latest/APIReference/API_CreateMaintenanceWindow.html):
  "User-provided idempotency token", with IdempotentParameterMismatch "when
  an idempotent operation is retried and the parameters don't match".
- AMP [CreateWorkspace](https://docs.aws.amazon.com/prometheus/latest/APIReference/API_CreateWorkspace.html),
  EKS [CreateCluster](https://docs.aws.amazon.com/eks/latest/APIReference/API_CreateCluster.html),
  Scheduler [CreateSchedule](https://docs.aws.amazon.com/scheduler/latest/APIReference/API_CreateSchedule.html),
  EFS [CreateAccessPoint](https://docs.aws.amazon.com/efs/latest/ug/API_CreateAccessPoint.html):
  only "to ensure the idempotency of the request" / "idempotent creation";
  what a retry returns is not spelled out.

## Real trigger

Any SDK retry after a lost response: a timeout, a connection reset, a
proxy or a fault injector in front of moto (ack-tla's stand is one). On
AWS the retry returns the first resource; on moto the caller gets one ID
and a second resource exists, or the caller gets an AlreadyExists /
ResourceInUse error for a call that succeeded. For ACK controllers the
second case matters: an AlreadyExists on Create is handled as terminal.
ack-tla's published findings do not depend on this: its lost responses
were on CreateRole, PublishVersion, CreateAccount and CreateKey, none of
which has a token.

## Upstream

`gh search issues --repo getmoto/moto` ("ClientToken idempotency",
"idempotency token", "IdempotentParameterMismatch", "CallerReference",
"clientToken duplicate"): nothing about it.

## Measured on AWS

`aws_check.py` (`aws-check.txt`, us-east-1, 11.12.2026): each Create sent
twice with the same token returns the same resource: ec2 CreateRouteTable,
CreateNetworkAcl, CreateLaunchTemplate (no AlreadyExists), athena
CreateNamedQuery, ssm CreateMaintenanceWindow, servicediscovery
CreateHttpNamespace (the same operation id), amp CreateWorkspace. moto
makes a second resource for six of them and fails CreateLaunchTemplate.
ssm CreatePatchBaseline was not measured (the script's parameters failed
validation). Everything was deleted; a check afterwards found nothing left.
Not measured: eks CreateCluster, scheduler CreateSchedule, RunInstances,
CreateVolume, CreateNetworkInterface, CreateNatGateway, route53, efs, mq.
