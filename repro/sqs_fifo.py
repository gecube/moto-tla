"""The SqsFifo.tla counterexamples, run against moto or AWS.

  python -I sqs_fifo.py --endpoint http://127.0.0.1:15000 [--runs N] [names]
  AWS_PROFILE=... python -I sqs_fifo.py --aws [--runs N] [names]

Each scenario prints one line per run with what it saw; the queues it
creates are deleted at the end.
"""
import argparse, threading, time, uuid
import boto3

ap = argparse.ArgumentParser()
ap.add_argument("--endpoint")
ap.add_argument("--aws", action="store_true")
ap.add_argument("--runs", type=int, default=1)
ap.add_argument("names", nargs="*")
args = ap.parse_args()
if args.aws:
    sqs = boto3.client("sqs", region_name="us-east-1")
else:
    sqs = boto3.client("sqs", endpoint_url=args.endpoint, region_name="us-east-1",
                       aws_access_key_id="x", aws_secret_access_key="x")
VIS = 2          # short visibility timeout for the "stalled consumer" steps
STALL = VIS + 1.5
made = []


def fifo(**attrs):
    a = {"FifoQueue": "true"}
    a.update(attrs)
    url = sqs.create_queue(QueueName=f"tla-{uuid.uuid4().hex[:10]}.fifo", Attributes=a)["QueueUrl"]
    made.append(url)
    return url


def send(q, body, group, dedup):
    sqs.send_message(QueueUrl=q, MessageBody=body, MessageGroupId=group,
                     MessageDeduplicationId=dedup)


def recv(q, n=1, wait=0, vis=30):
    r = sqs.receive_message(QueueUrl=q, MaxNumberOfMessages=n, WaitTimeSeconds=wait,
                            VisibilityTimeout=vis)
    return r.get("Messages", [])


def delete(q, handle):
    """DeleteMessage; returns "ok" or the error code and message."""
    try:
        sqs.delete_message(QueueUrl=q, ReceiptHandle=handle)
        return "ok"
    except sqs.exceptions.ClientError as e:
        return f"{e.response['Error']['Code']} ({e.response['Error']['Message'].rsplit('Reason: ', 1)[-1]})"


def group_longpoll():
    """GroupExclusive with StaleGroups: two consumers long poll an empty queue,
    then m1 and m2 of group G arrive."""
    q = fifo()
    got = {}

    def consumer(name):
        got[name] = [m["Body"] for m in recv(q, wait=10)]

    ts = [threading.Thread(target=consumer, args=(n,)) for n in ("B", "C")]
    for t in ts:
        t.start()
    time.sleep(2)
    sqs.send_message_batch(QueueUrl=q, Entries=[
        {"Id": "1", "MessageBody": "m1", "MessageGroupId": "G", "MessageDeduplicationId": "d1"},
        {"Id": "2", "MessageBody": "m2", "MessageGroupId": "G", "MessageDeduplicationId": "d2"}])
    for t in ts:
        t.join()
    bad = all(got.values())
    return bad, f"B={got['B']} C={got['C']}"


def group_shortpoll():
    """Control: the same two receives, one after the other, without waiting."""
    q = fifo()
    send(q, "m1", "G", "d1")
    send(q, "m2", "G", "d2")
    a, b = [m["Body"] for m in recv(q)], [m["Body"] for m in recv(q)]
    return bool(a and b), f"first={a} second={b}"


def resend_after_delete():
    """NoDuplicate with DedupPresent: m1 is received and deleted, then sent
    again with the same deduplication id (a retry after a lost acknowledgement)."""
    q = fifo()
    send(q, "m1", "G", "d1")
    m = recv(q)[0]
    sqs.delete_message(QueueUrl=q, ReceiptHandle=m["ReceiptHandle"])
    send(q, "m1", "G", "d1")
    again = [m["Body"] for m in recv(q, wait=1)]
    return bool(again), f"after the resend: {again}"


def scope_group():
    """NoLoss with IgnoreScope: DeduplicationScope messageGroup, the same
    deduplication id in groups G1 and G2."""
    q = fifo(DeduplicationScope="messageGroup", FifoThroughputLimit="perMessageGroupId")
    send(q, "for G1", "G1", "x")
    send(q, "for G2", "G2", "x")
    got = sorted(m["Body"] for m in recv(q, n=10, wait=1))
    return len(got) < 2, f"received {got}"


def stale_delete():
    """DeleteCurrent with AnyHandle: B stalls past the visibility timeout, C
    receives m1, B deletes with its old handle, C does not finish."""
    q = fifo()
    send(q, "m1", "G", "d1")
    hb = recv(q, vis=VIS)[0]["ReceiptHandle"]
    time.sleep(STALL)
    hc = recv(q, vis=VIS)
    late = delete(q, hb)
    time.sleep(STALL)
    again = [m["Body"] for m in recv(q, wait=1)]
    return not again, (f"C got {[m['Body'] for m in hc]}; B's late delete: {late}; "
                       f"after C's timeout: {again or 'nothing'}")


def stale_delete_group():
    """GroupExclusive with AnyHandle (the model's trace): as above, then B
    receives again while C still processes m1."""
    q = fifo()
    send(q, "m1", "G", "d1")
    send(q, "m2", "G", "d2")
    hb = recv(q, vis=VIS)[0]["ReceiptHandle"]
    time.sleep(STALL)
    c = [m["Body"] for m in recv(q, vis=30)]
    late = delete(q, hb)
    b2 = [m["Body"] for m in recv(q, wait=1)]
    return bool(c and b2), f"C={c} B's late delete: {late}; B again={b2}"


ALL = [group_longpoll, group_shortpoll, resend_after_delete, scope_group,
       stale_delete, stale_delete_group]
try:
    for f in ALL:
        if args.names and f.__name__ not in args.names:
            continue
        hits = 0
        for i in range(args.runs):
            bad, what = f()
            hits += bad
            print(f"{f.__name__:<20} run {i + 1}: {'DIFFERS' if bad else 'as documented'}  {what}",
                  flush=True)
        print(f"{f.__name__:<20} {hits}/{args.runs} differ from the documentation", flush=True)
finally:
    for url in made:
        try:
            sqs.delete_queue(QueueUrl=url)
        except Exception as e:  # noqa: BLE001
            print("cleanup", url.rsplit("/", 1)[-1], e)
