# AID-EMIT-1 — AI Identity Evidence Emitter Format

| Field         | Value                                                            |
|---------------|------------------------------------------------------------------|
| **Name**      | AID-EMIT-1                                                       |
| **Version**   | 1.4.0-draft                                                      |
| **Status**    | Draft — open for conformance review                              |
| **Date**      | 2026-12-03                                                       |
| **License**   | Apache-2.0 (same as the reference implementation)                |
| **Reference implementation** | [`praxis-proxy/policy` `reference/plugins/ocsf-audit`](https://github.com/praxis-proxy/policy/tree/c61d0440cb0486a4d18352a6441987ab66fd1160/reference/plugins/ocsf-audit) (the in-tree port, section 12); [`integrations/cpex-ocsf-audit`](../../integrations/cpex-ocsf-audit) is the original adapter and carries pre-1.3.0 records |
| **Conformance vectors** | `SAMPLE-OUTPUT.md`, `SAMPLE-OUTPUT-DECISIONS.md` and `SAMPLE-OUTPUT-PROVENANCE.md` in the [reference implementation](https://github.com/praxis-proxy/policy/tree/c61d0440cb0486a4d18352a6441987ab66fd1160/reference/plugins/ocsf-audit) (section 12) |

---

## Abstract

AID-EMIT-1 specifies a host-agnostic wire format for **signed, hash-chained,
OCSF-shaped audit evidence** emitted from a policy-enforcement point: what a
record contains, which bytes its fingerprint and signature cover, how records
chain, how enforcement decisions are rendered without losing distinctions, and
what a host engine must guarantee so that an out-of-tree emitter can attach
without source changes.

A record conforming to this specification can be verified **offline** — chain
integrity and signature — by any party holding the emitted JSON, the
authority's published public key, and this document. The format was first
verified against the CPEX audit seam (cpex PR #166) by the reference
implementation with zero source changes, and is versioned here so subsequent
hosts (including the Praxis policy engine, praxis#11/#12) implement a named
specification rather than vendoring an implementation.

This specification covers the **emitter side only**: producing verifiable
records. Key custody (HSM/KMS residency, rotation epochs, JWKS publication),
transparency-log anchoring and inclusion proofs, long-term re-attestation
across key rotations, cross-stream reconciliation at scale, and retention are
the domain of the authority operating the evidence plane, and are out of scope
here (see §2 and §13).

## Conformance language

The key words MUST, MUST NOT, SHOULD, SHOULD NOT, and MAY are to be
interpreted as described in RFC 2119 and RFC 8174 when, and only when, they
appear in all capitals.

Three conformance classes are defined (§12):

- **Emitter** — produces AID-EMIT-1 records.
- **Host seam** — the engine surface an emitter attaches to.
- **Verifier** — checks records per §11.

## 1. Terminology

- **Host** — the policy engine or gateway in which the emitter runs (e.g. the
  CPEX core, or PPE inside the Praxis gateway).
- **Emitter** — the component that renders host activity and decisions as
  AID-EMIT-1 records. The reference emitter is the `ocsf-audit` plugin in
  praxis-proxy/policy, ported from this repository's `cpex-ocsf-audit`.
- **Record** — one emitted OCSF event carrying an attestation entry.
- **Chain** — the sequence of records sharing a `chain_uid`, linked by
  `prev_event` back-references bound into each record's fingerprint.
- **Authority** — the party named by `authority_uid`, which owns the signing
  key and its custody story.
- **Decision record** — a record produced at pipeline verdict time carrying
  the executor's `DecisionLog` (§9), as opposed to a passive observation
  record.

### 1.1 Namespaces

Field names under `unmapped` use two prefixes:

- **`aid.*`** names this format's own facts, the ones OCSF has no field for:
  the stream stamps (section 7), the decision steps and verdict, the
  invocation span, the entry-taint labels and the content digests (section
  9). The prefix is the format's, so a record says the same thing whichever
  engine emitted it.
- **`cmf.*`** names gap fields of the Common Message Format, the message
  format the reference hosts speak: `cmf.completion.stop_reason`, `cmf.mcp.*`,
  `cmf.framework.*`, `cmf.security.labels`, `cmf.workload_identity` and the
  join key `cmf.request.request_id` (section 8). CMF is a message format shared
  across hosts and emitters, not a product, so the prefix stays. An emitter
  whose host does not speak CMF has no `cmf.*` members and names its host gap
  fields `aid.<host>.*` (section 1.2).

Both are wire names: consumers and SIEM queries key on them, so from this
revision on an emitter MUST NOT rename them. A different message format gets
its own host prefix, never a rename of these strings.

**Why this draft renames.** Drafts before 1.2.0 used `cpex.*` for the facts
now under `aid.*`, and pinned those strings on the same rule. `cpex` named one
product, the first host the reference emitter ran in. The reference emitter's
home is now the in-tree port in praxis-proxy/policy, an engine that is not
that product, and the first release that ships these records to a consumer is
its 0.5.0, which carries the port. No consumer has keyed on `cpex.*`, so the
rename happens here, before the first consumer exists, rather than through a
successor format once one does. Section 13 records the versioning
consequence. `cpex.*` is retired: an emitter MUST NOT produce it, and a
verifier MAY accept it, reading `cpex.stream`, `cpex.decision`, `cpex.span`,
`cpex.taint.input_labels` and `cpex.content` as the `aid` member of the same
name, for records produced by pre-release builds.

### 1.2 Member table

| Fact | Member | Section |
|---|---|---|
| Stream stamps | `unmapped."aid.stream"` | 7 |
| Decision steps and verdict | `unmapped."aid.decision"` | 9 |
| Invocation span | `unmapped."aid.span"` | 9 |
| Entry-taint labels | `unmapped."aid.taint.input_labels"` | 9 |
| Content provenance | `unmapped."aid.content"` | 9.2 |
| Join key, CMF hosts | `unmapped."cmf.request.request_id"` | 8 |
| Join key, other hosts | `unmapped."aid.request_id"` | 8 |
| Host gap fields, CMF hosts | `unmapped."cmf.*"` | 3 |
| Host gap fields, other hosts | `unmapped."aid.<host>.*"`, e.g. `aid.litellm.deployment` | 3 |

Rules:

1. A member has one structure and one meaning wherever it appears; the host
   prefix changes which gap fields exist, never what an `aid.*` member means.
2. An emitter uses one host prefix per record, `cmf.*` or `aid.<host>.*`, and
   carries the join key under that prefix's name. A verifier reads
   `aid.request_id` first and falls back to `cmf.request.request_id`.
3. A fact with a native OCSF home MUST be emitted there and MUST NOT be
   repeated under `unmapped`; the prefixes name only facts OCSF has no field
   for. The reference emitter's documented deviations from OCSF 1.10.0
   (fields it emits where the schema has no such member) are tracked in its
   README and are not an exception to this rule; they move in a later
   revision. The signature bytes are the case in point: OCSF 1.10.0 gave
   them a native home, so from 1.3.0 they ride there (section 5) and not
   under `unmapped`.
4. A prefix changes no covered-bytes rule. Every `aid.*` and `cmf.*` member
   sits inside the hashed bytes (section 4).
5. Records carry no namespace marker; the members present identify the host
   prefix. This matches section 13, where the wire-level descriptors, not a
   version field, are the self-description.
6. The host registration contract (section 10) describes the CMF seam. An
   emitter in another host conforms as an Emitter (section 12) and documents
   how it attaches, including whether it sees denied requests (section 9.3).

## 2. Scope and non-goals

In scope: the record shape, the canonical signing input, the fingerprint and
chain construction, the signature envelope, record identity, stream stamps,
the request join key, the decision vocabulary, the host registration contract,
the additive guarantee, and the offline verification procedure.

Out of scope, by design:

- **Key custody.** The emitter holds a key handle, not a key service. HSM/KMS
  residency, rotation epochs, and JWKS publication (including the
  never-unpublish guarantee for old keys) belong to the authority named by
  `authority_uid` — which is inside the hashed bytes precisely so the claimed
  authority cannot be swapped after the fact.
- **Third-party inclusion claims.** An emitter structurally cannot prove that
  a record was present in a log at a point in time; that is a claim only a
  party independently holding the log can make. Nothing in this format
  precludes such anchoring downstream; nothing in it provides it.
- **Transport and storage.** How records reach a consumer (stderr, file,
  HTTPS ingest, message bus) is deployment configuration.
- **Draw settlement and receipt minting.** Mandate settlement is a separate
  authority-plane API; this format only carries the join key (§8) that lets a
  settlement receipt reconcile against the record stream.

## 3. Record model

A record is an **OCSF API Activity (class_uid 6003)** event.
Records MUST set `metadata.version` to `1.10.0`. Drafts before 1.3.0
targeted `1.9.0`; section 13 says how a verifier treats those records. A
later OCSF release changes this wire format only through a revision of this
specification, never silently.

- `metadata.profiles` MUST declare `"ai_operation"` and `"security_control"`,
  and MUST additionally declare `"record_integrity"` when chaining is enabled.
- `metadata.product` SHOULD identify the emitter implementation.
- `metadata.uid` MUST be present on every chained record (§6).
- `metadata.correlation_uid` carries the conversation/run-stable id (the same
  value on every event of a run). Per-call ids ride at `api.request.uid`.
  Per-request ids used for receipt reconciliation ride at the join key (§8) —
  the three MUST NOT be conflated.
- Activity mapping: resource/prompt fetches and tools declaring
  `readOnlyHint: true` → `activity_id 2` (Read); other tool invocations →
  `activity_id 99` with `activity_name: "Invoke Tool"`; completions →
  `activity_id 99` with `activity_name: "Completion"`. `destructiveHint` is
  security context and MUST NOT be rendered as a Delete claim.
- Fields with no native OCSF home ride under `unmapped` (gap fields:
  `cmf.completion.stop_reason`, `cmf.mcp.*`, `cmf.framework.*`, monotonic
  security labels, workload identity). The executable field mapping in the
  reference implementation ([`src/ocsf.rs`](../../integrations/cpex-ocsf-audit/src/ocsf.rs))
  is the normative mapping reference for this version.
- Passive observation records carry `action_id 3` (Observed) /
  `disposition_id 17` (Logged). Decision records replace these per §9.

Set-derived arrays (security labels, roles, groups — anything built from an
unordered collection) MUST be sorted at build time, so the emitted event is
itself canonical and array order can remain significant during
canonicalization (§4).

## 4. Canonical signing input

The fingerprint and the signature cover the **same bytes**, produced as
follows from the record as emitted:

1. Remove `attestation_list[0].fingerprint` and
   `attestation_list[0].signatures` (the schema's own exclusions — these are
   derived from the hash and cannot be inside it). The attestation entry's
   `uid`, `chain_uid`, `authority_uid`, and `prev_event` **remain present**:
   the record's chain position and claimed authority are inside the hashed
   input.
2. Remove `unmapped.signature_key_id` (the JWKS key id, section 5) and
   `unmapped.signature_b64` (where pre-1.3.0 records carry the signature
   bytes). If this leaves `unmapped` empty, remove `unmapped` itself. A
   1.3.0 record carries its signature bytes inside
   `attestation_list[0].signatures`, which step 1 already removes, so the
   covered bytes are produced by the same rule as before: no byte that was
   covered becomes uncovered, and none that was uncovered becomes covered.
3. Serialize canonically per RFC 8785 (JCS): object keys sorted, compact
   output, array order preserved.

Emitters MUST declare this by setting, in the `fingerprint` object,
`serialization_id 2` (JCS). That declaration is a promise that an
off-the-shelf RFC 8785 implementation reproduces the bytes, for every value a
record can carry:

- Object keys are any Unicode string, sorted by UTF-16 code units (RFC 8785
  section 3.2.3). Byte order and code point order agree with it inside the
  Basic Multilingual Plane and differ above it, so a canonicalizer MUST sort
  by code units, not bytes.
- Numbers are IEEE 754 doubles written in the ES6 `Number::toString` form
  (RFC 8785 section 3.2.2.3): `1.0` is `1`, `1e21` is `1e+21`, `1e-7` stays
  `1e-7`, and the shortest round-trip digits are chosen with ties to even.
- Integers are written as their exact decimal digits. Values beyond 2^53,
  which this format carries (the stream `epoch` is a nanosecond value, section
  7), are outside RFC 8785's interoperable range, so a verifier MUST parse
  them exactly rather than through a double, and MUST parse floats with a
  correctly rounding parser so the digits it re-serializes are the digits it
  read.

Drafts before 1.2.0 constrained the value space to ASCII keys and integers
and told emitters that could not meet it to declare `serialization_id 99`.
That constraint is withdrawn: a float bound in a tool's `inputSchema` or a
non-ASCII annotation key is routine metadata and is valid under the RFC. An
emitter that implements some other scheme still declares `99` (Other) and
names it.

**Fingerprint.** `SHA-256` over the canonical bytes, emitted as bare
lowercase hex — no `sha256:` prefix, no encoding markers inside the value.
The fingerprint object declares its own interpretation:

```json
"fingerprint": {
  "algorithm_id": 3,  "algorithm": "SHA-256",
  "encoding_id": 1,   "encoding": "Hex",
  "serialization_id": 2, "serialization": "JCS",
  "value": "<64 lowercase hex chars>"
}
```

Note: `fingerprint.algorithm_id 3` (SHA-256) and
`digital_signature.algorithm_id 3` (ECDSA) are **different enums** that happen
to share a number. Implementations MUST NOT conflate them.

## 5. Signature envelope

Signing is optional (a chain with no signer is tamper-evident but not
identity-bound); when present it MUST be:

- **DSSE** (`digital_signature.serialization_id 5`): the signature is computed
  over the DSSE Pre-Authentication Encoding of the canonical bytes (§4), never
  the raw payload:

  ```
  "DSSEv1" SP LEN(type) SP type SP LEN(payload) SP payload
  ```

  with payload type `application/vnd.ocsf.event+json`.
- **ECDSA P-256 with SHA-256** (`digital_signature.algorithm_id 3`), signature
  serialized as DER, carried base64-encoded. Deterministic signing per
  RFC 6979 is RECOMMENDED (it makes emitter output reproducible, which the
  conformance vectors rely on).
- The `attestation_list[0].signatures[0]` entry is an OCSF
  `digital_signature` carrying the descriptor and the signature bytes:

  ```json
  { "algorithm_id": 3, "algorithm": "ECDSA",
    "serialization_id": 5, "serialization": "DSSE",
    "value": "<standard Base64 of the DER signature>" }
  ```

  `value` is the attribute OCSF 1.10.0 added for the signature bytes
  ([ocsf-schema#1709](https://github.com/ocsf/ocsf-schema/pull/1709)):
  standard Base64 (RFC 4648 section 4, padded) of the DER-encoded
  `Ecdsa-Sig-Value`, the same bytes pre-1.3.0 records carried at
  `unmapped.signature_b64`. OCSF describes `value` as the raw output of
  `algorithm_id`; for ECDSA this format fixes that output as DER, not the
  fixed-width `r || s` form JWS and COSE use. It sits inside `signatures`,
  so it is **outside the hashed bytes** (section 4, step 1).
- An emitter MUST NOT also write `unmapped.signature_b64`. The bytes now have
  a native home (section 1.2, rule 3), and a second copy only gives a
  verifier two values to disagree.
- The key identifier (the JWKS `kid`) rides at `unmapped.signature_key_id`,
  **outside the hashed bytes** (section 4, step 2). OCSF 1.10.0 still has no
  generic key-id field: `digital_signature.certificate` describes an
  X.509-style certificate (including issuer and serial number), not a bare
  JWKS `kid`.

Because the signed bytes include the attestation entry's `chain_uid`,
`authority_uid`, and `prev_event`, the signature commits to the record's chain
position and claimed authority — a spliced, reordered, or re-attributed record
fails verification without any reference to storage.

### 5.1 Post-quantum chain seals

Added in 1.4.0. A record MAY carry additional signatures after
`signatures[0]`. They exist so a chain can be sealed by a post-quantum
signature without changing anything a 1.3.0 verifier reads.

- `signatures[0]` is unchanged: when a record is signed it is the ECDSA
  entry above, and the rules of this section never replace it.
- Each entry in `signatures[1..]` is an OCSF `digital_signature` with
  `algorithm_id 99` (Other), `algorithm` naming the scheme exactly as in the
  table below, `serialization_id 5` (DSSE), and `value` holding the standard
  Base64 (RFC 4648 section 4, padded) of the raw signature bytes:

  ```json
  { "algorithm_id": 99, "algorithm": "ML-DSA-65",
    "serialization_id": 5, "serialization": "DSSE",
    "value": "<standard Base64 of the 3309-byte signature>" }
  ```

  | `algorithm` | Standard | Signature bytes | Public key bytes |
  |---|---|---|---|
  | `ML-DSA-65` | FIPS 204, pure | 3309 | 1952 |
  | `ML-DSA-87` | FIPS 204, pure | 4627 | 2592 |
  | `SLH-DSA-SHA2-128s` | FIPS 205, pure | 7856 | 32 |

- The signed message is the DSSE PAE of the covered bytes (section 4), the
  same message `signatures[0]` signs, with an empty context string. Every
  signature entry sits outside the covered bytes, so adding one changes no
  fingerprint and no ECDSA signature.
- A record MUST NOT carry `signatures[1..]` unless it also carries
  `signatures[0]`, and MUST NOT carry two entries with the same `algorithm`.
- The record names no key for an additional signature. The authority
  publishes its post-quantum public keys beside its ECDSA JWKS, bound to the
  same `authority_uid` (as JWKs of key type `AKP`, for example, per the IETF
  COSE drafts for ML-DSA and SLH-DSA), and a verifier tries the keys it holds
  for that `authority_uid` and `algorithm`. An authority SHOULD keep at most
  two keys per algorithm valid at once (current and previous), which bounds
  that search. A key id is deliberately absent: a new `unmapped` member would
  sit inside the covered bytes for a 1.3.0 verifier, which strips only
  `signature_b64` and `signature_key_id`, and would break it.

**What a seal covers.** Each record's covered bytes include
`prev_event.fingerprint`, the SHA-256 of its predecessor's covered bytes
(section 6). A verified post-quantum signature on record *k* therefore binds
records 1 to *k* of the chain, provided the verifier has also checked the
hash links between them (section 11, step 4). The security of the earlier
records then rests on SHA-256 and the post-quantum scheme, not on ECDSA. An
emitter does not need to sign every record twice; it seals the chain head.

**Cadence.** An emitter that seals SHOULD seal the last record of every
flush or batch it delivers, SHOULD seal at least once every 60 seconds while
records are flowing, and SHOULD seal the last record before a clean
shutdown. Records after the last seal remain protected by ECDSA alone until
the next seal.

**Stripping.** Additional signatures are outside every hashed byte, so
removing one leaves a record that still verifies under section 11, steps 1
to 4. A record cannot prove that it once carried a seal. Downgrade
protection is therefore verifier policy: a verifier that requires
post-quantum coverage MUST be configured with the algorithms and the maximum
unsealed run it accepts, and MUST report records beyond that run as a
finding rather than accept them silently.

**Unknown algorithms.** A verifier MUST ignore an additional signature whose
`algorithm` it does not implement, reporting it at most as information. A
verifier MUST NOT treat an unverifiable additional signature as a failure of
`signatures[0]`.

## 6. Chain fields and record identity

Every chained record carries exactly one attestation entry at
`attestation_list[0]`:

| Field | Requirement |
|---|---|
| `uid` | Attestation entry id. MUST be unique per record. |
| `chain_uid` | Stable id of the chain (one per emitter deployment / edge). All records of a chain share it. |
| `authority_uid` | The signing authority. MUST be present when signing is enabled. Inside the hashed bytes. |
| `prev_event` | Back-reference to the predecessor: its `metadata.uid`, its `type_uid`, and its full `fingerprint` object. Absent on the genesis record of a chain, present on every other record. |
| `fingerprint` | This record's fingerprint (§4). Excluded from its own hash. |
| `signatures` | Signature descriptor(s) (§5). Excluded from the hash. |

**Record identity.** `metadata.uid` MUST be present before hashing (the next
record's `prev_event.uid` points at it) and MUST be unique within the chain.
Consumers MUST deduplicate on `metadata.uid`, treating an identical replay as
idempotent, and MAY use `(epoch, stream_id, stream_seq)` (§7) as a fallback
identity where `metadata.uid` is unavailable.

**Concurrency.** Sequence allocation, predecessor read, and chain advance MUST
be atomic in the emitter: two concurrent emissions must not mint the same uid
or fork the chain off the same predecessor.

## 7. Stream stamps

When the host seam provides completeness/ordering stamps, decision records
MUST carry them at `unmapped."aid.stream"`, **inside the hashed bytes**:

```json
"aid.stream": {
  "epoch": 1755000000000000000,
  "stream_id": "decision",
  "stream_seq": 7,
  "emission_seq": 42
}
```

- `epoch` identifies one host process lifetime; it changes on restart. Chains
  and sequence claims are scoped to an epoch.
- `stream_seq` MUST be dense (increment by exactly 1) per
  `(epoch, stream_id)`, and MUST start at `0`: the first record a host emits
  in an epoch carries `stream_seq: 0`. (The reference host stamps from a
  zero-initialised counter, so a restart resets the sequence to 0, not 1.)
  A gap in `stream_seq` is **evidence** — a crashed emitter, a dropped
  record, or tampering — and consumers MUST surface it, not renumber or
  discard around it. That includes the head: an epoch whose first observed
  record is `stream_seq: n > 0` has lost records `0..n-1`, and a consumer
  holding the stream's history MUST surface that exactly like an interior
  gap. A verifier given only a slice of a stream MAY report a non-zero head
  as unverifiable rather than as a loss. Post-hoc renumbering is impossible
  by construction: the stamps are inside the fingerprinted bytes.
- `emission_seq` orders emissions across streams within an epoch.

## 8. Join key

Records for requests carrying a per-request id MUST emit it at
`unmapped."cmf.request.request_id"` on a CMF host and `unmapped."aid.request_id"`
on any other (section 1.2), inside the hashed bytes.

This is the reconciliation key between a record stream and externally issued
settlement artifacts: a signed draw receipt naming `correlation_id` reconciles
against the OCSF stream via
`receipt.correlation_id == event.unmapped."cmf.request.request_id"` (or
`event.unmapped."aid.request_id"`). It is
deliberately NOT `metadata.correlation_uid` (reserved for the run-stable id) —
a per-request id correlates nothing across events. A token's `revocation_id`
needs no event field; the receipt names it, and the join key connects the two.

## 9. Decision records

A decision record renders the executor's finalized `DecisionLog` — the ruling
and every step that produced it. The distinctions below are the point of the
format; an implementation that collapses any of them does not conform.

### 9.1 Verdict mapping

| Verdict | `action_id` / `action` | `disposition_id` / `disposition` | Status |
|---|---|---|---|
| Allow (clean) | 1 Allowed | 1 Allowed | — |
| Allow after payload or extensions modification | 4 Modified | 1 Allowed | — |
| Deny | 2 Denied | 2 Blocked | `status_id 2`, violation at `status_code` / `status_detail` |

- `activity_*` and `type_uid` are untouched by the overlay: they describe the
  operation observed; the action describes what the control did about it.
- The violation **code** MUST survive to `status_code` intact. In particular
  `plugin_panic` (a fail-closed panic) MUST arrive distinguishable by code
  from an ordinary `plugin_error`.
- A modified-allow MUST NOT be re-coded as a plain allow.

### 9.2 Step vocabulary

The ordered per-plugin steps ride at `unmapped."aid.decision".steps`, inside
the hashed bytes, using this fixed snake_case vocabulary (stable across
upstream enum renames — SIEM queries key on these strings):

`allowed` · `denied` · `modified_payload` · `modified_extensions` ·
`deny_ignored` · `aborted` · `error`

Two distinctions MUST be preserved:

- **`deny_ignored` is not `allowed`.** A suppressed deny — a policy fired and
  was overridden — is the record analysts actually ask for. The step keeps the
  action `deny_ignored`, and the record additionally carries the flat flag
  `unmapped."aid.decision".deny_ignored: true` so "every suppressed deny" is
  one query. The record's top-level action still reflects the enforcement
  outcome (allow), never the other way around.
- **`aborted` is not `error`.** An intentional cancellation (a concurrent
  sibling short-circuited the phase) must not read as a crash. `error`
  carries its message beside the action, not inside it.

A `denied` or `deny_ignored` step MAY carry a `detail` member naming the
violation that produced it: `code` and `reason` always, `description` and
`details` only when the plugin set them (the same shape the PPE reference
`audit-logger` emits). It is present when the host seam binds the violation to
the step (praxis-proxy/policy PR #84 and later) and absent when the seam
records the step without it (cpex PR #166, where only the terminal verdict
names a violation, at `status_code` / `status_detail`). A verifier MUST NOT
require `detail`, and MUST NOT infer from its absence that no violation
occurred — the step's action is the claim, `detail` is its provenance. For
`deny_ignored` it is the only place the objection's code survives, since no
verdict names a suppressed deny. Added in 1.1.0 (additive, inside the hashed
bytes like every other step member — so the vector for the decision demo
differs by exactly this member between the two hosts, §12).

Decision records also carry the terminal verdict (`unmapped."aid.decision"`),
the invocation span (`unmapped."aid.span"`), the entry-taint labels
(`unmapped."aid.taint.input_labels"`) and content provenance hashes
(`unmapped."aid.content"`), all inside the hashed bytes, so the decision facts
are tamper-evident, not advisory.

**Content digest form (informative, added in 1.1.1).** When the host captured
content provenance, a decision record carries `unmapped."aid.content"` with
two members, `input_hash` (the payload at pipeline entry) and `output_hash`
(the payload the caller receives, or the one refused on a deny). Both are the
host's values, carried as opaque strings inside the hashed bytes; the emitter
does not define the digest scheme and a verifier MUST NOT require one or
recompute either value. The form is self-describing:

- `hmac-sha256:<key_id>:<hex>`: a keyed digest under a deployment secret the
  host holds (praxis-proxy/policy PR #84 `2d717e8` and later, where the engine
  takes both digests and the sink never sees the key). `<key_id>` is a
  fingerprint of the key, stable across restarts and different after a
  rotation. Two digests are comparable only when their key ids match; a
  reader seeing different ids knows the key changed, not the content.
- `sha256:<hex>`: an unkeyed digest. This is what cpex PR #166 records (the
  emitter computes the output digest there, with the same function the host
  used at entry) and what PPE records under its explicit `unkeyed`
  development setting. A plain digest of short or templated content is
  guessable, which is why the keyed form exists; a reader should treat an
  unkeyed digest of redacted content as a confirmation oracle, not a secret.

Equal digests under one scheme and key mean the pipeline did not alter the
content; different ones mean it did. `output_hash` is `null` when nothing was
digested at emission (no payload, or one that does not opt in); a verifier
MUST NOT read null as "unchanged". The member is absent from the committed
vectors (section 12), which do not enable provenance.

### 9.3 Denial coverage

A conforming emitter attached in decision-sink mode (§10) MUST produce a
record for **denied** dispatches. This is the structural difference from a
post-hook observer, which only ever sees allowed traffic.

## 10. Host registration contract

A conforming host seam MUST support both attachment modes with these
semantics:

1. **Decision-audit sink (no `hooks:` configured).** The emitter auto-attaches
   as a decision-audit sink (`AuditHandler`) and is invoked at every pipeline
   verdict with the finalized `DecisionLog` — denials included.
2. **Post-hook observer (`hooks:` listed).** The emitter attaches to the
   listed post-hooks only, sees allowed traffic only, and MUST NOT also
   auto-attach as a sink — one dispatch never emits twice from one configured
   instance.

The emitter is observation-only in both modes: it MUST always return
success/continue to the host and MUST NOT alter payloads, extensions, or
verdicts.

## 11. Verification procedure

Given nothing but an emitted record, the authority's published public key, and
this document, a verifier:

1. Reconstructs the covered bytes per §4 (strip
   `attestation_list[0].fingerprint` / `.signatures`, strip
   `unmapped.signature_b64` / `signature_key_id`, dropping `unmapped` if
   emptied; canonicalize per RFC 8785).
2. Recomputes SHA-256 over those bytes; it MUST equal
   `attestation_list[0].fingerprint.value` (compared per the declared
   `encoding_id`).
3. Locates the signature bytes: `attestation_list[0].signatures[0].value`
   when that member is present, otherwise `unmapped.signature_b64` (a
   pre-1.3.0 record). When `value` is present it is the signature, whatever
   it holds: a malformed `value` fails verification and MUST NOT fall back
   to `unmapped.signature_b64`, so a bad new field is never masked by an old
   one. When both are present and differ, the verifier reads `value` and
   surfaces the disagreement as a finding. It then verifies the base64/DER
   ECDSA-P256 signature over the DSSE PAE (§5) of the same bytes, using the
   key identified by `unmapped.signature_key_id`.
4. For chain verification, additionally checks that each record's
   `prev_event.uid` and `prev_event.fingerprint.value` match the predecessor's
   `metadata.uid` and recomputed fingerprint, and that `stream_seq` is dense
   per `(epoch, stream_id)` and opens at `0` (§7). A mismatch, a gap, or a
   missing head is a finding to surface, never to repair silently.

5. For post-quantum seals (section 5.1), verifies each entry of
   `signatures[1..]` whose `algorithm` it implements, over the same DSSE
   PAE, against the keys published for the record's `authority_uid` and
   that algorithm. A seal that fails to verify under every such key is a
   finding. A verified seal on record *k* extends to every record before
   it whose hash link (step 4) the verifier checked. A verifier that
   enforces post-quantum coverage reports the records after the last
   verified seal of each chain, and fails them once the run exceeds its
   configured limit.

The reference implementation ships this rule as running code
(`sign::signing_input`, exercised by the `signed_event_verifies_offline` test
and printed as the `// verify` lines of `cargo run --example emit_sample`).
The signing-input rule (§4) is unchanged by 1.3.0, so a verifier that
implements step 3 checks records from every 1.x revision with one code
path. `sign::signature_value` in the reference implementation and the
standalone validator below both implement it.

## 12. Conformance and test vectors

**Emitter conformance:** produces records satisfying §3–§9 that pass the §11
procedure. The committed, deterministic outputs of the reference emitter are
the conformance vectors. From 1.3.0 they are the copies in the reference
implementation ([`praxis-proxy/policy` `reference/plugins/ocsf-audit`](https://github.com/praxis-proxy/policy/tree/c61d0440cb0486a4d18352a6441987ab66fd1160/reference/plugins/ocsf-audit)),
regenerated for OCSF 1.10.0 with the signature bytes in
`digital_signature.value`. The links below are the pre-1.3.0 copies in this
repository, kept for verifiers that still read records from older builds:

- [`SAMPLE-OUTPUT.md`](../../integrations/cpex-ocsf-audit/SAMPLE-OUTPUT.md) —
  dispatch records with chain + DSSE signatures (`emit_sample`).
- [`SAMPLE-OUTPUT-DECISIONS.md`](../../integrations/cpex-ocsf-audit/SAMPLE-OUTPUT-DECISIONS.md)
  — the five decision shapes: clean allow, modified-allow, denial with the
  violation surfaced, suppressed-deny + aborted branch, and the
  delegated-mandate record carrying the join key (`decision_sink_demo`).
  Generated on the PPE host; the cpex host produces the same bytes minus the
  `detail` member on the denying steps of records 3 and 4 (§9.2), and the
  file shows that delta.

- [`SAMPLE-OUTPUT-PROVENANCE.md`](../../integrations/cpex-ocsf-audit/SAMPLE-OUTPUT-PROVENANCE.md)
  (`provenance_demo`), added in 1.1.2: the content digest form of section
  9.2 in four records: unchanged content, a redaction (different digests,
  same key id, the redacted value in neither), the same content under a
  rotated key (a different key id), and the explicit unkeyed form. The keys,
  the key-id label and the canonical audit bytes are printed with the
  records, so every digest recomputes with nothing but HMAC-SHA256 and
  SHA-256. Generated on the PPE host; on cpex records 1 to 3 carry the
  unkeyed form, since that seam has no provenance key, and the file shows
  that delta.

**Where the `aid` names are pinned.** The three files in the reference
implementation are the vector set; a verifier that follows them alone covers
every member in section 1.2. The reference emitter's home is the in-tree port in praxis-proxy/policy
(`reference/plugins/ocsf-audit/`), and from 1.2.0 that tree's copies of the
three files carry the `aid` names, regenerated from the same examples and
pinned to this specification by commit from the crate's README. The copies
under `integrations/cpex-ocsf-audit/` in this repository are the pre-1.2.0
vectors and carry the retired `cpex` names until they are synced; the
validator accepts both (section 1.1). Only the decision and provenance
vectors changed under the 1.2.0 rename: the dispatch vector carries no
`aid.*` or `cpex.*` member. Under 1.3.0 every vector changes, because
`metadata.version` is inside the covered bytes; the signed dispatch vector
also moves its signature bytes to `value`.

A standalone validator ships at
[`scripts/aid_emit1_validator.py`](../../scripts/aid_emit1_validator.py) —
Python standard library only, including pure-Python ECDSA P-256 signature
verification, so it runs anywhere `python3` does:

```bash
python3 scripts/aid_emit1_validator.py records.ndjson --key pubkey.pem
```

It implements §11 (fingerprint, signature, chain, and stream checks), the
§3/§5/§6 well-formedness rules, and the §4 value-space enforcement; stream
gaps are surfaced as findings per §7 (errors with `--strict-gaps`), and
non-6003 records receive the integrity checks with class-level checks
skipped. Its test suite exercises the §12 verifier-conformance cases:
accept the vectors; reject a flipped payload byte, a reordered record, a
swapped `authority_uid`, and a renumbered `stream_seq`.

**Post-quantum seals (1.4.0).** A 1.4.0 verifier also accepts a record
carrying `signatures[1..]` (section 5.1) and verifies every seal whose
algorithm it implements; it rejects a seal that does not verify under the
authority's keys for its algorithm, a seal whose `value` is not valid
Base64 or has the wrong length for its algorithm, and seals on a record
without `signatures[0]`. A 1.3.0 verifier that reads only `signatures[0]`
accepts the same records unchanged. The standalone validator verifies
`SLH-DSA-SHA2-128s` seals with the Python standard library and `ML-DSA-*`
seals when the `cryptography` package (with ML-DSA support) is installed;
public keys are passed with `--pq-key ALGORITHM=PATH`, and the validator
reports the unsealed run at the end of each chain:

```bash
python3 scripts/aid_emit1_validator.py records.ndjson --key pubkey.pem \
    --pq-key SLH-DSA-SHA2-128s=authority.slhdsa.pub
```

**Host-seam conformance:** the registration contract (§10), the decision and
step vocabularies delivered intact (§9), stream stamps and the per-request id
delivered for inclusion in the hashed bytes (§7–§8), and the **additive
guarantee**: an existing out-of-tree emitter builds and passes its full test
suite against the host with zero source changes, and the host's behavior does
not change without explicit configuration. This is the claim verified against
cpex PR #166
([`SEAM-PORT-RESULTS.md`](../../integrations/cpex-ocsf-audit/SEAM-PORT-RESULTS.md));
each subsequent host port re-verifies it per
[`PRAXIS-PORT-PLAN.md`](../../integrations/cpex-ocsf-audit/PRAXIS-PORT-PLAN.md).
Any deviation a port surfaces is a conformance finding to report upstream, not
something for an emitter to silently absorb.

**Verifier conformance:** implements §11 exactly; accepts every vector,
the 1.3.0 vectors and the pre-1.3.0 copies alike; rejects any vector with a
flipped payload byte, a reordered record, a swapped `authority_uid`, or a
renumbered `stream_seq`; rejects a record whose `signatures[0].value` is
malformed even when `unmapped.signature_b64` holds a valid signature; and
reports a record whose two signature locations disagree.

## 13. Versioning

- The spec version is `MAJOR.MINOR.PATCH`. Wire-visible changes to the
  covered-bytes rule, the canonical form, the envelope, or the vocabularies
  are MAJOR. Additive, ignorable fields are MINOR — 1.1.0 added the optional
  step `detail` (section 9.2). Editorial fixes
  are PATCH: 1.1.1 added the informative note on the content digest form
  (section 9.2), and 1.1.2 the provenance vector that exercises it
  (section 12); neither changes a covered byte or an existing vector.
- 1.2.0-draft renames the format's own members from `cpex.*` to `aid.*`
  (section 1.1) and widens the section 4 value space to the whole of RFC
  8785. By the rule above a change to wire names is MAJOR. This revision
  keeps the 1.x line because no released emitter and no consumer exists for
  the `cpex` names: the only records ever produced under them came from
  pre-release builds, and the first release to ship this format is the
  praxis port's 0.5.0, which ships the `aid` names. The rename therefore
  changes what a future consumer will see, not what any consumer has seen.
  A verifier written for 1.1 reads the renamed members through the retired
  name map in section 1.1 and needs no other change; the widened value space
  requires a verifier to canonicalize with a full RFC 8785 implementation
  rather than sorted-keys JSON, which a verifier built on a real JCS library
  already does. The vectors for the decision and provenance demos change
  under the rename; the dispatch vector does not.
- 1.3.0-draft targets OCSF 1.10.0: `metadata.version` becomes `1.10.0`
  (section 3), and the signature bytes move from `unmapped.signature_b64` to
  `attestation_list[0].signatures[0].value` (section 5), the home
  ocsf-schema#1709 gave them. The covered-bytes rule (section 4) is
  unchanged, since both locations sit outside the covered bytes, as are the
  canonical form, the algorithms and the vocabularies. Moving the bytes is
  an envelope change, which the rule above makes MAJOR. This revision keeps
  the 1.x line because the verifier rule (section 11, step 3) reads both
  locations, so every pre-1.3.0 record still verifies under 1.3.0, and the
  two verifiers known to exist (the reference implementation's and the
  standalone validator) implement that rule. A verifier written for 1.2
  that reads only `unmapped.signature_b64` finds no signature on a 1.3.0
  record and must be updated to step 3; it does not otherwise change. The
  first release to emit 1.3.0 records is the praxis port's 0.9.0.
  An emitter MUST NOT produce the pre-1.3.0 location (section 5). A verifier
  MUST accept a record declaring `metadata.version` `1.9.0` with its
  signature at `unmapped.signature_b64`, since earlier releases emitted
  exactly that, and SHOULD NOT reject a record on `metadata.version` alone.
- 1.4.0-draft adds post-quantum chain seals (section 5.1): optional
  additional signatures in `signatures[1..]`, outside the covered bytes. It
  is MINOR by the rule above. No covered byte, no vector and no existing
  member changes, and a 1.3.0 verifier reads only `signatures[0]` and
  accepts sealed records unchanged. OCSF has no `digital_signature`
  algorithm enum value for ML-DSA or SLH-DSA yet, so seals use
  `algorithm_id 99` with the scheme named in `algorithm`; when OCSF adds
  values, a later revision will move to them and keep accepting 99.
- Records do not carry a spec-version field in v1; the emitted enum
  descriptors (`fingerprint.serialization_id`, `digital_signature.*`) are the
  wire-level self-description, and the OCSF schema version rides at
  `metadata.version`. A MAJOR revision that changes covered bytes will add an
  explicit marker.
- Known conformance caveats in this draft, tracked openly: OCSF schema
  validation in CI is structural-only today (open WS-E item);
  `AuditHandler::on_effect` lifecycle events await a richer OCSF class than
  6003; token identifiers on the delegation extension are an open upstream
  ask.

## 14. References

- OCSF schema — API Activity (6003), `ai_operation` / `security_control` /
  `record_integrity` profiles; attestation shape per ocsf-schema #1661
  (merged in 1.9.0); `digital_signature.value` for the signature bytes added
  in 1.10.0 by [#1709](https://github.com/ocsf/ocsf-schema/pull/1709), with no
  generic key-id field.
- RFC 8785 — JSON Canonicalization Scheme (JCS).
- DSSE — Dead Simple Signing Envelope, v1 PAE.
- RFC 6979 — Deterministic ECDSA.
- RFC 2119 / RFC 8174 — conformance key words.
- Reference implementation and vectors:
  [`praxis-proxy/policy` `reference/plugins/ocsf-audit`](https://github.com/praxis-proxy/policy/tree/c61d0440cb0486a4d18352a6441987ab66fd1160/reference/plugins/ocsf-audit); pre-1.3.0
  adapter and vectors: [`integrations/cpex-ocsf-audit`](../../integrations/cpex-ocsf-audit).
- Host seam: cpex PR #166 (canonical until the praxis seam lands — see the
  sequencing rule in
  [`PRAXIS-PORT-PLAN.md`](../../integrations/cpex-ocsf-audit/PRAXIS-PORT-PLAN.md)).
