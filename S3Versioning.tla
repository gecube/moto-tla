---------------------------- MODULE S3Versioning ----------------------------
(***************************************************************************)
(* One S3 key in one bucket: the versioning state of the bucket and the   *)
(* versions of the key, oldest first.  Each version is an object or a     *)
(* delete marker, with the version id "null" or a unique number.          *)
(*                                                                         *)
(* With every flag FALSE the bucket follows the AWS documentation:         *)
(*  - PutBucketVersioning: Enabled, "All objects added to the bucket       *)
(*    receive a unique version ID"; Suspended, "All objects added to the   *)
(*    bucket receive the version ID null".                                 *)
(*  - Adding objects to versioning-suspended buckets: an existing null     *)
(*    version is overwritten, "Version 111111 is not overwritten".         *)
(*  - DeleteObject: unversioned, "permanently deletes the object";         *)
(*    enabled, "inserts a delete marker"; suspended, "removes the object   *)
(*    that has a null versionId, if there is one, and inserts a delete     *)
(*    marker".  With versionId: "permanently deletes the version.  If the  *)
(*    object deleted is a delete marker, Amazon S3 sets the response       *)
(*    header x-amz-delete-marker to true."                                 *)
(*  - Deleting objects from versioning-suspended buckets: "Even in a       *)
(*    versioning-suspended bucket, the bucket owner can permanently delete *)
(*    a specified version by including the version ID in the DELETE        *)
(*    request".                                                            *)
(*                                                                         *)
(* Flags: what moto 5.2.7 does (moto/s3/models.py at 198484c).  moto       *)
(* treats only "Enabled" as versioned (FakeBucket.is_versioned):           *)
(*  PutWipes     put_object in a suspended bucket keeps only the new       *)
(*               version (L2373-L2378).  Open PR #10427.                   *)
(*  DelWipes     delete_object without a version in a suspended bucket     *)
(*               pops the key, every version (L2975).  Open PR #10705.     *)
(*  DelVWipes    delete_object WITH a version in a suspended bucket pops   *)
(*               the key too (same branch, L2975).                         *)
(*  MarkerHdr    deleting a delete marker by version sets                  *)
(*               x-amz-delete-marker only when that marker points at       *)
(*               another marker (L2999-L3006).                             *)
(*  PopCrash     popping a key disposes every version, and a delete        *)
(*               marker has no dispose(): AttributeError (utils.py L130-   *)
(*               L133).  Modelled as a crash flag.                         *)
(***************************************************************************)
EXTENDS Naturals, Sequences, FiniteSets

CONSTANTS MaxSteps, PutWipes, DelWipes, DelVWipes, MarkerHdr, PopCrash

Null == 0     \* the version id "null"

VARIABLES
    st,       \* "Unversioned", "Enabled" or "Suspended"
    vs,       \* versions, oldest first: [id |-> Nat, mk |-> BOOLEAN]
    nextId,   \* next unique version id (1, 2, ...)
    made,     \* unique ids ever created
    gone,     \* ids removed by a DeleteObject naming them
    hdr,      \* x-amz-delete-marker of the last DeleteObject with a version: "true" or "none"
    hdrWant,  \* what the documentation says that header is
    crashed,  \* moto raised instead of answering
    steps

vars == <<st, vs, nextId, made, gone, hdr, hdrWant, crashed, steps>>

Ids == {vs[i].id : i \in 1..Len(vs)}
Drop(id) == SelectSeq(vs, LAMBDA v : v.id # id)
HasMarker == \E i \in 1..Len(vs) : vs[i].mk

Init ==
    /\ st = "Unversioned" /\ vs = << >> /\ nextId = 1 /\ made = {} /\ gone = {}
    /\ hdr = "none" /\ hdrWant = "none" /\ crashed = FALSE /\ steps = 0

Step == steps < MaxSteps /\ ~crashed /\ steps' = steps + 1

\* moto pops the key: every version goes, and a marker among them crashes it.
Pop == /\ vs' = << >>
       /\ crashed' = (PopCrash /\ HasMarker)

Enable ==
    /\ Step /\ st' = "Enabled"
    /\ UNCHANGED <<vs, nextId, made, gone, hdr, hdrWant, crashed>>

Suspend ==
    /\ Step /\ st # "Unversioned" /\ st' = "Suspended"
    /\ UNCHANGED <<vs, nextId, made, gone, hdr, hdrWant, crashed>>

Put ==
    /\ Step /\ UNCHANGED <<st, gone, hdr, hdrWant>>
    /\ CASE st = "Enabled" ->
              /\ vs' = Append(vs, [id |-> nextId, mk |-> FALSE])
              /\ nextId' = nextId + 1 /\ made' = made \cup {nextId}
              /\ UNCHANGED crashed
         [] st = "Unversioned" ->
              /\ vs' = << [id |-> Null, mk |-> FALSE] >>
              /\ UNCHANGED <<nextId, made, crashed>>
         [] st = "Suspended" ->
              /\ vs' = IF PutWipes THEN << [id |-> Null, mk |-> FALSE] >>
                       ELSE Append(Drop(Null), [id |-> Null, mk |-> FALSE])
              /\ UNCHANGED <<nextId, made, crashed>>

\* DeleteObject without a version id.
Del ==
    /\ Step /\ UNCHANGED <<st, gone, hdr, hdrWant>>
    /\ CASE st = "Unversioned" ->
              /\ vs' = << >> /\ UNCHANGED <<nextId, made, crashed>>
         [] st = "Enabled" ->
              /\ vs' = Append(vs, [id |-> nextId, mk |-> TRUE])
              /\ nextId' = nextId + 1 /\ made' = made \cup {nextId}
              /\ UNCHANGED crashed
         [] st = "Suspended" ->
              /\ IF DelWipes THEN Pop
                 ELSE /\ vs' = Append(Drop(Null), [id |-> Null, mk |-> TRUE])
                      /\ UNCHANGED crashed
              /\ UNCHANGED <<nextId, made>>

\* DeleteObject naming version id v (present or not).
DelV(v) ==
    /\ Step /\ UNCHANGED <<st, nextId, made>>
    /\ LET isMk == \E i \in 1..Len(vs) : vs[i].id = v /\ vs[i].mk
           idx  == CHOOSE i \in 1..Len(vs) \cup {0} :
                      (i = 0 /\ ~\E j \in 1..Len(vs) : vs[j].id = v) \/ (i > 0 /\ vs[i].id = v)
           overMk == idx > 1 /\ vs[idx - 1].mk
       IN /\ hdrWant' = IF isMk THEN "true" ELSE "none"
          /\ hdr' = IF isMk /\ (~MarkerHdr \/ overMk) THEN "true" ELSE "none"
    /\ IF st = "Suspended" /\ DelVWipes
       THEN Pop
       ELSE /\ vs' = Drop(v) /\ UNCHANGED crashed
    /\ gone' = gone \cup {v}

Next ==
    \/ Enable \/ Suspend \/ Put \/ Del
    \/ \E v \in Ids \cup {Null, nextId} : DelV(v)

Spec == Init /\ [][Next]_vars

-----------------------------------------------------------------------------
(* What the documentation promises.                                        *)

\* At most one null version per key.
NullUnique == Cardinality({i \in 1..Len(vs) : vs[i].id = Null}) <= 1

\* A version with a unique id leaves only through a DeleteObject naming it.
NoLostVersion == \A v \in made : v \in Ids \/ v \in gone

\* Deleting a delete marker by its version id answers x-amz-delete-marker: true.
MarkerHeader == hdr = hdrWant

\* moto answers every request.
NoCrash == ~crashed

=============================================================================
