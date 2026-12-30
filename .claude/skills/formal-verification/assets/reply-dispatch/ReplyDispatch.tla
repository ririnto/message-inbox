-------------------------- MODULE ReplyDispatch --------------------------
EXTENDS Naturals, FiniteSets

CONSTANT Callers
VARIABLES phase, confirmed, claimed, posted
vars == <<phase, confirmed, claimed, posted>>

Init == /\ phase = "pending"
        /\ confirmed = {}
        /\ claimed = {}
        /\ posted = {}

Confirm(c) == /\ c \notin confirmed
              /\ confirmed' = confirmed \cup {c}
              /\ UNCHANGED <<phase, claimed, posted>>

Claim(c) == /\ phase = "pending"
            /\ c \in confirmed
            /\ phase' = "dispatching"
            /\ claimed' = claimed \cup {c}
            /\ UNCHANGED <<confirmed, posted>>

Post(c) == /\ c \in claimed \ posted
           /\ posted' = posted \cup {c}
           /\ UNCHANGED <<phase, confirmed, claimed>>

Complete(outcome) == /\ phase = "dispatching"
                     /\ posted # {}
                     /\ phase' = outcome
                     /\ UNCHANGED <<confirmed, claimed, posted>>

Purge == /\ phase \in {"pending", "sent", "rejected", "uncertain"}
         /\ phase' = "unavailable"
         /\ UNCHANGED <<confirmed, claimed, posted>>

Observe == UNCHANGED vars

Next == \/ \E c \in Callers : Confirm(c) \/ Claim(c) \/ Post(c)
        \/ \E outcome \in {"sent", "rejected", "uncertain"} : Complete(outcome)
        \/ Purge
        \/ Observe

Spec == Init /\ [][Next]_vars

SingleAttempt == Cardinality(posted) <= 1
=============================================================================
