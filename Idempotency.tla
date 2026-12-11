---------------------------- MODULE Idempotency ----------------------------
(***************************************************************************)
(* A Create call with an idempotency token, a lost response and the SDK's  *)
(* retry.  The SDK fills the token in once and sends it again on every     *)
(* attempt.                                                                *)
(*                                                                         *)
(* AWS (both flags FALSE), e.g. EC2: "If you retry a request that          *)
(* completed successfully using the same client token and the same         *)
(* parameters, the retry succeeds without performing any further actions." *)
(* (ec2/latest/devguide/ec2-api-idempotency.html); Athena CreateNamedQuery: *)
(* "If another CreateNamedQuery request is received, the same response is  *)
(* returned and another query is not created."; Route 53 CreateHostedZone: *)
(* HostedZoneAlreadyExists "when a hosted zone has already been created    *)
(* with the specified CallerReference".                                    *)
(*                                                                         *)
(* moto 5.2.7:                                                             *)
(*  IgnoreToken   every attempt creates a resource (RunInstances,          *)
(*                CreateRouteTable, amp CreateWorkspace, ...).             *)
(*  UniqueName    the resource has a unique name, and a second attempt     *)
(*                with the same token fails with AlreadyExists or          *)
(*                ResourceInUse (CreateLaunchTemplate, eks CreateCluster,  *)
(*                scheduler CreateSchedule).                               *)
(***************************************************************************)
EXTENDS Naturals

CONSTANTS MaxAttempts, IgnoreToken, UniqueName

VARIABLES
    attempts,   \* attempts the SDK has sent
    pending,    \* an attempt reached the server and its answer is in flight
    created,    \* resources the server made for this call
    answer,     \* what the caller ends with: "none", "ok", "error", "gaveup"
    tokenSeen   \* the server has seen the token

vars == <<attempts, pending, created, answer, tokenSeen>>

Init == attempts = 0 /\ pending = FALSE /\ created = 0 /\ answer = "none" /\ tokenSeen = FALSE

\* An attempt reaches the server; what the server does with it.
Serve ==
    /\ answer = "none" /\ ~pending /\ attempts < MaxAttempts
    /\ attempts' = attempts + 1
    /\ pending' = TRUE
    /\ IF ~tokenSeen \/ IgnoreToken
       THEN created' = created + 1
       ELSE created' = created
    /\ tokenSeen' = TRUE
    /\ UNCHANGED answer

\* moto with a unique name: the repeated attempt fails instead.
ServeConflict ==
    /\ UniqueName /\ ~IgnoreToken
    /\ answer = "none" /\ ~pending /\ attempts < MaxAttempts /\ tokenSeen
    /\ attempts' = attempts + 1
    /\ answer' = "error"
    /\ UNCHANGED <<pending, created, tokenSeen>>

\* The answer arrives, or the connection is reset and the SDK retries.
Answer == pending /\ answer' = "ok" /\ pending' = FALSE /\ UNCHANGED <<attempts, created, tokenSeen>>
Lose == pending /\ pending' = FALSE /\ UNCHANGED <<attempts, created, answer, tokenSeen>>
GiveUp == /\ answer = "none" /\ ~pending /\ attempts = MaxAttempts
          /\ answer' = "gaveup" /\ UNCHANGED <<attempts, pending, created, tokenSeen>>

ServeAws == Serve /\ ~(UniqueName /\ ~IgnoreToken /\ tokenSeen)

Next == ServeAws \/ ServeConflict \/ Answer \/ Lose \/ GiveUp

Spec == Init /\ [][Next]_vars

\* One logical Create makes at most one resource.
NoDuplicate == created <= 1

\* A Create that made its resource ends in success for the caller, unless
\* the SDK ran out of attempts.
RetrySucceeds == (answer = "error") => created = 0
=============================================================================
