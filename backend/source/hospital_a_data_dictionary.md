# Hospital A — Source data dictionary and test notes

**Dataset:** `hospital_a_flat.ndjson`  
**Snapshot:** 2026-12-14  
**Source:** Fictional legacy US patient registration system serving Greater Boston, Massachusetts.  
**Format:** UTF-8 NDJSON, one flat JSON object per line; 100 records, 31 possible source fields.

All records are synthetic; no real patient records were used. Names are generated, street addresses are illustrative, locality/ZIP combinations are representative, emails use `example.invalid`, and telephone numbers use the fictional 555-0100–0199 range. This is a simulated source contract, not an actual vendor export or a representative demographic sample. Facility and provider codes are fictional. No target-specific fields or rules are included.

## Source fields

Types describe the intended source contract before schema inference or coercion. `Required` means required under this fictional source's validation rules, not a requirement imposed by an external standard.

| Field | JSON type | Required | Meaning / expected format |
|---|---|---|---|
| PAT_ID | integer | Yes | Unique internal patient row key; positive integer. |
| MRN | string | Yes | Medical record number; unique in this extract, `A` followed by seven digits. |
| FACILITY_CD | string | Yes | Registration facility code. |
| FNAME | string | Yes | Given name; Unicode permitted. |
| MNAME | string | No | Middle name; may be null, blank or absent. |
| LNAME | string | Yes | Family name; punctuation and Unicode permitted. |
| NAME_SUFFIX | string | No | Name suffix, e.g. `Jr`, `III`. |
| ADMIN_SEX | string | Yes | Administrative sex code; see dictionary below. |
| DOB | string | Yes | Date of birth in `MM/dd/yyyy`; must be a real calendar date no later than registration. |
| MARITAL_CD | string | Yes | Marital status code. |
| RACE_DESC | string | Yes | Legacy single-value race description, including Unknown. |
| ETHNICITY_CD | string | Yes | Ethnicity code. |
| PREF_LANG | string | No | Preferred spoken language as a display name. |
| ADDR1 | string | No | Street address line 1. |
| ADDR2 | string | No | Apartment/unit; may be null, blank or absent. |
| CITY | string | No | Mailing city. |
| STATE_CD | string | No | Two-letter US state abbreviation. |
| ZIP | string | No | Five digits or ZIP+4; retain leading zeros. |
| COUNTRY_CD | string | No | Two-letter country code; `US` in this extract. |
| HOME_PHONE | string | No | Home telephone in `+1-AAA-555-01XX` format for these synthetic records. |
| CELL_PHONE | string | No | Mobile telephone; same synthetic format. |
| EMAIL_ADDR | string | No | Email address; may be null, blank or absent. |
| EMERG_CONTACT_NAME | string | No | Emergency contact's recorded full name. |
| EMERG_CONTACT_REL | string | No | Relationship to patient. |
| EMERG_CONTACT_PHONE | string | No | Emergency contact telephone. |
| PCP_ID | string | No | Internal primary care provider key, e.g. `PRV-00490`. No provider master is supplied. |
| PAT_STATUS | string | Yes | Registration record lifecycle state. |
| DECEASED_FLAG | string | Yes | `Y` or `N`; independent of registration lifecycle. |
| REG_DATE | string | Yes | Original registration date, `yyyy-MM-dd`. |
| LAST_UPD_TS | string | Yes | Last source update, ISO 8601 UTC timestamp. Date must be on or after registration and on or before snapshot date. |
| BILLING_ACCOUNT | string | Yes | Internal billing account key; no billing master is supplied. |

## Local code dictionaries

| Field | Code meanings |
|---|---|
| FACILITY_CD | `BOS01` Boston; `CAM01` Cambridge; `QCY01` Quincy (fictional registration sites). |
| ADMIN_SEX | `M` Male; `F` Female; `U` Unknown/not recorded. This is administrative sex, not gender identity. |
| MARITAL_CD | `S` Single; `M` Married; `D` Divorced; `W` Widowed; `U` Unknown. |
| ETHNICITY_CD | `H` Hispanic or Latino; `NH` Not Hispanic or Latino; `U` Unknown. |
| PAT_STATUS | `A` Active registration; `I` Inactive registration; `X` Merged/retired record. `X` is retained for legacy history; successor record is outside this extract. |
| DECEASED_FLAG | `Y` Yes; `N` No. A deceased patient must not have an active registration in this fictional system. |
| EMERG_CONTACT_REL | `SPOUSE`, `PARENT`, `GUARDIAN`, `SIBLING`, `CHILD`, `FRIEND`, `PARTNER`. |
| RACE_DESC | White; Black or African American; Asian; American Indian or Alaska Native; Native Hawaiian or Other Pacific Islander; Other; Unknown. These are fictional legacy-system display values, not a claim of current regulatory classification compliance. |

Optional fields may be null; the explicitly designated blank/missing fields are accepted as absent information. A patient can lack contact details or an address. Unknown codes explicitly listed above are valid. The emergency contact fields are supplied together or all null. A merged or inactive registration is not inherently erroneous.

## Test oracle (keep separate from the source data)

85 ordinary records + 10 deliberately designed valid edge cases + 5 deliberately faulty records = 100. Normal records can also have routine optional null values. The following IDs identify the specially constructed cases; there are no test labels inside the NDJSON.

### Valid edge cases — accept under source rules

| PAT_ID | Scenario |
|---|---|
| 100006 | Optional empty strings in middle name, address line 2 and email; null home phone. |
| 100014 | Unicode accents, curly apostrophe, hyphen and compound given name. |
| 100023 | Unknown administrative sex, marital status, race and ethnicity; null language. |
| 100031 | Newborn registered on date of birth; no personal phone/email; parent contact present. |
| 100044 | Centenarian with a valid leap-day birth date (02/29/1924). |
| 100053 | Valid ZIP+4 address with leading zero. |
| 100062 | Deceased, inactive registration; no assigned primary provider. |
| 100074 | No recorded address or personal contact methods. |
| 100086 | Merged/retired source record (`X`). |
| 100095 | Optional properties omitted entirely (MNAME, EMAIL_ADDR, ADDR2); null emergency contact and provider. |

### Faulty cases — reject or quarantine under strict source validation

| PAT_ID | Field | Fault |
|---|---|---|
| 100011 | MRN | Required identifier is null. |
| 100037 | DOB | Impossible date, 02/30/1984. |
| 100057 | ADMIN_SEX | Unsupported local code `Q`. |
| 100081 | ZIP | JSON number `2150` instead of string; original leading zero lost. |
| 100099 | LAST_UPD_TS | Update date precedes original registration date. |

Expected outcome under the stated rules: 95 accepted, 5 rejected. Other validation policies may differ. All 100 lines are syntactically valid JSON; malformed-JSON ingestion testing is deliberately excluded. A permissive parser or Spark schema inference may coerce mixed types, so test the ZIP type fault against raw JSON before coercion if exact JSON type validation is required. The file has been checked for parseability, record count, unique internal IDs, flatness, expected field presence, and the five designated failures; it has not been transformed or validated against a target standard.
