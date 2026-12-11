---------------------------- MODULE SqsFifo ----------------------------
(***************************************************************************)
(* An SQS FIFO queue with one producer and several consumers.             *)
(*                                                                         *)
(* The producer sends logical messages, each with a group and a           *)
(* deduplication id, and may send any of them again (a retry after a lost  *)
(* acknowledgement).  Consumers receive one message per call, may long     *)
(* poll, delete with the receipt handle they got, and may stall past the   *)
(* visibility timeout.  The whole behaviour fits in one 5-minute           *)
(* deduplication interval.                                                 *)
(*                                                                         *)
(* With every flag FALSE the queue follows the AWS documentation:          *)
(*  - ReceiveMessage: "While messages with a particular MessageGroupId are *)
(*    invisible, no more messages belonging to the same MessageGroupId are *)
(*    returned until the visibility timeout expires."                      *)
(*  - SendMessage: messages with an already sent MessageDeduplicationId    *)
(*    "are accepted successfully but aren't delivered during the 5-minute  *)
(*    deduplication interval", and SQS "continues to keep track of the     *)
(*    message deduplication ID even after the message is received and      *)
(*    deleted".                                                            *)
(*  - DeduplicationScope = messageGroup: deduplication per message group.  *)
(*  - DeleteMessage: "you must provide the most recently received          *)
(*    ReceiptHandle for the message (otherwise, the request succeeds, but  *)
(*    the message will not be deleted)".                                   *)
(*                                                                         *)
(* Each flag switches one piece to what moto 5.2.7 does                    *)
(* (moto/sqs/models.py at 198484c):                                        *)
(*  StaleGroups   ReceiveMessage takes the set of busy groups once, when   *)
(*                the call starts (L1001), and a long poll keeps using it. *)
(*  DedupPresent  add_message compares the deduplication id only with the  *)
(*                messages still in the queue (L562-L570).                 *)
(*  IgnoreScope   the deduplication key is the id alone, whatever the      *)
(*                DeduplicationScope.                                      *)
(*  AnyHandle     delete_message deletes a message that ever had the       *)
(*                handle (L613-L628).                                      *)
(***************************************************************************)
EXTENDS Naturals, Sequences, FiniteSets

CONSTANTS
    Scenario,       \* which messages the producer sends, see Sends
    Consumers,
    Scope,          \* "queue" or "messageGroup"
    MaxResend,      \* how many times the producer may send one message again
    MaxRecv,        \* bound on ReceiveMessage results, to keep the model finite
    StaleGroups, DedupPresent, IgnoreScope, AnyHandle

\* The producer's messages, in order: [g |-> group, d |-> deduplication id].
Sends ==
    CASE Scenario = "group"  -> <<[g |-> "G", d |-> "d1"], [g |-> "G", d |-> "d2"]>>
      [] Scenario = "resend" -> <<[g |-> "G", d |-> "d1"]>>
      [] Scenario = "scope"  -> <<[g |-> "G1", d |-> "x"], [g |-> "G2", d |-> "x"]>>

Logical == 1..Len(Sends)
None == <<0, 0>>

VARIABLES
    q,      \* stored copies: [m |-> logical msg, st |-> "vis"|"fly"|"del",
            \*                 h |-> current receipt handle, by |-> handle used to delete]
    sent,   \* sent[i]: times message i was sent
    seen,   \* deduplication keys accepted in this interval
    poll,   \* poll[c]: "idle" or "wait"
    snap,   \* snap[c]: the busy groups when c's call started
    hold,   \* hold[c]: <<copy, handle>> c is processing, or None
    nextH   \* next receipt handle

vars == <<q, sent, seen, poll, snap, hold, nextH>>

G(k) == Sends[q[k].m].g
Key(i) == IF Scope = "messageGroup" /\ ~IgnoreScope
          THEN <<Sends[i].g, Sends[i].d>> ELSE <<"*", Sends[i].d>>

Busy == {G(k) : k \in {k \in 1..Len(q) : q[k].st = "fly"}}

Init ==
    /\ q = << >>
    /\ sent = [i \in Logical |-> 0]
    /\ seen = {}
    /\ poll = [c \in Consumers |-> "idle"]
    /\ snap = [c \in Consumers |-> {}]
    /\ hold = [c \in Consumers |-> None]
    /\ nextH = 1

\* The producer sends message i, or sends it again after a lost acknowledgement.
Duplicate(i) ==
    IF DedupPresent
    THEN \E k \in 1..Len(q) : q[k].st # "del" /\ Key(q[k].m) = Key(i)
    ELSE Key(i) \in seen

Send(i) ==
    /\ sent[i] <= MaxResend
    /\ \A j \in 1..(i-1) : sent[j] > 0
    /\ sent' = [sent EXCEPT ![i] = @ + 1]
    /\ IF Duplicate(i)
       THEN UNCHANGED <<q, seen>>
       ELSE /\ q' = Append(q, [m |-> i, st |-> "vis", h |-> 0, by |-> 0])
            /\ seen' = seen \cup {Key(i)}
    /\ UNCHANGED <<poll, snap, hold, nextH>>

\* Consumer c starts a ReceiveMessage call; with WaitTimeSeconds it waits.
StartPoll(c) ==
    /\ poll[c] = "idle"
    /\ hold[c] = None
    /\ poll' = [poll EXCEPT ![c] = "wait"]
    /\ snap' = [snap EXCEPT ![c] = Busy]
    /\ UNCHANGED <<q, sent, seen, hold, nextH>>

\* The call returns the first visible copy whose group is not busy.  AWS
\* looks at the groups now, moto at the set it took when the call started.
BusyFor(c) == IF StaleGroups THEN snap[c] ELSE Busy
Eligible(c) == {k \in 1..Len(q) : q[k].st = "vis" /\ G(k) \notin BusyFor(c)}
First(S) == CHOOSE k \in S : \A j \in S : k <= j

\* AWS may return any group's next message; moto walks the queue in order.
GroupHead(k) == \A j \in 1..(k-1) : G(j) = G(k) => q[j].st = "del"

Receive(c) ==
    /\ poll[c] = "wait"
    /\ nextH <= MaxRecv
    /\ \E k \in Eligible(c) :
       /\ IF StaleGroups THEN k = First(Eligible(c)) ELSE GroupHead(k)
       /\ q' = [q EXCEPT ![k].st = "fly", ![k].h = nextH]
       /\ hold' = [hold EXCEPT ![c] = <<k, nextH>>]
    /\ nextH' = nextH + 1
    /\ poll' = [poll EXCEPT ![c] = "idle"]
    /\ UNCHANGED <<sent, seen, snap>>

\* The call ends empty (the wait time is over).
Timeout(c) ==
    /\ poll[c] = "wait"
    /\ poll' = [poll EXCEPT ![c] = "idle"]
    /\ UNCHANGED <<q, sent, seen, snap, hold, nextH>>

\* A consumer stalls past the visibility timeout: the copy is visible again,
\* and the consumer still processes it with its old handle.
Expire(k) ==
    /\ q[k].st = "fly"
    /\ q' = [q EXCEPT ![k].st = "vis"]
    /\ UNCHANGED <<sent, seen, poll, snap, hold, nextH>>

Stall == \E k \in 1..Len(q) : Expire(k)

\* Consumer c finishes and calls DeleteMessage with its handle.
Delete(c) ==
    /\ hold[c] # None
    /\ LET k == hold[c][1]
           h == hold[c][2]
           ok == q[k].st # "del" /\ (AnyHandle \/ q[k].h = h)
       IN q' = IF ok THEN [q EXCEPT ![k].st = "del", ![k].by = h] ELSE q
    /\ hold' = [hold EXCEPT ![c] = None]
    /\ UNCHANGED <<sent, seen, poll, snap, nextH>>

Next ==
    \/ \E i \in Logical : Send(i)
    \/ \E c \in Consumers : StartPoll(c) \/ Receive(c) \/ Timeout(c) \/ Delete(c)
    \/ Stall

Spec == Init /\ [][Next]_vars

-----------------------------------------------------------------------------
(* What the documentation promises.                                        *)

\* c processes a copy and nobody took it over: its handle is the current one
\* and the copy has not become visible again.
Live(c) == hold[c] # None /\ q[hold[c][1]].h = hold[c][2]
                          /\ q[hold[c][1]].st # "vis"

\* "Messages within the same message group are always processed one at a
\* time": two consumers never process live copies of one group.
GroupExclusive ==
    \A c1, c2 \in Consumers :
        (c1 # c2 /\ Live(c1) /\ Live(c2)) => G(hold[c1][1]) # G(hold[c2][1])

\* A copy is handed out only after every earlier copy of its group is deleted.
GroupOrder ==
    \A k \in 1..Len(q) : q[k].st = "fly" =>
        \A j \in 1..(k-1) : G(j) = G(k) => q[j].st = "del"

\* Within the interval a message is stored at most once, however often it is
\* sent and whether or not the first copy was already deleted.
NoDuplicate ==
    \A k, j \in 1..Len(q) : k # j => q[k].m # q[j].m

\* A sent message is stored unless a message with the same key (the same
\* group too, for DeduplicationScope messageGroup) came first.
NoLoss ==
    \A i \in Logical : sent[i] > 0 =>
        \E k \in 1..Len(q) :
            /\ Sends[q[k].m].d = Sends[i].d
            /\ (Scope = "messageGroup" => Sends[q[k].m].g = Sends[i].g)

\* A copy is deleted only with its most recent receipt handle.
DeleteCurrent ==
    \A k \in 1..Len(q) : q[k].st = "del" => q[k].by = q[k].h

=============================================================================
