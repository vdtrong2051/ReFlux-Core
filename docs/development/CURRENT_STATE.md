# Current state — C6 foundation candidate
C1–C5 COMPLETE & MERGED. C5 commit `487f5a45577cfa89e0a07073dbb1ee18a0db6b83`; PR #9 merge `7d4bc2d21a890345653fb7fb528323bac575e277`; PR CI success 46823037275. Actual Windows evidence `GD0C5_evidence_PASS_20261202T060520175772Z.zip`: 305/305, real 200/500/1000 simultaneous 600-tick load tiers, zero drop, 1000 vehicles p95 Canvas 38.89 ms / SUMO step 40.33 ms, explicit Job attestation and zero orphan/forced exits, independent/combined startup, backup/restore, restart recovery. C4 visual acceptance retained.

C6 adds audit/acceptance tooling and docs only, no product/core or lock change. C6 Windows clean clone, security/asset/dependency review, repeated lifecycle, full regression, long synthetic soak and fresh CI are pending; PASS is established by external evidence bound to the exact candidate tree and subsequent GitHub PR. GD0-D command lifecycle and GD1 actual corridor remain out of scope. Main unchanged until owner approval.

C6 Fix01: initial eight groups passed on original candidate, soak failed; retained evidence must be verified against original stage and runtime fingerprints. New targeted unit/static audit and soak remain pending.
