import Std

namespace CursorScope

def firstSegment : List Char → List Char
  | [] => []
  | c :: rest => if c = ':' then [] else c :: firstSegment rest

def afterSeparator : List Char → List Char
  | [] => []
  | c :: rest => if c = ':' then rest else afterSeparator rest

theorem firstSegment_delimited (segment suffix : List Char)
    (h : ':' ∉ segment) :
    firstSegment (segment ++ ':' :: suffix) = segment := by
  induction segment with
  | nil => simp [firstSegment]
  | cons c rest ih =>
    have hc : c ≠ ':' := by
      intro he
      apply h
      simp [he]
    have hr : ':' ∉ rest := by
      intro hm
      apply h
      simp [hm]
    simp [firstSegment, hc, ih hr]

theorem afterSeparator_delimited (segment suffix : List Char)
    (h : ':' ∉ segment) :
    afterSeparator (segment ++ ':' :: suffix) = suffix := by
  induction segment with
  | nil => simp [afterSeparator]
  | cons c rest ih =>
    have hc : c ≠ ':' := by
      intro he
      apply h
      simp [he]
    have hr : ':' ∉ rest := by
      intro hm
      apply h
      simp [hm]
    simp [afterSeparator, hc, ih hr]

def encode (provider conversation suffix : List Char) : List Char :=
  provider ++ ':' :: (conversation ++ ':' :: suffix)

theorem scopedCursor (provider conversation suffix expectedProvider expectedConversation rest : List Char)
    (hp : ':' ∉ provider) (hc : ':' ∉ conversation)
    (hep : ':' ∉ expectedProvider) (hec : ':' ∉ expectedConversation)
    (accepted : encode provider conversation suffix =
      encode expectedProvider expectedConversation rest) :
    provider = expectedProvider ∧ conversation = expectedConversation := by
  have providerEq := congrArg firstSegment accepted
  simp only [encode, firstSegment_delimited _ _ hp, firstSegment_delimited _ _ hep] at providerEq
  have tails := congrArg afterSeparator accepted
  simp only [encode, afterSeparator_delimited _ _ hp, afterSeparator_delimited _ _ hep] at tails
  have conversationEq := congrArg firstSegment tails
  simp only [firstSegment_delimited _ _ hc, firstSegment_delimited _ _ hec] at conversationEq
  exact ⟨providerEq, conversationEq⟩

end CursorScope
