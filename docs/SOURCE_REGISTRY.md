# Basira — Source Registry

- **Status:** documentation of the sources in snapshot **S0** (`basira-S0-20261019-f25d3787`). It is not a licence file. The project code license does not apply to these sources.
- **Machine-readable form:** `P01/canonical/S0/sources.json` (S1.2).
- **Rights position, applied to every source below:**
  - The project owner states that publication of the data is permitted.
  - **No independent verification** of rights or permissions has been performed by this project.
  - Licence texts listed here are quoted as stated by their publishers or intermediaries on the date read. They are not legal conclusions.
- **Counts** come from S0 and were verified in S1.2 and S1.3.

---

## 1. Tanzil Project: Quran text

| Field | Value |
|---|---|
| Source ID | `src.tanzil` (legacy `SRC-TANZIL`) |
| Source name | Tanzil Project |
| Original source | https://tanzil.net |
| Edition | Tanzil Quran Text (Uthmani, Version 1.1) |
| Intermediary dataset | None. A text file supplied by the owner: `assets/quran-uthmani-original.txt`, SHA-256 `6933e133dd56db778c801bf738848454e43648105a151e8d84d86a7cae39ec5f` |
| Records | 6,236 documents (`quran_text`), 6,236 provenance records |
| Attribution | "Tanzil Project — https://tanzil.net" (stored per verse and shown in every result) |
| Licence as stated | Creative Commons Attribution 3.0, with verbatim-copy terms (notice below). Terms page: https://tanzil.net/docs/Text_License |
| Acquisition | File supplied by the owner. Build of 2026-10-19 (`release_report.built_at` 2026-10-19T15:00:08Z). Download date from tanzil.net unknown |
| Owner assertion | Owner confirmed the Quran source (`review_status = owner_confirmed_quran`, `review_basis = project_owner_confirmed_source_2026-10-19`) and states publication is permitted |
| Independent verification | Rights: not performed. Text: all 6,236 verses match the bundled Tanzil file exactly (S1.2 round-trip and historical test). The comparison with tanzil.net itself was not possible from the work environment (host blocked) |
| Known limitations | Riwayah not documented in the file (`riwayah = null`; the S0 placeholder text is kept as recorded). Surah names not present (`surah_name = null`). The notice requires that the text not be changed: Basira stores it verbatim and normalizes only search copies |

**Original notice, preserved verbatim** (`assets/TANZIL-NOTICE.txt`, also stored in the S0 `settings` table and in `sources.json`):

```
# PLEASE DO NOT REMOVE OR CHANGE THIS COPYRIGHT BLOCK
#====================================================================
#
#  Tanzil Quran Text (Uthmani, Version 1.1)
#  Copyright (C) 2007-2026 Tanzil Project
#  License: Creative Commons Attribution 3.0
#
#  This copy of the Quran text is carefully produced, highly 
#  verified and continuously monitored by a group of specialists 
#  at Tanzil Project.
#
#  TERMS OF USE:
#
#  - Permission is granted to copy and distribute verbatim copies 
#    of this text, but CHANGING IT IS NOT ALLOWED.
#
#  - This Quran text can be used in any website or application, 
#    provided that its source (Tanzil Project) is clearly indicated, 
#    and a link is made to tanzil.net to enable users to keep
#    track of changes.
#
#  - This copyright notice shall be included in all verbatim copies 
#    of the text, and shall be reproduced appropriately in all files 
#    derived from or containing substantial portion of this text.
#
#  Please check updates at: http://tanzil.net/updates/
#
#====================================================================
```

## 2. Sunnah.com, through the intermediary dataset open-hadith-data: hadith

