----------------------------- MODULE Paginator -----------------------------
(***************************************************************************)
(* A client lists a collection page by page while items are deleted or    *)
(* added between its page requests.                                        *)
(*                                                                         *)
(* The server keeps the items in a fixed order (here: by value).  The      *)
(* client asks for a page, gets up to Size items and a token, and asks     *)
(* again with the token until there is none.  Between two requests:        *)
(*  - Own:    the client deletes every item of the page it just got (the   *)
(*            usual "empty the account" loop, and what boto3's batch       *)
(*            actions such as bucket.object_versions.delete() do);         *)
(*  - Other:  another client deletes one item;                             *)
(*  - Insert: another client adds one item that sorts before the others.   *)
(*                                                                         *)
(* What a caller relies on: the listing finishes without an error, returns *)
(* every item that was there from start to end exactly once, and does not  *)
(* stop before it has returned them.  AWS documents tokens only as "where  *)
(* the next call should start"; nothing says a delete invalidates one.     *)
(*                                                                         *)
(* Token strategies:                                                       *)
(*  position   the token is a position in the order (the last value        *)
(*             returned); the next page starts after it whether or not     *)
(*             that item still exists.  S3 ListObjects Marker in moto      *)
(*             (and in S3: "Marker can be any key in the bucket").         *)
(*  next_item  the token names the first item of the next page; the next   *)
(*             page starts at that item.  moto's opaque @paginate token    *)
(*             (moto/utilities/paginator.py), used by PaginatedResult.     *)
(*  last_item  the token names the last item returned; the next page      *)
(*             starts after it.  moto's "marker" strategy (autoscaling on  *)
(*             master), DynamoDB ListTables, S3 ListObjectVersions with    *)
(*             VersionIdMarker.                                            *)
(*  offset     the token is an index into the list.  SSM                   *)
(*             GetParametersByPath, Secrets Manager ListSecrets.           *)
(* Missing: what next_item / last_item do when the named item is gone:     *)
(*  "error" (InvalidToken, InvalidMarkerException, a 500) or "end" (an     *)
(*  empty page without a token: the listing silently stops).               *)
(***************************************************************************)
EXTENDS Naturals, Sequences, FiniteSets

CONSTANTS Initial, NewItem, Size, Strategy, Missing, Own, Other, Insert

VARIABLES
    live,      \* the items on the server
    phase,     \* "ask", "got" (page received, own deletes pending), "done", "error"
    tok,       \* the token; 0 = first request
    more,      \* whether the last response carried a token
    page,      \* the last page
    seen,      \* everything returned so far, in order
    gone,      \* items deleted before the client saw them
    budget     \* other deletes / inserts left

vars == <<live, phase, tok, more, page, seen, gone, budget>>

\* The server's order: the live items sorted by value.
RECURSIVE SortSet(_)
SortSet(S) == IF S = {} THEN << >>
              ELSE LET m == CHOOSE x \in S : \A y \in S : x <= y
                   IN <<m>> \o SortSet(S \ {m})

L == SortSet(live)
Idx(x) == CHOOSE i \in 1..Len(L) : L[i] = x
Sub(s, from, n) == IF from > Len(s) THEN << >>
                   ELSE SubSeq(s, from, IF from + n - 1 > Len(s) THEN Len(s) ELSE from + n - 1)
Range(s) == {s[i] : i \in 1..Len(s)}
Min(a, b) == IF a < b THEN a ELSE b

Init ==
    /\ live = Initial
    /\ phase = "ask"
    /\ tok = 0
    /\ more = FALSE
    /\ page = << >>
    /\ seen = << >>
    /\ gone = {}
    /\ budget = 1

\* The start index of the next page, or 0 if the token's item is gone.
Start ==
    IF tok = 0 THEN 1
    ELSE CASE Strategy = "position"  -> Cardinality({x \in live : x <= tok}) + 1
           [] Strategy = "next_item" -> IF tok \in live THEN Idx(tok) ELSE 0
           [] Strategy = "last_item" -> IF tok \in live THEN Idx(tok) + 1 ELSE 0
           [] Strategy = "offset"    -> tok + 1

Respond(p, s) ==
    LET hasMore == s + Len(p) <= Len(L)
        nt == CASE Strategy = "position"  -> p[Len(p)]
                [] Strategy = "next_item" -> L[s + Len(p)]
                [] Strategy = "last_item" -> p[Len(p)]
                [] Strategy = "offset"    -> s + Len(p) - 1
    IN /\ page' = p
       /\ seen' = seen \o p
       /\ more' = (Len(p) > 0 /\ hasMore)
       /\ tok' = IF Len(p) > 0 /\ hasMore THEN nt ELSE tok

Fetch ==
    /\ phase = "ask"
    /\ IF Start = 0
       THEN IF Missing = "error"
            THEN /\ phase' = "error"
                 /\ UNCHANGED <<tok, more, page, seen>>
            ELSE /\ phase' = "done"          \* an empty page and no token
                 /\ page' = << >>
                 /\ more' = FALSE
                 /\ UNCHANGED <<tok, seen>>
       ELSE LET s == Start
                p == Sub(L, s, Size)
            IN /\ Respond(p, s)
               /\ phase' = IF Len(p) > 0 /\ s + Len(p) <= Len(L)
                           THEN "got" ELSE "done"
    /\ UNCHANGED <<live, gone, budget>>

\* The client deletes its page before asking for the next one (or not).
AfterPage ==
    /\ phase = "got"
    /\ live' = IF Own THEN live \ Range(page) ELSE live
    /\ phase' = "ask"
    /\ UNCHANGED <<tok, more, page, seen, gone, budget>>

OtherDelete ==
    /\ Other
    /\ phase = "ask" /\ tok # 0
    /\ budget > 0
    /\ \E x \in live :
        /\ live' = live \ {x}
        /\ gone' = IF x \in Range(seen) THEN gone ELSE gone \cup {x}
    /\ budget' = budget - 1
    /\ UNCHANGED <<phase, tok, more, page, seen>>

InsertOne ==
    /\ Insert
    /\ phase = "ask" /\ tok # 0
    /\ budget > 0
    /\ NewItem \notin live
    /\ live' = live \cup {NewItem}
    /\ budget' = budget - 1
    /\ UNCHANGED <<phase, tok, more, page, seen, gone>>

\* The listing is over (keeps TLC from reporting a deadlock).
Over == phase \in {"done", "error"} /\ UNCHANGED vars

Next == Fetch \/ AfterPage \/ OtherDelete \/ InsertOne \/ Over

Spec == Init /\ [][Next]_vars

-----------------------------------------------------------------------------
NoError == phase # "error"

\* When the listing is over, every initial item was returned unless it was
\* deleted before the client got to it.
Complete == phase = "done" => \A x \in Initial : x \in Range(seen) \/ x \in gone

NoRepeat == \A i, j \in 1..Len(seen) : i # j => seen[i] # seen[j]

=============================================================================