| Field | Value |
|---|---|
| Source ID | `src.sunnah_com` (legacy `SRC-SUNNAH-UPLOADED`, legacy name "Sunnah.com — ملف بيانات مقدم من المستخدم") |
| Source name | Sunnah.com |
| Original source | https://sunnah.com. Every record links to `https://sunnah.com/<collection>:<number>` |
| Intermediary dataset | `Jaguar16/open-hadith-data`, https://github.com/Jaguar16/open-hadith-data. Commit unknown |
| Records | 46,891 documents (`hadith_text`), 46,891 provenance records, in 17 collections (provenance `input_collection`): bukhari 7,252; nasai 5,754; mishkat 5,306; abudawud 5,274; ibnmajah 4,339; tirmidhi 3,954; darimi 3,406; muslim 3,087; riyadussalihin 1,896; malik 1,846; bulugh 1,557; ahmad 1,374; adab 1,322; shamail 402; nawawi40 42; qudsi40 40; shahwaliullah40 40 |
| Attribution | `source_name — origin_url` on every result |
| Licence as stated (intermediary, read 2026-12-18) | Structured data CC0 1.0. Arabic texts declared public domain by the repository. English translations subject to sunnah.com terms. **English translations were not imported into Basira** (only Arabic text, plus English grade and narrator fields in metadata) |
| Acquisition | File supplied by the owner; acquisition date and commit unknown. Combined input SHA-256 (all build inputs) `711c65e6…07` per `release_report` |
| Owner assertion | Publication permitted (owner statement) |
| Independent verification | Rights: not performed. Content: not compared with sunnah.com (host blocked from the work environment). `review_status = imported_reference_not_independently_reviewed` |
| Known limitations | 56 groups (113 records) share a sunnah.com key; they keep permanent internal UUIDs (owner decision). The `grade_ar` field holds only the label «حكم :» in 9,996 records. Grades are imported as stated and not normalized; `source_grade` sometimes disagrees with `grade_en`. `narrator` is often an English phrase. 26,521 records have no grade, which does not mean weak |

## 3. binbaz.org.sa, through the intermediary dataset binbaz_database: fatwas

| Field | Value |
|---|---|
| Source ID | `src.binbaz` (legacy `SRC-04`) |
| Source name | الموقع الرسمي للشيخ ابن باز (official website of Sheikh Ibn Baz) |
| Original source | https://binbaz.org.sa. Every record links to `https://binbaz.org.sa/fatwas/<number>/…` |
| Intermediary dataset | `rn0x/binbaz_database`, https://github.com/rn0x/binbaz_database. Commit unknown |
| Records | 18,710 documents (`fatwa`); 19,666 provenance records (956 duplicate inputs were merged at build time, and their provenance was kept). Input collections: `nur_ealaa_aldarb` 12,213 inputs, `fatawaa_aldurus` 5,673, `fatawaa_aljamie_alkabir` 1,780. 4 inputs were quarantined at build time for a missing question |
| Attribution | `source_name — origin_url` on every result |
| Licence as stated (intermediary, read 2026-12-18) | MIT License for the repository. This is a software licence and does **not** by itself license the binbaz.org.sa content |
| Acquisition | File supplied by the owner; acquisition date and commit unknown |
| Owner assertion | Publication permitted (owner statement) |
| Independent verification | Rights: not performed. Content: not compared with binbaz.org.sa. `review_status = imported_reference_not_independently_reviewed` |
| Known limitations | `scholar = null` until documented (owner decision). `publication_date` is not present. 338 answers are not separated (the full text is kept). The runtime E0 `reference` is the file sequence number; the canonical model uses `binbaz.org.sa fatwa <N>` |

## 4. Data mentioned by the owner but not in S0

| Item | Status |
|---|---|
| Reports by UNICEF and other organizations | Mentioned by the owner as earlier data. **Not present in S0; not obtained, not verified, not registered.** The canonical model has `institutional_report` and `research_paper` type specifications ready for a future source adapter. |
| Railway deployment copy | Mentioned by the owner. **Not accessed and not changed.** Its content and relation to S0 are unknown. |

No new sources were collected in Sprint 1.
